import asyncio
import logging
import os
import signal
import sys
import time
from pathlib import Path

import websockets
from dotenv import load_dotenv


ROOT = Path(__file__).parent
SERVER_SCRIPT = ROOT / "stackchan_mcp_server.py"
INITIAL_BACKOFF_SECONDS = 1
MAX_BACKOFF_SECONDS = 60
BRIDGE_STATUS = {"state": "not_started", "last_connected_at": None, "last_error": None}


def load_local_env() -> None:
    for name in (".env.local", ".env.deepseek.local", ".env.stackchan.local"):
        load_dotenv(ROOT / name, override=False)


load_local_env()
logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")
logger = logging.getLogger("XIAOZHI_MCP_BRIDGE")


def endpoint_from_env() -> str:
    endpoint = os.getenv("XIAOZHI_MCP_ENDPOINT") or os.getenv("MCP_ENDPOINT") or ""
    if not endpoint:
        raise RuntimeError("请先在 .env.local 或环境变量中设置 XIAOZHI_MCP_ENDPOINT。")
    return endpoint


async def pipe_websocket_to_process(websocket, process: asyncio.subprocess.Process) -> None:
    while True:
        message = await websocket.recv()
        if isinstance(message, bytes):
            message = message.decode("utf-8")
        if process.stdin is None:
            raise RuntimeError("MCP server stdin is unavailable")
        process.stdin.write((message + "\n").encode("utf-8"))
        await process.stdin.drain()


async def pipe_process_to_websocket(process: asyncio.subprocess.Process, websocket) -> None:
    if process.stdout is None:
        raise RuntimeError("MCP server stdout is unavailable")
    while True:
        data = await process.stdout.readline()
        if not data:
            raise RuntimeError("MCP server process ended")
        await websocket.send(data.decode("utf-8"))


async def pipe_stderr(process: asyncio.subprocess.Process) -> None:
    if process.stderr is None:
        return
    while True:
        data = await process.stderr.readline()
        if not data:
            return
        sys.stderr.write(data.decode("utf-8", errors="replace"))
        sys.stderr.flush()


async def connect_once(endpoint: str) -> None:
    BRIDGE_STATUS["state"] = "connecting"
    logger.info("Connecting StackChan text-only MCP guide service...")
    async with websockets.connect(endpoint) as websocket:
        BRIDGE_STATUS.update(state="connected", last_connected_at=int(time.time() * 1000), last_error=None)
        logger.info("Connected. StackChan MCP page should show Online.")
        process = await asyncio.create_subprocess_exec(
            sys.executable, str(SERVER_SCRIPT),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=os.environ.copy(),
        )
        tasks = [asyncio.create_task(pump) for pump in (
            pipe_websocket_to_process(websocket, process),
            pipe_process_to_websocket(process, websocket),
            pipe_stderr(process),
        )]
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        finally:
            BRIDGE_STATUS["state"] = "disconnected"
            logger.info("Stopping local MCP server process.")
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            if process.returncode is None:
                process.terminate()
            try:
                await asyncio.wait_for(process.wait(), timeout=5)
            except asyncio.TimeoutError:
                process.kill()
                await process.wait()


async def run_forever() -> None:
    endpoint = endpoint_from_env()
    backoff = INITIAL_BACKOFF_SECONDS
    while True:
        try:
            await connect_once(endpoint)
            backoff = INITIAL_BACKOFF_SECONDS
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            BRIDGE_STATUS.update(state="retrying", last_error=type(exc).__name__)
            logger.warning("MCP bridge disconnected: %s. Reconnecting in %ss.", type(exc).__name__, backoff)
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, MAX_BACKOFF_SECONDS)


def stop(*_args) -> None:
    logger.info("Stopping StackChan MCP bridge.")
    raise KeyboardInterrupt


if __name__ == "__main__":
    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)
    try:
        asyncio.run(run_forever())
    except KeyboardInterrupt:
        logger.info("Stopped.")
