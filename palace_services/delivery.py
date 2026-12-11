"""Server-issued dialogue lines and idempotent browser delivery receipts."""

import time
import uuid
from typing import Any

from palace_services.memory import apply_memory_events, build_answer_memory, resolve_unresolved_threads


def queue_delivery(
    state: dict[str, Any],
    turns: list[dict[str, Any]],
    *,
    turn_id: str,
    gallery_id: str,
    artifact_id: str | None,
    question: str,
    verification: str,
    evidence_level: str | None,
    source_ids: list[str],
    resolve_ids: list[str],
    known_by: list[str],
    channel: str = "web",
) -> None:
    records = state.setdefault("delivery_lines", [])
    group_ids = [uuid.uuid4().hex for _ in turns]
    for index, turn in enumerate(turns):
        line_id = group_ids[index]
        turn["delivery_id"] = line_id
        records.append({
            "id": line_id, "turn_id": turn_id, "gallery_id": gallery_id,
            "artifact_id": artifact_id, "speaker_id": turn["speaker_id"],
            "text": turn["text"], "question": question, "status": "generated",
            "channel": channel,
            "known_by": list(dict.fromkeys([turn["speaker_id"], *known_by])),
            "verification": verification, "evidence_level": evidence_level,
            "source_ids": source_ids, "memory_ids": [],
            "resolve_ids": resolve_ids if index == len(turns) - 1 else [],
            "completion_group": group_ids,
            "at": int(time.time() * 1000),
        })
    state["delivery_lines"] = records[-80:]


def acknowledge_delivery(state: dict[str, Any], line_id: str, status: str, *, channel: str = "web") -> int:
    record = next((item for item in state.get("delivery_lines", []) if item["id"] == line_id), None)
    if not record:
        raise KeyError(line_id)
    if record.get("channel", "web") != channel:
        raise ValueError("wrong_delivery_channel")
    if record["turn_id"] != state.get("current_turn_id"):
        raise ValueError("stale_turn")
    if record["gallery_id"] != state.get("gallery_id") or record["artifact_id"] != state.get("artifact_id"):
        raise ValueError("stale_context")
    previous = record["status"]
    if previous == status or previous == "completed":
        return 0
    received = "started" if channel == "stackchan" else "displayed"
    if status == "completed" and previous != received:
        raise ValueError("line_not_started" if channel == "stackchan" else "line_not_displayed")
    if previous in {"failed", "interrupted"} and status != received:
        return 0
    if status == "submitted" and previous != "generated":
        return 0
    if status == received and not record["memory_ids"]:
        events = build_answer_memory(
            visitor_text=record["question"], speaker_id=record["speaker_id"],
            artifact_id=record["artifact_id"], gallery_id=record["gallery_id"],
            answer_text=record["text"], delivery_status=status,
            known_by=record["known_by"], verification=record["verification"],
            evidence_level=record["evidence_level"], source_ids=record["source_ids"],
        )
        apply_memory_events(state, [{**item, "question_text": record["question"]}
                                    for item in events if item["type"] == "answer_given"])
        record["memory_ids"] = [item["id"] for item in events if item["type"] == "answer_given"]
    record["status"] = status
    record["acknowledged_at"] = int(time.time() * 1000)
    for events in [state.get("memory_events", []), *(state.get("character_memory") or {}).values()]:
        for event in events:
            if event.get("id") in record["memory_ids"]:
                event["status"] = status
    if status == received:
        actor = state.setdefault("actors", {}).setdefault(record["speaker_id"], {})
        actor["last_spoke_at"] = record["acknowledged_at"]
    if status == "completed":
        completed_ids = {item["id"] for item in state["delivery_lines"] if item["status"] == "completed"}
        resolved = 0
        for item in state["delivery_lines"]:
            if item["turn_id"] == record["turn_id"] and set(item["completion_group"]).issubset(completed_ids):
                resolved += len(resolve_unresolved_threads(state, item["resolve_ids"], resolver_id=item["speaker_id"]))
        return resolved
    return 0
