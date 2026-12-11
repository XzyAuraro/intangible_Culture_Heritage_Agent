"""Context resolution for the text-only Xiaozhi MCP adapter."""

import re
from typing import Any

from palace_services.visit_context import query_intent


def spoken_dialogue(turns: list[dict[str, Any]]) -> str:
    groups = []
    previous = None
    for turn in turns:
        text = str(turn.get("text", "")).strip()
        if not text:
            continue
        if groups and turn.get("speaker_id") == previous:
            groups[-1] += text
        else:
            groups.append(text)
        previous = turn.get("speaker_id")
    return "\n".join(groups)


def named_role(question: str, aliases: dict[str, str]) -> str | None:
    prefix = r"^(?:(?:请问|请让|请|让|找|叫|换成|换|切换到|我想听|我想问|我要听|我要问|现在请|现在由)\s*)?"
    for alias in sorted(aliases, key=len, reverse=True):
        if alias and re.search(prefix + re.escape(alias) + r"(?:[，,:：、。.!！?？\s]|你|来|说|讲|回|答|看|在|能|可|$)", question.strip(), re.IGNORECASE):
            return aliases[alias]
    return None


def resolve_context(
    question: str, galleries: list[dict[str, Any]], web_state: dict[str, Any],
    gallery_id: str | None = None, artifact_id: str | None = None,
) -> tuple[str, str | None, str]:
    if query_intent(question) in {"recall", "compare"}:
        if web_state.get("active") and web_state.get("gallery_id"):
            return web_state["gallery_id"], web_state.get("artifact_id"), "visit_recall"
        if gallery_id:
            return gallery_id, artifact_id or None, "visit_recall"
    # An explicitly named object wins over a gallery mentioned for comparison.
    for gallery in galleries:
        for artifact in gallery["artifacts"]:
            aliases = {
                artifact["id"], artifact["title"],
                artifact["title"].replace("《", "").replace("》", ""),
                *artifact.get("spoken_aliases", []),
            }
            if any(alias and alias in question for alias in aliases):
                return gallery["id"], artifact["id"], "spoken_artifact"
    for gallery in galleries:
        if any(alias and alias in question for alias in (
            gallery["id"], gallery["name"], gallery["name"].removesuffix("馆"),
        )):
            return gallery["id"], None, "spoken_gallery"
    if web_state.get("active") and web_state.get("gallery_id"):
        return web_state["gallery_id"], web_state.get("artifact_id"), "web_state"
    if gallery_id:
        return gallery_id, artifact_id or None, "tool_args"
    raise ValueError("请选择网页展馆，或说出要参观的展馆名称。")
