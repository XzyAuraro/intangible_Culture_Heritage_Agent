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
    "工具content中的文本是可以直接说出的台词，必须从头到尾读完每段再等待游客回答；不添加姓名标签、某某说、转述引导或自行续写。"
    "structuredContent只供状态处理，不朗读其中的姓名、JSON、事件ID或视觉来源。"
    "连续追问沿用当前角色；游客明确换人时再指定target_character_id。"
    "每次只把本轮游客原话传给 palace_museum_guide，不拼接上一轮问题。"
    "游客要请某馆或本馆的讲解员来时，直接把原话交给 palace_museum_guide，不自行承诺转达。"
    "询问当前展馆、故人在哪里或在做什么时，必须调用宫廷讲解工具查状态，不沿用指定角色，也不要自行回答读不到。"
    "拍照必须先征得游客同意。不要播报或自行解读相机结果，立即调用 palace_visual_guide，"
    "保留游客原话和点名，仅转交真实相机返回的可见细节，只读角色回复。没有结果不假装看见，不伪造动作或播放回执。"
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


def guide_http_error(exc: urllib.error.HTTPError) -> dict[str, Any]:
    detail = ""
    try:
        body = json.loads(exc.read(4096)) if exc.fp is not None else {}
        if isinstance(body, dict) and isinstance(body.get("detail"), str):
            detail = body["detail"]
    except (ValueError, OSError):
        pass
    # Match only known categories; never expose arbitrary upstream messages or credentials.
    reason, text = "backend_unavailable", "讲解服务暂时没有完成这次请求，请稍后再试。"
    if exc.code == 403 and detail == "设备只能访问绑定的展台会话。":
        reason, text = "session_mismatch", "设备只能访问绑定的展台会话，请打开配对网页后选馆。"
    elif exc.code in {401, 403}:
        reason, text = "device_auth_failed", "设备身份校验未通过，需要检查服务端的设备配置。"
    elif exc.code == 422:
        if detail == "该角色不能作为回答者。":
            reason, text = "invalid_speaker", "没有识别到可讲解的角色，请点名乾隆或本馆讲解者。"
        elif detail == "该角色不属于当前展馆，请选择本馆讲解者。":
            reason, text = "speaker_outside_scene", "这位讲解者不负责当前展馆，请选择本馆讲解者或乾隆。"
        elif detail == "请选择网页展馆，或说出要参观的展馆名称。":
            reason, text = "gallery_required", "还没有确定展馆，请先在配对网页选馆，或直接说出展馆名称。"
        else:
            reason, text = "invalid_arguments", "这次工具参数不正确，请按游客原问题重新发起讲解。"
    elif exc.code == 409:
        if detail.startswith("当前场景不能执行该人物行动："):
            reason, text = "scene_action_rejected", "当前场景暂不能让这位人物发言，请重新点名本馆讲解者或乾隆。"
        elif detail.startswith("camera_"):
            reason, text = "observation_expired", "这次观察已失效，请重新发起一次实物观察。"
        else:
            reason, text = "context_changed", "刚才的场景或对话已变化，请停留在当前展馆后再问一次。"
    elif exc.code == 404:
        reason, text = "entity_not_found", "没有找到指定的展馆或文物，请换一个明确名称。"
    elif exc.code == 429:
        reason, text = "rate_limited", "提问有点密集，请稍等一下再问。"
    logger.warning("Museum backend rejected MCP request: HTTP %s reason=%s", exc.code, reason)
    return {"success": False, "text": text, "error": f"backend_http_{exc.code}",
            "reason": reason, "http_status": exc.code, "playback_acknowledged": False}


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
        return guide_http_error(exc)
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
        result["next_step"] = "征得游客同意后使用设备原生相机，只提取可见细节，不播报。立即携带原问题、点名和 request_id 调用 palace_visual_guide。此工具没有执行拍照。"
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
    """故宫角色直接发言；参观故宫、播放序章、继续、回答人物反问、跳过介绍、切馆、查人物行踪、请人、讲解和追问均调用。
    question保留游客原话。只原样说出content文本，换行处稍停，不加姓名或转述，不读动作。提问后等游客回答。

    当前场馆、选品和故人动态跟随绑定网页；游客问当前位置或动态时也调用本工具，保留本轮原话，不附加历史。
    只在游客明确点名时指定target_character_id。状态只在structuredContent中，不朗读。
    点名乾隆可用qianlong、乾隆或乾隆皇帝，唐英可用tang_ying或唐英；其他角色接受已登记的中文名或内部ID。
    needs_observation表示尚需同意和真实拍照；工具不拍照、不控制硬件，也不代表已播放。
    """
    result = await museum_guide_result(question, gallery_id, artifact_id, max_chars, session_id, target_character_id, observation_id)
    return speech_result(result, "这次没有接通，请再问一次。")


@mcp.tool()
async def palace_request_observation(question: str) -> CallToolResult:
    """请求单次实物观察，保留原话和点名。先询问同意，再用设备原生相机；不播报识别结果，立即交给palace_visual_guide。"""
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
