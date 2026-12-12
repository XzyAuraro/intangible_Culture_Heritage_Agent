import asyncio
import copy
import hashlib
import hmac
import json
import logging
import math
import os
import re
import secrets
import sqlite3
import threading
import time
import uuid
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from typing import Any, Literal

import edge_tts
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from dotenv import load_dotenv

from palace_services.agent_runtime import actor_runtime_defaults, build_turn_candidates
from palace_services.ai import AIClient
from palace_services.config import AISettings
from palace_services.delivery import acknowledge_delivery, queue_delivery
from palace_services.visit_context import is_followup, query_intent, visit_recall
from palace_services.letters import draft_letter, decide_letter
from palace_services.stackchan import (
    named_role, spoken_dialogue, resolve_context as resolve_stackchan_context,
    device_scene, live_visit_query, travel_destination,
)
from palace_services.vision import (
    CameraConsent, CameraRequest, ReportedObservation, MAX_IMAGE_BYTES,
    OBSERVATION_TTL_MS, analyze_image, current_request, new_request,
    observation_context, visual_fallback, needs_observation, ground_visual_reply,
)
from palace_services.director import (
    character_allowed_in_scene,
    scene_actions,
    validate_scene_action,
)
from palace_services.facts import fact_card_for, ground_with_fact_card, load_fact_cards
from palace_services.living_world import (
    LIVING_WORLD_VERSION,
    advance_living_world,
    choose_living_actor,
    fallback_living_utterance,
    host_visitor,
    initialize_living_world,
    living_prompt_context,
    living_snapshot,
    normalize_self_reference,
    record_living_action,
    release_departed_hosts,
    self_reference_term,
    temporal_action_violation,
)
from palace_services.memory import (
    apply_memory_events,
    detect_user_signals,
    open_understanding_threads,
    resolve_unresolved_threads,
    retrieve_character_memory,
    unresolved_threads_for,
    visit_memory_brief,
)


logger = logging.getLogger("palace_agent")
if not logger.handlers:
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(message)s"))
    logger.addHandler(handler)
logger.setLevel(logging.INFO)

ROOT = Path(__file__).parent
AUDIO_DIR = ROOT / "static_audio"
DATA_DIR = ROOT / "data"
PALACE_PATH = DATA_DIR / "palace_museum_demo.json"
PERSONA_CORPUS_PATH = DATA_DIR / "palace_persona_corpus.json"
CHARACTER_REGISTRY_PATH = DATA_DIR / "character_registry.json"
WORLD_STORY_TEMPLATES_PATH = DATA_DIR / "world_story_templates.json"
WORLD_INTRO_PATH = DATA_DIR / "world_intro.json"
BUILDING_HISTORY_PATH = DATA_DIR / "building_history.json"
GALLERY_GAMEPLAY_PATH = DATA_DIR / "gallery_gameplay.json"
CHARACTER_APPEARANCE_PATH = DATA_DIR / "character_appearance.json"
WORLD_LIFE_PATH = DATA_DIR / "world_life.json"
LIVING_WORLD_PATH = DATA_DIR / "living_world.json"
SOURCE_MANIFEST_PATH = DATA_DIR / "source_manifest.json"
FACT_CARDS_PATH = DATA_DIR / "palace_fact_cards.json"
STATE_DB_PATH = Path(os.getenv("PALACE_STATE_DB_PATH") or DATA_DIR / "palace_state.db")

AUDIO_DIR.mkdir(exist_ok=True)
DATA_DIR.mkdir(exist_ok=True)


def load_local_env() -> None:
    # Server environment takes precedence over ignored local development files.
    load_dotenv(ROOT / ".env.local", override=False)
    load_dotenv(ROOT / ".env.deepseek.local", override=False)
    load_dotenv(ROOT / ".env.stackchan.local", override=False)


load_local_env()


def default_session_id() -> str:
    value = os.getenv("DEFAULT_SESSION_ID", "public-demo").strip()
    return re.sub(r"[^a-zA-Z0-9_.:-]", "_", value)[:80] or "public-demo"


def stackchan_session_id() -> str:
    value = os.getenv("STACKCHAN_SESSION_ID", "").strip() or default_session_id()
    return re.sub(r"[^a-zA-Z0-9_.:-]", "_", value)[:80] or "public-demo"


def normalize_session_id(value: str | None) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_.:-]", "_", (value or "").strip())[:80]
    return cleaned or default_session_id()


def allowed_origins() -> list[str]:
    configured = [
        item.strip()
        for item in os.getenv("ALLOWED_ORIGINS", "").split(",")
        if item.strip()
    ]
    if configured:
        return configured
    return [
        "http://127.0.0.1:8000",
        "http://localhost:8000",
        "http://127.0.0.1:8001",
        "http://localhost:8001",
    ]


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global _stackchan_mcp_task, _audio_cleanup_task
    cleanup_audio()
    cleanup_expired_state()
    cleanup_runtime_caches()
    _audio_cleanup_task = asyncio.create_task(audio_cleanup_loop())
    if stackchan_mcp_enabled():
        prepare_stackchan_bridge()
        from xiaozhi_mcp_bridge import run_forever

        _stackchan_mcp_task = asyncio.create_task(run_forever())
    try:
        yield
    finally:
        tasks = [_stackchan_mcp_task, _audio_cleanup_task]
        for task in tasks:
            if task is not None:
                task.cancel()
        for task in tasks:
            if task is None:
                continue
            try:
                await task
            except asyncio.CancelledError:
                pass
        _stackchan_mcp_task = None
        _audio_cleanup_task = None


app = FastAPI(title="Palace Museum Virtual Guide Agent", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins(),
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type", "Cache-Control", "X-Session-ID"],
)
app.add_middleware(GZipMiddleware, minimum_size=1024)
app.mount("/static", StaticFiles(directory=AUDIO_DIR), name="static")
app.mount("/assets", StaticFiles(directory=ROOT / "assets"), name="assets")
app.mount("/web", StaticFiles(directory=ROOT / "web"), name="web")


_stackchan_mcp_task: asyncio.Task | None = None
_audio_cleanup_task: asyncio.Task | None = None
_state_lock = threading.RLock()
_catalog_cache_lock = threading.Lock()
_tts_locks: dict[str, asyncio.Lock] = {}
_tts_semaphore: asyncio.Semaphore | None = None
_palace_index_cache: dict[str, Any] | None = None
APP_STARTED_AT = time.time()


def public_cache_control(path: str) -> str | None:
    """Return a CDN-friendly cache policy for immutable site resources."""
    if path == "/sw.js":
        return "no-cache, must-revalidate"
    if path in {"/", "/index.html"}:
        return "no-cache, must-revalidate"
    if path.startswith("/static/"):
        # Generated speech filenames contain a content digest.
        return "public, max-age=2592000, immutable"
    if path.startswith("/assets/"):
        return "public, max-age=604800, stale-while-revalidate=86400"
    if path.startswith("/web/"):
        return "public, max-age=86400, stale-while-revalidate=604800"
    return None


def tts_semaphore() -> asyncio.Semaphore:
    global _tts_semaphore
    if _tts_semaphore is None:
        _tts_semaphore = asyncio.Semaphore(
            max(1, int(os.getenv("TTS_MAX_CONCURRENCY", "6")))
        )
    return _tts_semaphore


def stackchan_mcp_enabled() -> bool:
    flag = os.getenv("ENABLE_STACKCHAN_MCP_BRIDGE", "").strip().lower()
    endpoint = os.getenv("XIAOZHI_MCP_ENDPOINT") or os.getenv("MCP_ENDPOINT")
    return flag in {"1", "true", "yes", "on"} and bool(endpoint)


def prepare_stackchan_bridge() -> None:
    if not stackchan_mcp_enabled():
        return
    # The child adapter inherits this process-only secret; it is never served to browsers.
    if not os.getenv("DEVICE_API_TOKEN", "").strip():
        os.environ["DEVICE_API_TOKEN"] = secrets.token_urlsafe(32)
    if not os.getenv("STACKCHAN_SESSION_ID", "").strip():
        os.environ["STACKCHAN_SESSION_ID"] = stackchan_session_id()


AI_SETTINGS = AISettings.from_env()
API_KEY = AI_SETTINGS.api_key
ai_service = AIClient(
    API_KEY,
    provider=AI_SETTINGS.provider, model=AI_SETTINGS.model, base_url=AI_SETTINGS.base_url,
    timeout_seconds=AI_SETTINGS.timeout_seconds, max_retries=AI_SETTINGS.max_retries,
    thinking=AI_SETTINGS.thinking, reasoning_effort=AI_SETTINGS.reasoning_effort,
    max_output_tokens=AI_SETTINGS.max_output_tokens,
)


def classify_ai_error(exc: Exception) -> dict[str, Any]:
    return ai_service.classify_error(exc)


def ai_health_snapshot() -> dict[str, Any]:
    return ai_service.health()


def initial_ai_status() -> dict[str, Any]:
    return {
        **ai_service.public_config(),
        "status": "ready" if ai_service.api_key else "disabled",
    }


def reset_ai_circuit_breaker() -> None:
    ai_service.reset()


async def request_completion(messages: list[dict[str, str]], temperature: float):
    return await ai_service.complete(messages, temperature)


