import json
import re
from pathlib import Path
from typing import Any


def load_fact_cards(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"version": 0, "artifacts": {}}


def fact_card_for(registry: dict[str, Any], artifact_id: str | None) -> dict[str, Any] | None:
    if not artifact_id:
        return None
    card = (registry.get("artifacts") or {}).get(artifact_id)
    return card if isinstance(card, dict) else None


def ground_with_fact_card(
    text: str,
    card: dict[str, Any] | None,
    question: str,
    speaker_id: str | None = None,
) -> dict[str, Any]:
    if not card:
        return {
            "text": text,
            "changed": False,
            "status": "unscoped",
            "violations": [],
            "evidence_level": None,
            "source_ids": [],
        }
    verified_text = "".join(str(item.get("text", "")) for item in card.get("claims") or [])
    claims = [item for item in card.get("claims") or [] if isinstance(item, dict)]
    evidence_level = str(card.get("evidence_level") or "gallery-level")
    source_ids = list(dict.fromkeys(
        source_id
        for claim in claims
        for source_id in claim.get("source_ids") or []
    ))
    scoped_status = (
        "source_scoped"
        if evidence_level != "item-level"
        or any(claim.get("status") != "verified" for claim in claims)
        else "verified"
    )
    violations: list[str] = []
    for pattern in card.get("unsupported_patterns") or []:
        try:
            matches = re.findall(pattern, text)
        except re.error:
            continue
        if not matches:
            continue
        if all(str(match) in question or str(match) in verified_text for match in matches):
            continue
        violations.append(pattern)
    if not violations:
        return {
            "text": text,
            "changed": False,
            "status": scoped_status,
            "violations": [],
            "evidence_level": evidence_level,
            "source_ids": source_ids,
        }
    replacement = str(card.get("safe_fallback") or "").strip()
    if not replacement:
        replacement = str((card.get("claims") or [{}])[0].get("text") or text)
    return {
        "text": replacement,
        "changed": True,
        "status": "corrected",
        "violations": violations,
        "speaker_id": speaker_id,
        "evidence_level": evidence_level,
        "source_ids": source_ids,
    }
