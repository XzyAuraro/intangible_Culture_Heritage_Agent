"""Thin MCP adapter: all museum decisions remain in the running application."""

import asyncio
import json
import logging
import os
import sys
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urlsplit

from dotenv import load_dotenv
from mcp.server.fastmcp import FastMCP
from mcp.types import CallToolResult, TextContent

from palace_services.stackchan import spoken_dialogue


ROOT = Path(__file__).parent
for name in (".env.local", ".env.deepseek.local", ".env.stackchan.local"):
    load_dotenv(ROOT / name, override=False)
if sys.platform == "win32":
    for stream in (sys.stderr, sys.stdout):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")

logger = logging.getLogger("stackchan_palace_mcp")
mcp = FastMCP("PalaceMuseumGuide", instructions=(
    "StackChan是故宫角色与现实游客交谈的身体，不是转述员。故宫话题、身份追问和继续讲解都调用讲解工具。"
    "工具content中的文本是可以直接说出的台词，原样说出，不添加姓名标签、某某说、转述引导或自行续写。"
    "structuredContent只供状态处理，不朗读其中的姓名、JSON、事件ID或视觉来源。"
    "连续追问沿用当前角色；游客明确换人时再指定target_character_id。"
    "拍照必须先征得游客同意，仅转交真实相机返回的可见细节；没有结果不假装看见，不伪造动作或播放回执。"
))


def speech_result(result: dict[str, Any], fallback: str) -> CallToolResult:
    metadata = {key: value for key, value in result.items() if key not in {"request_fingerprint", "request_id"}}
    # Speaker captions and delivery receipts must never be serialized as audible text.
    text = spoken_dialogue(result["turns"]) if result.get("turns") else result.get("speech_text") or result.get("text") or fallback
    metadata["speech_text"] = text
    metadata["speak_role_names"] = False
    return CallToolResult(content=[TextContent(type="text", text=text)], structuredContent=metadata,
                          isError=result.get("success") is False)


def configured_session_id(value: str = "") -> str:
    configured = os.getenv("STACKCHAN_SESSION_ID", "").strip()
    if not configured:
        raise ValueError("请先配置 STACKCHAN_SESSION_ID，与网页配对链接保持一致。")
    if value and value != configured:
        raise ValueError("设备只能访问绑定的展台会话。")
    return configured


def guide_backend(payload: dict[str, Any]) -> dict[str, Any]:
    result = backend_request("/api/stackchan/guide", payload)
    if not isinstance(result, dict) or result.get("schema_version") != 2:
        raise ValueError("后台不是当前 StackChan v2 讲解接口。")
    return result