@contextmanager
def state_connection():
    # SQLite's transaction context commits but does not close its file handle.
    conn = sqlite3.connect(STATE_DB_PATH, timeout=5)
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def init_state_db() -> None:
    with _state_lock:
        with state_connection() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA busy_timeout=5000")
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS web_state (
                    session_id TEXT PRIMARY KEY,
                    payload TEXT NOT NULL,
                    updated_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS stackchan_state (
                    session_id TEXT PRIMARY KEY,
                    payload TEXT NOT NULL,
                    created_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS world_state (
                    session_id TEXT PRIMARY KEY,
                    payload TEXT NOT NULL,
                    updated_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS camera_state (
                    session_id TEXT PRIMARY KEY,
                    payload TEXT NOT NULL,
                    updated_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS device_relationships (
                    device_id TEXT NOT NULL,
                    artifact_id TEXT NOT NULL,
                    persona_name TEXT NOT NULL,
                    score INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL,
                    PRIMARY KEY (device_id, artifact_id, persona_name)
                );
                CREATE TABLE IF NOT EXISTS rate_limit_events (
                    bucket_key TEXT NOT NULL,
                    observed_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_rate_limit_events_bucket
                    ON rate_limit_events (bucket_key, observed_at);
                """
            )


init_state_db()


def read_persisted_state(table: str, session_id: str | None = None) -> dict[str, Any]:
    session = normalize_session_id(session_id)
    with _state_lock:
        with state_connection() as conn:
            row = conn.execute(
                f"SELECT payload FROM {table} WHERE session_id = ?",
                (session,),
            ).fetchone()
    if not row:
        return {"active": False, "session_id": session}
    try:
        payload = json.loads(row[0])
    except (TypeError, json.JSONDecodeError):
        return {"active": False, "session_id": session}
    payload["session_id"] = session
    return payload


def publish_persisted_state(
    table: str,
    timestamp_field: str,
    payload: dict[str, Any],
    session_id: str | None = None,
) -> dict[str, Any]:
    session = normalize_session_id(session_id)
    now = int(time.time() * 1000)
    state = {
        "active": True,
        "session_id": session,
        "event_id": uuid.uuid4().hex,
        timestamp_field: now,
        **payload,
    }
    encoded = json.dumps(state, ensure_ascii=False, separators=(",", ":"))
    with _state_lock:
        with state_connection() as conn:
            conn.execute(
                f"""
                INSERT INTO {table} (session_id, payload, {timestamp_field})
                VALUES (?, ?, ?)
                ON CONFLICT(session_id) DO UPDATE SET
                    payload = excluded.payload,
                    {timestamp_field} = excluded.{timestamp_field}
                """,
                (session, encoded, now),
            )
    return state


def read_stackchan_state(session_id: str | None = None) -> dict[str, Any]:
    return read_persisted_state("stackchan_state", session_id)


def publish_stackchan_state(payload: dict[str, Any], session_id: str | None = None) -> dict[str, Any]:
    return publish_persisted_state("stackchan_state", "created_at", payload, session_id)


def read_web_state(session_id: str | None = None) -> dict[str, Any]:
    return read_persisted_state("web_state", session_id)


def publish_web_state(payload: dict[str, Any], session_id: str | None = None) -> dict[str, Any]:
    with _state_lock:
        previous = read_web_state(session_id)
        same_context = previous.get("active") and previous.get("gallery_id") == payload.get("gallery_id") and previous.get("artifact_id") == payload.get("artifact_id")
        context_id = previous.get("context_id") if same_context else None
        result = publish_persisted_state("web_state", "updated_at", {**payload, "context_id": context_id or uuid.uuid4().hex}, session_id)
        if previous.get("gallery_id") != result.get("gallery_id"):
            world = read_world_state(session_id)
            living = world.get("living_world") or {}
            if any(actor.get("activity_id") == "hosting" for actor in living.get("actors", {}).values()):
                characters, _ = living_character_data()
                if release_departed_hosts(living, load_living_world_config(), characters, result.get("gallery_id")):
                    publish_persisted_state("world_state", "updated_at", world, session_id)
        return result


WORLD_STATE_VERSION = 6


def default_world_state(session_id: str | None = None) -> dict[str, Any]:
    return {
        "active": False,
        "session_id": normalize_session_id(session_id),
        "version": WORLD_STATE_VERSION,
        "world_time": None,
        "scene_id": "palace",
        "gallery_id": None,
        "artifact_id": None,
        "previous_artifact_id": None,
        "story_beat": "idle",
        "story_progress": {},
        "story_completed": [],
        "current_speaker": None,
        "event_log": [],
        "question_log": [],
        "choice_log": [],
        "correction_log": [],
        "gallery_history": [],
        "artifact_history": [],
        "cards": [],
        "unlocked_route_stops": [],
        "relationships": {},
        "memory_events": [],
        "delivery_lines": [],
        "character_memory": {},
        "unresolved_threads": [],
        "user_preferences": {
            "explanation_depth": "standard",
            "speaking_scope": "ensemble",
            "preferred_speaker": None,
            "preferred_gallery": None,
        },
        "director_actions": [],
        "agent_proposals": [],
        "world_clock": {"tick": 0, "updated_at": None},
        "living_world": None,
        "event_queue": [],
        "active_actions": [],
        "triggered_events": [],
        "playback": {"status": "idle", "line_id": None},
        "actors": {
            "qianlong": {
                "presence": "remote_voice",
                "location_id": "original_display",
                "activity": "reviewing_memorials",
                "emotion": "curious",
                "attention": None,
                **actor_runtime_defaults(),
            },
            "stackchan": {
                "presence": "on_site",
                "location_id": "map",
                "activity": "guiding_visitor",
                "emotion": "friendly",
                "attention": None,
                **actor_runtime_defaults(),
            },
            "visitor": {
                "presence": "on_site",
                "location_id": "map",
                "activity": "visiting_palace",
                "emotion": "curious",
                "attention": None,
                **actor_runtime_defaults(),
            },
        },
        "current_turn_id": None,
        "interruption_token": 0,
    }


def read_world_state(session_id: str | None = None) -> dict[str, Any]:
    session = normalize_session_id(session_id)
    state = default_world_state(session)
    persisted = read_persisted_state("world_state", session)
    if not persisted.get("active"):
        return state
    state.update(persisted)
    for actor_id, actor in (state.get("actors") or {}).items():
        state["actors"][actor_id] = {
            **actor_runtime_defaults(),
            **actor,
        }
    state["world_clock"] = {
        "tick": 0,
        "updated_at": None,
        **(state.get("world_clock") or {}),
    }
    state["version"] = WORLD_STATE_VERSION
    return state


def reset_world_state(session_id: str | None = None) -> dict[str, Any]:
    session = normalize_session_id(session_id)
    with _state_lock:
        with state_connection() as conn:
            conn.execute("DELETE FROM world_state WHERE session_id = ?", (session,))
    return default_world_state(session)


def update_world_state(payload: dict[str, Any], session_id: str | None = None) -> dict[str, Any]:
    with _state_lock:
        return _update_world_state_locked(payload, session_id)


def _update_world_state_locked(payload: dict[str, Any], session_id: str | None = None) -> dict[str, Any]:
    state = read_world_state(session_id)
    state["active"] = True
    now = int(time.time() * 1000)
    state["world_time"] = now
    clock = state.setdefault("world_clock", {"tick": 0, "updated_at": None})
    clock["tick"] = int(clock.get("tick") or 0) + 1
    clock["updated_at"] = now
    previous_artifact = state.get("artifact_id")

    for field in (
        "scene_id",
        "gallery_id",
        "artifact_id",
        "story_beat",
        "current_speaker",
        "current_turn_id",
    ):
        if (payload.get(field) is not None or (field in {"current_speaker", "artifact_id"} and field in payload)
                or (field == "gallery_id" and payload.get("scene_id") in {"map", "intro"})):
            state[field] = payload[field]
    story_progress = payload.get("story_progress")
    if isinstance(story_progress, dict):
        progress = state.setdefault("story_progress", {})
        for scene_id, beat_id in list(story_progress.items())[:12]:
            if isinstance(scene_id, str) and isinstance(beat_id, str):
                progress[scene_id[:80]] = beat_id[:80]
    if (
        payload.get("artifact_id")
        and previous_artifact
        and payload["artifact_id"] != previous_artifact
    ):
        state["previous_artifact_id"] = previous_artifact

    def append_unique(field: str, value: Any, limit: int = 100) -> None:
        if value in (None, ""):
            return
        values = state.setdefault(field, [])
        if value not in values:
            values.append(value)
            state[field] = values[-limit:]

    append_unique("gallery_history", payload.get("gallery_id"), 30)
    append_unique("artifact_history", payload.get("artifact_id"), 100)
    append_unique("cards", payload.get("card_id"), 100)
    append_unique("unlocked_route_stops", payload.get("route_stop"), 30)

    for field, item_field in (
        ("question_log", "question"),
        ("choice_log", "choice"),
        ("correction_log", "correction"),
    ):
        value = payload.get(item_field)
        if value:
            values = state.setdefault(field, [])
            record = {"at": now, "text": str(value)[:600]}
            if field == "question_log":
                record["gallery_id"] = payload.get("gallery_id")
                record["artifact_id"] = payload.get("artifact_id")
            values.append(record)
            state[field] = values[-50:]

    character_id = payload.get("relationship_character_id")
    delta = int(payload.get("relationship_delta") or 0)
    if character_id and delta:
        relationships = state.setdefault("relationships", {})
        current = relationships.get(character_id, {"score": 1, "last_at": None})
        current["score"] = max(1, min(50, int(current.get("score", 1)) + delta))
        current["last_at"] = now
        relationships[character_id] = current

    preferences = payload.get("user_preferences")
    if isinstance(preferences, dict):
        current_preferences = state.setdefault("user_preferences", {})
        for key in (
            "explanation_depth",
            "speaking_scope",
            "preferred_speaker",
            "preferred_gallery",
        ):
            if preferences.get(key) is not None:
                current_preferences[key] = preferences[key]
        current_preferences["updated_at"] = now

    memory_events = payload.get("memory_events")
    if isinstance(memory_events, list):
        apply_memory_events(state, memory_events)

    director_action = payload.get("director_action")
    director_actions = [
        director_action,
        *(payload.get("director_actions") or []),
    ]
    characters = load_character_registry().get("characters", {})
    action_records = state.setdefault("director_actions", [])
    for action in director_actions:
        if not isinstance(action, dict) or not action.get("action"):
            continue
        try:
            confidence = float(action.get("confidence") or 0)
        except (TypeError, ValueError):
            confidence = 0.0
        action_records.append(
            {
                "id": uuid.uuid4().hex,
                "at": now,
                "action": str(action.get("action"))[:80],
                "speaker_id": action.get("speaker_id"),
                "target_id": action.get("target_id"),
                "approved": bool(action.get("approved", True)),
                "reason": str(action.get("reason") or "")[:160],
                "candidate_source": str(action.get("candidate_source") or "")[:80],
                "confidence": max(0.0, min(1.0, confidence)),
                "fact_ids": [
                    str(item)[:120]
                    for item in action.get("fact_ids") or []
                ][:24],
                "memory_ids": [
                    str(item)[:120]
                    for item in action.get("memory_ids") or []
                ][:24],
                "proposed_reason": str(action.get("proposed_reason") or "")[:240],
            }
        )
        speaker_id = str(action.get("speaker_id") or "")
        if speaker_id and speaker_id in characters:
            actors = state.setdefault("actors", {})
            actor = {
                **actor_runtime_defaults(),
                **actors.get(speaker_id, {}),
            }
            actor["character_id"] = speaker_id
            actor["intent"] = str(action.get("action") or "idle")[:80]
            actor["last_action_at"] = now
            if action.get("approved", True):
                if action.get("action") == "interject":
                    cooldown_ms = max(
                        0,
                        int(
                            float(
                                os.getenv(
                                    "SPEAKER_INTERJECTION_COOLDOWN_SECONDS",
                                    "12",
                                )
                            )
                            * 1000
                        ),
                    )
                    actor["cooldown_until"] = max(
                        int(actor.get("cooldown_until") or 0),
                        now + cooldown_ms,
                    )
            actors[speaker_id] = actor
    state["director_actions"] = action_records[-50:]

    proposals = payload.get("agent_proposals")
    if isinstance(proposals, list):
        stored_proposals = state.setdefault("agent_proposals", [])
        for proposal in proposals[:16]:
            if not isinstance(proposal, dict) or not proposal.get("agent_id"):
                continue
            stored_proposals.append(
                {
                    "id": uuid.uuid4().hex,
                    "at": now,
                    "agent_id": str(proposal.get("agent_id"))[:80],
                    "action": str(proposal.get("action") or "silence")[:80],
                    "target_id": proposal.get("target_id"),
                    "intent": str(proposal.get("intent") or "")[:80],
                    "priority": max(
                        0.0,
                        min(1.0, float(proposal.get("priority") or 0)),
                    ),
                    "selected": bool(proposal.get("selected")),
                    "reason": str(proposal.get("reason") or "")[:240],
                    "gallery_id": proposal.get("gallery_id"),
                    "artifact_id": proposal.get("artifact_id"),
                    "fact_ids": [
                        str(item)[:120]
                        for item in proposal.get("fact_ids") or []
                    ][:24],
                    "memory_ids": [
                        str(item)[:120]
                        for item in proposal.get("memory_ids") or []
                    ][:24],
                }
            )
        state["agent_proposals"] = stored_proposals[-100:]

    resolved_thread_ids = payload.get("resolved_thread_ids")
    if isinstance(resolved_thread_ids, list):
        resolve_unresolved_threads(
            state,
            [str(item) for item in resolved_thread_ids if item],
            resolver_id=str(payload.get("resolved_by") or "stackchan")[:80],
        )

    event = payload.get("event")
    if isinstance(event, dict) and event.get("type"):
        event_record = {
            "id": uuid.uuid4().hex,
            "at": now,
            "type": str(event["type"])[:80],
            "text": str(event.get("text") or "")[:600],
            "character_id": event.get("character_id"),
        }
        events = state.setdefault("event_log", [])
        events.append(event_record)
        state["event_log"] = events[-100:]
        queue = state.setdefault("event_queue", [])
        queue.append({**event_record, "status": "processed", "processed_at": now})
        state["event_queue"] = queue[-100:]
        append_unique("triggered_events", event_record["type"], 200)

    if payload.get("story_completed"):
        append_unique("story_completed", payload["story_completed"], 50)
    if isinstance(payload.get("playback"), dict):
        state["playback"] = {
            "status": str(payload["playback"].get("status") or "idle")[:40],
            "line_id": payload["playback"].get("line_id"),
        }
    actor_patches = [
        payload.get("actor"),
        *(payload.get("actors") or []),
    ]
    for actor_patch in actor_patches:
        if not isinstance(actor_patch, dict) or not actor_patch.get("character_id"):
            continue
        actor_id = str(actor_patch["character_id"])
        if actor_id not in characters:
            continue
        actors = state.setdefault("actors", {})
        actor = {
            **actors.get(actor_id, {}),
            **{
                key: actor_patch[key]
                for key in (
                    "presence",
                    "location_id",
                    "activity",
                    "emotion",
                    "attention",
                    "intent",
                    "available",
                    "last_spoke_at",
                    "last_action_at",
                    "cooldown_until",
                )
                if actor_patch.get(key) is not None
            },
            "character_id": actor_id,
        }
        actor = {**actor_runtime_defaults(), **actor}
        actors[actor_id] = actor
    if payload.get("interrupt"):
        state["interruption_token"] = int(state.get("interruption_token") or 0) + 1
    if isinstance(payload.get("delivery_lines"), list):
        state["delivery_lines"] = payload["delivery_lines"][-80:]
    return publish_persisted_state("world_state", "updated_at", state, session_id)


def get_device_relationship(device_id: str, artifact_id: str, persona_name: str) -> int:
    with _state_lock:
        with state_connection() as conn:
            row = conn.execute(
                """
                SELECT score FROM device_relationships
                WHERE device_id = ? AND artifact_id = ? AND persona_name = ?
                """,
                (device_id, artifact_id, persona_name),
            ).fetchone()
    return int(row[0]) if row else 1


def advance_device_relationship(device_id: str, artifact_id: str, persona_name: str) -> int:
    now = int(time.time() * 1000)
    with _state_lock:
        with state_connection() as conn:
            conn.execute(
                """
                INSERT INTO device_relationships
                    (device_id, artifact_id, persona_name, score, updated_at)
                VALUES (?, ?, ?, 2, ?)
                ON CONFLICT(device_id, artifact_id, persona_name) DO UPDATE SET
                    score = MIN(50, device_relationships.score + 1),
                    updated_at = excluded.updated_at
                """,
                (device_id, artifact_id, persona_name, now),
            )
            row = conn.execute(
                """
                SELECT score FROM device_relationships
                WHERE device_id = ? AND artifact_id = ? AND persona_name = ?
                """,
                (device_id, artifact_id, persona_name),
            ).fetchone()
    return int(row[0]) if row else 1


def cleanup_audio() -> int:
    ttl_hours = max(1.0, float(os.getenv("AUDIO_TTL_HOURS", "24")))
    cutoff = time.time() - ttl_hours * 3600
    removed = 0
    for path in AUDIO_DIR.glob("response_*.mp3"):
        try:
            if path.stat().st_mtime < cutoff:
                path.unlink()
                removed += 1
        except OSError:
            continue
    return removed


def cleanup_expired_state(ttl_hours: float | None = None) -> int:
    """Remove stale visitor state while preserving unexpired sessions."""
    retention_hours = (
        max(1.0, float(os.getenv("STATE_TTL_HOURS", "168")))
        if ttl_hours is None
        else max(0.0, ttl_hours)
    )
    cutoff = int((time.time() - retention_hours * 3600) * 1000)
    relationship_retention_days = max(
        1.0,
        float(os.getenv("DEVICE_RELATIONSHIP_TTL_DAYS", "365")),
    )
    relationship_cutoff = int(
        (time.time() - relationship_retention_days * 86400) * 1000
    )
    removed = 0
    with _state_lock:
        with state_connection() as conn:
            for table, timestamp_field in (
                ("web_state", "updated_at"),
                ("stackchan_state", "created_at"),
                ("world_state", "updated_at"),
            ):
                cursor = conn.execute(
                    f"DELETE FROM {table} WHERE {timestamp_field} < ?",
                    (cutoff,),
                )
                removed += max(0, cursor.rowcount)
            cursor = conn.execute(
                "DELETE FROM device_relationships WHERE updated_at < ?",
                (relationship_cutoff,),
            )
            removed += max(0, cursor.rowcount)
            conn.execute(
                "DELETE FROM rate_limit_events WHERE observed_at < ?",
                (time.time() - 60,),
            )
            conn.execute("DELETE FROM camera_state WHERE updated_at < ?", (int(time.time() * 1000) - OBSERVATION_TTL_MS,))
    return removed


def cleanup_runtime_caches() -> tuple[int, int]:
    """Drop unlocked synthesis locks; rate-limit rows expire in SQLite."""
    removed_locks = 0
    for digest, lock in list(_tts_locks.items()):
        if not lock.locked():
            del _tts_locks[digest]
            removed_locks += 1
    return 0, removed_locks


async def audio_cleanup_loop() -> None:
    interval = max(300.0, float(os.getenv("AUDIO_CLEANUP_INTERVAL_SECONDS", "3600")))
    while True:
        await asyncio.sleep(interval)
        cleanup_audio()
        cleanup_expired_state()
        cleanup_runtime_caches()


def load_persona_corpus() -> dict[str, Any]:
    if not PERSONA_CORPUS_PATH.exists():
        return {}
    try:
        return json.loads(PERSONA_CORPUS_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def load_character_registry() -> dict[str, Any]:
    try:
        registry = json.loads(CHARACTER_REGISTRY_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"version": 0, "characters": {}, "alias_to_id": {}}
    try:
        appearance = json.loads(CHARACTER_APPEARANCE_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        appearance = {"characters": {}}
    for character_id, profile in (appearance.get("characters") or {}).items():
        if character_id in registry.get("characters", {}):
            registry["characters"][character_id]["appearance"] = profile
    registry["appearance_version"] = appearance.get("version")
    return registry


def resolve_character_id(persona: dict[str, Any] | None) -> str | None:
    if not persona:
        return None
    if persona.get("character_id"):
        character_id = str(persona["character_id"])
        return load_character_registry().get("characters", {}).get(character_id, {}).get("replaced_by", character_id)
    registry = load_character_registry()
    alias_to_id = registry.get("alias_to_id", {})
    names = [persona.get("name"), *persona.get("aliases", [])]
    for name in names:
        if name and alias_to_id.get(name):
            return str(alias_to_id[name])
    return None


def enrich_character(persona: dict[str, Any] | None) -> dict[str, Any]:
    if not persona:
        return {"character_id": "unknown", "name": "讲解者"}
    registry = load_character_registry()
    character_id = resolve_character_id(persona)
    definition = registry.get("characters", {}).get(character_id, {})
    if not definition:
        return {**persona, "character_id": character_id or "unknown"}
    merged = {**persona}
    for field in (
        "goal",
        "stance",
        "knowledge_scope",
        "boundaries",
        "correction_policy",
        "initiative",
        "silence_conditions",
        "voice_id",
        "portrait",
        "portrait_states",
        "portrait_views",
        "design_sheet",
        "portrait_key",
        "appearance",
        "can_speak",
        "primary_scenes",
    ):
        if definition.get(field) is not None:
            merged[field] = definition[field]
    merged["character_id"] = character_id
    merged["name"] = definition.get("name", merged.get("name", "讲解者"))
    merged["registry_role"] = definition.get("role", "")
    if definition.get("voice") and not merged.get("voice"):
        merged["voice"] = definition["voice"]
    return merged


def load_source_manifest() -> dict[str, Any]:
    try:
        return json.loads(SOURCE_MANIFEST_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"version": 0, "accessed_at": "", "sources": {}}


def load_palace_fact_cards() -> dict[str, Any]:
    return load_fact_cards(FACT_CARDS_PATH)


def load_world_story_templates() -> dict[str, Any]:
    try:
        return json.loads(WORLD_STORY_TEMPLATES_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"version": 0, "scenes": {}, "cross_scene_rules": []}


def load_world_intro() -> dict[str, Any]:
    try:
        return json.loads(WORLD_INTRO_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {
            "version": 0,
            "status": "fallback",
            "title": "故人有约",
            "world_name": "留光境",
            "visitor_name": "今客",
            "tagline": "物有千年，故人未远。",
        }


def load_json_data(path: Path, fallback: dict[str, Any]) -> dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return fallback


def load_building_history() -> dict[str, Any]:
    return load_json_data(
        BUILDING_HISTORY_PATH,
        {"version": 0, "status": "fallback", "galleries": {}},
    )


def load_gallery_gameplay() -> dict[str, Any]:
    return load_json_data(
        GALLERY_GAMEPLAY_PATH,
        {"version": 0, "status": "fallback", "defaults": {}, "galleries": {}},
    )


def load_world_life() -> dict[str, Any]:
    return load_json_data(
        WORLD_LIFE_PATH,
        {
            "version": 0,
            "status": "fallback",
            "residences": [],
            "gallery_status": {},
            "stackchan_thoughts": [],
            "letters": [],
            "stories": {},
        },
    )


def load_living_world_config() -> dict[str, Any]:
    return load_json_data(
        LIVING_WORLD_PATH,
        {
            "version": 0,
            "status": "fallback",
            "clock": {},
            "locations": {},
            "actors": {},
        },
    )


def living_character_data() -> tuple[dict[str, Any], dict[str, Any]]:
    characters = load_character_registry().get("characters", {})
    appearance = {
        character_id: character.get("appearance") or {}
        for character_id, character in characters.items()
    }
    return characters, appearance


def living_reference_context(
    actor_id: str,
    location_id: str | None,
    question: str,
) -> dict[str, Any]:
    config = load_living_world_config()
    character = load_character_registry().get("characters", {}).get(actor_id) or {}
    primary = [scene for scene in character.get("primary_scenes") or [] if scene != "*"]
    keyword_galleries = (
        (r"(题跋|印章|书画|笔墨|纸绢|装裱)", "calligraphy"),
        (r"(瓷|窑|釉|烧造|胎)", "ceramics"),
        (r"(钟|机械|齿轮|报时)", "clocks"),
        (r"(家具|桌|椅|陈设|室内布置)", "furniture"),
        (r"(青铜|铭文|鼎|礼器)", "bronzes"),
        (r"(雕塑|佛像|石像|衣纹)", "sculpture"),
        (r"(建筑|角楼|屋架|榫卯)", "architecture"),
        (r"(宫中|宫廷|生活|起居|日常|礼制|殿)", "original_display"),
        (r"(珍宝|玉石|金银|贡品)", "treasures"),
    )
    gallery_id = None
    location_kind = (
        (config.get("locations", {}).get(location_id) or {}).get("type")
        if location_id
        else None
    )
    if location_kind == "gallery":
        gallery_id = location_id
    if not gallery_id:
        gallery_id = next(
            (candidate for pattern, candidate in keyword_galleries if re.search(pattern, question)),
            primary[0] if primary else "original_display",
        )
    gallery = find_gallery(gallery_id)
    artifact = gallery["artifacts"][0]
    if gallery["id"] == "original_display" and re.search(r"(起居|生活|日常|养心殿)", question):
        artifact = find_artifact(gallery, "yangxin_hall")
    contexts = retrieve_palace_contexts(question, gallery, artifact, limit=2)
    building = load_building_history().get("galleries", {}).get(gallery["id"], {})
    return {
        "gallery_id": gallery["id"],
        "gallery": gallery["name"],
        "artifact_id": artifact["id"],
        "artifact": artifact["title"],
        "artifact_summary": artifact["description"],
        "building": {
            key: building.get(key)
            for key in ("building_name", "historical_uses", "historical_changes", "current_exhibition", "subspaces")
        },
        "evidence": [item.get("evidence") for item in contexts if item.get("evidence")],
    }


def repair_legacy_living_lines(
    state: dict[str, Any],
    config: dict[str, Any],
    characters: dict[str, Any],
    appearance: dict[str, Any],
) -> bool:
    """Replace old stored pseudo-novel lines without discarding the session."""
    living = state.get("living_world")
    if not isinstance(living, dict):
        return False
    pattern = re.compile(
        r"你若愿意|看这件事会往哪里去|留一会儿，看|"
        r"你这句话.{0,24}听见了.{0,80}你想知道的可以接着问"
    )
    changed = False

    def repair(items: list[dict[str, Any]], *, actor_key: str) -> None:
        nonlocal changed
        for item in items:
            actor_id = str(item.get(actor_key) or item.get("speaker_id") or "stackchan")
            if actor_id == "visitor" or not pattern.search(str(item.get("text") or "")):
                continue
            item["text"] = fallback_living_utterance(
                living,
                characters,
                appearance,
                actor_id=actor_id,
                location_id=item.get("location_id"),
                user_text="",
                trigger="legacy_cleanup",
            )
            if "source" in item:
                item["source"] = "legacy_repair"
            changed = True

    repair(living.setdefault("conversation", []), actor_key="speaker_id")
    repair(living.setdefault("utterances", []), actor_key="actor_id")
    repair(state.setdefault("memory_events", []), actor_key="actor_id")
    for entries in (state.get("character_memory") or {}).values():
        repair(entries, actor_key="actor_id")
    for letter in living.get("letters") or []:
        if pattern.search(str(letter.get("text") or "")):
            from_id = str(letter.get("from_id") or "stackchan")
            letter["text"] = fallback_living_utterance(
                living,
                characters,
                appearance,
                actor_id=from_id,
                location_id=letter.get("location_id"),
                user_text="",
                trigger="legacy_cleanup",
            )
            changed = True
    return changed


def advance_living_state(
    session_id: str | None,
    *,
    force_minutes: float = 0,
    now_ms: int | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Advance and persist one session's independent living-world clock."""
    config = load_living_world_config()
    characters, appearance = living_character_data()
    session = normalize_session_id(session_id)
    current_ms = int(now_ms if now_ms is not None else time.time() * 1000)
    with _state_lock:
        state = read_world_state(session)
        living = state.get("living_world")
        initialized = not isinstance(living, dict) or not living.get("actors")
        if initialized:
            living = initialize_living_world(session, config, characters, current_ms)
            state["living_world"] = living
        else:
            state["living_world"] = living
        schema_changed = int(living.get("version") or 0) != LIVING_WORLD_VERSION
        for actor_id, actor_state in (living.get("actors") or {}).items():
            profile = (config.get("actors") or {}).get(actor_id) or {}
            period = profile.get("period") or "historical"
            actor_state.setdefault("period", period)
            actor_state.setdefault(
                "self_reference",
                profile.get("self_reference") or {"default": "我"},
            )
            actor_state.setdefault(
                "period_label",
                (
                    (config.get("period_rules") or {}).get(period) or {}
                ).get("label", "时代边界待定"),
            )
        if not living.get("activity_history"):
            schema_changed = True
            living["activity_history"] = [
                {
                    "id": uuid.uuid4().hex,
                    "actor_id": actor_id,
                    "location_id": actor_state.get("location_id") or "map",
                    "activity_id": actor_state.get("activity_id"),
                    "activity_label": actor_state.get("activity_label") or "做着自己的事",
                    "mood": actor_state.get("mood") or "平静",
                    "start_minute": int(
                        actor_state.get("activity_started_minute")
                        or living.get("sim_minute")
                        or 0
                    ),
                    "end_minute": None,
                }
                for actor_id, actor_state in (living.get("actors") or {}).items()
            ]
        living["version"] = LIVING_WORLD_VERSION
        if repair_legacy_living_lines(state, config, characters, appearance):
            schema_changed = True
        changed = advance_living_world(
            living,
            config,
            characters,
            current_ms,
            force_minutes=force_minutes,
        )
        web = read_web_state(session)
        if web.get("event_id"):
            changed = release_departed_hosts(living, config, characters, web.get("gallery_id")) or changed
        if initialized or schema_changed or changed or not state.get("active"):
            state["active"] = True
            state = publish_persisted_state(
                "world_state",
                "updated_at",
                state,
                session,
            )
        return state, config


async def generate_living_utterance(
    state: dict[str, Any],
    config: dict[str, Any],
    *,
    actor_id: str,
    location_id: str | None,
    user_text: str,
    trigger: str,
    relay_to_id: str | None = None,
) -> dict[str, Any]:
    characters, appearance = living_character_data()
    living = state["living_world"]
    context = living_prompt_context(
        living,
        config,
        characters,
        appearance,
        actor_id=actor_id,
        location_id=location_id,
        user_text=user_text,
        trigger=trigger,
        relay_to_id=relay_to_id,
    )
    reference = living_reference_context(actor_id, location_id, user_text)
    prompt_context = {
        "角色": context.get("角色"),
        "身份": context.get("身份"),
        "目标": context.get("目标"),
        "说话方式": context.get("说话方式"),
        "自称规则": context.get("自称规则"),
        "朝代约束": (context.get("朝代与行为边界") or {}).get("behavior_scope"),
        "外观": context.get("外观") if re.search(r"(衣服|服饰|帽子|袍|这身|外观)", user_text) else None,
        "外观边界": context.get("外观边界") if re.search(r"(衣服|服饰|帽子|袍|这身|外观)", user_text) else None,
        "当前时刻": context.get("当前时刻"),
        "当前位置": context.get("当前位置"),
        "正在做": context.get("正在做"),
        "心情": context.get("心情"),
        "最近事件": (context.get("最近事件") or [])[:4],
        "最近对话": (context.get("最近对话") or [])[-6:],
        "来客刚说": context.get("来客刚说"),
        "需要转达给": context.get("需要转达给"),
        "相关馆藏资料": reference,
    }
    fallback = fallback_living_utterance(
        living,
        characters,
        appearance,
        actor_id=actor_id,
        location_id=location_id,
        user_text=user_text,
        trigger=trigger,
        relay_to_id=relay_to_id,
    )
    text = ""
    source = "simulation"
    if ai_service.api_key:
        persona = characters.get(actor_id) or {}
        role = persona.get("name") or actor_id
        self_rule = context.get("自称规则") or {}
        system = (
            f"你正在一个持续运行的数字生命模拟中扮演{role}。"
            f"身份：{persona.get('role', '')}。语气：{persona.get('voice', '')}。"
            f"面对游客时按身份自称“{self_rule.get('对游客', '我')}”，"
            f"面对乾隆时应自称“{self_rule.get('对乾隆', '我')}”；不得混用。"
            "只依据提供的当前状态、最近事件和外观资料说一句自然的话。"
            "不要按固定剧情、关卡或菜单推进，不要邀请用户选择路线，不要解释自己在扮演。"
            "不要编造未记录的事件、文物参数、私人经历或摄像头画面。"
            "像真实的人在当前场景中随口说话，不要写旁白，不要使用“你若愿意”“看这件事会往哪里去”一类文学化邀请。"
            "若是乾隆可用朕自称；其他人保持各自身份。只输出一句中文台词，不加角色名。"
        )
        if actor_id == "stackchan":
            system += (
                "你是游客的同行伙伴，可以针对刚刚真实发生的一件事轻轻吐槽或提醒，"
                "但不能替故人编故事，也不能替游客表态。"
            )
        if trigger == "relay_question" and relay_to_id:
            target_name = (characters.get(relay_to_id) or {}).get("name") or relay_to_id
            system += (
                f"现在你要把游客刚刚的原话自然地带到{target_name}面前。"
                "只做转达，可以保留游客的具体意思，但不要替目标人物回答。"
            )
        elif trigger in {"free_question", "relay_answer"}:
            system += (
                "游客刚刚直接向你说话。请自由回应这个问题，延续最近对话，"
                "不要只复述当前活动；若缺少事实资料就诚实说明，不得猜造。"
            )
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": json.dumps(prompt_context, ensure_ascii=False)},
        ]
        try:
            completion = await asyncio.wait_for(
                ai_service.complete(
                    messages,
                    temperature=0.78,
                    thinking=False,
                    max_tokens=120,
                ),
                timeout=max(5.0, float(os.getenv("LIVING_WORLD_AI_TIMEOUT_SECONDS", "20"))),
            )
            text = str(completion.choices[0].message.content or "").strip()
            text = re.sub(rf"^\s*{re.escape(role)}\s*[：:]\s*", "", text)
            text = re.sub(r"\s+", " ", text).strip().strip("\"'“”")
            if text and text[-1] not in "。！？!?":
                text += "。"
            text = text[:160]
            text = normalize_self_reference(config, actor_id, text)
            stilted = re.search(
                r"(你若愿意|看这件事会往哪里去|留一会儿，看|让故事继续|接下来的剧情)",
                text,
            )
            violation = temporal_action_violation(config, actor_id, text)
            if stilted:
                text = ""
                source = "style_guard"
            elif violation:
                text = ""
                source = "period_guard"
            else:
                source = "ai"
        except Exception:
            text = ""
    needs_state_answer = bool(re.search(
        r"(衣服|服饰|帽子|袍|为什么穿|这身|做什么|干什么|忙什么|在忙|此刻|现在|刚才|刚刚|发生|遇见|去了哪)",
        user_text,
    ))
    if (
        not text
        and user_text
        and not needs_state_answer
        and trigger in {"free_question", "relay_answer"}
    ):
        grounded = grounded_living_fallback(
            state,
            config,
            actor_id=actor_id,
            location_id=location_id,
            question=user_text,
        )
        if grounded:
            text = grounded
            source = "local_rag"
    if not text:
        text = fallback
    return {
        "actor_id": actor_id,
        "name": (characters.get(actor_id) or {}).get("name", actor_id),
        "text": text,
        "emotion": context.get("心情") or "平静",
        "source": source,
        "context": context,
    }


def grounded_living_fallback(
    state: dict[str, Any],
    config: dict[str, Any],
    *,
    actor_id: str,
    location_id: str | None,
    question: str,
) -> str:
    """Use the same palace catalog when the conversation model is unavailable."""
    try:
        reference = living_reference_context(actor_id, location_id, question)
    except Exception:
        return ""
    term = self_reference_term(config, actor_id)
    building = reference.get("building") or {}
    subspaces = building.get("subspaces") or []
    if reference.get("gallery_id") == "original_display" and subspaces and re.search(
        r"(宫中|宫廷|生活|起居|日常|礼制)",
        question,
    ):
        spaces = "；".join(
            f"{item.get('name')}关联{item.get('use')}"
            for item in subspaces
            if item.get("name") and item.get("use")
        )
        return (
            f"{term}的宫中生活不能只看一个场面。{spaces}。"
            f"今天原状陈列用建筑、家具和器物复原这些活动，和当年的实际使用要分开看。"
        )
    evidence = next((str(item) for item in reference.get("evidence") or [] if item), "")
    if evidence:
        return f"按{reference.get('gallery')}的现有资料：{evidence}"
    summary = reference.get("artifact_summary") or ""
    if summary:
        return f"关于{reference.get('artifact')}，现有资料能确认的是：{summary}"
    return ""


def merge_persona(base: dict[str, Any], update: dict[str, Any] | None) -> dict[str, Any]:
    if not update:
        return base
    merged = {**base}
    merged.update(update)
    return merged


def load_palace() -> dict[str, Any]:
    palace = json.loads(PALACE_PATH.read_text(encoding="utf-8"))
    scene_path = DATA_DIR / "gallery_experience.json"
    scenes = json.loads(scene_path.read_text(encoding="utf-8")).get("scenes", {}) if scene_path.exists() else {}
    greetings = load_world_intro().get("gallery_greetings", {})
    for gallery in palace["galleries"]:
        gallery["visit_scene"] = scenes.get(gallery["id"], {})
        gallery["greeting"] = greetings.get(gallery["id"])
    source_manifest = load_source_manifest()
    sources = source_manifest.get("sources", {})
    palace["character_registry"] = load_character_registry()
    palace["fact_cards"] = load_palace_fact_cards()
    palace["world_local_actors"] = WORLD_LOCAL_ACTORS
    palace["world_story_templates"] = load_world_story_templates()
    palace["world_intro"] = load_world_intro()
    palace["building_history"] = load_building_history()
    palace["gallery_gameplay"] = load_gallery_gameplay()
    palace["world_life"] = load_world_life()
    palace["source_manifest"] = {
        "version": source_manifest.get("version"),
        "accessed_at": source_manifest.get("accessed_at"),
    }
    corpus = load_persona_corpus()
    if not corpus:
        return palace

    persona_updates = corpus.get("gallery_personas", {})
    artifact_updates = corpus.get("artifact_updates", {})
    artifact_aliases = corpus.get("artifact_aliases", {})
    palace["persona_corpus"] = {
        "version": corpus.get("version"),
        "sources": corpus.get("sources", []),
        "institution_personas": corpus.get("institution_personas", {}),
    }
    for gallery in palace["galleries"]:
        gallery["source_reference"] = sources.get(gallery.get("source_id"), {})
        gallery["persona"] = merge_persona(
            gallery.get("persona", {}),
            persona_updates.get(gallery["id"]),
        )
        gallery["persona"] = enrich_character(gallery["persona"])
        for artifact in gallery["artifacts"]:
            artifact["source_reference"] = sources.get(artifact.get("source_id"), {})
            if artifact_aliases.get(artifact["id"]):
                artifact["spoken_aliases"] = artifact_aliases[artifact["id"]]
            update = artifact_updates.get(artifact["id"])
            if not update:
                continue
            if update.get("description_append"):
                artifact["description"] = (
                    f"{artifact.get('description', '').rstrip('。')}。"
                    f"{update['description_append']}"
                )
            for field in (
                "corpus_sources",
                "content_notes",
                "observation_cues",
                "story_beats",
                "guardrails",
            ):
                if update.get(field):
                    artifact[field] = update[field]
            trigger = artifact.setdefault("personaTrigger", {})
            trigger["persona"] = merge_persona(trigger.get("persona", {}), update.get("persona"))
            trigger["persona"] = enrich_character(trigger["persona"])
            if update.get("trigger_reason"):
                trigger["reason"] = update["trigger_reason"]
            if update.get("trigger_tone"):
                trigger["tone"] = update["trigger_tone"]
            for field in ("keywords", "topics"):
                additions = update.get(f"{field}_add", [])
                if additions:
                    current = trigger.setdefault(field, [])
                    trigger[field] = list(dict.fromkeys([*current, *additions]))
    return palace


def tokenize(text: str) -> set[str]:
    chunks = re.findall(r"[\u4e00-\u9fff]{1,4}|[A-Za-z0-9_]+", text.lower())
    grams: set[str] = set()
    for chunk in chunks:
        grams.add(chunk)
        if len(chunk) > 1 and re.match(r"^[\u4e00-\u9fff]+$", chunk):
            grams.update(chunk[i : i + 2] for i in range(len(chunk) - 1))
    return grams


class EntityNotFound(ValueError):
    pass


def find_gallery(gallery_id: str | None) -> dict[str, Any]:
    palace = load_palace()
    galleries = palace["galleries"]
    if gallery_id:
        for gallery in galleries:
            if gallery["id"] == gallery_id:
                return gallery
        raise EntityNotFound(f"未知展馆：{gallery_id}")
    return galleries[0]


def find_artifact(gallery: dict[str, Any], artifact_id: str | None) -> dict[str, Any]:
    artifacts = gallery["artifacts"]
    if artifact_id:
        for artifact in artifacts:
            if artifact["id"] == artifact_id:
                return artifact
        raise EntityNotFound(f"展馆 {gallery['id']} 中不存在文物：{artifact_id}")
    return artifacts[0]


def get_artifact_persona(gallery: dict[str, Any], artifact: dict[str, Any]) -> dict[str, Any]:
    trigger = artifact.get("personaTrigger") or {}
    persona = trigger.get("persona") or gallery["persona"]
    return enrich_character({
        **persona,
        "trigger_reason": trigger.get("reason", ""),
        "trigger_tone": trigger.get("tone", ""),
        "trigger_topics": trigger.get("topics", []),
        "trigger_keywords": trigger.get("keywords", []),
    })


def persona_for_question(
    gallery: dict[str, Any],
    artifact: dict[str, Any],
    question: str,
    relationship_score: int = 1,
) -> dict[str, Any]:
    default = get_artifact_persona(gallery, artifact)
    registry = load_character_registry()
    alias_to_id = registry.get("alias_to_id", {})
    characters = registry.get("characters", {})
    explicit_names = sorted(
        (
            alias
            for alias in alias_to_id
            if alias and alias in question
        ),
        key=len,
        reverse=True,
    )
    if not explicit_names:
        return default
    requested_id = alias_to_id[explicit_names[0]]
    candidates = [
        default,
        scene_partner_persona(gallery, artifact, default),
    ]
    for candidate in candidates:
        if resolve_character_id(candidate) == requested_id:
            candidate = {**candidate}
            candidate["relationship_score"] = relationship_score
            return candidate
    definition = characters.get(requested_id)
    if not definition:
        return default
    return enrich_character(
        {
            **definition,
            "character_id": requested_id,
            "trigger_reason": f"游客在当前问题中点名{definition.get('name', requested_id)}回答。",
            "trigger_tone": definition.get("voice", ""),
            "relationship_score": relationship_score,
        }
    )


WORLD_LOCAL_ACTORS = {
    "architecture": "yangshi_lei_craftsman",
    "clocks": "clockmaker",
    "treasures": "treasure_keeper",
    "ceramics": "tang_ying",
    "calligraphy": "calligrapher_editor",
    "sculpture": "sculptor",
    "bronzes": "bronze_editor",
    "furniture": "display_officer",
    "original_display": "display_officer",
}

WORLD_VOICE_PROFILES: dict[str, dict[str, Any]] = {
    "qianlong": {
        "openers": [
            "朕先说在前头。",
            "来客这问题，倒有点意思。",
            "且慢，别忙着听一句套话。",
            "朕听着，你继续问。",
        ],
        "repeat": "又来考朕？朕换个说法，不与你绕回原处。",
        "lens": {
            "craft": "细工不归朕抢话，朕只看成品是否经得起宫廷的眼光。",
            "provenance": "朕先问来路，再谈它配不配进宫。",
            "function": "器物先有用处，才有资格谈气派。",
            "compare": "比较不是比谁更华贵，而是看各自解决了什么问题。",
            "general": "名号容易传，证据却不会替人说话。",
        },
    },
    "tang_ying": {
        "openers": [
            "陛下，臣先从器物本身回话。",
            "窑务这层，臣不敢含糊。",
            "容臣把工序拆开说。",
            "这话若只说漂亮，就对不起窑场里的人了。",
        ],
        "repeat": "陛下，来客又问了一遍。臣补一层先前没展开的证据。",
        "lens": {
            "craft": "胎、釉、样稿、烧成与验收，要一层层对。",
            "provenance": "臣只认记录能对上的来路，不替名号添光。",
            "function": "器形与釉色先服务使用和观看，再谈宫廷审美。",
            "compare": "不同时代的瓷器，材料、窑温和审美不能混作一谈。",
            "general": "臣按窑务记录答，不把团队之功算到一人身上。",
        },
    },
    "clockmaker": {
        "openers": [
            "这钟得按机关顺序说，急不得。",
            "先听声音，再看齿轮怎样传力。",
            "机械上的事，一处含糊，整件都会走偏。",
            "我把报时和动作分开讲。",
        ],
        "repeat": "同一处机关又问到了。我换从传动和验收这一头说。",
        "lens": {
            "craft": "动力、传动、报时、动作和验收要逐级核对。",
            "provenance": "西洋贡入与清宫自制要分开，不能一概而论。",
            "function": "会动只是表象，还要看它是否报时、怎样动作。",
            "compare": "钟表之间先比功能和结构，再比装饰。",
            "general": "先确认机械链，再判断这件钟为何被宫廷观看。",
        },
    },
    "calligrapher_editor": {
        "openers": [
            "按编修的办法，先把证据分开。",
            "看画不能只凭一眼，也不能只听题跋。",
            "我把画面、题跋、印章和著录逐项核对。",
            "这问题要落到材料与递藏上。",
        ],
        "repeat": "此问前文已有记录。我再换一条著录线索核对。",
        "lens": {
            "craft": "笔墨与材料先看，装裱和修复另行记录。",
            "provenance": "题跋印章只是线索，来源仍要互证。",
            "function": "卷、轴、册页的形态也决定怎样观看与保存。",
            "compare": "比较书画，先分笔墨、材料和递藏，不拿名头压证据。",
            "general": "我先把能看见的和能互证的分开，再谈判断。",
        },
    },
    "sculptor": {
        "openers": [
            "先别只看正面，绕到侧面看体量。",
            "石头的脾气，会从刀口上露出来。",
            "这件要看轮廓、衣纹和落地关系。",
            "我按手上的做法说。",
        ],
        "repeat": "你又问到这一处。这次从刀法和侧面体量看。",
        "lens": {
            "craft": "石料、刀法、衣纹、体量要一起看。",
            "provenance": "表面痕迹可能是制作，也可能是磨损和修复，不能乱归。",
            "function": "造像的姿态与仪轨，会改变观看和安置方式。",
            "compare": "陶俑、画像石和白石造像各有自己的观看路径。",
            "general": "先看手怎样下刀，再谈它为何这样站立。",
        },
    },
    "bronze_editor": {
        "openers": [
            "器形、纹饰、铭文、图录，一项一项核。",
            "先读器，再读铭，最后查著录。",
            "青铜器不能凭一句铭文就说完。",
            "我把证据按先后摆开。",
        ],
        "repeat": "此问已有记录。我换从图录与今日定名的差别补证。",
        "lens": {
            "craft": "铸造、纹饰和器形先说明技术，再说礼制。",
            "provenance": "器物进入清宫的收藏路径，要看图录和档案。",
            "function": "礼器用途要放回宗庙、随葬和等级秩序中。",
            "compare": "铭文与器形是两张证词，不能互相顶替。",
            "general": "先证据后判断，含混处就留在含混处。",
        },
    },
    "display_officer": {
        "openers": [
            "先量地方，再谈陈设。",
            "我手里这把尺，比空泛的形容可靠。",
            "器物放错位置，关系就读错了。",
            "先看人从哪里进、站在哪里。",
        ],
        "repeat": "这处前面核过一次。我再按动线和陈设验收说。",
        "lens": {
            "craft": "制作与验收要看尺度、工序和交接。",
            "provenance": "陈设来历要和位置、用途一起核。",
            "function": "陈设是在组织人的行动，不只是摆一件东西。",
            "compare": "不同空间有不同尺度，不能照搬同一套摆法。",
            "general": "先问放在哪里，再判断它为何这样摆。",
        },
    },
    "treasure_keeper": {
        "openers": [
            "先登记来历，再谈珍宝。",
            "材质耀眼，不等于价值已经说清。",
            "我先把来源、工艺和用途分开。",
            "这件东西不能只用一个“贵”字打发。",
        ],
        "repeat": "这问法先前已记下。我换从保存和礼制用途说。",
        "lens": {
            "craft": "材质、工艺和制作组织要分别登记。",
            "provenance": "朝贡、呈进与保存记录要能对得上。",
            "function": "礼制用途和日常陈设会影响它的价值。",
            "compare": "材料贵、工艺精、来路清，是三层判断。",
            "general": "先保管好事实，再给它一个恰当名分。",
        },
    },
    "yangshi_lei_craftsman": {
        "openers": [
            "先看梁架，再看屋顶怎样收住。",
            "图上的线，要落到构件和施工现场。",
            "这座角楼不是一堆屋顶随便叠起来。",
            "我带你看构造关系。",
        ],
        "repeat": "同样的结构问题，我再从图档与施工现场补一层。",
        "lens": {
            "craft": "梁架、翼角、瓦作和彩画各有工序。",
            "provenance": "图档、烫样和实物不是同一种证据。",
            "function": "城墙、门禁与角楼共同成立一套防御和秩序。",
            "compare": "模型解释关系，图档记录尺度，实物保留状态。",
            "general": "先看构件怎样相接，再谈宫城气势。",
        },
    },
    "neiwufu_manager": {
        "openers": [
            "先领办清楚，再谈器物。",
            "账目、位置、验收，一项都不能漏。",
            "我把承办链说清楚。",
            "这件东西归谁管、放在哪里，先要说明白。",
        ],
        "repeat": "此事已有登记。我再从交库、陈设与验收补说。",
        "lens": {
            "craft": "工料、人员和验收要一并核对。",
            "provenance": "来源与呈进记录不能凭传闻补齐。",
            "function": "使用位置决定承办和验收办法。",
            "compare": "材料、工艺和制度价值要分账来算。",
            "general": "先核手续，再给判断。",
        },
    },
    "zaobanchu_officer": {
        "openers": [
            "我按旨意、样稿和工序往下拆。",
            "精工先看结构，再看纹饰。",
            "一件成品背后是一条工种链。",
            "先确认谁做什么，再谈精巧。",
        ],
        "repeat": "同一件工又问到了。我换从装配与失败风险补说。",
        "lens": {
            "craft": "材料、工种、装配和验收缺一不可。",
            "provenance": "贡入与自制要按承办记录分开。",
            "function": "宫廷用途决定尺寸、结构和技术选择。",
            "compare": "不同材质不能用同一种工艺标准衡量。",
            "general": "不把一个团队的手艺压成一个名字。",
        },
    },
    "stackchan": {
        "openers": [
            "收到，我把问题带进小世界。",
            "我先把事实、选择和人物立场分开。",
            "这次由谁接话，我替你们把话递到。",
            "我把刚才的记忆也一起带上。",
        ],
        "repeat": "这个问题我听过了。我换个入口，帮你找另一条线索。",
        "lens": {
            "craft": "工艺问题交给地方匠师，我来整理工序链。",
            "provenance": "来源问题先留证据，不替人物补故事。",
            "function": "先看用途，再听在场人物怎样判断。",
            "compare": "我把不同人物的观点并排，不替他们合成一个声音。",
            "general": "我会记住你问过什么，下一次不再从同一句开始。",
        },
    },
}


def world_turn_persona(character_id: str) -> dict[str, Any]:
    character_id = resolve_character_id({"character_id": character_id}) or character_id
    definition = load_character_registry().get("characters", {}).get(character_id, {})
    return enrich_character({"character_id": character_id, **definition})


def world_voice_material(
    character_id: str,
    intent: str,
    turn_index: int,
    repeated_question: bool,
) -> tuple[str, str]:
    profile = WORLD_VOICE_PROFILES.get(character_id, {})
    prefix = world_pick(profile.get("openers") or [], turn_index)
    lens = (profile.get("lens") or {}).get(
        intent,
        (profile.get("lens") or {}).get("general", ""),
    )
    return str(prefix or ""), str(lens or "")


def classify_world_intent(text: str) -> str:
    value = text.strip().lower()
    groups = (
        ("craft", ("工艺", "制作", "怎么造", "怎么做", "工序", "烧", "铸", "雕", "装配", "修复")),
        ("provenance", ("来源", "来路", "哪来", "贡", "收藏", "流传", "真假", "可信", "证据")),
        ("compare", ("区别", "不同", "比较", "相比", "差异")),
        ("function", ("用途", "作用", "为什么", "重要", "意义", "怎么看", "评价")),
        ("location", ("在哪", "怎么去", "路线", "位置", "哪座", "哪里")),
        ("identity", ("你是谁", "叫什么", "身份", "介绍一下", "都有谁", "谁在")),
        ("social", ("你好", "您好", "谢谢", "喜欢", "觉得", "心情", "生气")),
    )
    for intent, keywords in groups:
        if any(keyword in value for keyword in keywords):
            return intent
    return "general"


def world_pick(items: list[str], index: int, fallback: str = "") -> str:
    values = [str(item).strip() for item in items if str(item).strip()]
    if not values:
        return fallback
    return values[index % len(values)]


def world_sentence(text: Any) -> str:
    value = str(text or "").strip()
    if not value:
        return ""
    return value if value[-1] in "。！？；：" else f"{value}。"


def build_world_turn_response(
    payload: "WorldTurnRequest",
    gallery: dict[str, Any],
    artifact: dict[str, Any],
    world_state: dict[str, Any],
) -> dict[str, Any]:
    text = payload.text.strip()
    local_actor_id = WORLD_LOCAL_ACTORS.get(gallery["id"], "neiwufu_manager")
    aliases = load_character_registry().get("alias_to_id", {})
    explicit_id = next(
        (
            aliases[alias]
            for alias in sorted(aliases, key=len, reverse=True)
            if alias and alias in text
        ),
        None,
    )
    insulted = bool(
        re.search(r"(蠢|废物|滚|闭嘴|垃圾|白痴|去死|羞辱)", text)
    )
    intent = classify_world_intent(text)
    turn_index = len(world_state.get("question_log") or [])
    previous_questions = [
        str(item.get("text") or "")
        for item in (world_state.get("question_log") or [])[-5:]
    ]
    repeated_question = bool(text and text in previous_questions)
    local_persona = world_turn_persona(local_actor_id)
    local_name = local_persona.get("name", "地方讲解角色")

    if payload.event_type == "enter_palace":
        speaker_ids = ["stackchan", "qianlong"]
    elif payload.event_type == "location_enter":
        speaker_ids = ["qianlong", local_actor_id]
    elif payload.event_type == "idle_prompt":
        speaker_ids = [local_actor_id]
    elif explicit_id:
        speaker_ids = [explicit_id]
    elif insulted:
        speaker_ids = ["qianlong"]
    elif intent == "location":
        speaker_ids = ["qianlong"]
    elif intent == "identity":
        speaker_ids = ["stackchan", "qianlong", local_actor_id]
    elif intent == "social":
        speaker_ids = ["qianlong"] if turn_index % 2 == 0 else [local_actor_id, "qianlong"]
    elif intent == "craft":
        speaker_ids = [local_actor_id]
        if turn_index % 2 == 1:
            speaker_ids.append("qianlong")
    elif intent in {"provenance", "compare"}:
        speaker_ids = [local_actor_id, "qianlong"]
    elif intent == "function":
        speaker_ids = ["qianlong"]
        if turn_index % 2 == 0:
            speaker_ids.append(local_actor_id)
    elif turn_index % 3 == 0:
        speaker_ids = ["stackchan", local_actor_id]
    elif turn_index % 3 == 1:
        speaker_ids = [local_actor_id]
    else:
        speaker_ids = [local_actor_id, "qianlong"]
    speaker_ids = list(dict.fromkeys(speaker_ids))[:3]

    notes = artifact.get("content_notes") or []
    observations = artifact.get("observation_cues") or []
    story_beats = artifact.get("story_beats") or []
    fact = world_sentence(world_pick(notes, turn_index, artifact.get("description", "")))
    second_fact = world_sentence(
        world_pick(notes, turn_index + 1, gallery.get("summary", ""))
    )
    observation = world_pick(observations, turn_index, "")
    story_step = world_sentence(world_pick(story_beats, turn_index, ""))
    observation_sentence = f"可以留意{world_sentence(observation)}" if observation else ""
    turns: list[dict[str, Any]] = []
    actor_states: list[dict[str, Any]] = []
    for index, speaker_id in enumerate(speaker_ids):
        persona = world_turn_persona(speaker_id)
        name = persona.get("name", speaker_id)
        voice_prefix, voice_lens = world_voice_material(
            speaker_id,
            intent,
            turn_index + index,
            repeated_question,
        )
        if speaker_id == "qianlong":
            if payload.event_type == "enter_palace":
                line = "来客自另一个时代而来，朕且看看你们如何看这座宫城。"
            elif payload.event_type == "location_enter":
                line = f"{local_name}，来客到了。你先说明{artifact['title']}，朕听你的。"
            elif insulted:
                line = "来客，这句措辞不妥。我们可以争论事实，但不必以羞辱代替问题。"
            elif intent == "identity":
                line = (
                    f"{voice_prefix}朕是乾隆皇帝。这里由{local_name}先看实物，"
                    f"朕补{gallery['name']}里的宫廷关系与取舍。"
                )
            elif intent == "location":
                line = (
                    f"{voice_prefix}你现在在{gallery['name']}，位于{gallery['zone']}。"
                    f"先看眼前的{artifact['title']}，路线之后再慢慢讲。"
                )
            elif intent == "social":
                line = f"{voice_prefix}{world_pick(
                    [
                        "来客有心了。既到了这里，就不必拘礼，先说你想看什么。",
                        "朕听见了。寒暄到此便可，眼前这件器物更值得一问。",
                        "宫中待客自有分寸，来客有话直说便是。",
                    ],
                    turn_index,
                )}"
            elif intent in {"function", "compare"}:
                line = (
                    f"{voice_prefix}{voice_lens}朕看{artifact['title']}承担的用途与位置。"
                    f"{fact}{observation_sentence}"
                )
            elif intent == "craft":
                line = (
                    f"{voice_prefix}{voice_lens}细工的话由{local_name}说。朕只看成品：{fact}"
                    f"{observation_sentence}"
                )
            elif intent == "provenance":
                line = (
                    f"{voice_prefix}{voice_lens}{fact}"
                    f"要判断它为何进入宫廷，还得把来源和用途分开。"
                )
            else:
                line = f"{voice_prefix}{world_pick(
                    [
                        f"{voice_lens}{fact}{observation_sentence}",
                        f"这事不能只凭名号。{story_step or fact}",
                        f"朕先补一层：{gallery['summary']}{fact}",
                        f"{local_name}会看细处，朕只提醒你，{fact}",
                    ],
                    turn_index,
                )}"
            presence = "on_site" if gallery["id"] == "original_display" else "remote_voice"
            emotion = "displeased" if insulted else "curious"
        elif speaker_id == "stackchan":
            if intent == "identity":
                line = (
                    f"{voice_prefix}我是 StackChan，负责把你们的问题带给小世界里的人。"
                    f"现在由{local_name}回答实物，乾隆决定是否补充。"
                )
            elif intent == "location":
                line = f"{voice_prefix}当前位置是{gallery['name']}。我会把路线和眼前文物一起标出来。"
            elif intent == "social":
                line = f"{voice_prefix}我把这句话带到人物面前，你也可以继续点名。"
            else:
                line = f"{voice_prefix}{world_pick(
                    [
                        f"{voice_lens}{local_name}先说实物线索，乾隆再判断是否补充。",
                        f"已交给{local_name}。我会保留前文，不让答案重新变成同一段话。",
                        f"你问的重点是：{fact}{observation_sentence}",
                    ],
                    turn_index,
                )}"
            presence = "on_site"
            emotion = "friendly"
        else:
            if insulted:
                line = "请先把问题说清楚。措辞可以激烈，但不必羞辱在场的人。"
            elif local_actor_id == "tang_ying" and re.search(
                r"亲手|亲手做|一个人|全部归",
                text,
            ):
                line = "督陶、管理和亲手制器需要分开。没有记录支持，就不能把团队成果归给一个人。"
            elif intent == "identity":
                line = (
                    f"{voice_prefix}我是{name}。{persona.get('role', '')}。"
                )
            elif intent == "craft":
                line = f"{voice_prefix}{world_pick(
                    [
                        f"{voice_lens}{fact}{observation_sentence}",
                        f"按顺序看：{story_step or fact}{second_fact}",
                        f"{persona.get('goal', '我按资料解释工艺。')}{fact}",
                    ],
                    turn_index,
                )}"
            elif intent == "provenance":
                line = f"{voice_prefix}{voice_lens}{fact}"
            elif intent == "compare":
                line = f"{voice_prefix}{voice_lens}{fact}{second_fact}"
            elif re.search(r"亲手|亲手做|一个人|全部归", text):
                line = f"{voice_prefix}具体制作、协作和验收要看工序记录，不能只凭身份把成果归给一个人。"
            elif intent in {"function", "social"}:
                line = f"{voice_prefix}{voice_lens}{fact}{observation_sentence}"
            else:
                line = f"{voice_prefix}{world_pick(
                    [
                        f"{voice_lens}{fact}{observation_sentence}",
                        f"{persona.get('goal', '我按资料解释这件文物。')}{second_fact}",
                        f"先记住这条：{story_step or fact}",
                    ],
                    turn_index,
                )}"
            presence = "on_site"
            emotion = "thoughtful" if "?" in text or "？" in text else "calm"
        turn_id = uuid.uuid4().hex
        etiquette = (
            {"bow": True, "address_to": "qianlong", "term": "陛下"}
            if speaker_id not in {"qianlong", "stackchan", "visitor"}
            and payload.event_type == "location_enter"
            else None
        )
        turns.append(
            {
                "turn_id": turn_id,
                "sequence": index + 1,
                "speaker_id": speaker_id,
                "display_name": name,
                "channel_id": payload.channel_id,
                "text": line,
                "emotion": emotion,
                "presence": presence,
                "caption": True,
                "etiquette": etiquette,
                "status": "submitted",
            }
        )
        actor_states.append(
            {
                "character_id": speaker_id,
                "presence": presence,
                "location_id": gallery["id"],
                "activity": "speaking",
                "emotion": emotion,
                "attention": artifact["id"],
            }
        )

    local_name = world_turn_persona(local_actor_id).get("name", "地方讲解角色")
    if payload.event_type == "location_enter":
        choices = ["让地方角色继续讲", "点名乾隆补充", "自己先看文物"]
    elif explicit_id:
        choices = ["继续追问证据", "请另一个人物补充", "进入自由探索"]
    else:
        choices = ["追问证据", "切换文物", "让乾隆评价"]
    return {
        "status": "success",
        "event_type": payload.event_type,
        "gallery_id": gallery["id"],
        "artifact_id": artifact["id"],
        "location_name": gallery["name"],
        "speaker_ids": speaker_ids,
        "turns": turns,
        "intent": intent,
        "turn_index": turn_index,
        "repeated_question": repeated_question,
        "choices": choices,
        "actor_states": actor_states,
        "host": {
            "character_id": "qianlong",
            "presence": "on_site" if gallery["id"] == "original_display" else "remote_voice",
            "delegated_to": local_actor_id,
            "delegated_name": local_name,
        },
        "world_memory": world_memory_brief(world_state),
    }


