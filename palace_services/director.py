import os
import time
from typing import Any


ALLOWED_ACTIONS = {
    "answer",
    "delegate",
    "clarify",
    "interject",
    "invite_observe",
    "invite_compare",
    "silence",
}

GLOBAL_SPEAKERS = {"qianlong", "stackchan", "visitor", "evidence_reviewer"}


def character_allowed_in_scene(
    character_id: str,
    characters: dict[str, Any],
    gallery_id: str | None,
) -> bool:
    if not gallery_id or character_id in GLOBAL_SPEAKERS:
        return True
    character = characters.get(character_id) or {}
    primary_scenes = character.get("primary_scenes") or []
    return not primary_scenes or "*" in primary_scenes or gallery_id in primary_scenes


def character_presence_allowed(
    character_id: str,
    state: dict[str, Any] | None,
    gallery_id: str | None,
) -> bool:
    if not gallery_id or not state:
        return True
    actor = (state.get("actors") or {}).get(character_id) or {}
    if actor.get("available") is False:
        return False
    presence = actor.get("presence")
    if presence == "memory_only":
        return False
    location_id = actor.get("location_id")
    return not (
        presence == "on_site"
        and location_id
        and location_id not in {gallery_id, "map"}
    )


def _decision(
    approved: bool,
    reason: str,
    *,
    candidate_source: str,
    confidence: float,
    fact_ids: list[str] | None,
    memory_ids: list[str] | None,
    proposed_reason: str,
) -> dict[str, Any]:
    return {
        "approved": approved,
        "reason": reason,
        "candidate_source": candidate_source,
        "confidence": max(0.0, min(1.0, float(confidence))),
        "fact_ids": [str(item)[:120] for item in fact_ids or []][:24],
        "memory_ids": [str(item)[:120] for item in memory_ids or []][:24],
        "proposed_reason": str(proposed_reason or "")[:240],
    }


def validate_scene_action(
    *,
    action: str,
    speaker_id: str,
    target_id: str | None,
    characters: dict[str, Any],
    state: dict[str, Any] | None,
    artifact_id: str | None,
    gallery_id: str | None = None,
    candidate_source: str = "unspecified",
    confidence: float = 1.0,
    fact_ids: list[str] | None = None,
    memory_ids: list[str] | None = None,
    proposed_reason: str = "",
    now_ms: int | None = None,
    direct_request: bool = False,
    camera_guest: bool = False,
    invited_delegator: str | None = None,
) -> dict[str, Any]:
    decision_fields = {
        "candidate_source": candidate_source,
        "confidence": confidence,
        "fact_ids": fact_ids,
        "memory_ids": memory_ids,
        "proposed_reason": proposed_reason,
    }
    if action not in ALLOWED_ACTIONS:
        return _decision(False, "outside_allowed_actions", **decision_fields)
    speaker = characters.get(speaker_id) or {}
    if not speaker.get("can_speak"):
        return _decision(False, "speaker_cannot_speak", **decision_fields)
    invited = speaker_id == invited_delegator and action == "delegate"
    if not (invited or (camera_guest and direct_request)) and not character_allowed_in_scene(speaker_id, characters, gallery_id):
        return _decision(False, "speaker_outside_scene", **decision_fields)
    if not character_presence_allowed(speaker_id, state, gallery_id):
        return _decision(False, "speaker_not_present", **decision_fields)
    if target_id and target_id != "visitor":
        target = characters.get(target_id) or {}
        if not target.get("can_speak"):
            return _decision(False, "target_cannot_speak", **decision_fields)
        if not character_allowed_in_scene(target_id, characters, gallery_id):
            return _decision(False, "target_outside_scene", **decision_fields)
        if not character_presence_allowed(target_id, state, gallery_id):
            return _decision(False, "target_not_present", **decision_fields)
    preferences = (state or {}).get("user_preferences") or {}
    if (
        preferences.get("speaking_scope") == "solo"
        and preferences.get("preferred_gallery") in {None, gallery_id}
        and preferences.get("preferred_speaker")
        and speaker_id != preferences["preferred_speaker"]
        and action in {"interject", "clarify"}
        and not direct_request
    ):
        return _decision(False, "visitor_requested_solo_speaker", **decision_fields)
    if action in {"invite_observe", "invite_compare"} and not artifact_id:
        return _decision(False, "no_artifact_selected", **decision_fields)
    if action == "interject":
        current = int(now_ms if now_ms is not None else time.time() * 1000)
        actor = (state or {}).get("actors", {}).get(speaker_id, {})
        if current < int(actor.get("cooldown_until") or 0):
            return _decision(False, "speaker_cooldown", **decision_fields)
        cooldown_ms = max(0, int(float(os.getenv("SPEAKER_INTERJECTION_COOLDOWN_SECONDS", "12")) * 1000))
        for record in reversed((state or {}).get("director_actions") or []):
            if (
                record.get("action") == "interject"
                and record.get("speaker_id") == speaker_id
                and record.get("approved")
            ):
                if current - int(record.get("at") or 0) < cooldown_ms:
                    return _decision(False, "speaker_cooldown", **decision_fields)
                break
    return _decision(True, "scene_constraints_passed", **decision_fields)


def scene_actions(
    *,
    local_actor_id: str,
    has_artifact: bool,
    artifact_id: str | None = None,
    gallery_id: str | None = None,
    state: dict[str, Any] | None,
) -> list[dict[str, str]]:
    preferences = (state or {}).get("user_preferences") or {}
    preferred = (
        preferences.get("preferred_speaker")
        if preferences.get("preferred_gallery") == gallery_id
        else None
    )
    actions = [
        {"action": "clarify", "target": "stackchan", "label": "没听懂，换简单点"},
        {
            "action": "answer",
            "target": preferred or local_actor_id,
            "label": "只听本馆讲解者",
        },
    ]
    if has_artifact:
        actions.extend(
            [
                {"action": "invite_observe", "target": local_actor_id, "label": "观察一处细节"},
                {"action": "invite_compare", "target": "qianlong", "label": "换个视角比较"},
            ]
        )
    unresolved = [
        item
        for item in (state or {}).get("unresolved_threads") or []
        if item.get("status") == "open"
        and item.get("gallery_id") == gallery_id
        and item.get("artifact_id") == artifact_id
    ]
    if unresolved:
        actions.append(
            {"action": "clarify", "target": "stackchan", "label": "继续上次没解决的问题"}
        )
    return actions