def backend_request(path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    base = os.getenv("STACKCHAN_BACKEND_URL", f"http://127.0.0.1:{os.getenv('PORT', '8000')}").strip().rstrip("/")
    parsed = urlsplit(base)
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("STACKCHAN_BACKEND_URL 不能包含密钥、查询参数或片段。")
    if not parsed.hostname or parsed.scheme not in {"http", "https"}:
        raise ValueError("STACKCHAN_BACKEND_URL 必须是 HTTP(S) 服务地址。")
    if parsed.scheme != "https" and parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
        raise ValueError("远程后台必须使用 HTTPS。")
    token = os.getenv("DEVICE_API_TOKEN", "").strip()
    if not token:
        raise ValueError("请配置 DEVICE_API_TOKEN；密钥不要告诉模型或游客。")
    request = urllib.request.Request(
        f"{base}{path}", data=json.dumps(payload).encode("utf-8") if payload is not None else None,
        headers={"Content-Type": "application/json", "X-Device-Token": token}, method="POST" if payload is not None else "GET",
    )

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None

    # Do not forward the device secret to an unexpected redirect destination.
    with urllib.request.build_opener(NoRedirect).open(request, timeout=100) as response:
        result = json.loads(response.read().decode("utf-8"))
    if not isinstance(result, dict):
        raise ValueError("后台没有返回结构化结果。")
    return result


async def museum_guide_result(
    question: str, gallery_id: str = "", artifact_id: str = "",
    max_chars: int = 300, session_id: str = "", target_character_id: str = "",
    observation_id: str = "",
) -> dict[str, Any]:
    """故宫讲解、点名乾隆或唐英、解释当前网页文物时调用。

    返回经过本项目核验的角色台词。按 turns 顺序播报，不补写事实，不替游客回答。
    当前文物优先跟随绑定网页；总览未选品时不假定第一件文物。
    返回 needs_observation 时先询问游客同意，再调用设备原生相机，最后用 palace_visual_guide 转交结果。
    工具返回不代表播放完成，不得由模型伪造播放回执。不控制舵机、相机或设置。
    max_chars 为旧版兼容参数，不再截断后台已核验的台词。
    """
    del max_chars
    try:
        session = configured_session_id(session_id)
        query = str(question or "请讲解当前文物。").strip()
        if not query or len(query) > 600:
            raise ValueError("问题长度应为 1 至 600 字。")
        payload: dict[str, Any] = {"session_id": session, "text": query, "request_id": uuid.uuid4().hex}
        for key, value in (("gallery_id", gallery_id), ("artifact_id", artifact_id), ("target_character_id", target_character_id), ("observation_id", observation_id)):
            if value:
                payload[key] = value
        result = await asyncio.to_thread(guide_backend, payload)
        return {
            key: value for key, value in {"success": True, **result}.items()
            if key not in {"request_fingerprint", "request_id"}
        }
    except urllib.error.HTTPError as exc:
        logger.warning("Museum backend rejected MCP request: HTTP %s", exc.code)
        return {"success": False, "text": "本次讲解没有接通，请确认网页选馆与设备配对。", "error": f"backend_http_{exc.code}", "playback_acknowledged": False}
    except (ValueError, OSError) as exc:
        logger.warning("Museum MCP request failed: %s", type(exc).__name__)
        return {"success": False, "text": "故宫讲解服务暂未接通，请检查展台配置后重试。", "error": type(exc).__name__, "playback_acknowledged": False}


async def camera_backend(path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    try:
        return await asyncio.to_thread(backend_request, path, payload)
    except urllib.error.HTTPError as exc:
        return {"success": False, "error": f"backend_http_{exc.code}", "text": "观察请求暂未完成，请确认选馆、授权和设备状态。", "image_seen": False}
    except (ValueError, OSError) as exc:
        return {"success": False, "error": type(exc).__name__, "text": "设备网关暂未接通。", "image_seen": False}


async def request_observation_result(question: str) -> dict[str, Any]:
    """请求一次器物观察，先征得游客同意。只创建请求，不会自动拍照。

    出厂小智相机可用时，游客同意后调用其原生 self.camera.take_photo，
    再用 palace_visual_guide 转交识别结果。没有照片或结果时不能假装看见。
    云端原图上传仅适用于已适配授权和回传协议的设备。
    """
    try:
        session = configured_session_id()
    except ValueError:
        return {"success": False, "error": "session_not_configured"}
    result = await camera_backend("/api/stackchan/camera/request", {"session_id": session, "question": question, "source": "stackchan_snapshot"})
    if result.get("request_id"):
        result["next_step"] = "征得游客同意后使用设备原生相机；再将识别文字交给 palace_visual_guide。此工具没有执行拍照。"
    return result


async def observation_status_result() -> dict[str, Any]:
    """读取本展台最近一次观察状态；不拍照、不授权、不生成新的观察。"""
    try:
        query = urlencode({"session_id": configured_session_id()})
    except ValueError:
        return {"success": False, "error": "session_not_configured"}
    return await camera_backend(f"/api/stackchan/camera/state?{query}")


async def visual_guide_result(question: str, request_id: str = "", observed_details: str = "", target_character_id: str = "") -> dict[str, Any]:
    """让故宫角色解释本次观察。observed_details 只能填原生相机刚返回的可见细节。

    禁止凭空补写识别结果。文字转述会标记为未收到原图，不能据此鉴定真伪、年代、价格或具体馆藏。
    若后台已接收授权照片，可留空 observed_details，按 request_id 使用已核验的观察。
    """
    if observed_details:
        if not request_id:
            pending = await observation_status_result()
            issued = pending if pending.get("status") in {"awaiting_consent", "ready_to_capture"} else await request_observation_result(question)
            request_id = issued.get("request_id", "")
            if not request_id:
                return issued
        try:
            session = configured_session_id()
        except ValueError:
            return {"success": False, "error": "session_not_configured"}
        result = await camera_backend("/api/stackchan/camera/report", {"session_id": session, "request_id": request_id, "description": observed_details})
    else:
        result = await observation_status_result()
    observation = result.get("observation") or {}
    if (request_id and result.get("request_id") != request_id) or not observation.get("id"):
        return {"success": False, "text": "这次还没有可用的观察，请先征得同意并拍照，不要猜测画面。", "image_seen": False}
    answer = await museum_guide_result(question, target_character_id=target_character_id, observation_id=observation["id"])
    answer["observation_source"] = observation["source"]
    answer["image_seen"] = observation["image_seen"]
    return answer


async def device_status_result() -> dict[str, Any]:
    """检查云端配置和设备协议能力；不把云端就绪当作真机在线，不控制硬件。"""
    try:
        query = urlencode({"session_id": configured_session_id()})
    except ValueError:
        return {"success": False, "error": "session_not_configured"}
    return await camera_backend(f"/api/stackchan/status?{query}")


@mcp.tool()
async def palace_museum_guide(
    question: str, gallery_id: str = "", artifact_id: str = "",
    max_chars: int = 300, session_id: str = "", target_character_id: str = "", observation_id: str = "",
) -> CallToolResult:
    """故宫角色直接发言；讲解、点名、你是谁、继续讲等追问均调用。只原样说出content文本，不加姓名或转述。

    当前选品跟随绑定网页；不指定target_character_id时由后台保持当前角色。状态只在structuredContent中，不朗读。
    needs_observation表示尚需同意和真实拍照；工具不拍照、不控制硬件，也不代表已播放。
    """
    result = await museum_guide_result(question, gallery_id, artifact_id, max_chars, session_id, target_character_id, observation_id)
    return speech_result(result, "这次没有接通，请再问一次。")


@mcp.tool()
async def palace_request_observation(question: str) -> CallToolResult:
    """请求单次实物观察，不会拍照。先询问同意，再用设备原生相机；识别结果交给palace_visual_guide。"""
    result = await request_observation_result(question)
    result["text"] = "可以让我看一张你眼前物品的照片吗？" if result.get("request_id") else "这次还不能拍照，请先检查观察状态。"
    # Camera request IDs are protocol handles, unlike a guide request's private retry ID.
    response = speech_result(result, result["text"])
    if result.get("request_id"):
        response.structuredContent["request_id"] = result["request_id"]
    return response


@mcp.tool()
async def palace_observation_status() -> CallToolResult:
    """读取观察状态，不拍照、不授权。structuredContent供流程判断，不要读出JSON。"""
    result = await observation_status_result()
    result["text"] = "这次观察已经有结果。" if (result.get("observation") or {}).get("id") else "这次还没有可用的观察结果。"
    response = speech_result(result, result["text"])
    if result.get("request_id"):
        response.structuredContent["request_id"] = result["request_id"]
    return response


@mcp.tool()
async def palace_visual_guide(question: str, request_id: str = "", observed_details: str = "", target_character_id: str = "") -> CallToolResult:
    """角色通过身体的视觉通道回应眼前实物。只说content台词，不加姓名、某某说或据设备转述。

    observed_details仅填写刚才真实原生相机返回的细节，禁止猜测。文字描述不等于云端收到原图，
    来源和image_seen留在structuredContent中；不能据此鉴定真伪、年代、价格或具体馆藏。
    """
    return speech_result(await visual_guide_result(question, request_id, observed_details, target_character_id), "这次还没有看清，请再试一次。")


@mcp.tool()
async def palace_device_status() -> CallToolResult:
    """检查配置和协议，不控制硬件。云端就绪不代表真机已执行动作，状态JSON不要朗读。"""
    result = await device_status_result()
    result["text"] = "已检查云端状态，实际拍照和发声仍需设备确认。" if result.get("success") is not False else "这次没有接通设备网关。"
    return speech_result(result, result["text"])


if __name__ == "__main__":
    mcp.run(transport="stdio")