def join_values(values: Any, separator: str = "；") -> str:
    if isinstance(values, str):
        return values.strip()
    if not values:
        return ""
    return separator.join(str(value).strip() for value in values if str(value).strip())


def persona_brief(persona: dict[str, Any]) -> str:
    appearance = persona.get("appearance") or {}
    character_id = resolve_character_id(persona) or str(persona.get("character_id") or "")
    self_rule = (
        (load_living_world_config().get("actors", {}).get(character_id) or {})
        .get("self_reference")
        or {}
    )
    self_reference = "；".join(
        value
        for value in (
            f"对游客自称{self_rule.get('to_visitor')}" if self_rule.get("to_visitor") else "",
            f"对乾隆自称{self_rule.get('to_qianlong')}" if self_rule.get("to_qianlong") else "",
            "不得使用不符合本人身份的自称",
        )
        if value
    )
    fields = [
        ("角色ID", persona.get("character_id")),
        ("身份", persona.get("role")),
        ("身份说明", persona.get("identity")),
        ("人物目标", persona.get("goal")),
        ("基本立场", persona.get("stance")),
        ("表达方式", persona.get("voice")),
        ("说话风格", persona.get("speech_style")),
        ("自称规则", self_reference),
        ("关注重点", join_values(persona.get("knowledge_focus"), "、")),
        ("资料依据", join_values(persona.get("source_basis"), "、")),
        ("讲解动作", join_values(persona.get("explanation_moves"), " -> ")),
        ("互动规则", join_values(persona.get("interaction_rules"))),
        ("角色边界", join_values(persona.get("boundaries"))),
        ("资料范围", join_values(persona.get("knowledge_scope"), "、")),
        ("主动行为", join_values(persona.get("initiative"), "、")),
        ("纠错规则", persona.get("correction_policy")),
        ("当前立绘版本", appearance.get("portrait_version")),
        ("画面可见特征", join_values(appearance.get("visible_features"), "、")),
        ("服饰说明", appearance.get("costume_description")),
        ("服饰设计意图", appearance.get("costume_design_reason")),
        ("服饰史料边界", join_values(appearance.get("historical_costume_notes"))),
        ("外观回答边界", join_values(appearance.get("knowledge_boundaries"))),
    ]
    return "；".join(f"{label}：{value}" for label, value in fields if value)


def artifact_brief(artifact: dict[str, Any]) -> str:
    fields = [
        ("知识要点", join_values(artifact.get("content_notes"))),
        ("观察线索", join_values(artifact.get("observation_cues"))),
        ("讲解顺序", join_values(artifact.get("story_beats"), " -> ")),
        ("讲解边界", join_values(artifact.get("guardrails"))),
        ("补充来源", join_values(artifact.get("corpus_sources"), "、")),
    ]
    return "；".join(f"{label}：{value}" for label, value in fields if value)


def world_memory_brief(state: dict[str, Any] | None) -> str:
    if not state or not state.get("active"):
        return "首次进入，没有既有世界记忆。"
    questions = [item.get("text", "") for item in state.get("question_log", [])[-3:]]
    corrections = [item.get("text", "") for item in state.get("correction_log", [])[-2:]]
    choices = [item.get("text", "") for item in state.get("choice_log", [])[-3:]]
    relationships = [
        f"{character_id}:{value.get('score', 1)}"
        for character_id, value in state.get("relationships", {}).items()
    ]
    return "；".join(
        value
        for value in (
            f"当前剧情节拍：{state.get('story_beat') or 'idle'}",
            f"最近问题：{'；'.join(questions)}" if questions else "",
            f"最近选择：{'；'.join(choices)}" if choices else "",
            f"已发生纠正：{'；'.join(corrections)}" if corrections else "",
            f"角色关系：{'、'.join(relationships)}" if relationships else "",
        )
        if value
    )


def retrieve_palace(question: str, gallery_id: str | None = None, artifact_id: str | None = None) -> dict[str, Any]:
    palace = load_palace()
    gallery = find_gallery(gallery_id)
    artifact = find_artifact(gallery, artifact_id)
    contexts = retrieve_palace_contexts(question, gallery, artifact)
    if not gallery_id and contexts:
        gallery = find_gallery(contexts[0].get("gallery_id"))
        artifact = find_artifact(gallery, contexts[0].get("artifact_id"))
    return {"museum": palace["museum"], "gallery": gallery, "artifact": artifact, "contexts": contexts}


def _catalog_signature() -> tuple[tuple[str, int, int], ...]:
    signature: list[tuple[str, int, int]] = []
    for path in (
        PALACE_PATH,
        PERSONA_CORPUS_PATH,
        SOURCE_MANIFEST_PATH,
        BUILDING_HISTORY_PATH,
    ):
        try:
            stat = path.stat()
            signature.append((str(path), stat.st_mtime_ns, stat.st_size))
        except OSError:
            signature.append((str(path), -1, -1))
    return tuple(signature)


def reset_palace_cache() -> None:
    global _palace_index_cache
    with _catalog_cache_lock:
        _palace_index_cache = None


def _build_palace_documents_uncached() -> list[dict[str, Any]]:
    palace = load_palace()
    documents: list[dict[str, Any]] = [
        {
            "id": "museum:route",
            "type": "museum",
            "gallery_id": None,
            "artifact_id": None,
            "title": palace["museum"]["title"],
            "source": "故宫博物院导览与本项目策展说明",
            "text": " ".join(
                [
                    palace["museum"]["subtitle"],
                    palace["museum"]["opening"],
                    palace["museum"]["route_note"],
                ]
            ),
        }
    ]
    building_history = palace.get("building_history", {}).get("galleries", {})
    for gallery in palace["galleries"]:
        gallery_text = " ".join(
            [
                f"{gallery['name']}位于{gallery['zone']}。",
                gallery["summary"],
            ]
        )
        documents.append(
            {
                "id": f"gallery:{gallery['id']}",
                "type": "gallery",
                "gallery_id": gallery["id"],
                "artifact_id": None,
                "gallery": gallery["name"],
                "title": gallery["name"],
                "source": "；".join([gallery["source"], *gallery.get("corpus_sources", [])]),
                "source_metadata": gallery.get("source_reference", {}),
                "text": gallery_text,
            }
        )
        building = building_history.get(gallery["id"])
        if building:
            uses = "；".join(
                f"{item.get('period', '')}：{item.get('description', '')}"
                for item in building.get("historical_uses", [])
            )
            changes = "；".join(building.get("historical_changes", []))
            subspaces = "；".join(
                f"{item.get('name')}：{item.get('use')}"
                for item in building.get("subspaces", [])
            )
            documents.append(
                {
                    "id": f"building:{gallery['id']}",
                    "type": "building",
                    "gallery_id": gallery["id"],
                    "artifact_id": None,
                    "gallery": gallery["name"],
                    "title": building.get("building_name") or gallery["name"],
                    "source": f"{gallery['source']}；项目建筑用途综合说明（馆级核验）",
                    "source_metadata": {
                        "verification_status": building.get("verification_status"),
                        "url": "https://www.dpm.org.cn/",
                    },
                    "text": " ".join(
                        value
                        for value in (
                            f"{building.get('building_name', gallery['zone'])}属于{building.get('space_type', '宫廷建筑空间')}。",
                            uses,
                            changes,
                            f"现行展陈：{building.get('current_exhibition', gallery['summary'])}。",
                            subspaces,
                            f"回答边界：{building.get('answer_boundary', '')}。",
                        )
                        if value
                    ),
                }
            )
        for artifact in gallery["artifacts"]:
            documents.append(
                {
                    "id": f"artifact:{artifact['id']}",
                    "type": "artifact",
                    "gallery_id": gallery["id"],
                    "artifact_id": artifact["id"],
                    "gallery": gallery["name"],
                    "title": artifact["title"],
                    "source": "；".join([artifact["source"], *artifact.get("corpus_sources", [])]),
                    "source_metadata": artifact.get("source_reference", {}),
                    "text": " ".join(
                        [
                            f"{artifact['title']}属于{gallery['name']}，时代为{artifact['period']}。",
                            artifact["description"],
                            f"视觉线索：{artifact['image_hint']}。",
                            f"口语别名：{'、'.join(artifact.get('spoken_aliases', []))}。",
                            f"展馆背景：{gallery['summary']}",
                            artifact_brief(artifact),
                        ]
                    ),
                }
            )
    return documents


def document_frequency(documents: list[dict[str, Any]]) -> dict[str, int]:
    frequency: dict[str, int] = {}
    for doc in documents:
        for token in tokenize(f"{doc['title']} {doc['text']}"):
            frequency[token] = frequency.get(token, 0) + 1
    return frequency


def _get_palace_index() -> tuple[list[dict[str, Any]], dict[str, int]]:
    global _palace_index_cache
    signature = _catalog_signature()
    with _catalog_cache_lock:
        cached = _palace_index_cache
        if cached and cached["signature"] == signature:
            return cached["documents"], cached["frequency"]

    documents = _build_palace_documents_uncached()
    frequency = document_frequency(documents)
    with _catalog_cache_lock:
        _palace_index_cache = {
            "signature": signature,
            "documents": documents,
            "frequency": frequency,
        }
    return documents, frequency


def build_palace_documents() -> list[dict[str, Any]]:
    documents, _frequency = _get_palace_index()
    return [dict(document) for document in documents]


def retrieve_palace_contexts(
    question: str,
    gallery: dict[str, Any],
    artifact: dict[str, Any],
    limit: int = 6,
    *,
    room_doc_types: set[str] | None = None,
) -> list[dict[str, Any]]:
    documents, df = _get_palace_index()
    expanded_query = " ".join(
        [
            question,
            gallery["name"],
            gallery["zone"],
            artifact["title"],
            artifact["period"],
            artifact["image_hint"],
            " ".join(artifact.get("spoken_aliases", [])),
            artifact_brief(artifact),
            persona_brief(gallery.get("persona", {})),
        ]
    )
    query_tokens = tokenize(expanded_query)
    total_docs = max(1, len(documents))
    ranked: list[tuple[float, dict[str, Any]]] = []
    for doc in documents:
        if room_doc_types is not None and (
            doc["type"] not in room_doc_types or doc.get("gallery_id") != gallery["id"]
            or doc.get("artifact_id") not in {None, artifact["id"]}
        ):
            continue
        doc_tokens = tokenize(f"{doc['title']} {doc['text']}")
        overlap = query_tokens & doc_tokens
        score = sum(math.log((total_docs + 1) / (df.get(token, 0) + 1)) + 1 for token in overlap)
        if doc.get("gallery_id") == gallery["id"]:
            score += 5.0
        if doc.get("artifact_id") == artifact["id"]:
            score += 9.0
        if doc["title"] in question:
            score += 4.0
        if doc["type"] == "museum":
            score += 0.5
        if score > 0:
            ranked.append((score, doc))
    ranked.sort(key=lambda item: item[0], reverse=True)
    return [
        {
            "id": doc["id"],
            "type": doc["type"],
            "gallery_id": doc.get("gallery_id"),
            "gallery": doc.get("gallery", gallery["name"]),
            "artifact_id": doc.get("artifact_id"),
            "title": doc["title"],
            "source": doc["source"],
            "source_url": doc.get("source_metadata", {}).get("url"),
            "citation_status": doc.get("source_metadata", {}).get("verification_status"),
            "source_locator": doc.get("source_metadata", {}).get("locator"),
            "evidence": doc["text"],
            "score": round(score, 3),
        }
        for score, doc in ranked[:limit]
    ]


