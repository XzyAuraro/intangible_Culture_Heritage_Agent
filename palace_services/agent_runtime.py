from typing import Any


def actor_runtime_defaults() -> dict[str, Any]:
    return {
        "intent": "idle",
        "available": True,
        "last_spoke_at": None,
        "last_action_at": None,
        "cooldown_until": 0,
    }


def build_turn_candidates(
    *,
    question: str,
    speaker_id: str,
    delegation: dict[str, Any] | None,
    local_actor_id: str,
    gallery_id: str,
    artifact_id: str | None,
    memory_ids: list[str] | None = None,
    fact_ids: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Create bounded character proposals before the director picks the next action."""
    simplified = any(
        phrase in question
        for phrase in ("没听懂", "听不懂", "简单点", "通俗一点", "换个说法")
    )
    personal = any(
        phrase in question
        for phrase in ("喜欢", "审美", "趣味", "怎么看", "你觉得", "感受")
    )
    candidates: list[dict[str, Any]] = []

    def add(
        actor_id: str,
        action: str,
        target_id: str,
        intent: str,
        priority: float,
        reason: str,
        *,
        selected: bool = False,
    ) -> None:
        candidates.append(
            {
                "agent_id": actor_id,
                "action": action,
                "target_id": target_id,
                "intent": intent,
                "priority": round(max(0.0, min(1.0, priority)), 3),
                "reason": reason,
                "selected": selected,
                "gallery_id": gallery_id,
                "artifact_id": artifact_id,
                "fact_ids": list(fact_ids or []),
                "memory_ids": list(memory_ids or []),
            }
        )

    if delegation:
        delegator = str(delegation.get("speaker_id") or "qianlong")
        add(
            delegator,
            "delegate",
            speaker_id,
            "delegate_specialist",
            0.98,
            "the host assigned a technical question to the specialist",
            selected=True,
        )
        add(
            speaker_id,
            "answer",
            "visitor",
            "explain_artifact",
            0.96,
            "the specialist accepted the delegated question",
            selected=True,
        )
    else:
        add(
            speaker_id,
            "clarify" if speaker_id == "stackchan" and simplified else "answer",
            "visitor",
            "clarify_understanding" if speaker_id == "stackchan" and simplified else "explain_artifact",
            0.95,
            "the role router assigned this actor to the visitor's question",
            selected=True,
        )

    if speaker_id != "stackchan":
        add(
            "stackchan",
            "clarify" if simplified else "silence",
            "visitor",
            "translate_or_wait",
            0.82 if simplified else 0.2,
            (
                "the visitor reported an understanding gap"
                if simplified
                else "no translation or clarification task is active"
            ),
            selected=False,
        )
    if speaker_id != "qianlong":
        add(
            "qianlong",
            "interject" if personal else "silence",
            speaker_id,
            "offer_perspective" if personal else "wait",
            0.72 if personal else 0.18,
            (
                "the question invites a host perspective"
                if personal
                else "the specialist can answer without host interruption"
            ),
            selected=False,
        )
    if local_actor_id not in {speaker_id, "qianlong", "stackchan"}:
        add(
            local_actor_id,
            "silence",
            speaker_id,
            "wait",
            0.16,
            "the local specialist is not the primary speaker for this turn",
        )
    return sorted(candidates, key=lambda item: item["priority"], reverse=True)
