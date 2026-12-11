"""Visitor-authored pages; generated character replies are never saved as visitor words."""

import time
import uuid
from typing import Any


def draft_letter(state: dict[str, Any], text: str, prompt_id: str, turn_id: str) -> dict[str, Any]:
    draft = {"id": uuid.uuid4().hex, "text": text, "prompt_id": prompt_id, "turn_id": turn_id,
             "chapter_id": "ceramics-chapter", "artifact_id": "qing_imperial_porcelain",
             "at": int(time.time() * 1000), "author": "visitor", "status": "draft"}
    state.setdefault("human_book", {"entries": []})["draft"] = draft
    state.setdefault("story_progress", {})["ceramics-chapter"] = "reply_received"
    return draft


def decide_letter(state: dict[str, Any], draft_id: str, confirm: bool) -> dict[str, Any]:
    book = state.setdefault("human_book", {"entries": []})
    existing = next((entry for entry in book.get("entries", []) if entry["id"] == draft_id), None)
    if existing and confirm:
        return existing
    draft = book.get("draft")
    if not draft or draft["id"] != draft_id:
        raise ValueError("letter_draft_changed")
    result = {**draft, "status": "confirmed" if confirm else "discarded"}
    if confirm:
        result["confirmed_at"] = int(time.time() * 1000)
        book["entries"] = [*book.get("entries", []), result][-20:]
    book.pop("draft", None)
    state.setdefault("story_progress", {})["ceramics-chapter"] = "ending"
    return result