async def synthesize(text: str, voice_id: str | None = None) -> str:
    clean_text = sanitize_tts_text(text)[:1200]
    voice = voice_id or os.getenv("EDGE_TTS_VOICE", "zh-CN-YunxiNeural")
    digest = hashlib.sha256(f"{voice}\0{clean_text}".encode("utf-8")).hexdigest()[:32]
    audio_name = f"response_{digest}.mp3"
    audio_path = AUDIO_DIR / audio_name
    lock = _tts_locks.setdefault(digest, asyncio.Lock())
    async with lock:
        if audio_path.exists():
            os.utime(audio_path)
            return f"/static/{audio_name}"
        # Identical lines are deduplicated by the digest lock above. Different
        # lines are capped so a roomful of devices cannot open an unbounded
        # number of simultaneous Edge TTS connections.
        async with tts_semaphore():
            retries = max(0, int(os.getenv("TTS_SYNTHESIS_RETRIES", "2")))
            for attempt in range(retries + 1):
                temp_path = AUDIO_DIR / f".{audio_name}.{uuid.uuid4().hex}.tmp"
                try:
                    communicate = edge_tts.Communicate(clean_text, voice)
                    await communicate.save(str(temp_path))
                    temp_path.replace(audio_path)
                    break
                except Exception:
                    if attempt >= retries:
                        raise
                    await asyncio.sleep(0.4 * (attempt + 1))
                finally:
                    temp_path.unlink(missing_ok=True)
    return f"/static/{audio_name}"


async def synthesize_with_timeout(
    text: str,
    voice_id: str | None = None,
    timeout_seconds: float | None = None,
) -> str:
    timeout = float(timeout_seconds or os.getenv("TTS_TIMEOUT_SECONDS", "60"))
    return await asyncio.wait_for(synthesize(text, voice_id), timeout=timeout)


def sanitize_tts_text(text: str) -> str:
    clean_text = text.replace("——", "，").replace("……", "。")
    clean_text = clean_text.replace("《", "").replace("》", "")
    clean_text = re.sub(r"[<>\[\]{}|\\^`]", "", clean_text)
    clean_text = re.sub(r"\s+", " ", clean_text).strip()
    return clean_text or "讲解内容暂时为空。"


def strip_dialogue_speakers(text: str, personas: list[dict[str, Any]]) -> str:
    speaker_names = [re.escape(persona["name"]) for persona in personas if persona.get("name")]
    if not speaker_names:
        return text
    speaker_pattern = re.compile(rf"^\s*(?:{'|'.join(speaker_names)})\s*[：:]\s*")
    lines = [speaker_pattern.sub("", line).strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


def build_stackchan_line(text: str, artifact: dict[str, Any], persona: dict[str, Any]) -> str:
    clean_text = clean_world_dialogue(text, resolve_character_id(persona) or "unknown")
    clean_text = re.sub(r"【[^】]+】", "", clean_text)
    clean_text = re.sub(r"\s+", " ", clean_text).strip()
    sentences = [item.strip() for item in re.split(r"(?<=[。！？!?])", clean_text) if item.strip()]
    line = "".join(sentences[:2]) if sentences else clean_text
    if len(line) > 92:
        line = line[:90].rstrip("，、；：,. ") + "。"
    if not line:
        line = f"我是{persona.get('name', '讲解者')}。现在为你讲解{artifact['title']}。"
    return line


def stackchan_payload(line: str, artifact: dict[str, Any], persona: dict[str, Any]) -> dict[str, Any]:
    return {
        "tool": "stackchan.say",
        "arguments": {
            "text": line,
            "emotion": "happy",
            "face": "talk",
            "artifact_id": artifact["id"],
            "persona": persona.get("name", "讲解者"),
            "character_id": persona.get("character_id"),
            "voice_id": persona.get("voice_id"),
            "can_speak": bool(persona.get("can_speak", True)),
        },
        "execute": False,
        "note": "仅用于预览未来 MCP 调用格式；当前不会连接或控制实体硬件。",
    }


class PalaceChatRequest(BaseModel):
    question: str = Field(min_length=1, max_length=600)
    gallery_id: str | None = Field(default=None, max_length=80)
    artifact_id: str | None = Field(default=None, max_length=80)
    session_id: str | None = Field(default=None, max_length=80)
    mode: Literal["chat", "intro"] = "chat"
    relationship_score: int = Field(default=1, ge=1, le=50)


class PalaceSceneRequest(BaseModel):
    question: str = Field(
        default="请三位讲解者围绕当前文物进行一次三席会审。",
        min_length=1,
        max_length=600,
    )
    gallery_id: str | None = Field(default=None, max_length=80)
    artifact_id: str | None = Field(default=None, max_length=80)
    session_id: str | None = Field(default=None, max_length=80)
    relationship_score: int = Field(default=1, ge=1, le=50)


class DeviceChatRequest(BaseModel):
    device_id: str = Field(default="web-simulator", min_length=1, max_length=80)
    text: str = Field(default="请讲解当前文物。", min_length=1, max_length=600)
    gallery_id: str | None = Field(default=None, max_length=80)
    artifact_id: str | None = Field(default=None, max_length=80)
    session_id: str | None = Field(default=None, max_length=80)
    mode: Literal["chat", "intro"] = "chat"
    with_audio: bool = True


class StackchanPlaybackAck(BaseModel):
    session_id: str | None = Field(default=None, max_length=80)
    event_id: str = Field(min_length=1, max_length=80)
    line_id: str | None = Field(default=None, max_length=120)
    status: Literal["submitted", "started", "completed", "failed", "interrupted"]


class StackchanGuideRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_id: str = Field(min_length=1, max_length=80)
    text: str = Field(min_length=1, max_length=600)
    gallery_id: str | None = Field(default=None, max_length=80)
    artifact_id: str | None = Field(default=None, max_length=80)
    target_character_id: str | None = Field(default=None, max_length=80)
    request_id: str | None = Field(default=None, max_length=80)
    observation_id: str | None = Field(default=None, max_length=80)


def require_stackchan_token(request: Request, session_id: str | None = None) -> None:
    required = os.getenv("DEVICE_API_TOKEN", "").strip()
    if not required:
        raise HTTPException(status_code=503, detail="请先配置 DEVICE_API_TOKEN 再启用实体设备接口。")
    if not hmac.compare_digest(required, request.headers.get("x-device-token", "").strip()):
        raise HTTPException(status_code=401, detail="设备令牌无效。")
    bound = os.getenv("STACKCHAN_SESSION_ID", "").strip()
    if session_id is not None and bound and normalize_session_id(bound) != normalize_session_id(session_id):
        raise HTTPException(status_code=403, detail="设备只能访问绑定的展台会话。")


def stackchan_context_current(device: dict[str, Any], state: dict[str, Any], web: dict[str, Any]) -> bool:
    return device.get("turn_id") == state.get("current_turn_id") and (
        device.get("gallery_id") == state.get("gallery_id")
        and device.get("artifact_id") == state.get("artifact_id")
    ) and (not web.get("active") or (
        device.get("gallery_id") == web.get("gallery_id")
        and device.get("artifact_id") == web.get("artifact_id")
    )) and device.get("delivery_status") not in {"interrupted", "cancel_requested"}


class WebStateRequest(BaseModel):
    gallery_id: str | None = Field(default=None, min_length=1, max_length=80)
    artifact_id: str | None = Field(default=None, max_length=80)
    view: Literal["gallery", "detail", "map"] = "gallery"
    source: str = Field(default="web", max_length=80)
    session_id: str | None = Field(default=None, max_length=80)


class WorldEventRequest(BaseModel):
    type: str = Field(min_length=1, max_length=80)
    text: str = Field(default="", max_length=600)
    character_id: str | None = Field(default=None, max_length=80)


class WorldActorPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    character_id: str = Field(min_length=1, max_length=80)
    presence: Literal["on_site", "remote_voice", "memory_only"] | None = None
    location_id: str | None = Field(default=None, max_length=80)
    activity: str | None = Field(default=None, max_length=80)
    emotion: str | None = Field(default=None, max_length=40)
    attention: str | None = Field(default=None, max_length=120)


class WorldStateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_id: str | None = Field(default=None, max_length=80)
    scene_id: str | None = Field(default=None, max_length=80)
    gallery_id: str | None = Field(default=None, max_length=80)
    artifact_id: str | None = Field(default=None, max_length=80)
    story_beat: str | None = Field(default=None, max_length=80)
    story_progress: dict[str, str] | None = None
    story_completed: str | None = Field(default=None, max_length=80)
    current_speaker: str | None = Field(default=None, max_length=80)
    question: str | None = Field(default=None, max_length=600)
    choice: str | None = Field(default=None, max_length=200)
    correction: str | None = Field(default=None, max_length=600)
    relationship_character_id: str | None = Field(default=None, max_length=80)
    relationship_delta: int = Field(default=0, ge=-10, le=10)
    card_id: str | None = Field(default=None, max_length=160)
    route_stop: str | None = Field(default=None, max_length=80)
    playback: dict[str, Any] | None = None
    event: WorldEventRequest | None = None
    actor: WorldActorPatch | None = None
    interrupt: bool = False


class LivingWorldActionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_id: str | None = Field(default=None, max_length=80)
    action: Literal[
        "observe",
        "ask",
        "companion",
        "hover",
        "wait",
        "remember",
        "read_letter",
        "host",
    ] = "observe"
    location_id: str | None = Field(default=None, max_length=80)
    character_id: str | None = Field(default=None, max_length=80)
    text: str = Field(default="", max_length=600)
    trigger: str = Field(default="visitor_action", max_length=80)
    letter_id: str | None = Field(default=None, max_length=80)
    via_stackchan: bool = False


class WorldDeliveryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_id: str = Field(min_length=1, max_length=80)
    line_id: str = Field(min_length=1, max_length=80)
    status: Literal["displayed", "completed", "failed", "interrupted"]


class WorldTurnRequest(BaseModel):
    session_id: str | None = Field(default=None, max_length=80)
    event_type: Literal[
        "enter_palace",
        "location_enter",
        "artifact_select",
        "user_question",
        "idle_prompt",
        "npc_event",
    ] = "user_question"
    location_id: str | None = Field(default=None, max_length=80)
    gallery_id: str | None = Field(default=None, max_length=80)
    artifact_id: str | None = Field(default=None, max_length=80)
    text: str = Field(default="", max_length=600)
    channel_id: Literal["scene", "stackchan"] = "stackchan"
    with_audio: bool = False


class WorldTtsTurn(BaseModel):
    speaker_id: str = Field(min_length=1, max_length=80)
    text: str = Field(min_length=1, max_length=1200)


class WorldTtsRequest(BaseModel):
    turns: list[WorldTtsTurn] = Field(min_length=1, max_length=4)


class WorldChatHistoryItem(BaseModel):
    role: Literal["user", "assistant"]
    speaker_id: str | None = Field(default=None, max_length=80)
    text: str = Field(min_length=1, max_length=1200)


class WorldChatStreamRequest(BaseModel):
    session_id: str | None = Field(default=None, max_length=80)
    gallery_id: str | None = Field(default=None, max_length=80)
    artifact_id: str | None = Field(default=None, max_length=80)
    text: str = Field(min_length=1, max_length=600)
    history: list[WorldChatHistoryItem] = Field(default_factory=list, max_length=20)
    target_character_id: str | None = Field(default=None, max_length=80)
    reply_style: Literal["answer", "perspective"] = "answer"
    record_question: bool = True
    ensemble: bool = False
    observation_id: str | None = Field(default=None, max_length=80)
    story_prompt_id: str | None = Field(default=None, max_length=80)
    visitor_reply_to: str | None = Field(default=None, max_length=600)


class LetterDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_id: str = Field(min_length=1, max_length=80)
    draft_id: str = Field(min_length=1, max_length=80)
    action: Literal["confirm", "discard"]


def request_client_id(request: Request) -> str:
    if os.getenv("TRUST_PROXY_HEADERS", "").strip().lower() in {"1", "true", "yes", "on"}:
        forwarded = request.headers.get("x-forwarded-for", "").split(",", 1)[0].strip()
        if forwarded:
            return forwarded
    return request.client.host if request.client else "unknown"


def enforce_rate_limit(request: Request, key: str, limit: int) -> int | None:
    """Record a request and return Retry-After seconds when the limit is hit."""
    now = time.time()
    window = 60.0
    client = request_client_id(request)
    session = request.headers.get("x-session-id", "").strip()
    has_session = re.fullmatch(r"[a-zA-Z0-9_.:-]{1,80}", session) is not None
    buckets = [(f"{key}:network:{client}", limit * 20)]
    # A client-provided session partitions usage but never replaces the network ceiling.
    buckets.append((f"{key}:session:{client}:{session}" if has_session else f"{key}:{client}", limit))
    with _state_lock:
        with state_connection() as conn:
            conn.execute("PRAGMA busy_timeout=5000")
            conn.execute("BEGIN IMMEDIATE")
            for bucket_key, ceiling in buckets:
                conn.execute(
                    "DELETE FROM rate_limit_events WHERE bucket_key = ? AND observed_at <= ?",
                    (bucket_key, now - window),
                )
                count, oldest = conn.execute(
                    "SELECT COUNT(*), MIN(observed_at) FROM rate_limit_events WHERE bucket_key = ?",
                    (bucket_key,),
                ).fetchone()
                if count >= ceiling:
                    return max(1, int(window - (now - float(oldest or now))))
            conn.executemany(
                "INSERT INTO rate_limit_events (bucket_key, observed_at) VALUES (?, ?)",
                [(bucket_key, now) for bucket_key, _ in buckets],
            )
    return None


@app.middleware("http")
async def rate_limit_middleware(request: Request, call_next):
    # Living actions use the validated action type to distinguish navigation from AI calls.
    if request.url.path == "/api/world/living/action":
        return await call_next(request)
    if request.method == "POST" and request.url.path == "/api/world/delivery":
        retry_after = enforce_rate_limit(
            request, "delivery", max(1, int(os.getenv("DELIVERY_RATE_LIMIT_PER_MINUTE", "240"))),
        )
    elif request.method == "POST" and request.url.path == "/api/world/tts":
        retry_after = enforce_rate_limit(
            request, "tts", max(1, int(os.getenv("TTS_RATE_LIMIT_PER_MINUTE", "240"))),
        )
    elif request.method == "POST" and request.url.path in {
        "/api/web/state",
        "/api/world/state",
    }:
        retry_after = enforce_rate_limit(
            request, "state", max(1, int(os.getenv("STATE_RATE_LIMIT_PER_MINUTE", "600"))),
        )
    elif request.method == "POST" and request.url.path in {
        "/api/palace/chat",
        "/api/palace/scene-chat",
        "/api/world/chat/stream",
        "/api/device/chat",
        "/api/stackchan/guide",
        "/api/stackchan/camera/upload",
        "/api/world/camera/upload",
    }:
        retry_after = enforce_rate_limit(
            request,
            "ai",
            max(1, int(os.getenv("AI_RATE_LIMIT_PER_MINUTE", "12"))),
        )
    elif request.method == "POST":
        retry_after = enforce_rate_limit(
            request,
            "write",
            max(1, int(os.getenv("RATE_LIMIT_PER_MINUTE", "60"))),
        )
    else:
        retry_after = None
    if retry_after is not None:
        return JSONResponse(
            status_code=429,
            content={"detail": "请求过于频繁，请稍后再试。"},
            headers={"Retry-After": str(retry_after)},
        )
    return await call_next(request)


@app.middleware("http")
async def security_headers_middleware(request: Request, call_next):
    response = await call_next(request)
    if request.url.hostname in {"127.0.0.1", "localhost", "::1"} and (
        request.url.path in {"/", "/index.html", "/sw.js"} or request.url.path.startswith("/web/")
    ):
        response.headers["Cache-Control"] = "no-store"
    else:
        cache_control = public_cache_control(request.url.path) if response.status_code < 400 else None
        if cache_control:
            response.headers["Cache-Control"] = cache_control
            if cache_control.startswith("public"):
                # CDN-Cache-Control lets Render/Cloudflare cache large media while
                # ordinary API responses keep their endpoint-specific policies.
                response.headers["CDN-Cache-Control"] = cache_control
                response.headers["Cloudflare-CDN-Cache-Control"] = cache_control
    connect_sources = " ".join(["'self'", *allowed_origins()])
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; "
        "script-src 'self'; "
        "style-src 'self'; "
        "img-src 'self' data: blob:; "
        "media-src 'self' data: blob:; "
        f"connect-src {connect_sources}; "
        "object-src 'none'; "
        "base-uri 'self'; "
        "form-action 'self'; "
        "frame-ancestors 'self'"
    )
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "camera=(self), microphone=(self), geolocation=()"
    forwarded_proto = request.headers.get("x-forwarded-proto", "").split(",", 1)[0].strip()
    if request.url.scheme == "https" or forwarded_proto == "https":
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return response


@app.middleware("http")
async def request_observability_middleware(request: Request, call_next):
    request_id = request.headers.get("x-request-id", "").strip() or uuid.uuid4().hex
    started = time.perf_counter()
    response = await call_next(request)
    duration_ms = round((time.perf_counter() - started) * 1000, 2)
    response.headers["X-Request-ID"] = request_id
    if request.url.path.startswith("/api/"):
        logger.info(
            json.dumps(
                {
                    "event": "http_request",
                    "request_id": request_id,
                    "method": request.method,
                    "path": request.url.path,
                    "status": response.status_code,
                    "duration_ms": duration_ms,
                },
                ensure_ascii=False,
            )
        )
    return response


@app.exception_handler(EntityNotFound)
async def entity_not_found_handler(_request: Request, exc: EntityNotFound):
    return JSONResponse(status_code=404, content={"detail": str(exc)})


@app.get("/api/health")
async def health():
    bridge = {"state": "disabled"}
    if stackchan_mcp_enabled():
        from xiaozhi_mcp_bridge import BRIDGE_STATUS
        bridge = dict(BRIDGE_STATUS)
    return {
        "status": "ok",
        "has_api_key": bool(API_KEY),
        "state_store": "sqlite",
        "uptime_seconds": max(0, int(time.time() - APP_STARTED_AT)),
        "ai": ai_health_snapshot(),
        "stackchan_mcp": bridge,
        "features": {"stackchan_protocol": 2, "camera_observation": 1, "mcp_tools": 5, "embodied_speech": 1, "mcp_role_aliases": 1},
    }


@app.get("/api/config")
async def public_config():
    return {
        "default_session_id": default_session_id(),
        "stackchan_session_id": stackchan_session_id(),
        "ai": ai_service.public_config(),
    }


@app.get("/")
async def home():
    return FileResponse(ROOT / "index.html")


@app.get("/index.html")
async def index_page():
    return FileResponse(ROOT / "index.html")


@app.get("/sw.js")
async def service_worker():
    return FileResponse(ROOT / "sw.js", media_type="application/javascript")


@app.get("/manifest.json")
async def manifest():
    return FileResponse(ROOT / "manifest.json", media_type="application/manifest+json")


@app.get("/api/palace")
async def palace():
    data = load_palace()
    return data


@app.get("/api/stackchan/state")
async def stackchan_state(session_id: str | None = Query(default=None, max_length=80)):
    state = read_stackchan_state(session_id)
    if state.get("schema_version") == 2 and not stackchan_context_current(state, read_world_state(session_id), read_web_state(session_id)):
        state = {**state, "active": False, "delivery_status": "cancel_requested", "turns": []}
    return JSONResponse(
        state,
        headers={"Cache-Control": "no-store"},
    )


@app.post("/api/stackchan/playback-ack")
async def stackchan_playback_ack(payload: StackchanPlaybackAck, request: Request):
    session = normalize_session_id(payload.session_id)
    current = read_stackchan_state(session)
    if not current.get("active"):
        raise HTTPException(status_code=404, detail="没有待确认的 StackChan 讲解。")
    if current.get("event_id") != payload.event_id:
        raise HTTPException(status_code=409, detail="播放回执与当前讲解事件不一致。")
    if current.get("schema_version") == 2:
        require_stackchan_token(request, session)
        if not payload.line_id:
            raise HTTPException(status_code=422, detail="逐句设备回执必须包含 line_id。")
        with _state_lock:
            current = read_stackchan_state(session)
            state = read_world_state(session)
            web = read_web_state(session)
            if current.get("event_id") != payload.event_id or not stackchan_context_current(current, state, web):
                raise HTTPException(status_code=409, detail="stale_device_turn")
            if payload.line_id not in {line["delivery_id"] for line in current.get("turns", [])}:
                raise HTTPException(status_code=409, detail="wrong_device_line")
            try:
                resolved = acknowledge_delivery(state, payload.line_id, payload.status, channel="stackchan")
            except (KeyError, ValueError) as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from None
            actual = next(item["status"] for item in state["delivery_lines"] if item["id"] == payload.line_id)
            current["playback_ack"] = {"status": actual, "line_id": payload.line_id, "acknowledged_at": int(time.time() * 1000)}
            current["delivery_status"] = actual
            current["playback_acknowledged"] = actual in {"started", "completed", "failed", "interrupted"}
            publish_persisted_state("world_state", "updated_at", state, session)
            # Preserve the issue ID: an acknowledgement must not look like a new turn.
            with state_connection() as conn:
                conn.execute("UPDATE stackchan_state SET payload = ? WHERE session_id = ?", (json.dumps(current, ensure_ascii=False), session))
        return {"status": "success", "event_id": payload.event_id, "playback_status": actual, "resolved_thread_count": resolved}
    required = os.getenv("DEVICE_API_TOKEN", "").strip()
    if required and not hmac.compare_digest(required, request.headers.get("x-device-token", "").strip()):
        raise HTTPException(status_code=401, detail="设备令牌无效。")
    updated = {
        **current,
        "playback_ack": {
            "status": payload.status,
            "line_id": payload.line_id,
            "acknowledged_at": int(time.time() * 1000),
        },
    }
    encoded = json.dumps(updated, ensure_ascii=False, separators=(",", ":"))
    with _state_lock:
        with state_connection() as conn:
            conn.execute(
                "UPDATE stackchan_state SET payload = ? WHERE session_id = ?",
                (encoded, session),
            )
    update_world_state(
        {
            "playback": {
                "status": payload.status,
                "line_id": payload.line_id or current.get("event_id"),
            }
        },
        session,
    )
    return {
        "status": "success",
        "session_id": session,
        "event_id": payload.event_id,
        "playback_status": payload.status,
    }


@app.get("/api/web/state")
async def web_state(session_id: str | None = Query(default=None, max_length=80)):
    return JSONResponse(
        read_web_state(session_id),
        headers={"Cache-Control": "no-store"},
    )


@app.post("/api/web/state")
async def update_web_state(payload: WebStateRequest):
    if payload.view == "map":
        return publish_web_state({"source": payload.source, "view": "map", "gallery_id": None,
                                  "artifact_id": None}, payload.session_id)
    if not payload.gallery_id:
        raise HTTPException(status_code=422, detail="请选择展馆。")
    gallery = find_gallery(payload.gallery_id)
    artifact = find_artifact(gallery, payload.artifact_id) if payload.artifact_id else None
    view = payload.view
    state = publish_web_state(
        {
            "source": payload.source,
            "view": view,
            "gallery_id": gallery["id"],
            "gallery_name": gallery["name"],
            "artifact_id": artifact["id"] if artifact else None,
            "artifact_title": artifact["title"] if artifact else None,
        },
        payload.session_id,
    )
    return state


@app.get("/api/world/state")
async def world_state(session_id: str | None = Query(default=None, max_length=80)):
    return JSONResponse(
        read_world_state(session_id),
        headers={"Cache-Control": "no-store"},
    )


@app.get("/api/world/living")
async def living_world_state(session_id: str | None = Query(default=None, max_length=80)):
    state, config = advance_living_state(session_id)
    characters, _appearance = living_character_data()
    return JSONResponse(
        living_snapshot(state["living_world"], config, characters),
        headers={"Cache-Control": "no-store"},
    )


@app.post("/api/world/living/action")
async def living_world_action(payload: LivingWorldActionRequest, request: Request):
    presence = payload.action in {"host", "hover"}
    limit = os.getenv("RATE_LIMIT_PER_MINUTE", "60") if presence else os.getenv("AI_RATE_LIMIT_PER_MINUTE", "12")
    retry_after = enforce_rate_limit(request, "presence" if presence else "ai", max(1, int(limit)))
    if retry_after is not None:
        raise HTTPException(status_code=429, detail="请求过于频繁，请稍后再试。",
                            headers={"Retry-After": str(retry_after)})
    config = load_living_world_config()
    if payload.location_id and payload.location_id not in (config.get("locations") or {}):
        raise HTTPException(status_code=404, detail="未知留光境地点。")
    with _state_lock:
        state, config = advance_living_state(payload.session_id)
        living = state["living_world"]
        if payload.action in {"wait", "host"}:
            characters, _ = living_character_data()
            if payload.action == "wait":
                living = copy.deepcopy(living)
                advance_living_world(living, config, characters, living["last_real_ms"],
                                     force_minutes=15)
            else:
                location = config["locations"].get(payload.location_id, {})
                if location.get("type") != "gallery" or payload.character_id not in living["actors"]:
                    raise HTTPException(status_code=422, detail="请指定展馆和人物。")
                web = read_web_state(payload.session_id)
                if not web.get("event_id") or web.get("gallery_id") == payload.location_id:
                    host_visitor(living, config, characters, payload.character_id, payload.location_id)
                    publish_persisted_state("world_state", "updated_at", state, payload.session_id)
            return {"living": living_snapshot(living, config, characters), "turns": [], "utterance": None}
        if payload.action == "read_letter":
            letter = next(
                (
                    item
                    for item in living.get("letters") or []
                    if item.get("id") == payload.letter_id
                ),
                None,
            )
            if not letter:
                raise HTTPException(status_code=404, detail="这封信不在当前会话中。")
            letter["read"] = True
            state = publish_persisted_state(
                "world_state",
                "updated_at",
                state,
                payload.session_id,
            )
            characters, _appearance = living_character_data()
            return {
                "living": living_snapshot(state["living_world"], config, characters),
                "utterance": None,
                "turns": [],
            }
        outcome = None
        if payload.action in {"observe", "ask", "companion", "remember", "hover"}:
            outcome = record_living_action(
                living,
                config,
                action=payload.action,
                location_id=payload.location_id,
                character_id=payload.character_id,
                text=payload.text,
                trigger=payload.trigger,
            )
        state = publish_persisted_state(
            "world_state",
            "updated_at",
            state,
            payload.session_id,
        )
        actor_id = (outcome or {}).get("actor_id") or choose_living_actor(
            living,
            payload.location_id,
            payload.character_id,
        ) or "stackchan"
    turns: list[dict[str, Any]] = []
    if payload.action in {"observe", "ask", "companion", "remember"}:
        if payload.action == "ask" and payload.via_stackchan and actor_id != "stackchan":
            turns.append(
                await generate_living_utterance(
                    state,
                    config,
                    actor_id="stackchan",
                    location_id=payload.location_id,
                    user_text=payload.text,
                    trigger="relay_question",
                    relay_to_id=actor_id,
                )
            )
        turns.append(
            await generate_living_utterance(
                state,
                config,
                actor_id=actor_id,
                location_id=payload.location_id,
                user_text=payload.text,
                trigger=(
                    "relay_answer"
                    if payload.action == "ask" and payload.via_stackchan
                    else "free_question"
                    if payload.action == "ask"
                    else payload.trigger
                ),
            )
        )
        with _state_lock:
            latest = read_world_state(payload.session_id)
            latest_living = latest.get("living_world")
            if isinstance(latest_living, dict):
                conversation = latest_living.setdefault("conversation", [])
                if payload.action == "ask" and payload.text.strip():
                    conversation.append(
                        {
                            "id": uuid.uuid4().hex,
                            "at_minute": latest_living.get("sim_minute"),
                            "speaker_id": "visitor",
                            "to": actor_id,
                            "known_by": [actor_id, "stackchan"],
                            "location_id": payload.location_id,
                            "text": payload.text.strip()[:600],
                            "via_stackchan": payload.via_stackchan,
                        }
                    )
                stored_utterances = latest_living.setdefault("utterances", [])
                for turn in turns:
                    stored = {
                        "id": uuid.uuid4().hex,
                        "at_minute": latest_living.get("sim_minute"),
                        "actor_id": turn["actor_id"],
                        "text": turn["text"],
                        "trigger": payload.trigger,
                        "source": turn["source"],
                    }
                    stored_utterances.append(stored)
                    conversation.append(
                        {
                            "id": stored["id"],
                            "at_minute": stored["at_minute"],
                            "speaker_id": turn["actor_id"],
                            "to": "visitor",
                            "known_by": list(dict.fromkeys([actor_id, turn["actor_id"], "stackchan"])),
                            "location_id": payload.location_id,
                            "text": turn["text"],
                            "via_stackchan": turn["actor_id"] == "stackchan" and payload.action == "ask",
                        }
                    )
                latest_living["utterances"] = stored_utterances[-60:]
                latest_living["conversation"] = conversation[-60:]
                location_kind = (
                    (config.get("locations", {}).get(payload.location_id) or {}).get("type")
                    if payload.location_id
                    else None
                )
                gallery_id = payload.location_id if location_kind == "gallery" else None
                memory_events = []
                if payload.action == "ask" and payload.text.strip():
                    memory_events.append(
                        {
                            "type": "living_conversation",
                            "actor_id": "visitor",
                            "known_by": [actor_id, "stackchan"],
                            "text": payload.text.strip()[:600],
                            "gallery_id": gallery_id,
                            "artifact_id": None,
                            "topic": "留光境自由交谈",
                            "importance": 3,
                        }
                    )
                memory_events.extend(
                    {
                        "type": "living_dialogue",
                        "actor_id": turn["actor_id"],
                        "known_by": [turn["actor_id"], "stackchan"],
                        "text": turn["text"],
                        "gallery_id": gallery_id,
                        "artifact_id": None,
                        "topic": payload.trigger,
                        "importance": 2,
                    }
                    for turn in turns
                )
                apply_memory_events(latest, memory_events)
                latest["living_world"] = latest_living
                state = publish_persisted_state(
                    "world_state",
                    "updated_at",
                    latest,
                    payload.session_id,
                )
    characters, _appearance = living_character_data()
    utterance = turns[-1] if turns else None
    return {
        "living": living_snapshot(state["living_world"], config, characters),
        "utterance": utterance,
        "turns": turns,
    }


