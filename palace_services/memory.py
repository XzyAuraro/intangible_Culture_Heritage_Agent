import time
import uuid
from typing import Any


def _event(
    event_type: str,
    text: str,
    *,
    actor_id: str,
    known_by: list[str],
    artifact_id: str | None,
    gallery_id: str | None = None,
    topic: str = "",
    status: str = "recorded",
    importance: int = 2,
    visibility: str = "direct_participants",
    evidence_level: str | None = None,
    source_ids: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "id": uuid.uuid4().hex,
        "at": int(time.time() * 1000),
        "type": event_type,
        "actor_id": actor_id,
        "known_by": list(dict.fromkeys(item for item in known_by if item)),
        "text": str(text)[:600],
        "artifact_id": artifact_id,
        "gallery_id": gallery_id,
        "topic": str(topic)[:160],
        "status": status,
        "importance": max(0, min(5, int(importance))),
        "visibility": str(visibility)[:80],
        "evidence_level": evidence_level,
        "source_ids": list(dict.fromkeys(str(item)[:80] for item in source_ids or [])),
    }


def detect_user_signals(
    text: str,
    *,
    speaker_id: str,
    local_actor_id: str,
    artifact_id: str | None,
    gallery_id: str | None = None,
    target_is_solo: bool = False,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    events: list[dict[str, Any]] = []
    preferences: dict[str, Any] = {}
    simplified = any(
        phrase in text
        for phrase in ("没听懂", "听不懂", "简单点", "通俗一点", "换个说法")
    )
    if simplified:
        events.append(
            _event(
                "understanding_need",
                text,
                actor_id="visitor",
                known_by=[speaker_id, "stackchan", local_actor_id],
                artifact_id=artifact_id,
                gallery_id=gallery_id,
                topic="解释深度",
                status="open",
                importance=5,
            )
        )
        events.append(
            _event(
                "observer_note",
                "游客需要更通俗的解释",
                actor_id="stackchan",
                known_by=["stackchan"],
                artifact_id=artifact_id,
                gallery_id=gallery_id,
                topic="游客理解状态",
                status="recorded",
                importance=3,
                visibility="reported",
            )
        )
        preferences["explanation_depth"] = "simple"
    solo = target_is_solo or any(
        phrase in text for phrase in ("只听", "只让", "不要乾隆插话", "不要别人插话")
    )
    if solo:
        events.append(
            _event(
                "speaker_preference",
                text,
                actor_id="visitor",
                known_by=[speaker_id, "qianlong", "stackchan", local_actor_id],
                artifact_id=artifact_id,
                gallery_id=gallery_id,
                topic="主讲人选择",
                status="active",
                importance=4,
            )
        )
        preferences["speaking_scope"] = "solo"
        preferences["preferred_speaker"] = speaker_id
    corrected = any(phrase in text for phrase in ("不对", "你错了", "不是这样", "更正"))
    if corrected:
        events.append(
            _event(
                "visitor_correction",
                text,
                actor_id="visitor",
                known_by=[speaker_id, "stackchan", "qianlong", local_actor_id],
                artifact_id=artifact_id,
                gallery_id=gallery_id,
                topic="事实纠正",
                status="active",
                importance=5,
            )
        )
    return events, preferences


def build_answer_memory(
    *,
    visitor_text: str,
    speaker_id: str,
    artifact_id: str | None,
    answer_text: str,
    delegation: dict[str, Any] | None = None,
    interjection: dict[str, Any] | None = None,
    gallery_id: str | None = None,
    verification: str | None = None,
    evidence_level: str | None = None,
    source_ids: list[str] | None = None,
    delivery_status: str = "completed",
    known_by: list[str] | None = None,
) -> list[dict[str, Any]]:
    known_by = list(known_by or [speaker_id, "stackchan"])
    if delegation:
        known_by.append("qianlong")
    if interjection:
        known_by.append(str(interjection.get("speaker_id") or ""))
    return [
        _event(
            "visitor_question",
            visitor_text,
            actor_id="visitor",
            known_by=known_by,
            artifact_id=artifact_id,
            gallery_id=gallery_id,
            topic="本轮提问",
            importance=3,
        ),
        _event(
            "answer_given",
            answer_text,
            actor_id=speaker_id,
            known_by=known_by,
            artifact_id=artifact_id,
            gallery_id=gallery_id,
            topic="网页回答交付记录",
            status=delivery_status,
            importance=2,
            evidence_level=evidence_level,
            source_ids=source_ids,
        ),
    ]


def apply_memory_events(state: dict[str, Any], events: list[dict[str, Any]]) -> None:
    stored = state.setdefault("memory_events", [])
    character_memory = state.setdefault("character_memory", {})
    unresolved = state.setdefault("unresolved_threads", [])
    stored_ids = {
        str(item.get("id"))
        for item in stored
        if isinstance(item, dict) and item.get("id")
    }
    for event in events:
        if not isinstance(event, dict) or not event.get("type"):
            continue
        try:
            event_at = int(event.get("at") or time.time() * 1000)
        except (TypeError, ValueError):
            event_at = int(time.time() * 1000)
        try:
            importance = max(0, min(5, int(event.get("importance") or 2)))
        except (TypeError, ValueError):
            importance = 2
        record_id = str(event.get("id") or uuid.uuid4().hex)[:80]
        if record_id in stored_ids:
            continue
        stored_ids.add(record_id)
        record = {
            "id": record_id,
            "at": event_at,
            "type": str(event.get("type"))[:80],
            "actor_id": str(event.get("actor_id") or "visitor")[:80],
            "known_by": [str(item)[:80] for item in event.get("known_by") or []][:12],
            "text": str(event.get("text") or "")[:600],
            "artifact_id": event.get("artifact_id"),
            "gallery_id": event.get("gallery_id"),
            "topic": str(event.get("topic") or "")[:160],
            "status": str(event.get("status") or "recorded")[:40],
            "importance": importance,
            "visibility": str(event.get("visibility") or "direct_participants")[:80],
            "evidence_level": event.get("evidence_level"),
            "source_ids": [
                str(item)[:80]
                for item in event.get("source_ids") or []
            ][:12],
            "question_text": str(event.get("question_text") or "")[:600],
        }
        stored.append(record)
        for character_id in record["known_by"]:
            entries = character_memory.setdefault(character_id, [])
            entries.append(record)
            character_memory[character_id] = entries[-40:]
        if record["status"] == "open":
            unresolved.append(record)
            state["unresolved_threads"] = unresolved[-30:]
    state["memory_events"] = stored[-200:]


def open_understanding_threads(
    state: dict[str, Any] | None,
    *,
    artifact_id: str | None,
    resolver_id: str,
    gallery_id: str | None = None,
) -> list[str]:
    """Return unresolved interpretation needs that a delivered clarification can close."""
    if not state or not resolver_id:
        return []
    return [
        str(item.get("id"))
        for item in state.get("unresolved_threads") or []
        if item.get("id")
        and item.get("type") == "understanding_need"
        and item.get("status") == "open"
        and item.get("artifact_id") == artifact_id
        and item.get("gallery_id") == gallery_id
        and resolver_id in (item.get("known_by") or [])
    ]


def resolve_unresolved_threads(
    state: dict[str, Any],
    thread_ids: list[str],
    *,
    resolver_id: str,
) -> list[dict[str, Any]]:
    """Mark delivered follow-up explanations as resolved without deleting their audit trail."""
    wanted = set(thread_ids)
    if not wanted:
        return []
    now = int(time.time() * 1000)
    resolved: list[dict[str, Any]] = []
    for item in state.get("unresolved_threads") or []:
        if item.get("id") in wanted and item.get("status") == "open":
            item["status"] = "resolved"
            item["resolved_at"] = now
            item["resolved_by"] = resolver_id
            resolved.append(item)
    for event in state.get("memory_events") or []:
        if event.get("id") in wanted and event.get("status") == "open":
            event["status"] = "resolved"
            event["resolved_at"] = now
            event["resolved_by"] = resolver_id
    for entries in (state.get("character_memory") or {}).values():
        for event in entries:
            if event.get("id") in wanted:
                event.update(status="resolved", resolved_at=now, resolved_by=resolver_id)
    return resolved


def character_memory_brief(
    state: dict[str, Any] | None,
    character_id: str,
    *,
    limit: int = 6,
    gallery_id: str | None = None,
    artifact_id: str | None = None,
    question: str = "",
) -> str:
    if not state:
        return "没有可引用的人物记忆。"
    entries = retrieve_character_memory(
        state,
        character_id,
        gallery_id=gallery_id,
        artifact_id=artifact_id,
        question=question,
        limit=limit,
    )
    if not entries:
        return "没有与你本人相关、且你有权引用的对话记忆。"
    labels = {
        "visitor_question": "游客曾问",
        "answer_given": "你曾展示的回答",
        "understanding_need": "游客曾表示不易理解",
        "speaker_preference": "游客曾指定主讲",
        "visitor_correction": "游客曾纠正",
        "observer_note": "你被转述得知",
    }
    return "；".join(
        (
            f"{('你获知的回答' if item.get('type') == 'answer_given' and item.get('actor_id') != character_id else labels.get(item.get('type'), '事件'))}：{item.get('text')}"
            + ("（播放完成，不代表已理解）" if item.get("type") == "answer_given" and item.get("status") == "completed" else "")
            + ("（已展示或开始播放，可能打断，不能声称游客听完）" if item.get("type") == "answer_given" and item.get("status") != "completed" else "")
            + ("（已解决）" if item.get("status") == "resolved" else "")
        )
        for item in entries
        if item.get("text")
    )


def retrieve_character_memory(
    state: dict[str, Any] | None,
    character_id: str,
    *,
    gallery_id: str | None = None,
    artifact_id: str | None = None,
    question: str = "",
    limit: int = 6,
) -> list[dict[str, Any]]:
    """Retrieve scoped events by relevance instead of taking only the latest rows."""
    if not state:
        return []
    now = int(time.time() * 1000)
    compact_question = "".join(
        char for char in str(question) if char not in "，。！？；：,.!?;: \n\t"
    )
    question_terms = {
        compact_question[index:index + 2]
        for index in range(max(0, len(compact_question) - 1))
        if compact_question[index:index + 2]
    }
    candidates = (state.get("character_memory") or {}).get(character_id, [])
    scored: list[tuple[float, dict[str, Any]]] = []
    for item in candidates[-120:]:
        if character_id not in (item.get("known_by") or []):
            continue
        if gallery_id and item.get("gallery_id") and item.get("gallery_id") != gallery_id:
            continue
        score = float(item.get("importance") or 2)
        if artifact_id and item.get("artifact_id") == artifact_id:
            score += 5.0
        if gallery_id and item.get("gallery_id") == gallery_id:
            score += 2.5
        if item.get("type") == "visitor_correction":
            score += 2.0
        if item.get("status") == "open":
            score += 1.5
        if item.get("status") == "resolved":
            score -= 0.5
        age_seconds = max(0.0, (now - int(item.get("at") or now)) / 1000)
        score += max(0.0, 1.5 - age_seconds / 86400)
        if question_terms:
            haystack = f"{item.get('topic', '')}{item.get('text', '')}"
            score += min(2.0, sum(0.2 for term in question_terms if term in haystack))
        scored.append((score, item))
    scored.sort(
        key=lambda pair: (
            pair[0],
            int(pair[1].get("at") or 0),
        ),
        reverse=True,
    )
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for _, item in scored:
        item_id = str(item.get("id") or "")
        if item_id and item_id in seen:
            continue
        seen.add(item_id)
        result.append(item)
        if len(result) >= limit:
            break
    return result


def retrieve_visit_memory(
    state: dict[str, Any] | None,
    question: str,
    *,
    current_gallery_id: str | None = None,
    gallery_names: dict[str, str] | None = None,
    accessor_id: str | None = None,
    limit: int = 8,
) -> list[dict[str, Any]]:
    """Retrieve actual visitor events across halls for one isolated session."""
    if not state:
        return []
    gallery_names = gallery_names or {}
    compact_question = "".join(
        char for char in str(question) if char not in "，。！？；：,.!?;: \n\t"
    )
    question_terms = {
        compact_question[index:index + 2]
        for index in range(max(0, len(compact_question) - 1))
        if compact_question[index:index + 2]
    }
    named_galleries: set[str] = set()
    for gallery_id, name_spec in gallery_names.items():
        names = [name for name in str(name_spec or "").replace("/", " ").split() if name]
        if any(name in str(question) for name in names):
            named_galleries.add(gallery_id)
    now = int(time.time() * 1000)
    allowed_types = {
        "visitor_question",
        "answer_given",
        "visitor_correction",
        "speaker_preference",
        "understanding_need",
    }
    scored: list[tuple[float, dict[str, Any]]] = []
    for item in (state.get("memory_events") or [])[-200:]:
        if not isinstance(item, dict) or item.get("type") not in allowed_types:
            continue
        if (
            accessor_id
            and item.get("actor_id") != "visitor"
            and accessor_id not in (item.get("known_by") or [])
        ):
            continue
        if (
            named_galleries
            and item.get("gallery_id") not in named_galleries
            and item.get("gallery_id") != current_gallery_id
        ):
            continue
        haystack = f"{item.get('topic', '')}{item.get('text', '')}"
        score = float(item.get("importance") or 2) * 0.35
        if item.get("type") in {"visitor_question", "answer_given"}:
            score += 2.0
        if current_gallery_id and item.get("gallery_id") == current_gallery_id:
            score += 1.4
        if named_galleries and item.get("gallery_id") in named_galleries:
            score += 7.0
        if question_terms:
            score += min(4.0, sum(0.35 for term in question_terms if term in haystack))
        age_seconds = max(0.0, (now - int(item.get("at") or now)) / 1000)
        score += max(0.0, 1.2 - age_seconds / 86400)
        scored.append((score, item))
    scored.sort(
        key=lambda pair: (pair[0], int(pair[1].get("at") or 0)),
        reverse=True,
    )
    return [item for _, item in scored[:limit]]


def visit_memory_brief(
    state: dict[str, Any] | None,
    question: str,
    *,
    current_gallery_id: str | None = None,
    gallery_names: dict[str, str] | None = None,
    accessor_id: str | None = None,
    limit: int = 8,
) -> str:
    entries = retrieve_visit_memory(
        state,
        question,
        current_gallery_id=current_gallery_id,
        gallery_names=gallery_names,
        accessor_id=accessor_id,
        limit=limit,
    )
    if not entries:
        return "没有找到此前真实发生、且与本轮问题相关的跨馆参观记录。"
    gallery_names = gallery_names or {}
    labels = {
        "visitor_question": "今客曾问",
        "answer_given": "当时实际回答",
        "visitor_correction": "今客曾纠正",
        "speaker_preference": "今客曾指定",
        "understanding_need": "今客曾表示未听懂",
    }
    lines: list[str] = []
    for item in entries:
        gallery_spec = str(gallery_names.get(str(item.get("gallery_id") or ""), "未知场馆"))
        gallery = gallery_spec.replace("/", " ").split()[0] if gallery_spec else "未知场馆"
        lines.append(
            f"[{gallery}] {labels.get(item.get('type'), '记录')}：{item.get('text', '')}"
        )
    return "；".join(lines)


def unresolved_threads_for(
    state: dict[str, Any] | None,
    character_id: str,
    artifact_id: str | None,
    gallery_id: str | None = None,
) -> list[dict[str, Any]]:
    if not state:
        return []
    return [
        item
        for item in state.get("unresolved_threads") or []
        if character_id in (item.get("known_by") or [])
        and item.get("gallery_id") == gallery_id
        and item.get("artifact_id") == artifact_id
        and item.get("status") == "open"
    ][-4:]
