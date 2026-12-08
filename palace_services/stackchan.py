"""Context resolution for the text-only Xiaozhi MCP adapter."""

from typing import Any


def resolve_context(
    question: str, galleries: list[dict[str, Any]], web_state: dict[str, Any],
    gallery_id: str | None = None, artifact_id: str | None = None,
) -> tuple[str, str | None, str]:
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