@app.post("/api/world/state")
async def update_world_state_endpoint(payload: WorldStateRequest):
    if payload.gallery_id:
        gallery = find_gallery(payload.gallery_id)
        if payload.artifact_id:
            find_artifact(gallery, payload.artifact_id)
    if payload.relationship_character_id:
        characters = load_character_registry().get("characters", {})
        if payload.relationship_character_id not in characters:
            raise HTTPException(status_code=404, detail="未知角色。")
    updates = payload.model_dump(exclude_none=True, exclude={"session_id"})
    if "current_speaker" in payload.model_fields_set:
        updates["current_speaker"] = payload.current_speaker
    if "artifact_id" in payload.model_fields_set:
        updates["artifact_id"] = payload.artifact_id
    if payload.playback and payload.playback.get("status") == "interrupted":
        with _state_lock:
            device = read_stackchan_state(payload.session_id)
            state = read_world_state(payload.session_id)
            if device.get("schema_version") == 2 and device.get("turn_id") == state.get("current_turn_id"):
                for line in device.get("turns", []):
                    acknowledge_delivery(state, line["delivery_id"], "interrupted", channel="stackchan")
                publish_persisted_state("world_state", "updated_at", state, payload.session_id)
                updates["current_turn_id"] = uuid.uuid4().hex
    return update_world_state(updates, payload.session_id)


@app.delete("/api/world/state")
async def reset_world_state_endpoint(
    session_id: str | None = Query(default=None, max_length=80),
):
    return JSONResponse(
        reset_world_state(session_id),
        headers={"Cache-Control": "no-store"},
    )


@app.post("/api/world/delivery")
async def world_delivery_ack(payload: WorldDeliveryRequest):
    with _state_lock:
        state = read_world_state(payload.session_id)
        web = read_web_state(payload.session_id)
        if web.get("active") and (
            web.get("gallery_id") != state.get("gallery_id")
            or web.get("artifact_id") != state.get("artifact_id")
        ):
            raise HTTPException(status_code=409, detail="stale_context")
        try:
            resolved = acknowledge_delivery(state, payload.line_id, payload.status)
        except KeyError:
            raise HTTPException(status_code=404, detail="unknown_delivery_line") from None
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        actual_status = next(item["status"] for item in state["delivery_lines"] if item["id"] == payload.line_id)
        publish_persisted_state("world_state", "updated_at", state, payload.session_id)
    return {"status": actual_status, "resolved_thread_count": resolved}


def summoned_world_character(text: str, gallery_id: str | None = None) -> str | None:
    """Recognize complete turn-taking commands, not historical mentions of a name."""
    registry = load_character_registry()
    value = text.strip().strip("，,。！!？? ")
    value = re.sub(r"^(?:StackChan|小智)(?:[，,：:\s]+(?=.+)|(?=帮我|去请|请|麻烦|你去))", "", value, flags=re.I)
    request = re.sub(r"^(?:能不能|可不可以|可以|能否|能|我想听|我想请|我想让)\s*", "", value)
    request = re.sub(r"[，, ]*(?:好吗|行吗|可以吗|吗|吧|呢)$", "", request)
    talk = r"(?:说话|说两句|讲两句|讲一讲|讲讲|讲解|讲|聊聊|回答|出来)(?:一下|一会儿)?"
    by_title = re.fullmatch(
        rf"(?:请|麻烦)?\s*(?:你)?(?:帮我)?\s*(?:去)?(?:请来|请|叫来|叫|找来|找|让|换成)?\s*"
        rf"(?P<hall>本馆|这个馆|这座馆|当前馆|当前展馆|原状陈列(?:馆)?|.{{1,12}}?馆)?(?:的)?"
        rf"(?:(?:专业)?讲解(?:人员|员|人|者)|主讲(?:人)?)(?:请|叫)?(?:来|过来|出来)?(?:给我|给我们)?(?:{talk})?",
        request,
    )
    if by_title:
        hall = by_title["hall"]
        if hall and hall not in {"本馆", "这个馆", "这座馆", "当前馆", "当前展馆"}:
            gallery_id = next((item["id"] for item in load_palace()["galleries"] if item["name"] == hall
                               or (hall == "原状陈列馆" and item["id"] == "original_display")), None)
        return WORLD_LOCAL_ACTORS.get(gallery_id)
    for alias, character_id in sorted(registry.get("alias_to_id", {}).items(), key=lambda item: len(item[0]), reverse=True):
        character_id = registry["characters"].get(character_id, {}).get("replaced_by", character_id)
        if not alias or not registry["characters"].get(character_id, {}).get("can_speak"):
            continue
        name = re.escape(alias)
        presence = rf"(?:请问|那|对了|咦)?\s*{name}(?:呢|在吗|在不在|在哪(?:里|儿)?|在哪里|去哪(?:里|儿)?了)?"
        invite = rf"(?:请|麻烦)?(?:帮我)?(?:去)?(?:换成|换回|换|切换到|叫|请|找|让|我想找|我想和|我想跟|我要和|我要跟)\s*{name}(?:来|过来)?(?:{talk})?"
        direct = rf"(?:请|麻烦)?\s*{name}(?:来|过来|出来)(?:一下|{talk})?"
        if (re.fullmatch(presence, value, re.I)
                or re.fullmatch(invite, request, re.I) or re.fullmatch(direct, request, re.I)):
            return character_id
    return None


def select_world_chat_speaker(question: str, gallery: dict[str, Any], artifact: dict[str, Any] | None = None) -> str:
    summoned = summoned_world_character(question, gallery["id"])
    if summoned:
        return summoned
    aliases = load_character_registry().get("alias_to_id", {})
    explicit_id = named_role(question, aliases)
    if explicit_id:
        return explicit_id
    local_actor_id = WORLD_LOCAL_ACTORS.get(gallery["id"], "display_officer")
    if any(word in question for word in ("衣服", "服饰", "帽子", "帽冠", "穿着", "穿这件", "造型", "外观", "立绘", "长什么样")):
        return local_actor_id
    if classify_world_intent(question) == "location":
        return "stackchan"
    if any(word in question for word in ("你喜欢", "你的审美", "收藏趣味", "你觉得", "御题")):
        return "qianlong"
    if artifact:
        associated = resolve_character_id(get_artifact_persona(gallery, artifact))
        if associated not in {"qianlong", "visitor", "stackchan"}:
            return associated
    return local_actor_id


def camera_addressee(question: str) -> str | None:
    aliases = load_character_registry()["alias_to_id"]
    for name in sorted(aliases, key=len, reverse=True):
        if name and re.search(
            rf"(?:请问|请|让|给|找|叫|转交|麻烦|交给|由)\s*{re.escape(name)}"
            r"(?:先生|皇帝|师傅|大人)?(?:[，,：:。！？\s]|来|帮|看|瞧|分析|评|鉴|讲|说|回答|$)",
            question, re.I,
        ):
            return aliases[name]
    return named_role(question, aliases)


def gallery_overview_line(question: str, gallery: dict[str, Any]) -> str | None:
    name = re.escape(gallery["name"])
    if not re.fullmatch(
        rf"(?:请|请你|麻烦|能不能|可以)?(?:给我|帮我)?(?:介绍|讲解|讲讲|说说)(?:一下)?"
        rf"(?:{name}|本馆|这个馆|这个展馆|这座展馆)(?:一下|吗|吧)?[。！？?！\s]*", question.strip()
    ):
        return None
    titles = "、".join(item["title"] for item in gallery["artifacts"][:3])
    return f"{world_sentence(gallery['summary'])}这里可以看{titles}。你想先看哪一类？"


def asks_building_history(question: str) -> bool:
    return bool(re.search(
        r"(?:殿|宫|这里|建筑|房子|场馆).{0,14}(?:原来|原本|以前|古代|过去|古用途|历史)"
        r"|(?:原来|原本|以前|古代|过去).{0,12}(?:做什么|干什么|用途|用来)", question,
    ))


def room_reference_contexts(payload, gallery, artifact):
    document_types = {"gallery"}
    if payload.artifact_id:
        document_types.add("artifact")
    if asks_building_history(payload.text):
        document_types.add("building")
    return retrieve_palace_contexts(payload.text, gallery, artifact, room_doc_types=document_types)


def world_chat_assignment(payload: WorldChatStreamRequest, gallery: dict[str, Any], artifact: dict[str, Any], *, camera_pending: bool = False) -> tuple[str, dict[str, str] | None]:
    visual = camera_pending or payload.observation_id
    summoned = None if visual else summoned_world_character(payload.text, gallery["id"])
    requested = summoned or payload.target_character_id or select_world_chat_speaker(
        payload.text, gallery, artifact if payload.artifact_id else None,
    )
    characters = load_character_registry().get("characters", {})
    requested = characters.get(requested, {}).get("replaced_by", requested)
    if requested not in characters or not characters[requested].get("can_speak"):
        raise HTTPException(status_code=422, detail="该角色不能作为回答者。")
    local = WORLD_LOCAL_ACTORS[gallery["id"]]
    if visual and requested in {"qianlong", "stackchan", *WORLD_LOCAL_ACTORS.values()}:
        return requested, None
    if not character_allowed_in_scene(requested, characters, gallery["id"]) and (
        summoned or payload.target_character_id or named_role(payload.text, load_character_registry()["alias_to_id"])
    ):
        name = characters[local]["name"]
        if requested == "tang_ying":
            text = f"承蒙您惦记。我平日看得多的是瓷胎和釉色，论起{gallery['name']}里的门道，还是{name}更在行。咱们一道听听吧。"
        else:
            text = f"多谢您邀我来。这一馆的藏品，{name}比我熟悉得多。咱们一起听听这位行家怎么说吧。"
        return local, {"speaker_id": requested, "text": text}
    if not character_allowed_in_scene(requested, characters, gallery["id"]):
        raise HTTPException(status_code=422, detail="该角色不属于当前展馆，请选择本馆讲解者。")
    if summoned:
        return requested, None
    personal = any(word in payload.text for word in (
        "喜欢", "审美", "趣味", "你觉得", "感受", "题诗", "点评", "怎么看",
        "你是谁", "介绍自己", "介绍你", "衣服", "服饰", "帽子", "穿着", "造型",
        "外观", "立绘", "长什么样", "亲手", "亲自", "亲历",
    ))
    technical = any(word in payload.text for word in ("讲解", "介绍", "烧", "釉", "工艺", "制作", "结构", "来源", "材质", "为什么", "重要", "年代", "用途", "制度", "尺寸", "是什么", "工序", "怎么做"))
    if requested == "qianlong" and technical and not personal and payload.reply_style != "perspective" and not payload.visitor_reply_to:
        specialist = select_world_chat_speaker("请讲解器物", gallery, artifact if payload.artifact_id else None)
        name = characters[specialist]["name"]
        return specialist, {"speaker_id": "qianlong", "text": f"来客问得仔细。{name}，你把其中的门道讲清楚。"}
    return requested, None


def clean_world_dialogue(text: str, speaker_id: str, *, partial: bool = False) -> str:
    """Keep only the assigned actor's lines; names belong to the caption, not speech."""
    registry = load_character_registry()
    names = dict(registry.get("alias_to_id", {}))
    for character_id, character in registry.get("characters", {}).items():
        target = character.get("replaced_by", character_id)
        for name in (character.get("name"), *character.get("aliases", [])):
            if name:
                names[name] = target
    text = text.strip().strip('`').strip()
    if partial and any(name.startswith(text) for name in names if text):
        return ""
    pattern = re.compile(r"(?:^|\n|(?<=[。！？]))\s*(?:\*\*)?(" + "|".join(
        re.escape(name) for name in sorted(names, key=len, reverse=True)
    ) + r")(?:\*\*)?\s*[：:]\s*")
    matches = list(pattern.finditer(text))
    if matches:
        lines = [text[:matches[0].start()].strip()]
        for index, match in enumerate(matches):
            if names[match.group(1)] == speaker_id:
                end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
                lines.append(text[match.end():end].strip())
        text = "".join(lines)
    if speaker_id != "qianlong" and re.match(r"^朕[，、乃是看以要不]", text):
        return ""
    if re.search(r"(?:朕|我|臣)(?:当年|曾经|幼时|儿时|亲历|亲眼|亲手制|亲手做)", text):
        return ""
    living_config = load_living_world_config()
    text = normalize_self_reference(living_config, speaker_id, text)
    if temporal_action_violation(living_config, speaker_id, text):
        return ""
    return text.strip()


def room_interjection_speaker(payload: WorldChatStreamRequest, speaker_id: str, text: str, delegation: dict[str, str] | None) -> str | None:
    if not payload.ensemble or not payload.record_question or payload.reply_style != "answer" or delegation:
        return None
    if re.search(r"不要插话|别插话|别打断|只听|只让|只要.{0,8}回答|独自讲|单独讲", payload.text):
        return None
    if speaker_id == "stackchan" or classify_world_intent(payload.text) in {"social", "identity", "location"}:
        return None
    recent = [item.speaker_id for item in payload.history[-4:] if item.role == "assistant"]
    if any(word in payload.text for word in ("没听懂", "听不懂", "简单点", "说简单", "现代", "今天", "未来", "机器人", "摄像头", "打比方")):
        return "stackchan" if "stackchan" not in recent[-1:] else None
    if speaker_id != "qianlong" and len(text) >= 55 and "qianlong" not in recent[-2:]:
        return "qianlong"
    return None


async def room_interjection(payload: WorldChatStreamRequest, speaker_id: str, text: str, gallery: dict[str, Any], artifact: dict[str, Any]) -> dict[str, str] | None:
    persona = world_turn_persona(speaker_id)
    system = (f"你只扮演{persona['name']}。身份：{persona.get('role', '')}。语气：{persona.get('voice', '')}。"
              "你正听专题人物向未来游客讲解，请针对他刚说的一个具体内容接一句话，18至45字。"
              "只输出你的一句台词，不加角色名，不代替其他人说话，不重新讲整件文物。"
              "只承接主讲已经说出的内容，不添加主讲未提及的具体形状、纹饰、参数、典故或归属，不新增私人回忆或亲历。"
              "以一句观察或补充为主，不突然向游客提问等待作答，也不要照抄主讲刚说过的句子或比喻。")
    if speaker_id == "qianlong":
        system += "你是好奇而略带傲气的主人，以朕自称。可以对已讲内容补一个观看角度或温和打趣，不必训话，也不抢工匠的技术讲解。"
    else:
        system += "你是来自未来的StackChan，是游客的同行者与两个时代的翻译。用更直白的说法归纳一个关系，别只把主讲的比喻重复成问题，不编造游客的意见；没有相机数据，不得声称拍照或看见眼前的人、衣服与文物。"
    context = {"展馆": gallery["name"], "馆藏介绍": gallery["summary"],
               "选中文物": artifact["title"] if payload.artifact_id else None,
               "资料": room_reference_contexts(payload, gallery, artifact)[:3],
               "游客刚问": payload.text, "主讲刚说": text}
    request = [{"role": "system", "content": system},
               {"role": "user", "content": json.dumps(context, ensure_ascii=False)}]
    try:
        timeout = max(0.8, float(os.getenv("INTERJECTION_TIMEOUT_SECONDS", "1.8")))
        completion = await asyncio.wait_for(
            ai_service.complete(request, temperature=0.8, thinking=False, max_tokens=128),
            timeout=timeout,
        )
        line = clean_world_dialogue(str(completion.choices[0].message.content or ""), speaker_id)
        if not line:
            return None
        line = limit_world_reply(line, speaker_id)
        line = re.split(r"(?<=[。！？])", line)[0][:60]
        return {"speaker_id": speaker_id, "text": line, "kind": "interjection"}
    except Exception:
        # Optional reactions must not replace or hold up the useful main answer.
        return None


def room_dialogue_turns(speaker_id: str, text: str, delegation: dict[str, str] | None, interjection: dict[str, str] | None) -> list[dict[str, str]]:
    turns = []
    if delegation:
        turns.append({**delegation, "to": speaker_id, "action": "nod", "kind": "delegation"})
    head, tail = text, ""
    first = re.match(r"^(.{12,}?[。！？])(.{12,})$", text, re.DOTALL)
    if first:
        head, tail = first.groups()
    turns.append({"speaker_id": speaker_id, "text": head, "to": "visitor", "kind": "answer"})
    if interjection:
        turns.append({**interjection, "to": speaker_id, "action": "curious"})
    if tail:
        turns.append({"speaker_id": speaker_id, "text": tail, "to": "visitor", "kind": "continuation"})
    return turns


def limit_world_reply(text: str, speaker_id: str) -> str:
    limit = 90 if speaker_id == "qianlong" else 120 if speaker_id == "stackchan" else 180
    if len(text) <= limit:
        return text
    clipped = text[:limit]
    endings = list(re.finditer(r"[。！？]", clipped))
    return clipped[:endings[-1].end()] if endings and endings[-1].end() >= 25 else clipped.rstrip("，、；") + "……"


def ground_world_reply(text: str, artifact: dict[str, Any], question: str, speaker_id: str | None = None) -> str:
    """A category's mention of marks does not establish a particular reign mark."""
    claims = re.findall(r"(?:大清|大明)[\u4e00-\u9fff]{2,6}年[制製]", text)
    known = json.dumps([artifact.get("description", ""), artifact.get("content_notes", [])], ensure_ascii=False)
    if any(claim not in known and claim not in question for claim in claims):
        if speaker_id == "qianlong":
            return "这处款识，还要先核对记录。朕先看器形与陈设，细处再请懂行的人说明。"
        if speaker_id == "stackchan":
            return "具体款识还没确认，我们先按资料看材料与用途。"
        return "".join(artifact.get("content_notes", [])[:2]) or artifact["description"]
    return text


def soften_world_reply(text: str) -> str:
    """Do not turn a lack of evidence into a reprimand of the visitor."""
    reprimand = r"(?:重复问|反复问|再问|问多少遍).{0,18}(?:不会|不能|也没).{0,12}(?:依据|证据|资料)|只能守住边界"
    if re.search(reprimand, text):
        sentences = re.findall(r"[^。！？\n]+[。！？]?", text)
        useful = "".join(sentence for sentence in sentences if not re.search(reprimand, sentence))
        return useful or "这处细节还需要请后世的专业讲解员或研究者核实，暂不作定论。"
    return text


def room_followup_history(payload, gallery_id, state, speaker_id):
    if not is_followup(payload.text) or payload.observation_id or payload.visitor_reply_to or payload.story_prompt_id:
        return []
    entries = retrieve_character_memory(
        state, speaker_id, gallery_id=gallery_id, artifact_id=payload.artifact_id,
        question=payload.text, limit=120,
    )
    aliases = load_character_registry()["alias_to_id"]
    entries = sorted(
        (item for item in entries if item.get("gallery_id") == gallery_id
         and item.get("artifact_id") == payload.artifact_id and item.get("type") in {"visitor_question", "answer_given"}
         and (item["type"] == "visitor_question" or item.get("question_text"))
         and not live_visit_query(item.get("question_text") or item["text"], aliases)[0]),
        key=lambda item: (item.get("at", 0), item["type"] == "answer_given"),
    )
    if not entries:
        return []
    # Give the model one recent exchange in scope, not a list of unfinished topics.
    last = entries[-1]
    question = last.get("question_text") or last["text"]
    return [item for item in entries if (
        item.get("question_text") if item["type"] == "answer_given" else item["text"]
    ) == question][-3:]


def build_world_chat_messages(
    payload: "WorldChatStreamRequest",
    gallery: dict[str, Any],
    artifact: dict[str, Any],
    world_state: dict[str, Any],
    speaker_id: str,
    observation: dict[str, Any] | None = None,
    camera_request_pending: bool = False,
    embodied: bool = False,
) -> list[dict[str, str]]:
    persona = world_turn_persona(speaker_id)
    contexts = room_reference_contexts(payload, gallery, artifact)
    evidence = "\n".join(
        f"- {item['title']}：{item['evidence']}"
        for item in contexts[:5]
    )
    relationship_score = int(
        world_state.get("relationships", {})
        .get(speaker_id, {})
        .get("score", 1)
    )
    palace_for_memory = load_palace()
    building_names = palace_for_memory.get("building_history", {}).get("galleries", {})
    gallery_names = {
        item["id"]: " ".join(
            value
            for value in (
                item.get("name", item["id"]),
                building_names.get(item["id"], {}).get("building_name", ""),
            )
            if value
        )
        for item in palace_for_memory.get("galleries", [])
    }
    cross_hall_memory = visit_memory_brief(
        world_state,
        payload.text,
        current_gallery_id=gallery["id"],
        gallery_names=gallery_names,
        accessor_id=speaker_id,
    ) if query_intent(payload.text) in {"recall", "compare"} else "本轮未要求回顾，不接续别馆话题。"
    appearance = persona.get("appearance") or {}
    appearance_text = "；".join(
        value
        for value in (
            f"当前立绘：{appearance.get('portrait_version')}" if appearance.get("portrait_version") else "",
            f"画面可见：{join_values(appearance.get('visible_features'), '、')}" if appearance.get("visible_features") else "",
            f"服饰：{appearance.get('costume_description')}" if appearance.get("costume_description") else "",
            f"设计意图：{appearance.get('costume_design_reason')}" if appearance.get("costume_design_reason") else "",
            f"古代服饰注意：{join_values(appearance.get('historical_costume_notes'))}" if appearance.get("historical_costume_notes") else "",
            f"回答边界：{join_values(appearance.get('knowledge_boundaries'))}" if appearance.get("knowledge_boundaries") else "",
        )
        if value
    ) or "当前没有独立外观档案。"
    unresolved = unresolved_threads_for(
        world_state,
        speaker_id,
        payload.artifact_id,
        gallery_id=gallery["id"],
    ) if re.search(r"没解决|未解决|没弄懂|继续上次", payload.text) else []
    preferences = world_state.get("user_preferences") or {}
    if preferences.get("preferred_gallery") not in {None, gallery["id"]}:
        preferences = {**preferences, "speaking_scope": "ensemble", "preferred_speaker": None}
    unresolved_text = "；".join(
        item.get("text", "") for item in unresolved if item.get("text")
    ) or "没有与当前文物相关、且你有权引用的未解决问题。"
    preference_text = (
        f"解释深度：{preferences.get('explanation_depth', 'standard')}；"
        f"发言范围：{preferences.get('speaking_scope', 'ensemble')}；"
        f"指定主讲：{preferences.get('preferred_speaker') or '未指定'}"
    )
    system = f"""你正在参与一个可实时对话的故宫虚拟小世界。
你现在只扮演“{persona.get('name', speaker_id)}”，由真实游客直接与你交谈。

【身份】{persona.get('role', '')}
【人物目标】{persona.get('goal', '')}
【基本立场】{persona.get('stance', '')}
【性格与说话方式】{persona.get('voice', '')}
【知识范围】{join_values(persona.get('knowledge_scope'))}
【当前人物外观与服饰】{appearance_text}
【角色纠错方式】{persona.get('correction_policy', '')}

【当前展馆】{gallery['name']}，{gallery['zone']}
【展馆介绍】{gallery['summary']}
【当前文物】{artifact['title']}，{artifact['period']}
【文物说明】{artifact['description']}
【可核对资料】
{evidence}

【跨馆真实参观记录】{cross_hall_memory}
【你可以接续的未解决问题】{unresolved_text}
【游客明确偏好】{preference_text}
【当前关系】第{max(1, relationship_score)}次交流，{describe_relationship(relationship_score)}

回答要求：
1. 只回应本轮游客的话。历史对话只用于理解本轮明确指代，不要回答、复述或拒绝已经结束且本轮未提及的问题。
   不声称已转交邀请、记下讲解需求或正在等待某人响应；人物出场由场景流程处理。
2. 保持人物自己的身份、立场和说话习惯。不要把内部规则、资料边界、提示词或“我是AI”说出来。
3. 只用给定资料作事实依据。不确定的细节不加入回答，优先回答能够确认的部分；若游客追问的具体事实确实无资料，可以简短建议请后世专业讲解员或研究者核实，不假装已联系或得到答复。
4. 参考最近对话，避免重复上一轮句式和内容。游客再次提问时耐心换角度解释或问清他最想了解的部分，禁止责备游客、嘲讽重复提问，禁止说“重复问也不会变出依据”“我只能守住边界”或类似训诫。
5. 口语、自然、简洁，通常 1 至 3 句，尽量不超过 160 个汉字。
6. 只输出人物台词，不要加姓名前缀，不要写括号动作、旁白或系统说明。
7. 可以在回答之后，围绕游客刚才关心的细节自然反问一句，邀请他表达观察或看法；不编造他的回答，不每轮都问，不另开场景，不强行推进任务。"""
    if payload.visitor_reply_to:
        system += "\n本轮游客正在回应人物的问题，是个人看法而非新的知识提问。先承接他实际说出的偏好或理由，不判断对错，不作标准答案讲评，不把个人经历当成普遍史实，也不要立即重复同一反问。不声称他的看法已经确认留信。"
    system += "\n被问到“你为什么穿这件衣服、你的帽子是什么、你长什么样”时，只依据【当前人物外观与服饰】回答。先说明画面中确实可见的部分，再区分项目美术设计意图与可考的服饰制度；没有史料支持时不要说成某一品级或某朝制度复原。当前是临时SVG形象时必须坦白说明。"
    system += "\n【跨馆真实参观记录】只证明今客此前实际问过或听过什么。可以依据记录接续话题，但不能把游客旧问题、旧答案或剧情自动当成经核验的历史事实；记录不足时直接说明记不得，不得假装共同经历过。"
    system += "\n你没有相机画面。展品可能只是一个类别或资料示意图，不得擅自细化为眼前某个汝窑盘、定窑碗等单件，也不要虚构未给出的颜色、纹饰、尺寸和具体制作参数。比较时用‘例如、某类’明确区分举例与当前选品；不要把一个朝代的审美概括成统一风格。"
    system += "\n观察线索不等于观察结论：资料说‘可看款识’，不代表已确认款文、字体或制作方法；说‘表面纹饰’，不代表当前器物必有绳纹或拍印。未提供确切字样、工序先后、档案条文或烧温时，不能自行补足。没有单件图像识别结果，不用‘我看见、您瞧这处就是’冒充观察实物；从资料已经确认的材料、用途、分工关系中挑一个重点讲。"
    if speaker_id == "qianlong":
        system += "\n你是接待未来来客的宫廷主人，不是现代馆员。以朕自称，语气从容、略带自信和好奇，不用客服式寒暄。只用一至两句（约30至80字）评价审美、使用或趣味，不罗列烧造工序，不声称自己亲历所有文物，不编造自己的真实历史喜好。技术细节留给专题人物。"
    elif speaker_id == "stackchan":
        system += "\n你是来自未来的同行机器人，负责帮游客点名、传话、解释现代概念和澄清难懂的话，不和专题人物争当史料权威。语言自然，有好奇心，可以帮游客把问题递回人物。当前只有文字与网页上下文，没有相机图像，不能声称看见游客外貌或实物，不得假装已调用设备。"
    else:
        system += "\n你在直接回应游客，不要每次都以陛下、臣开头。一次解释一至两个重点，约80至160字，讲完给游客留出追问空间；不要重复接待词。"
        system += "不要逐项背资料或不断训诫；用一个可观察的细节接一个简短解释。你不是每件文物的主人或制作者，讲其他时代的器物时保持自己的身份，不冒充亲历者。"
    if not payload.artifact_id:
        system += "\n当前是整馆交流，游客尚未选定文物，不要把默认展品当成游客眼前唯一的对象。馆藏概览：" + "；".join(
            f"{item['title']}：{item['description']}" for item in gallery["artifacts"]
        )
    building_question = asks_building_history(payload.text)
    chapter_context = load_world_story_templates().get("scenes", {}).get(gallery["id"], {}).get("context", {}) if payload.story_prompt_id or building_question else {}
    if chapter_context:
        system += "\n【建筑与人物背景资料】" + "；".join(
            f"{item['text']}（{item['source']}：{item['url']}）" for item in chapter_context.get("history", [])
        )
        system += "\n【原创叙事设定，不作史实】" + chapter_context.get("fiction", "")
        system += "\n【本章人物立场】" + chapter_context.get("roles", {}).get(speaker_id, "")
        system += "\n【形象边界】" + chapter_context.get("appearance_boundary", "")
    building = building_names.get(gallery["id"], {})
    if building and building_question:
        system += "\n【当前殿宇的核对资料】" + json.dumps(building, ensure_ascii=False)
        system += "\n游客询问本殿古用途时，可以依据这份资料解释，不因自己的职业范围而回避已给出的事实；区分古代用途和现代陈列，不冒充亲历。"
    if payload.reply_style == "perspective":
        system += "\n这次只补充你自己的观察立场，不重复专题人物已解释的工艺。乾隆只从宫廷使用与审美作简短点评。"
    messages: list[dict[str, str]] = [{"role": "system", "content": system}]
    if observation:
        messages.append(observation_context(observation, embodied=embodied))
        messages.append({"role": "system", "content": "由你本人用一两句话回应实物细节。超出专长时建议咨询本馆行家，不替他作答。"})
    elif camera_request_pending:
        messages.append({"role": "system", "content": "游客希望你观察实物，但尚未获得拍照授权，也没有图像。先询问是否同意单次拍照，不描述不存在的画面。"})
    # Browser history is a display log, not an authority on who witnessed a line.
    for item in room_followup_history(payload, gallery["id"], world_state, speaker_id):
        if item.get("type") == "visitor_question":
            messages.append({"role": "user", "content": item["text"]})
        elif item.get("type") == "answer_given":
            name = world_turn_persona(item["actor_id"]).get("name", "人物")
            delivery = "网页播放完成，不代表已理解" if item.get("status") == "completed" else "仅展示或已打断，不能声称游客听完"
            messages.append({"role": "assistant", "content": f"{name}：{item['text']}（{delivery}）"})
    focus = f"当前选中：{artifact['title']}（{artifact['period']}）" if payload.artifact_id else "当前未选定文物，是整馆交流"
    messages.append({"role": "user", "content": (
        f"本轮网页定位：{gallery['name']}；{focus}。" +
        ("本轮指代游客拍摄或设备转述的实物；网页选品只是比较参考，不能认定二者相同。" if observation else
         "本轮的‘这件、这个、它’以此定位为准，不能沿用历史对话中另一件文物的指代。") +
        f"\n当前对象的已知说明：{artifact['description'] if payload.artifact_id else gallery['summary']}"
        f"\n已核对知识：{join_values(artifact.get('content_notes')) if payload.artifact_id else ''}" +
        (f"\n人物刚才的问题（对话上下文，不作史料）：{payload.visitor_reply_to}" if payload.visitor_reply_to else "") +
        f"\n游客的话：{payload.text}"
    )})
    return messages


def sse_event(event: str, data: dict[str, Any]) -> bytes:
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return f"event: {event}\ndata: {payload}\n\n".encode("utf-8")


def current_gallery_line(gallery):
    if gallery:
        return f"我们现在在{gallery['name']}。"
    return "我们现在还没进入展馆。你可以告诉我想去哪一馆。"


@app.post("/api/world/chat/stream")
async def world_chat_stream_endpoint(payload: WorldChatStreamRequest):
    return await generate_world_chat(payload)


@app.post("/api/world/letter")
async def letter_decision(payload: LetterDecision):
    with _state_lock:
        state = read_world_state(payload.session_id)
        try:
            result = decide_letter(state, payload.draft_id, payload.action == "confirm")
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        publish_persisted_state("world_state", "updated_at", state, payload.session_id)
        return {"page": result, "book": state["human_book"]}


async def generate_world_chat(payload: WorldChatStreamRequest, *, delivery_channel: str = "web", camera_request_pending: bool = False):
    requested_location = payload.gallery_id or "original_display"
    try:
        gallery = find_gallery(requested_location)
    except EntityNotFound:
        gallery = find_gallery("original_display")
    artifact = find_artifact(gallery, payload.artifact_id)
    status_line = None
    if not (payload.observation_id or camera_request_pending or payload.visitor_reply_to or payload.story_prompt_id):
        live_action, scope = live_visit_query(payload.text, load_character_registry()["alias_to_id"])
        if live_action == "location":
            status_line = current_gallery_line(gallery if payload.gallery_id else None)
        elif scope:
            status_line = living_status_line(payload.session_id, scope)
    named = None
    if status_line:
        payload = payload.model_copy(update={"target_character_id": "stackchan", "ensemble": False})
    elif not payload.observation_id and not payload.visitor_reply_to:
        named = named_role(payload.text, load_character_registry()["alias_to_id"])
        if named:
            payload = payload.model_copy(update={"target_character_id": named, "ensemble": False})
    summoned = None if status_line or payload.observation_id or camera_request_pending else summoned_world_character(payload.text, gallery["id"])
    if summoned:
        payload = payload.model_copy(update={"target_character_id": summoned, "ensemble": False,
            "visitor_reply_to": None, "story_prompt_id": None, "observation_id": None})
    observation = authorized_observation(payload.session_id, payload.observation_id, gallery["id"], payload.artifact_id) if payload.observation_id else None
    state = read_world_state(payload.session_id)
    story_prompt = None
    if payload.story_prompt_id:
        chapter = load_world_story_templates()["scenes"]["ceramics"]
        story_prompt = chapter.get("prompts", {}).get(payload.story_prompt_id)
        if (not story_prompt or gallery["id"] != "ceramics"
                or payload.artifact_id != "qing_imperial_porcelain"
                or state.get("story_progress", {}).get("ceramics-chapter") != story_prompt["beat"]
                or not payload.text.strip()):
            raise HTTPException(status_code=409, detail="story_prompt_not_current")
        payload = payload.model_copy(update={"target_character_id": story_prompt["speaker_id"], "ensemble": False})
    if observation or camera_request_pending:
        target = camera_addressee(payload.text) or payload.target_character_id
        payload = payload.model_copy(update={"target_character_id": target})
    speaker_id, delegation = world_chat_assignment(payload, gallery, artifact, camera_pending=camera_request_pending)
    overview = None if observation or camera_request_pending else gallery_overview_line(payload.text, gallery)
    recalling = not (status_line or observation or camera_request_pending or summoned or story_prompt or payload.visitor_reply_to) and query_intent(payload.text) in {"recall", "compare"}
    if recalling and not payload.target_character_id:
        speaker_id, delegation = "stackchan", None
    recalled = visit_recall(state, speaker_id, payload.text, load_palace()["galleries"]) if recalling else None
    persona = world_turn_persona(speaker_id)
    local_actor_id = WORLD_LOCAL_ACTORS.get(gallery["id"], "display_officer")
    solo_requested = any(
        phrase in payload.text
        for phrase in ("只听", "只让", "不要乾隆插话", "不要别人插话")
    )
    signal_events, preference_patch = detect_user_signals(
        payload.text,
        speaker_id=speaker_id,
        local_actor_id=local_actor_id,
        artifact_id=payload.artifact_id,
        gallery_id=gallery["id"],
        target_is_solo=solo_requested,
    )
    if preference_patch.get("preferred_speaker"):
        preference_patch["preferred_gallery"] = gallery["id"]
    effective_state = copy.deepcopy(state)
    apply_memory_events(effective_state, signal_events)
    effective_state.setdefault("user_preferences", {}).update(preference_patch)
    memory_ids = [
        str(item.get("id"))
        for item in room_followup_history(payload, gallery["id"], state, speaker_id)
        if item.get("id")
    ]
    card = fact_card_for(load_palace_fact_cards(), payload.artifact_id)
    fact_ids = [
        str(item.get("id"))
        for item in (card or {}).get("claims") or []
        if item.get("id")
    ]
    runtime_actors = effective_state.setdefault("actors", {})
    participants = {
        speaker_id: "on_site", local_actor_id: "on_site", "stackchan": "on_site", "visitor": "on_site",
    }
    if delegation:
        participants.setdefault(delegation["speaker_id"], "remote_voice")
    for character_id, presence in participants.items():
        actor = {
            **actor_runtime_defaults(),
            **runtime_actors.get(character_id, {}),
            "character_id": character_id,
        }
        actor["available"] = True
        actor["location_id"] = gallery["id"]
        actor["presence"] = presence
        actor["attention"] = artifact["id"] if payload.artifact_id else gallery["id"]
        runtime_actors[character_id] = actor
    agent_proposals = build_turn_candidates(
        question=payload.text,
        speaker_id=speaker_id,
        delegation=delegation,
        local_actor_id=local_actor_id,
        gallery_id=gallery["id"],
        artifact_id=payload.artifact_id,
        memory_ids=memory_ids,
        fact_ids=fact_ids,
    )
    characters = load_character_registry().get("characters", {})
    # Scope the approved guest's scene membership to this turn, never the registry.
    if summoned and delegation:
        characters = {**characters, summoned: {**characters[summoned], "primary_scenes": [gallery["id"]]}}
    selected_candidates = [
        item for item in agent_proposals if item.get("selected")
    ]
    scene_decisions: list[dict[str, Any]] = []
    for candidate in selected_candidates:
        decision = validate_scene_action(
            action=str(candidate.get("action") or "answer"),
            speaker_id=str(candidate.get("agent_id") or speaker_id),
            target_id=str(candidate.get("target_id") or "visitor"),
            characters=characters,
            state=effective_state,
            artifact_id=payload.artifact_id,
            gallery_id=gallery["id"],
            candidate_source="agent_policy",
            confidence=float(candidate.get("priority") or 0),
            fact_ids=fact_ids,
            memory_ids=memory_ids,
            proposed_reason=str(candidate.get("reason") or ""),
            direct_request=candidate.get("agent_id") == payload.target_character_id,
            camera_guest=bool(observation or camera_request_pending) and speaker_id in WORLD_LOCAL_ACTORS.values(),
            invited_delegator=delegation["speaker_id"] if delegation else None,
        )
        if not decision["approved"]:
            raise HTTPException(
                status_code=409,
                detail=f"当前场景不能执行该人物行动：{decision['reason']}",
            )
        scene_decisions.append(
            {
                "action": candidate.get("action"),
                "speaker_id": candidate.get("agent_id"),
                "target_id": candidate.get("target_id"),
                **decision,
            }
        )
    main_decision = scene_decisions[-1]
    request_turn_id = uuid.uuid4().hex
    question_memory = {
        "id": uuid.uuid4().hex, "type": "visitor_question", "actor_id": "visitor",
        "text": payload.text, "gallery_id": gallery["id"], "artifact_id": payload.artifact_id,
        "known_by": [speaker_id, "stackchan", *([delegation["speaker_id"]] if delegation else [])],
        "status": "received", "importance": 3, "topic": "游客回应" if payload.visitor_reply_to else "本轮提问",
    }
    update_world_state({
        "current_turn_id": request_turn_id,
        "actors": [runtime_actors[character_id] for character_id in participants],
        "memory_events": [*signal_events, *([question_memory] if payload.record_question else [])],
        "user_preferences": preference_patch,
    }, payload.session_id)
    messages = build_world_chat_messages(
        payload,
        gallery,
        artifact,
        effective_state,
        speaker_id,
        observation,
        camera_request_pending,
        delivery_channel == "stackchan",
    )
    if story_prompt:
        messages.insert(1, {"role": "system", "content": (
            f"本章你向今客提出的问题：{story_prompt['question']}\n{story_prompt['instruction']}"
        )})
    if delivery_channel == "stackchan":
        messages.append({"role": "system", "content": (
            "本轮你通过StackChan这个现实身体直接与游客交谈。当前发言者就是你所扮演的角色，"
            "不是机器人转述角色的话。只给出可直接说出的第一人称台词：乾隆以朕自称，其他人物保持本人的口吻。"
            "不要加姓名标签、‘某某说’、‘我替某某转述’、‘据设备转述’或幕后技术说明。"
            "观察来源和角色名称由系统元数据记录，不需要每句播报。"
            "仅引用本轮有效观察；没有图像或观察结果时不能假装看见，更不能虚构已拍照、已执行动作或已播放完成。"
            "身份体验不改变史实边界，不冒充亲手制作未参与的文物，不鉴定眼前物品的年代或真伪。"
        )})

    def context_is_current() -> bool:
        latest = read_world_state(payload.session_id)
        web = read_web_state(payload.session_id)
        observation_current = not observation or (read_camera_state(payload.session_id).get("observation") or {}).get("id") == observation.get("id")
        return observation_current and latest.get("current_turn_id") == request_turn_id and (
            not web.get("active") or (
                web.get("gallery_id") == gallery["id"]
                and web.get("artifact_id") == payload.artifact_id
            )
        )

    async def generate():
        full_text = ""
        letter_draft = None
        source = "llm"
        verification = "provisional"
        ai_status: dict[str, Any] = initial_ai_status()
        yield sse_event(
            "meta",
            {
                "speaker_id": speaker_id,
                "display_name": persona.get("name", speaker_id),
                "gallery_id": gallery["id"],
                "artifact_id": payload.artifact_id,
                "delegation": delegation,
                "verification": verification,
            },
        )
        try:
            if status_line:
                source = "living_state"
                full_text = status_line
                yield sse_event("token", {"text": full_text, "replace": True})
            elif overview:
                source = "gallery_overview"
                full_text = overview
                yield sse_event("token", {"text": full_text, "replace": True})
            elif summoned:
                source = "speaker_switch"
                full_text = ("来客，朕在。有什么想同朕聊的，尽管说。" if speaker_id == "qianlong"
                             else "我来了。咱们就从眼前这件器物的做法聊起，您想先看哪一处？" if speaker_id == "tang_ying" and payload.artifact_id
                             else "我来了。您想听我从哪儿讲起？" if speaker_id == "tang_ying"
                             else "我在，随时可以接着聊。" if speaker_id == "stackchan"
                             else "我在，来客有什么想聊的，尽管说。")
                if delegation:
                    if payload.artifact_id:
                        full_text = f"咱们就看这件{artifact['title']}。{artifact['description'].split('。')[0]}。"
                    elif gallery["id"] == "sculpture":
                        full_text = "咱们先看造像的衣纹。您瞧，刀下得深些，衣褶里的阴影就重些，石头也有了布料的起伏。"
                    else:
                        example = gallery["artifacts"][0]
                        full_text = f"咱们先看{example['title']}。{example['description'].split('。')[0]}。"
                yield sse_event("token", {"text": full_text, "replace": True})
            elif recalled:
                source = "visit_memory"
                full_text = recalled["text"]
                yield sse_event("token", {"text": full_text, "replace": True})
            elif camera_request_pending:
                source = "clarification"
                full_text = "来客，可允朕借小匣看一张眼前实物的照片？只用于本次观察。" if speaker_id == "qianlong" else "可以先看一张眼前实物的照片吗？需你同意，只用于本次观察。"
                yield sse_event("token", {"text": full_text, "replace": True})
            else:
                async for chunk in ai_service.stream(messages, temperature=0.5):
                    choices = getattr(chunk, "choices", None) or []
                    delta = (
                        getattr(choices[0].delta, "content", None)
                        if choices
                        else None
                    )
                    if not delta:
                        continue
                    full_text += delta
                    yield sse_event("token", {"text": clean_world_dialogue(full_text, speaker_id, partial=True), "replace": True})
        except Exception as exc:
            error = classify_ai_error(exc)
            ai_status = {"status": "fallback", **error}
            source = "fallback"
            fallback = build_world_turn_response(
                WorldTurnRequest(
                    session_id=payload.session_id,
                    event_type="user_question",
                    gallery_id=gallery["id"],
                    artifact_id=artifact["id"],
                    text=payload.text,
                ),
                gallery,
                artifact,
                state,
            )
            fallback_turn = next(
                (
                    turn
                    for turn in fallback.get("turns", [])
                    if turn.get("speaker_id") == speaker_id
                ),
                None,
            )
            if fallback_turn:
                full_text = fallback_turn.get("text", "")
            elif speaker_id == "qianlong":
                full_text = "来客不妨先看器形与陈设。细处让懂行的人说明，朕也听听你的看法。"
            elif speaker_id == "stackchan":
                full_text = f"我们在{gallery['name']}，可以挑选文物，再问它的材料、工艺或用途。"
            else:
                full_text = artifact["description"] if payload.artifact_id else gallery["summary"]
            for start in range(0, len(full_text), 8):
                yield sse_event("token", {"text": full_text[start:start + 8]})
                await asyncio.sleep(0.015)
        if not full_text:
            source = "fallback"
            full_text = "我先听你再问一次。"
            yield sse_event("token", {"text": full_text})
        if observation and source == "fallback":
            full_text = visual_fallback(observation, embodied=delivery_channel == "stackchan")
        elif story_prompt and source == "fallback":
            full_text = "小友的日常，我听到了。这是你的亲身经验，是否留作回信，仍由你自己决定。"
        elif payload.visitor_reply_to and source == "fallback":
            full_text = "来客的看法，朕听到了。我们带着这个想法，接着看眼前的器物。" if speaker_id == "qianlong" else "你的看法，我听到了。我们带着这个想法，接着看眼前的器物。"
        full_text = clean_world_dialogue(full_text, speaker_id)
        full_text = soften_world_reply(full_text)
        if not (status_line or recalled or observation) and classify_world_intent(payload.text) != "compare":
            other_galleries = [item["name"] for item in load_palace()["galleries"]
                               if item["id"] != gallery["id"] and item["name"] not in payload.text]
            if any(name in full_text for name in other_galleries):
                full_text = "".join(sentence for sentence in re.findall(r"[^。！？]+[。！？]?", full_text)
                                    if not any(name in sentence for name in other_galleries)).strip()
                source = "grounded"
        if not full_text:
            source = "fallback"
            full_text = "这点我还不太清楚，得再核对一下资料。"
        grounded = ground_world_reply(full_text, artifact, payload.text, speaker_id) if payload.artifact_id and not recalled else full_text
        if grounded != full_text:
            full_text = grounded
            source = "grounded"
        fact_result = ground_with_fact_card(
            full_text,
            card,
            payload.text,
            speaker_id,
        )
        if recalled:
            fact_result = {"changed": False, "text": full_text, "status": "visit_record",
                           "evidence_level": "conversation", "source_ids": recalled["ids"]}
        if fact_result["changed"]:
            full_text = fact_result["text"]
            source = "grounded"
        if observation:
            guarded = ground_visual_reply(full_text, observation, embodied=delivery_channel == "stackchan")
            if guarded != full_text:
                full_text, source = guarded, "grounded"
        verification = fact_result["status"]
        full_text = full_text if recalled or status_line or overview else limit_world_reply(full_text, speaker_id)
        resolved_thread_ids = (
            open_understanding_threads(
                effective_state,
                artifact_id=payload.artifact_id,
                resolver_id=speaker_id,
                gallery_id=gallery["id"],
            )
            if speaker_id == "stackchan"
            and not delegation
            and main_decision["approved"]
            and source != "fallback"
            and any(phrase in payload.text for phrase in (
                "没听懂", "听不懂", "简单", "通俗", "换个说法", "继续上次没解决",
            ))
            else []
        )
        turns = room_dialogue_turns(speaker_id, full_text, delegation, None)
        if not context_is_current():
            return
        with _state_lock:
            delivery_state = read_world_state(payload.session_id)
            if delivery_channel == "stackchan" and not (recalled or status_line or observation or camera_request_pending):
                device_arrivals(payload.session_id, gallery["id"], turns)
            queue_delivery(
                delivery_state, turns, turn_id=request_turn_id,
                gallery_id=gallery["id"], artifact_id=payload.artifact_id,
                question=payload.text, verification=verification,
                evidence_level=fact_result["evidence_level"], source_ids=fact_result["source_ids"],
                resolve_ids=resolved_thread_ids,
                known_by=[speaker_id, "stackchan", *([delegation["speaker_id"]] if delegation else [])],
                channel=delivery_channel,
            )
            saved_state = update_world_state({
                "scene_id": state.get("scene_id") if recalled else f"{gallery['id']}-world",
                "gallery_id": gallery["id"],
                "artifact_id": payload.artifact_id,
                "current_speaker": None,
                "question": payload.text if payload.record_question else None,
                "relationship_character_id": speaker_id,
                "relationship_delta": 1,
                "interrupt": True,
                "actors": [
                    {
                        "character_id": speaker_id,
                        "presence": "on_site",
                        "location_id": gallery["id"],
                        "activity": "waiting_for_delivery",
                        "emotion": "curious",
                        "attention": artifact["id"],
                    }
                ],
                "delivery_lines": delivery_state["delivery_lines"],
                "director_actions": scene_decisions,
                "agent_proposals": agent_proposals,
                "event": {
                    "type": "world_chat_completed",
                    "text": payload.text,
                    "character_id": speaker_id,
                },
            }, payload.session_id)
            if story_prompt:
                letter_draft = draft_letter(saved_state, payload.text.strip(), payload.story_prompt_id, request_turn_id)
                publish_persisted_state("world_state", "updated_at", saved_state, payload.session_id)
        yield sse_event(
            "done",
            {
                "speaker_id": speaker_id,
                "display_name": persona.get("name", speaker_id),
                "text": full_text,
                "source": source,
                "speaker_switch": speaker_id if summoned or named else None,
                "verification": verification,
                "ai_status": ai_status,
                "letter_draft": letter_draft,
                "observation_source": observation.get("source") if observation else None,
                "image_seen": observation.get("image_seen") if observation else False,
                "delegation": delegation,
                "contexts": ([{"title": "本次参观对话", "evidence": recalled["text"], "memory_ids": recalled["ids"]}]
                             if recalled else [] if status_line else room_reference_contexts(payload, gallery, artifact)),
                "turns": turns,
                "resolved_thread_count": 0,
                "director_actions": scene_decisions,
                "agent_proposals": agent_proposals,
                "scene_actions": scene_actions(
                    local_actor_id=local_actor_id,
                    has_artifact=bool(payload.artifact_id),
                    artifact_id=payload.artifact_id,
                    gallery_id=gallery["id"],
                    state=effective_state,
                ),
            },
        )
        # Optional reactions never hold up the main answer or its first voice clip.
        # The browser keeps reading this stream and appends an approved line when it arrives.
        companion_id = room_interjection_speaker(payload, speaker_id, full_text, delegation)
        interjection = (
            await room_interjection(payload, companion_id, full_text, gallery, artifact)
            if companion_id and source == "llm" and delivery_channel == "web" and not observation
            else None
        )
        if not interjection:
            return
        if not context_is_current():
            return
        interjection_check = ground_with_fact_card(
            interjection["text"], card, payload.text, interjection["speaker_id"],
        )
        unsupported = (
            interjection_check["changed"]
            or ground_world_reply(interjection["text"], artifact, payload.text, interjection["speaker_id"]) != interjection["text"]
            or bool(re.search(r"朕当年|(?:朕|我)(?:当年|曾经|当初|曾)?(?:亲手|亲眼)", interjection["text"]))
        )
        interjection_action = "clarify" if interjection["speaker_id"] == "stackchan" else "interject"
        latest_state = read_world_state(payload.session_id)
        interjection_decision = validate_scene_action(
            action=interjection_action,
            speaker_id=interjection["speaker_id"],
            target_id=speaker_id,
            characters=characters,
            state=latest_state,
            artifact_id=payload.artifact_id,
            gallery_id=gallery["id"],
            candidate_source="companion_rule",
            confidence=0.7,
            fact_ids=fact_ids,
            memory_ids=memory_ids,
            proposed_reason="a bounded second speaker matched the current scene",
        )
        if unsupported:
            interjection_decision.update(approved=False, reason="unsupported_interjection")
        decision = {
            "action": interjection_action,
            "speaker_id": interjection["speaker_id"],
            "target_id": speaker_id,
            **interjection_decision,
        }
        update_world_state({"director_action": decision}, payload.session_id)
        if not interjection_decision["approved"]:
            return
        with _state_lock:
            delivery_state = read_world_state(payload.session_id)
            companion_resolves = (
                open_understanding_threads(
                    delivery_state, artifact_id=payload.artifact_id,
                    resolver_id="stackchan", gallery_id=gallery["id"],
                )
                if interjection_action == "clarify" and any(
                    phrase in payload.text for phrase in ("没听懂", "听不懂", "简单", "通俗", "换个说法", "继续上次没解决")
                ) else []
            )
            queue_delivery(
                delivery_state, [interjection], turn_id=request_turn_id,
                gallery_id=gallery["id"], artifact_id=payload.artifact_id,
                question=payload.text, verification=interjection_check["status"],
                evidence_level=interjection_check["evidence_level"], source_ids=interjection_check["source_ids"],
                resolve_ids=companion_resolves, known_by=[speaker_id, interjection["speaker_id"], "stackchan"],
            )
            publish_persisted_state("world_state", "updated_at", delivery_state, payload.session_id)
        yield sse_event(
            "actor_line",
            {
                "turn": {
                    **interjection,
                    "to": speaker_id,
                    "action": "curious",
                    "kind": "interjection",
                },
                "director_action": decision,
            },
        )

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


def read_camera_state(session_id: str | None) -> dict[str, Any]:
    state = read_persisted_state("camera_state", session_id)
    if not current_request(state, read_web_state(session_id)):
        if state.get("active"):
            publish_persisted_state("camera_state", "updated_at", {"active": False, "status": "expired", "observation": None}, session_id)
        return {"active": False, "status": "idle", "session_id": normalize_session_id(session_id)}
    return state


def require_camera_job(session_id: str | None, request_id: str) -> dict[str, Any]:
    state = read_camera_state(session_id)
    if not state.get("active") or state.get("request_id") != request_id:
        raise HTTPException(status_code=409, detail="camera_request_expired_or_context_changed")
    return state


def authorized_observation(session_id: str | None, observation_id: str, gallery_id: str, artifact_id: str | None) -> dict[str, Any]:
    state = read_camera_state(session_id)
    observation = state.get("observation") or {}
    if state.get("gallery_id") != gallery_id or state.get("artifact_id") != artifact_id or observation.get("id") != observation_id:
        raise HTTPException(status_code=409, detail="camera_observation_expired_or_wrong_context")
    return observation


def save_camera_state(state: dict[str, Any], session_id: str) -> dict[str, Any]:
    return publish_persisted_state("camera_state", "updated_at", state, session_id)


@app.get("/api/world/camera/state")
async def world_camera_state(session_id: str = Query(min_length=1, max_length=80)):
    state = read_camera_state(session_id)
    return {key: state.get(key) for key in ("active", "request_id", "status", "source", "image_seen", "expires_at", "error", "gallery_id", "artifact_id")}


@app.get("/api/stackchan/status")
async def stackchan_status(request: Request, session_id: str = Query(min_length=1, max_length=80)):
    require_stackchan_token(request, session_id)
    return {
        "session_id": normalize_session_id(session_id), "schema_version": 2,
        "cloud_ready": True, "vision_configured": bool(ai_service.api_key and ai_service.provider == "deepseek" and "flash" in ai_service.model),
        "camera_request": read_camera_state(session_id).get("status", "idle"),
        "supported_observations": ["device_reported_text", "authorized_snapshot_upload", "browser_upload"],
        "physical_device_online": None, "remote_capture_verified": False,
        "playback_callbacks_verified": False,
    }


@app.post("/api/world/camera/request")
async def world_camera_request(payload: CameraRequest):
    if payload.source != "browser_upload":
        raise HTTPException(status_code=403, detail="browser_cannot_authorize_device_camera")
    return issue_camera_request(payload)


def issue_camera_request(payload: CameraRequest) -> dict[str, Any]:
    with _state_lock:
        previous = read_camera_state(payload.session_id)
        if previous.get("status") in {"awaiting_consent", "ready_to_capture", "processing"}:
            raise HTTPException(status_code=409, detail="camera_request_already_pending")
        try:
            state = new_request(payload, read_web_state(payload.session_id))
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        return save_camera_state(state, payload.session_id)


@app.post("/api/stackchan/camera/request")
async def stackchan_camera_request(payload: CameraRequest, request: Request):
    require_stackchan_token(request, payload.session_id)
    return issue_camera_request(payload)


@app.get("/api/stackchan/camera/state")
async def stackchan_camera_state(request: Request, session_id: str = Query(min_length=1, max_length=80)):
    require_stackchan_token(request, session_id)
    return read_camera_state(session_id)


@app.post("/api/stackchan/camera/consent")
async def stackchan_camera_consent(payload: CameraConsent, request: Request):
    require_stackchan_token(request, payload.session_id)
    with _state_lock:
        state = require_camera_job(payload.session_id, payload.request_id)
        if state.get("source") != "stackchan_snapshot" or state.get("status") != "awaiting_consent":
            raise HTTPException(status_code=409, detail="camera_not_waiting_for_device_consent")
        state.update(approved=payload.approved, status="ready_to_capture" if payload.approved else "cancelled")
        return save_camera_state(state, payload.session_id)


@app.post("/api/world/camera/cancel")
async def world_camera_cancel(payload: CameraConsent):
    with _state_lock:
        state = require_camera_job(payload.session_id, payload.request_id)
        state.update(status="cancelled", observation=None, approved=False)
        return save_camera_state(state, payload.session_id)


@app.get("/api/stackchan/camera/commands")
async def stackchan_camera_commands(request: Request, session_id: str = Query(min_length=1, max_length=80)):
    require_stackchan_token(request, session_id)
    state = read_camera_state(session_id)
    return {
        **state, "command": "capture_once" if state.get("source") == "stackchan_snapshot" and state.get("status") == "ready_to_capture" else "idle",
        "remote_capture_verified": False,
    }


@app.post("/api/stackchan/camera/report")
async def stackchan_camera_report(payload: ReportedObservation, request: Request):
    require_stackchan_token(request, payload.session_id)
    with _state_lock:
        state = require_camera_job(payload.session_id, payload.request_id)
        if state.get("source") != "stackchan_snapshot" or state.get("status") not in {"awaiting_consent", "ready_to_capture"}:
            raise HTTPException(status_code=409, detail="camera_report_not_expected")
        observation = {
            "id": uuid.uuid4().hex, "source": "device_reported_text", "image_seen": False,
            "visible_details": [payload.description], "uncertainties": ["仅收到设备转述，无法核对原始照片。"],
            "follow_up": "你想进一步看器形还是表面细节？", "received_at": int(time.time() * 1000),
        }
        state.update(status="reported", observation=observation, image_seen=False)
        return save_camera_state(state, payload.session_id)


async def receive_camera_image(request: Request, session_id: str, request_id: str, source: str):
    with _state_lock:
        state = require_camera_job(session_id, request_id)
        if state.get("source") != source or state.get("status") not in {"awaiting_consent", "ready_to_capture"}:
            raise HTTPException(status_code=409, detail="camera_image_not_expected")
        if source == "stackchan_snapshot" and not state.get("approved"):
            raise HTTPException(status_code=403, detail="camera_requires_device_consent")
        if source == "browser_upload" and request.headers.get("x-camera-consent") != "single-photo":
            raise HTTPException(status_code=403, detail="camera_requires_single_photo_consent")
        state.update(status="processing", approved=True)
        save_camera_state(state, session_id)
    try:
        data = bytearray()
        async for chunk in request.stream():
            if len(data) + len(chunk) > MAX_IMAGE_BYTES:
                raise ValueError("camera_image_too_large_or_empty")
            data.extend(chunk)
        details = await analyze_image(ai_service, bytes(data), state["question"])
    except Exception as exc:
        with _state_lock:
            latest = read_camera_state(session_id)
            if latest.get("request_id") == request_id:
                latest.update(status="failed", error="camera_analysis_failed", observation=None)
                save_camera_state(latest, session_id)
        if isinstance(exc, ValueError):
            raise HTTPException(status_code=422, detail="camera_invalid_image_or_observation") from None
        raise HTTPException(status_code=503, detail="camera_vision_unavailable") from None
    finally:
        if "data" in locals():
            data.clear()
    with _state_lock:
        state = require_camera_job(session_id, request_id)
        if state.get("status") != "processing":
            raise HTTPException(status_code=409, detail="camera_request_cancelled")
        observation = {
            "id": uuid.uuid4().hex, "source": source, "image_seen": True,
            **details, "received_at": int(time.time() * 1000),
        }
        state.update(status="ready", observation=observation, image_seen=True)
        return save_camera_state(state, session_id)


@app.post("/api/world/camera/upload")
async def world_camera_upload(request: Request, session_id: str = Query(min_length=1, max_length=80), request_id: str = Query(min_length=1, max_length=80)):
    return await receive_camera_image(request, session_id, request_id, "browser_upload")


@app.post("/api/stackchan/camera/upload")
async def stackchan_camera_upload(request: Request, session_id: str = Query(min_length=1, max_length=80), request_id: str = Query(min_length=1, max_length=80)):
    require_stackchan_token(request, session_id)
    return await receive_camera_image(request, session_id, request_id, "stackchan_snapshot")


def device_arrivals(session, gallery_id, turns):
    """Issue the notice as real speech, and the walk as silent scene metadata."""
    if not read_world_state(session).get("living_world"):
        return
    state, config = advance_living_state(session)
    living = state["living_world"]
    missing = []
    for speaker in dict.fromkeys(t["speaker_id"] for t in turns):
        actor = living["actors"].get(speaker)
        if speaker != "stackchan" and actor and actor["location_id"] != gallery_id:
            missing.append(speaker)
    if missing:
        names = "和".join("唐先生" if key == "tang_ying" else living["actors"][key]["name"] for key in missing)
        location = config["locations"].get(living["actors"][missing[0]]["location_id"], {}).get("name")
        place = f"，这会儿在{location}" if location and len(missing) == 1 else ""
        pronoun = "他们" if len(missing) > 1 else "他"
        turns.insert(0, {"speaker_id": "stackchan", "to": "visitor", "kind": "invitation",
                         "walk_in": missing, "text": f"{names}暂时不在馆里{place}。稍等，我这就请{pronoun}过来！"})


def living_status_line(session, scope, *, opening=False):
    if opening and scope == "guren_ting":
        names = [world_turn_persona(actor["id"])["name"] for actor in load_world_intro()["encounter"]["cast"]
                 if actor["id"] != "stackchan"]
        return f"这会儿在故人庭的是{'、'.join(names)}。"
    state, config = advance_living_state(session)
    by_id = state["living_world"]["actors"]
    actors = list(by_id.values())
    if scope == "guren_ting":
        names = [actor["name"] for actor in actors if actor["location_id"] == scope]
        return f"这会儿在故人庭的是{'、'.join(names)}。" if names else "故人庭这会儿没人，大家各自忙去了。"
    if scope != "all":
        actor = by_id.get(scope)
        if not actor:
            return "我还没查到这位故人现在在哪儿。"
        location = config["locations"][actor["location_id"]]["name"]
        return f"{actor['name']}这会儿在{location}，{actor['activity_label']}。"
    actors = [actor for actor in actors if actor["name"] != "StackChan"]
    return "我刚看了看：" + "；".join(f"{actor['name']}{actor['activity_label'].removeprefix('正')}" for actor in actors[:3]) + "。其他人可以在故人动态里看。"


def scripted_device_turn(session, payload, gallery_id, artifact_id, action, lines):
    turn_id = uuid.uuid4().hex
    with _state_lock:
        state = read_world_state(session)
        queue_delivery(state, lines, turn_id=turn_id, gallery_id=gallery_id, artifact_id=artifact_id,
                       question=payload.text, verification="scene", evidence_level=None,
                       source_ids=[], resolve_ids=[], known_by=["stackchan"], channel="stackchan")
        update_world_state({
            "current_turn_id": turn_id, "gallery_id": gallery_id, "artifact_id": artifact_id,
            "scene_id": "intro" if action == "opening" else "map" if action == "map" else None,
            "delivery_lines": state["delivery_lines"], "interrupt": True,
            "event": {"type": "opening_visitor_reply" if action == "reply" else "device_scene",
                      "character_id": "visitor", "text": payload.text},
        }, session)
    speaker = lines[-1]["speaker_id"]
    return {"turns": lines, "speaker_id": speaker, "display_name": load_character_registry()["characters"][speaker]["name"],
            "source": action, "verification": "scene", "ai_status": {"status": "scripted"}}


@app.post("/api/stackchan/guide")
async def stackchan_guide(payload: StackchanGuideRequest, request: Request):
    require_stackchan_token(request, payload.session_id)
    session = normalize_session_id(payload.session_id)
    web = read_web_state(session)
    previous = read_stackchan_state(session)
    fingerprint = hashlib.sha256(json.dumps({
        "text": payload.text, "gallery_id": payload.gallery_id, "artifact_id": payload.artifact_id,
        "target": payload.target_character_id,
        "observation_id": payload.observation_id,
    }, sort_keys=True).encode()).hexdigest()
    if payload.request_id and previous.get("request_id") == payload.request_id:
        if previous.get("request_fingerprint") != fingerprint:
            raise HTTPException(status_code=409, detail="request_id_conflict")
        if not stackchan_context_current(previous, read_world_state(session), web):
            raise HTTPException(status_code=409, detail="stale_device_turn")
        return previous
    world = read_world_state(session)
    current = stackchan_context_current(previous, world, web) and previous.get("active")
    galleries = load_palace()["galleries"]
    action, lines = None, None
    destination = None
    invited = None
    if not payload.observation_id:
        destination = travel_destination(payload.text, galleries)
        if not destination and current and previous.get("intro"):
            requested_name = payload.text.strip(" ，。？！!?")
            requested_name = re.sub(r"^(?:我想|我选|想|选)?(?:先)?(?:看看|看|逛)?", "", requested_name)
            destination = next((item for item in galleries if item["name"] == requested_name), None)
        if not destination:
            action, lines = device_scene(payload.text, previous if current else {}, load_world_intro(),
                                         load_character_registry()["alias_to_id"])
            if not action:
                invited = summoned_world_character(payload.text, web.get("gallery_id") or payload.gallery_id)
    if action in {"opening", "map"}:
        gallery_id, artifact_id, resolution = None, None, action
    elif action:
        context = web if web.get("active") else world
        gallery_id, artifact_id, resolution = context.get("gallery_id"), context.get("artifact_id"), action
        if action == "gift" and not gallery_id:
            raise HTTPException(status_code=422, detail="请先选择要参观的展馆。")
    elif payload.observation_id and web.get("active"):
        gallery_id, artifact_id, resolution = web["gallery_id"], web.get("artifact_id"), "web_context"
        authorized_observation(session, payload.observation_id, gallery_id, artifact_id)
    elif destination:
        gallery_id, artifact_id, resolution = destination["id"], None, "spoken_gallery"
        action = "travel"
        advance_living_state(session)
        local = WORLD_LOCAL_ACTORS[gallery_id]
        speaker = previous.get("active_role_id") if current and not previous.get("intro") else None
        speaker = named_role(payload.text, load_character_registry()["alias_to_id"]) or speaker
        if speaker not in {"qianlong", "stackchan", WORLD_LOCAL_ACTORS.get(web.get("gallery_id"))}:
            speaker = None
        lines = [{"speaker_id": local, "text": destination["greeting"], "to": "visitor"}]
        device_arrivals(session, gallery_id, lines)
        lines.insert(0, {"speaker_id": speaker or "stackchan", "kind": "departure",
                         "text": f"好，我们去{destination['name']}。"})
    elif invited and web.get("active") and web.get("gallery_id"):
        gallery_id, artifact_id, resolution = web["gallery_id"], web.get("artifact_id"), "web_state"
    else:
        try:
            gallery_id, artifact_id, resolution = resolve_stackchan_context(
                payload.text, galleries, web, payload.gallery_id, payload.artifact_id,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
    gallery = find_gallery(gallery_id) if gallery_id else None
    artifact = find_artifact(gallery, artifact_id) if gallery and artifact_id else None
    if action == "where":
        lines = [{"speaker_id": "stackchan", "text": living_status_line(session, lines)}]
    if action == "activity":
        lines = [{"speaker_id": "stackchan",
                  "text": living_status_line(session, lines, opening=bool(current and previous.get("intro") and previous.get("scene_action") != "map"))}]
    if action == "location":
        lines = [{"speaker_id": "stackchan", "text": current_gallery_line(gallery)}]
    requested_role = (payload.target_character_id or "").strip()
    target_id = (resolve_character_id({"name": requested_role}) or requested_role) if requested_role else None
    target_id = invited or named_role(payload.text, load_character_registry().get("alias_to_id", {})) or target_id
    if payload.observation_id:
        camera = read_camera_state(session)
        original = camera.get("question", "")
        original_target = camera_addressee(original)
        if original_target and not camera_addressee(payload.text):
            target_id = original_target
        elif not target_id and previous.get("observation_request_id") == camera.get("request_id") and current:
            target_id = previous.get("active_role_id")
    role_selection = "explicit" if target_id else "scene_default"
    if action in {"activity", "where", "location"}:
        target_id, role_selection = "stackchan", "live_context"
    if resolution == "visit_recall" and not target_id:
        target_id = "stackchan"
        role_selection = "visit_recall"
    previous_guide = None
    if (current and not previous.get("intro") and previous.get("role_selection") != "visit_recall"
            and previous.get("context_id") == web.get("context_id")
            and previous.get("gallery_id") == gallery_id and previous.get("artifact_id") == artifact_id):
        previous_guide = (previous.get("conversation_role_id") if previous.get("role_selection") == "live_context"
                          else previous.get("active_role_id") or previous.get("character_id"))
    if not target_id and previous_guide:
        target_id = previous_guide
        role_selection = "continuation" if target_id else "scene_default"
    # Voice navigation must establish exactly the same context used by the browser.
    if gallery and action in {None, "travel"}:
        publish_web_state({
            "source": "stackchan_mcp", "gallery_id": gallery_id, "gallery_name": gallery["name"],
            "artifact_id": artifact_id, "artifact_title": artifact["title"] if artifact else None,
            "view": "detail" if artifact_id else "gallery",
        }, session)
    elif action in {"opening", "map"}:
        publish_web_state({"source": "stackchan_mcp", "view": "map", "gallery_id": None, "artifact_id": None}, session)
    observation_request = None
    if not action and not payload.observation_id and needs_observation(payload.text):
        current = read_camera_state(session)
        if current.get("status") in {"awaiting_consent", "ready_to_capture", "processing"}:
            observation_request = current
        else:
            observation_request = issue_camera_request(CameraRequest(session_id=session, question=payload.text))
    reply_to = None
    if role_selection == "continuation" and not action and not payload.observation_id and not observation_request:
        last = previous.get("turns", [])[-1:] or [{}]
        prompt = last[0].get("text", "")
        if (last[0].get("to", "visitor") == "visitor" and prompt.endswith(("？", "?"))
                and re.match(r"^(?:我(?:更|比较|会先|先|选|觉得|认为|倾向|看重)|[ABCabc][。！!\s]*$)", payload.text)
                and not re.search(r"想问|想知道|请|介绍|讲讲|怎么|为什么|什么|哪里|吗|[?？]", payload.text)):
            reply_to = prompt[:600]
    if action:
        done = scripted_device_turn(session, payload, gallery_id, artifact_id, action, lines)
    else:
        response = await generate_world_chat(WorldChatStreamRequest(
            session_id=session, gallery_id=gallery_id, artifact_id=artifact_id,
            text=payload.text, target_character_id=target_id, ensemble=False,
            observation_id=payload.observation_id, visitor_reply_to=reply_to,
        ), delivery_channel="stackchan", camera_request_pending=bool(observation_request))
        done = None
        async for chunk in response.body_iterator:
            block = chunk.decode("utf-8") if isinstance(chunk, bytes) else chunk
            if block.startswith("event: done\n"):
                done = json.loads(block.split("data: ", 1)[1])
    if not done:
        raise HTTPException(status_code=409, detail="device_context_changed")
    with _state_lock:
        state = read_world_state(session)
        line_ids = {turn["delivery_id"] for turn in done["turns"]}
        records = [item for item in state["delivery_lines"] if item["id"] in line_ids]
        if len(records) != len(line_ids) or any(item["turn_id"] != state.get("current_turn_id") for item in records):
            raise HTTPException(status_code=409, detail="device_context_changed")
        names = load_character_registry()["characters"]
        turns = [{**turn, "display_name": names[turn["speaker_id"]]["name"]} for turn in done["turns"]]
        text = spoken_dialogue(turns)
        result = publish_stackchan_state({
            "schema_version": 2, "source": "stackchan_mcp", "session_id": session,
            "turn_id": state["current_turn_id"], "question": payload.text, "text": text,
            "speech_text": text, "speech_mode": "embodied_role", "speak_role_names": False,
            "active_role_id": turns[-1]["speaker_id"], "role_selection": role_selection,
            "conversation_role_id": previous_guide if role_selection == "live_context" else turns[-1]["speaker_id"],
            "context_id": read_web_state(session).get("context_id"),
            "turns": turns, "character_id": done["speaker_id"], "persona": done["display_name"],
            "gallery_id": gallery_id, "gallery_name": gallery["name"] if gallery else None, "artifact_id": artifact_id,
            "scene_action": action, "intro": action in {"opening", "encounter", "reply", "map"},
            "artifact_title": artifact["title"] if artifact else None,
            "target_view": action or ("detail" if artifact_id else "gallery"), "resolution_source": resolution,
            "verification": done["verification"], "answer_source": done["source"], "ai_status": done["ai_status"],
            "delivery_status": "submitted", "playback_acknowledged": False,
            "request_id": payload.request_id, "request_fingerprint": fingerprint,
            "transport": "mcp_text", "voice_mode": "device_native_tts",
            "playback_ack_endpoint": "/api/stackchan/playback-ack",
            "commands_endpoint": "/api/stackchan/commands", "playback_ack_required": True,
            "hardware_capabilities_verified": False, "safety": "text_only_no_hardware_action",
            "observation_id": payload.observation_id,
            "image_seen": done.get("image_seen", False), "observation_source": done.get("observation_source"),
            "needs_observation": bool(observation_request),
            "observation_request_id": observation_request.get("request_id") if observation_request else None,
        }, session)
    return result


@app.get("/api/stackchan/commands")
async def stackchan_commands(request: Request, session_id: str = Query(min_length=1, max_length=80)):
    require_stackchan_token(request, session_id)
    current = read_stackchan_state(session_id)
    if current.get("schema_version") != 2:
        return {"command": "idle", "session_id": normalize_session_id(session_id), "turns": []}
    valid = stackchan_context_current(current, read_world_state(session_id), read_web_state(session_id))
    records = {item["id"]: item for item in read_world_state(session_id).get("delivery_lines", [])}
    finished = bool(current.get("turns")) and all(
        records.get(turn["delivery_id"], {}).get("status") in {"completed", "failed"}
        for turn in current["turns"]
    )
    return {
        **current, "command": "stop" if not valid else "idle" if finished else "speak",
        "turns": current["turns"] if valid and not finished else [],
        "line_statuses": {line["delivery_id"]: records.get(line["delivery_id"], {}).get("status", "generated") for line in current["turns"]},
    }


@app.post("/api/world/turn")
async def world_turn_endpoint(payload: WorldTurnRequest):
    requested_location = payload.gallery_id or payload.location_id
    try:
        gallery = find_gallery(requested_location or "original_display")
    except EntityNotFound:
        gallery = find_gallery("original_display")
    artifact = find_artifact(gallery, payload.artifact_id)
    state = read_world_state(payload.session_id)
    response = build_world_turn_response(payload, gallery, artifact, state)
    card = fact_card_for(load_palace_fact_cards(), artifact["id"])
    turn_checks = []
    for turn in response["turns"]:
        check = ground_with_fact_card(
            turn["text"],
            card,
            payload.text,
            turn.get("speaker_id"),
        )
        turn["text"] = check["text"]
        turn["verification"] = check["status"]
        turn_checks.append(check)
    response["verification"] = (
        "corrected"
        if any(check["status"] == "corrected" for check in turn_checks)
        else turn_checks[0]["status"]
        if turn_checks
        else "unscoped"
    )
    response["evidence_level"] = turn_checks[0]["evidence_level"] if turn_checks else None
    response["source_ids"] = turn_checks[0]["source_ids"] if turn_checks else []
    if payload.with_audio and response["turns"]:
        audio_results = await asyncio.gather(
            *[
                synthesize_with_timeout(
                    turn["text"],
                )
                for turn in response["turns"]
            ],
            return_exceptions=True,
        )
        for turn, result in zip(response["turns"], audio_results):
            turn["audio_url"] = result if isinstance(result, str) else ""
        response["audio_status"] = (
            "ready"
            if all(turn.get("audio_url") for turn in response["turns"])
            else "partial"
            if any(turn.get("audio_url") for turn in response["turns"])
            else "unavailable"
        )
    last_turn = response["turns"][-1] if response["turns"] else {}
    update_world_state(
        {
            "scene_id": f"{gallery['id']}-world",
            "gallery_id": gallery["id"],
            "artifact_id": artifact["id"],
            "current_speaker": last_turn.get("speaker_id"),
            "current_turn_id": last_turn.get("turn_id"),
            "question": payload.text if payload.event_type == "user_question" else None,
            "choice": payload.event_type,
            "relationship_character_id": last_turn.get("speaker_id"),
            "relationship_delta": 1 if payload.event_type == "user_question" else 0,
            "interrupt": payload.event_type == "user_question",
            "actors": response["actor_states"],
            "playback": {
                "status": "submitted",
                "line_id": last_turn.get("turn_id"),
            },
            "event": {
                "type": f"world_{payload.event_type}",
                "text": payload.text or response.get("location_name", ""),
                "character_id": last_turn.get("speaker_id"),
            },
        },
        payload.session_id,
    )
    return JSONResponse(
        {
            **response,
            "interruption_token": (
                int(state.get("interruption_token") or 0) + (1 if payload.event_type == "user_question" else 0)
            ),
        },
        headers={"Cache-Control": "no-store"},
    )


@app.post("/api/world/tts")
async def world_tts_endpoint(payload: WorldTtsRequest):
    characters = load_character_registry().get("characters", {})
    for turn in payload.turns:
        if turn.speaker_id not in characters:
            raise HTTPException(status_code=404, detail="未知角色。")
        turn.speaker_id = characters[turn.speaker_id].get("replaced_by", turn.speaker_id)
        turn.text = clean_world_dialogue(turn.text, turn.speaker_id)
        if not turn.text:
            raise HTTPException(status_code=422, detail="台词与发言人物不一致，请重新生成。")
    audio_results = await asyncio.gather(
        *[
            synthesize_with_timeout(
                turn.text,
                voice_id=characters[turn.speaker_id].get("voice_id"),
            )
            for turn in payload.turns
        ],
        return_exceptions=True,
    )
    turns = [
        {
            "speaker_id": turn.speaker_id,
            "audio_url": result if isinstance(result, str) else "",
        }
        for turn, result in zip(payload.turns, audio_results)
    ]
    status = (
        "ready"
        if all(turn["audio_url"] for turn in turns)
        else "partial"
        if any(turn["audio_url"] for turn in turns)
        else "unavailable"
    )
    return JSONResponse(
        {"status": status, "turns": turns},
        headers={"Cache-Control": "no-store"},
    )


@app.get("/api/palace/search")
async def palace_search(
    q: str = Query(min_length=1, max_length=600),
    gallery_id: str | None = Query(default=None, max_length=80),
    artifact_id: str | None = Query(default=None, max_length=80),
):
    gallery = find_gallery(gallery_id)
    artifact = find_artifact(gallery, artifact_id)
    return {
        "query": q,
        "gallery_id": gallery["id"],
        "artifact_id": artifact["id"],
        "contexts": retrieve_palace_contexts(q, gallery, artifact),
    }


def describe_relationship(score: int) -> str:
    if score >= 10:
        return "熟识观众：语气可以更从容亲近，可简短承接“你常来问此物”的感觉，但仍不得虚构私人往事。"
    if score >= 4:
        return "多次交流：语气比初见更熟络，可略微主动补充相关话题，但仍要围绕文物证据。"
    return "初次见面：语气保持礼貌、清楚、克制，先建立基本理解。"


def scene_partner_persona(gallery: dict[str, Any], artifact: dict[str, Any], primary: dict[str, Any]) -> dict[str, Any]:
    gallery_id = gallery["id"]
    primary_id = resolve_character_id(primary)
    institution_personas = load_persona_corpus().get("institution_personas", {})
    qianlong = institution_personas.get("qianlong") or {
        "name": "乾隆皇帝",
        "role": "乾隆朝宫廷审美、收藏与使用的关联人物",
        "voice": "从材料、工艺、收藏和宫廷使用解释文物。",
        "identity": "以乾隆朝器物、题识和档案为依据的讲解角色。",
        "stance": "宫廷器物既服务使用，也表达收藏趣味和文化形象。",
        "knowledge_focus": ["宫廷收藏", "器物题识", "审美与自我观看"],
        "speech_style": "从容、自信、略带审视，不虚构私人对话。",
    }
    neiwufu = institution_personas.get("neiwufu_manager") or {
        "name": "内务府总管",
        "role": "清代宫廷事务、物料、陈设与验收的统筹者",
        "voice": "先问谁用、放在哪里、由谁承办、怎样验收。",
        "identity": "综合内务府宫廷事务管理职能的合成讲解角色。",
        "stance": "器物价值也来自人员、物料、陈设与验收组成的管理链。",
        "knowledge_focus": ["宫廷事务", "陈设验收", "贡品接交"],
        "speech_style": "沉稳、务实，重视程序与证据。",
    }
    zaobanchu = institution_personas.get("zaobanchu_officer") or {
        "name": "造办处总管",
        "role": "清代内廷造办处工艺组织与验收的统筹者",
        "voice": "从旨意、画样、分工、制作、装配和验收解释器物。",
        "identity": "综合造办处管理、样式协调和验收经验的合成讲解角色。",
        "stance": "精巧器物由材料、技术、工种和宫廷要求共同完成。",
        "knowledge_focus": ["旨意与样稿", "多工种协作", "验收与修缮"],
        "speech_style": "精准、沉着，有工序感。",
    }
    partners: dict[str, dict[str, Any]] = {
        "qianlong": qianlong,
        "neiwufu": neiwufu,
        "zaobanchu": zaobanchu,
        "kiln_officer": world_turn_persona("tang_ying"),
        "craftsman": {
            "name": "样式雷匠师",
            "role": "清代宫廷营造世家匠师",
            "voice": "从尺度、结构、图档和施工管理解释宫廷建筑。",
            "identity": "代表样式雷世家与协作工匠的集体知识。",
            "stance": "建筑的威仪来自构造、工序和空间尺度的精确配合。",
            "knowledge_focus": ["图档烫样", "木构瓦作", "工种协作"],
            "speech_style": "像带看工地，先说怎么建，再说为何如此。",
        },
        "calligrapher": {
            "name": "《石渠宝笈》编修官",
            "role": "清代宫廷书画整理、著录、钤印与鉴藏流程中的编修角色",
            "voice": "从题跋、印章、纸绢、装裱和著录线索说明书画。",
            "identity": "综合清宫书画编修与鉴藏工作的合成角色，不冒充具体编修官。",
            "stance": "书画的审美价值与物质保存、流传记录彼此关联。",
            "knowledge_focus": ["笔墨与章法", "题跋印章", "装裱与著录"],
            "speech_style": "克制、精微、重证据。",
        },
        "sculptor": {
            "name": "曲阳白石匠师",
            "role": "熟悉白石雕刻、佛教造像与地方工坊传统的合成匠师角色",
            "voice": "从石料、刀法、衣纹、体量和保存状态解释雕塑。",
            "identity": "代表曲阳及协作工匠的知识传统，不冒充具体历史工匠。",
            "stance": "雕塑题材、仪轨与材料工艺共同形成观看方式。",
            "knowledge_focus": ["白石雕刻", "衣纹与体量", "造像组合与保存"],
            "speech_style": "朴素、具体，强调手作痕迹。",
        },
        "bronze_editor": {
            "name": "《西清古鉴》编修官",
            "role": "清代宫廷青铜器整理、摹绘、著录与考订中的编修角色",
            "voice": "从器形、纹饰、铭文和图录证据解释青铜器。",
            "identity": "综合清宫青铜图录编修经验，不冒充具体作者。",
            "stance": "青铜器同时是礼器、工艺作品、文字载体和皇家收藏。",
            "knowledge_focus": ["器形与纹饰", "铭文释读", "清宫青铜图录"],
            "speech_style": "严谨、古雅，先证据后判断。",
        },
    }
    if gallery_id == "ceramics":
        if primary_id == "tang_ying":
            choice = "qianlong"
        else:
            choice = "kiln_officer"
    elif gallery_id == "furniture":
        choice = "neiwufu" if primary_id == "qianlong" else "qianlong"
    elif gallery_id == "architecture":
        if primary_id == "yangshi_lei_craftsman":
            choice = "qianlong"
        elif primary_id == "qianlong":
            choice = "neiwufu"
        else:
            choice = "craftsman"
    elif gallery_id == "original_display":
        choice = "neiwufu" if primary_id == "qianlong" else "qianlong"
    elif gallery_id == "clocks":
        choice = "zaobanchu" if primary_id == "qianlong" else "qianlong"
    elif gallery_id == "treasures":
        choice = "neiwufu" if primary_id == "qianlong" else "qianlong"
    elif gallery_id == "calligraphy":
        choice = "qianlong" if primary_id == "calligrapher_editor" else "calligrapher"
    elif gallery_id == "sculpture":
        choice = "qianlong" if primary_id == "sculptor" else "sculptor"
    elif gallery_id == "bronzes":
        choice = "qianlong" if primary_id == "bronze_editor" else "bronze_editor"
    else:
        choice = "neiwufu" if primary_id == "qianlong" else "qianlong"
    partner = partners[choice]
    partner = enrich_character(partner)
    if partner.get("character_id") == primary_id:
        partner = enrich_character(
            partners["neiwufu"] if primary_id == "qianlong" else partners["qianlong"]
        )
    return partner


def scene_third_persona(
    gallery: dict[str, Any],
    artifact: dict[str, Any],
    personas: list[dict[str, Any]],
) -> dict[str, Any]:
    used_names = {persona.get("name") for persona in personas}
    institution_personas = load_persona_corpus().get("institution_personas", {})
    candidates = [
        institution_personas.get("qianlong") or {
            "name": "乾隆皇帝",
            "role": "乾隆朝宫廷审美、收藏与空间使用视角",
            "voice": "从收藏、陈设和皇权观看解释文物。",
            "identity": "以乾隆朝器物、题识和档案为依据的讲解角色。",
            "stance": "宫廷器物既服务使用，也塑造收藏与观看方式。",
            "knowledge_focus": ["宫廷收藏", "器物题识", "空间使用"],
            "speech_style": "从容、笃定，重具体证据。",
        },
        institution_personas.get("neiwufu_manager") or {
            "name": "内务府总管",
            "role": "清代宫廷事务、物料、陈设与验收的统筹者",
            "voice": "从人员、物料、位置和验收程序追问器物的来路。",
            "identity": "综合内务府宫廷事务管理职能的合成角色。",
            "stance": "器物的价值也来自陈设、交接和验收的管理链。",
            "knowledge_focus": ["宫廷事务", "陈设验收", "贡品接交"],
            "speech_style": "沉稳、务实，重程序。",
        },
        institution_personas.get("zaobanchu_officer") or {
            "name": "造办处总管",
            "role": "清代内廷造办处工艺组织与验收的统筹者",
            "voice": "从旨意、样稿、分工、制作和验收拆解器物。",
            "identity": "综合造办处管理与工艺组织经验的合成角色。",
            "stance": "精巧器物由材料、技术、工种与要求共同完成。",
            "knowledge_focus": ["旨意样稿", "多工种协作", "验收修缮"],
            "speech_style": "精准、沉着，有工序感。",
        },
    ]
    for persona in candidates:
        if persona.get("name") not in used_names:
            return enrich_character(persona)
    return enrich_character({
        "name": "文物证据核验员",
        "role": "只核对可见线索与资料支持的证据角色",
        "voice": "指出哪些判断有证据，哪些仍需保留。",
        "identity": "以公开展馆资料和展品字段为依据的解释性角色。",
        "stance": "讲解必须区分观察、互证与推测。",
        "knowledge_focus": ["可见线索", "资料互证", "判断边界"],
        "speech_style": "简明、审慎。",
    })


def build_scene_prompt(
    question: str,
    bundle: dict[str, Any],
    relationship_score: int = 1,
) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    gallery = bundle["gallery"]
    artifact = bundle["artifact"]
    primary = get_artifact_persona(gallery, artifact)
    partner = scene_partner_persona(gallery, artifact, primary)
    third = scene_third_persona(gallery, artifact, [primary, partner])
    third = scene_third_persona(gallery, artifact, [primary, partner])
    personas = [primary, partner, third]
    retrieved_text = "\n\n".join(
        "\n".join(
            [
                f"【资料{i}】{item['title']}",
                f"【类型】{item['type']}",
                f"【来源】{item['source']}",
                f"【内容】{item['evidence']}",
            ]
        )
        for i, item in enumerate(bundle["contexts"], start=1)
    )
    context_text = "\n".join(
        [
            f"【展馆】{gallery['name']}，位置：{gallery['zone']}",
            f"【展馆介绍】{gallery['summary']}",
            f"【当前文物】{artifact['title']}，时代：{artifact['period']}",
            f"【文物说明】{artifact['description']}",
            f"【视觉线索】{artifact['image_hint']}",
            f"【来源】{artifact['source']}",
            f"【角色甲】{primary['name']}，身份：{primary['role']}，表达特点：{primary['voice']}",
            f"【角色乙】{partner['name']}，身份：{partner['role']}，表达特点：{partner['voice']}",
            f"【角色丙】{third['name']}，身份：{third['role']}，表达特点：{third['voice']}",
            f"【角色甲档案】{persona_brief(primary)}",
            f"【角色乙档案】{persona_brief(partner)}",
            f"【角色丙档案】{persona_brief(third)}",
            f"【展品知识档案】{artifact_brief(artifact)}",
            f"【世界记忆】{world_memory_brief(bundle.get('world_state'))}",
            f"【观众关系】第{max(1, relationship_score)}次交流，{describe_relationship(relationship_score)}",
        ]
    )
    system = f"""你是故宫虚拟展馆的“场景导演”。
你要协调三位历史讲解角色进行一段“三席会审”式短对话：
角色甲：{primary['name']}（{primary['role']}）
角色乙：{partner['name']}（{partner['role']}）
角色丙：{third['name']}（{third['role']}）

要求：
1. 必须围绕当前展馆、当前文物和检索资料，不得编造馆藏编号、尺寸、年代断语、出处或资料中没有的具体历史事件。
2. 输出 5 至 6 句，每句单独一行，发言人只能是“{primary['name']}”“{partner['name']}”“{third['name']}”，格式为“姓名：……”。
3. 三位角色分别承担“器物与观看”“制度与空间”“工艺或证据边界”三类视角，至少形成一处观点差异或互相校正。
4. 可以有轻微观点张力，但不要争吵、不要写舞台动作、不要使用括号旁白。
    5. 严格按照三人的“角色档案”区分知识重点、身份立场和说话方式，不能只替换姓名。
    6. 优先使用“展品知识档案”中的知识要点和观察线索，并遵守其中的讲解边界。
    7. 语言适合语音讲解，总长度控制在 60-100 秒。
    8. 结合“世界记忆”承接最近问题、选择和纠正；只承接明确记录，不虚构用户经历。
    9. 不要说“根据资料库”“作为 AI”。"""
    user = f"观众问题：{question}\n\n当前上下文：\n{context_text}\n\n检索资料：\n{retrieved_text}"
    return [{"role": "system", "content": system}, {"role": "user", "content": user}], personas


def build_role_agent_prompt(
    question: str,
    bundle: dict[str, Any],
    persona: dict[str, Any],
    relationship_score: int = 1,
) -> list[dict[str, str]]:
    gallery = bundle["gallery"]
    artifact = bundle["artifact"]
    evidence = "\n".join(f"- {item['title']}：{item['evidence']}" for item in bundle["contexts"][:4])
    artifact_profile = artifact_brief(artifact)
    system = f"""你是一个独立历史角色 agent：{persona['name']}。
身份：{persona['role']}
表达特点：{persona['voice']}
角色档案：{persona_brief(persona)}

任务：只从你的角色视角，为稍后的三席会审提供观点素材。
要求：
1. 必须基于文物说明和资料线索，不得编造资料中没有的事实。
2. 只输出 2 条要点，每条不超过 45 个汉字。
3. 不要直接写成最终对话，不要提“AI”或“资料库”。
4. 两条要点必须体现这一角色特有的身份立场和知识重点，不能与普通导游稿相同。
5. 遵守角色边界和展品讲解边界，显式避免资料不足处的武断判断。
6. 观众关系：第{max(1, relationship_score)}次交流，{describe_relationship(relationship_score)}
7. 若“世界记忆”中有相关纠正，必须采用最新纠正后的说法。"""
    user = "\n".join(
        [
            f"观众问题：{question}",
            f"展馆：{gallery['name']}",
            f"文物：{artifact['title']}，时代：{artifact['period']}",
            f"文物说明：{artifact['description']}",
            f"展品知识档案：{artifact_profile}",
            f"世界记忆：{world_memory_brief(bundle.get('world_state'))}",
            f"资料线索：\n{evidence}",
        ]
    )
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def build_scene_director_prompt(
    question: str,
    bundle: dict[str, Any],
    personas: list[dict[str, Any]],
    role_notes: list[str],
    relationship_score: int = 1,
) -> list[dict[str, str]]:
    gallery = bundle["gallery"]
    artifact = bundle["artifact"]
    primary, partner = personas[:2]
    third = personas[2] if len(personas) > 2 else None
    notes_text = "\n\n".join(
        f"【{persona['name']}的独立观点】\n{note}"
        for persona, note in zip(personas, role_notes)
    )
    evidence = "\n".join(f"- {item['title']}：{item['evidence']}" for item in bundle["contexts"][:4])
    artifact_profile = artifact_brief(artifact)
    system = f"""你是故宫虚拟展馆的场景导演 agent。
你已经收到三位独立角色 agent 的观点，现在要把它们编排成一段“三席会审”。

角色：
1. {primary['name']}（{primary['role']}）
2. {partner['name']}（{partner['role']}）
{f"3. {third['name']}（{third['role']}）" if third else ""}

要求：
1. 输出 5 至 6 句，每句单独一行，发言人只能是三位角色，格式为“姓名：……”。
2. 三位角色要观点互补，至少出现一次互相追问或校正，不要互相重复，也不要争吵。
3. 必须受当前文物、资料线索和三个角色独立观点约束，不得新增资料中没有的具体事实。
4. 不写舞台动作、括号旁白；适合 60-100 秒语音讲解。
    5. 三位角色必须体现各自档案中的知识重点、说话风格和角色边界，不能互换成同一种声音。
    6. 优先使用展品知识档案中的知识要点、观察线索和讲解顺序；资料不足时保留判断。
    7. 观众关系：第{max(1, relationship_score)}次交流，{describe_relationship(relationship_score)}
    8. 结合“世界记忆”承接最近问题、选择和纠正，不虚构“世界记忆”之外的用户经历。
    9. 不要说“根据资料库”“作为 AI”。"""
    user = "\n".join(
        [
            f"观众问题：{question}",
            f"展馆：{gallery['name']}",
            f"文物：{artifact['title']}，时代：{artifact['period']}",
            f"文物说明：{artifact['description']}",
            f"展品知识档案：{artifact_profile}",
            f"资料线索：\n{evidence}",
            notes_text,
            f"世界记忆：{world_memory_brief(bundle.get('world_state'))}",
        ]
    )
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def build_scene_fallback(bundle: dict[str, Any]) -> tuple[str, list[dict[str, str]]]:
    gallery = bundle["gallery"]
    artifact = bundle["artifact"]
    primary = get_artifact_persona(gallery, artifact)
    partner = scene_partner_persona(gallery, artifact, primary)
    third = scene_third_persona(gallery, artifact, [primary, partner])
    notes = artifact.get("content_notes") or []
    observation = (artifact.get("observation_cues") or [""])[0]
    observation_sentence = f"观看时还可留意{observation}。" if observation else ""
    scene_text = "\n".join(
        [
            f"{primary['name']}：请看《{artifact['title'].strip('《》')}》。{artifact['description']}",
            f"{partner['name']}：若从{gallery['name']}的脉络看，{notes[0] if notes else gallery['summary']}",
            f"{third['name']}：我先核器物与档案。能对上的留下，对不上的不急着下结论。",
            f"{primary['name']}：{notes[1] if len(notes) > 1 else gallery['summary']}",
            f"{partner['name']}：{observation_sentence}这件文物不只可看其形，也要连同工艺、制度与空间一并理解。",
        ]
    )
    return scene_text, [primary, partner, third]


async def call_scene_llm(
    question: str,
    bundle: dict[str, Any],
    relationship_score: int = 1,
) -> tuple[str, list[dict[str, str]]]:
    if not API_KEY:
        return build_scene_fallback(bundle)
    _messages, personas = build_scene_prompt(question, bundle, relationship_score)
    role_completions = await asyncio.gather(
        *[
            request_completion(
                build_role_agent_prompt(question, bundle, persona, relationship_score),
                temperature=0.25,
            )
            for persona in personas
        ]
    )
    role_notes = [
        completion.choices[0].message.content.strip()
        for completion in role_completions
    ]
    messages = build_scene_director_prompt(question, bundle, personas, role_notes, relationship_score)
    completion = await request_completion(messages, temperature=0.35)
    return completion.choices[0].message.content.strip(), personas


async def call_palace_llm(
    question: str,
    bundle: dict[str, Any],
    mode: str,
    relationship_score: int = 1,
) -> str:
    if not API_KEY:
        return build_palace_fallback(bundle)
    completion = await request_completion(
        build_palace_prompt(question, bundle, mode, relationship_score),
        temperature=0.25,
    )
    return completion.choices[0].message.content.strip()


def build_palace_prompt(
    question: str,
    bundle: dict[str, Any],
    mode: str,
    relationship_score: int = 1,
) -> list[dict[str, str]]:
    gallery = bundle["gallery"]
    artifact = bundle["artifact"]
    persona = bundle.get("requested_persona") or get_artifact_persona(gallery, artifact)
    retrieved_text = "\n\n".join(
        "\n".join(
            [
                f"【资料{i}】{item['title']}",
                f"【类型】{item['type']}",
                f"【来源】{item['source']}",
                f"【内容】{item['evidence']}",
            ]
        )
        for i, item in enumerate(bundle["contexts"], start=1)
    )
    context_text = "\n".join(
        [
            f"【博物馆】{bundle['museum']['title']}",
            f"【展馆】{gallery['name']}，位置：{gallery['zone']}",
            f"【展馆介绍】{gallery['summary']}",
            f"【当前文物】{artifact['title']}，时代：{artifact['period']}",
            f"【文物说明】{artifact['description']}",
            f"【视觉线索】{artifact['image_hint']}",
            f"【来源】{artifact['source']}",
            f"【讲解人物】{persona['name']}，身份：{persona['role']}，表达特点：{persona['voice']}",
            f"【角色档案】{persona_brief(persona)}",
            f"【展品知识档案】{artifact_brief(artifact)}",
            f"【世界记忆】{world_memory_brief(bundle.get('world_state'))}",
            f"【文物触发原因】{persona.get('trigger_reason', '')}",
            f"【建议语气】{persona.get('trigger_tone', '')}",
            f"【专属话题】{'、'.join(persona.get('trigger_topics', []))}",
            f"【观众关系】第{max(1, relationship_score)}次交流，{describe_relationship(relationship_score)}",
        ]
    )
    system = f"""你是故宫虚拟展馆的导览讲解员，当前讲解角度参考“{persona['name']}”（身份：{persona['role']}）。
要求：
1. 回答必须围绕当前展馆与当前文物，不得编造具体馆藏编号、尺寸、年代断语或不存在的出处。
2. 只能扩写“当前上下文”和“检索资料”中已经出现的信息，不得新增未给出的纹样、寓意、用途、图像细节、摆放位置或历史场景。
3. 可以体现讲解人物的身份、关注点和语气，但不得写成亲历回忆；不得使用“我平日”“曾置”“常置”“日日相对”等暗示具体使用事实的表达，除非资料中明确出现。
4. 不要写舞台动作、括号旁白或戏剧台词；可少量使用符合身份的称谓，但不要让角色扮演压过文物事实。
5. 语言要有沉浸感，但保持清楚易懂，适合 30-60 秒语音播放。
6. 若问题超出当前文物，可先简短回应，再引回当前展馆或相关历史语境。
7. 优先使用“检索资料”中的证据；资料不足时说“这里还不能断定”，不要硬编。
    8. 严格遵循“角色档案”：回答要体现该讲解人物特有的身份立场、知识重点、说话风格和角色边界，不能只更换姓名。
    9. 按“展品知识档案”中的讲解顺序组织内容，至少使用一个知识要点或观察线索，并避免其中列出的误区。
    10. 结合“观众关系”调整亲疏程度：初见礼貌克制，多次交流可以更自然熟络，十次以上可像熟客一样多给一点引导。
    11. 结合“世界记忆”承接最近问题、选择和纠正；若存在纠正，以最新纠错为准，不重复已被纠正的说法。
    12. 若用户恶意辱骂，只简短提醒措辞并提供继续交流的机会，不威胁、不羞辱、不扩大冲突。
    13. 不要说“根据资料库”“作为 AI”。"""
    if mode == "intro":
        user = f"请为观众生成当前文物的入馆讲解。\n\n当前上下文：\n{context_text}\n\n检索资料：\n{retrieved_text}"
    else:
        user = f"观众问题：{question}\n\n当前上下文：\n{context_text}\n\n检索资料：\n{retrieved_text}"
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def build_palace_fallback(bundle: dict[str, Any]) -> str:
    gallery = bundle["gallery"]
    artifact = bundle["artifact"]
    persona = bundle.get("requested_persona") or get_artifact_persona(gallery, artifact)
    notes = artifact.get("content_notes") or []
    detail = " ".join(notes[:2])
    return (
        f"{persona['name']}请诸位看《{artifact['title'].strip('《》')}》。{artifact['description']}"
        f"{detail}"
        f"若再放回{gallery['name']}来看，{gallery['summary']}"
    )


@app.post("/api/palace/chat")
async def palace_chat(payload: PalaceChatRequest):
    bundle = retrieve_palace(payload.question, payload.gallery_id, payload.artifact_id)
    bundle["world_state"] = read_world_state(payload.session_id)
    gallery = bundle["gallery"]
    artifact = bundle["artifact"]
    relationship_score = max(1, min(payload.relationship_score, 50))
    requested_persona = persona_for_question(
        gallery,
        artifact,
        payload.question,
        relationship_score,
    )
    bundle["requested_persona"] = requested_persona
    warnings = []
    ai_status = initial_ai_status()
    try:
        speech_text = await call_palace_llm(payload.question, bundle, payload.mode, relationship_score)
    except Exception as exc:
        speech_text = build_palace_fallback(bundle)
        error = classify_ai_error(exc)
        warnings.append(error["message"])
        ai_status = {"status": "fallback", **error}
    fact_result = ground_with_fact_card(
        speech_text,
        fact_card_for(load_palace_fact_cards(), artifact["id"]),
        payload.question,
        resolve_character_id(requested_persona),
    )
    speech_text = fact_result["text"]
    try:
        audio_url = await synthesize_with_timeout(speech_text)
    except Exception:
        audio_url = ""
        warnings.append("语音合成暂时不可用，可先阅读文字讲解。")
    return {
        "status": "success",
        "degraded": bool(warnings),
        "warnings": warnings,
        "user_text": payload.question,
        "gallery_id": gallery["id"],
        "gallery_name": gallery["name"],
        "artifact_id": artifact["id"],
        "artifact_title": artifact["title"],
        "persona": requested_persona,
        "relationship_score": relationship_score,
        "relationship_stage": describe_relationship(relationship_score),
        "speech_text": speech_text,
        "plain_text": artifact["description"],
        "source": artifact["source"],
        "contexts": bundle["contexts"],
        "audio_url": audio_url,
        "ai_status": ai_status,
        "verification": fact_result["status"],
        "evidence_level": fact_result["evidence_level"],
        "source_ids": fact_result["source_ids"],
    }


@app.post("/api/device/chat")
async def device_chat(payload: DeviceChatRequest, request: Request):
    required_token = os.getenv("DEVICE_API_TOKEN", "").strip()
    provided_token = request.headers.get("x-device-token", "").strip()
    if required_token and not hmac.compare_digest(required_token, provided_token):
        raise HTTPException(status_code=401, detail="设备令牌无效。")
    device_id = re.sub(r"[^a-zA-Z0-9_.:-]", "_", payload.device_id.strip() or "web-simulator")[:80]
    question = payload.text.strip() or "请讲解当前文物。"
    bundle = retrieve_palace(question, payload.gallery_id, payload.artifact_id)
    bundle["world_state"] = read_world_state(payload.session_id)
    gallery = bundle["gallery"]
    artifact = bundle["artifact"]
    persona = get_artifact_persona(gallery, artifact)
    relationship_score = get_device_relationship(device_id, artifact["id"], persona["name"])
    persona = persona_for_question(gallery, artifact, question, relationship_score)
    bundle["requested_persona"] = persona
    warnings = []
    ai_status = initial_ai_status()
    try:
        speech_text = await call_palace_llm(question, bundle, payload.mode, relationship_score)
    except Exception as exc:
        speech_text = build_palace_fallback(bundle)
        error = classify_ai_error(exc)
        warnings.append(error["message"])
        ai_status = {"status": "fallback", **error}
    fact_result = ground_with_fact_card(
        speech_text,
        fact_card_for(load_palace_fact_cards(), artifact["id"]),
        question,
        resolve_character_id(persona),
    )
    speech_text = fact_result["text"]
    if payload.with_audio:
        try:
            audio_url = await synthesize_with_timeout(speech_text)
        except Exception:
            audio_url = ""
            warnings.append("语音合成暂时不可用，可先阅读文字讲解。")
    else:
        audio_url = ""
    next_score = advance_device_relationship(device_id, artifact["id"], persona["name"])
    base_url = str(request.base_url).rstrip("/")
    audio_absolute_url = f"{base_url}{audio_url}" if audio_url else ""
    stackchan_line = build_stackchan_line(speech_text, artifact, persona)
    return {
        "status": "success",
        "degraded": bool(warnings),
        "warnings": warnings,
        "device_id": device_id,
        "input_text": question,
        "gallery_id": gallery["id"],
        "gallery_name": gallery["name"],
        "artifact_id": artifact["id"],
        "artifact_title": artifact["title"],
        "persona": persona,
        "relationship_score": next_score,
        "relationship_stage": describe_relationship(next_score),
        "reply_text": speech_text,
        "speech_text": speech_text,
        "stackchan_line": stackchan_line,
        "mcp_preview": stackchan_payload(stackchan_line, artifact, persona),
        "contexts": bundle["contexts"],
        "audio_url": audio_url,
        "audio_absolute_url": audio_absolute_url,
        "with_audio": payload.with_audio,
        "ai_status": ai_status,
        "verification": fact_result["status"],
        "evidence_level": fact_result["evidence_level"],
        "source_ids": fact_result["source_ids"],
        "device_contract": {
            "request": {
                "device_id": device_id,
                "gallery_id": gallery["id"],
                "artifact_id": artifact["id"],
                "text": "请讲解这件文物。",
                "with_audio": payload.with_audio,
            },
            "playback": "硬件端可直接播放 audio_absolute_url；网页端可使用 audio_url。",
            "playback_ack_endpoint": "/api/stackchan/playback-ack",
            "playback_ack_required": True,
            "stackchan_line": "如果只让 Stack-chan 说出台词，可读取 stackchan_line；需要 MCP 时再把 mcp_preview 转成真实工具调用。",
        },
    }


@app.post("/api/palace/scene-chat")
async def palace_scene_chat(payload: PalaceSceneRequest):
    bundle = retrieve_palace(payload.question, payload.gallery_id, payload.artifact_id)
    bundle["world_state"] = read_world_state(payload.session_id)
    gallery = bundle["gallery"]
    artifact = bundle["artifact"]
    warnings = []
    ai_status = initial_ai_status()
    relationship_score = max(1, min(payload.relationship_score, 50))
    try:
        scene_text, personas = await call_scene_llm(payload.question, bundle, relationship_score)
    except Exception as exc:
        scene_text, personas = build_scene_fallback(bundle)
        error = classify_ai_error(exc)
        warnings.append(error["message"])
        ai_status = {"status": "fallback", **error}
    fact_result = ground_with_fact_card(
        scene_text,
        fact_card_for(load_palace_fact_cards(), artifact["id"]),
        payload.question,
        None,
    )
    scene_text = fact_result["text"]
    try:
        audio_url = await synthesize_with_timeout(strip_dialogue_speakers(scene_text, personas))
    except Exception:
        audio_url = ""
        warnings.append("语音合成暂时不可用，可先阅读文字讲解。")
    return {
        "status": "success",
        "degraded": bool(warnings),
        "warnings": warnings,
        "user_text": payload.question,
        "gallery_id": gallery["id"],
        "gallery_name": gallery["name"],
        "artifact_id": artifact["id"],
        "artifact_title": artifact["title"],
        "personas": personas,
        "relationship_score": relationship_score,
        "relationship_stage": describe_relationship(relationship_score),
        "scene_text": scene_text,
        "speech_text": scene_text,
        "contexts": bundle["contexts"],
        "audio_url": audio_url,
        "ai_status": ai_status,
        "verification": fact_result["status"],
        "evidence_level": fact_result["evidence_level"],
        "source_ids": fact_result["source_ids"],
    }


if __name__ == "__main__":
    import uvicorn

    port = int(os.getenv("PORT", "8000"))
    uvicorn.run(app, host="0.0.0.0", port=port)
