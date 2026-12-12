"""Context resolution for the text-only Xiaozhi MCP adapter."""

import re
from typing import Any

from palace_services.visit_context import query_intent


def travel_destination(text, galleries):
    value = re.sub(r"[\s，,。？！?!、～~]", "", text)
    value = re.sub(r"^(乾隆皇帝|乾隆|皇上|陛下|唐英|唐先生|StackChan|小智)", "", value, flags=re.I)
    value = re.sub(r"^(?:能不能|可以|请)?你?带(?:我们|我)?(?:去|到|参观|看看|逛逛)?", "去", value)
    match = re.fullmatch(
        r"(?:好啊|好的|好|那|接下来|下一站)?(?:我们|咱们|我)?(?:能不能|可以|能|想要|想|要|请|麻烦)?"
        r"(?:您|你)?(?:带我们|带我|陪我|一起)?(?:再|先)?(?:去|到|前往|转到|换到|切换到|回到|返回|参观|进入|逛逛)"
        r"(?:参观一下|参观|看看|逛逛)?(.+?)(?:去看看|去逛逛|看看|逛逛|走走|参观一下|参观)?(?:可以吗|好不好|好吗|行吗|吧|啊|吗|了)?", value)
    if match:
        return next((g for g in galleries if match[1] == g["name"] or
                     (g["id"] == "original_display" and match[1] == "原状陈列馆")), None)


def activity_scope(text: str) -> str | None:
    question = re.sub(r"[\s，,。？！?!]", "", text)
    if re.search(r"故人[庭居]|故人小院", question) and re.search(r"有谁|谁在|有哪些|哪些人|哪几位|在干什么|在做什么", question):
        return "guren_ting"
    if re.search(r"故人动态|(?:大家|其他人|别的人|他们|故人们?).{0,12}(?:(?:干|做|忙)些?什么|在哪里|在哪儿|在哪|动态|都在忙)", question):
        return "all"
    return None


def asks_current_gallery(text: str) -> bool:
    question = re.sub(r"[\s，,。？！?!]", "", text)
    question = re.sub(r"^(?:我想问|我是问|请问)?(?:StackChan|小智)(?:请问)?", "", question, flags=re.I)
    return bool(re.fullmatch(
        r"(?:请问|告诉我|帮我看看|能告诉我)?(?:现在|当前|此刻|这会儿)?"
        r"(?:我们|我|你|网页|页面)?(?:现在|当前|此刻|这会儿)?"
        r"(?:(?:是|在|到了|逛到|逛的是|参观的是|显示的是|打开的是|身处)(?:哪|什么)(?:个|一座|一间|一|座|间)?(?:场馆|展馆|馆)|"
        r"(?:当前|现在)?(?:场馆|展馆|馆)(?:是哪个|叫什么(?:名字)?)|(?:在哪里|在哪儿|到哪了|在哪))"
        r"(?:呢|吗|啊|了)?", question,
    ))


def living_actor_query(text: str, aliases: dict[str, str]) -> str | None:
    value = re.sub(r"[\s，,。？！?!]", "", text)
    value = re.sub(r"^(?:请问|我想问|帮我看看)", "", value)
    status = re.fullmatch(r"(.+?)(?:现在|这会儿|此刻)?(?:在哪儿|在哪里|在哪|在干什么|在做什么|在忙什么)(?:呢|吗)?", value)
    if not status:
        return None
    name = status[1]
    return aliases.get(name) or aliases.get(re.sub(r"^(?:StackChan|小智)(?:请问)?", "", name, flags=re.I))


def live_visit_query(text: str, aliases: dict[str, str]) -> tuple[str, str | None]:
    if scope := activity_scope(text):
        return "activity", scope
    if asks_current_gallery(text):
        return "location", None
    if actor_id := living_actor_query(text, aliases):
        return "where", actor_id
    return "", None


def device_scene(text, previous, intro, aliases):
    """Return only server-authored speech. Never turn visitor input into playback."""
    value = re.sub(r"[\s，,。？！?!]", "", text)
    if value in {"打开人间书", "打开《人间书》", "查看人间书", "看看人间书"}:
        return "memory", [{"speaker_id": "stackchan", "text": "我们翻翻《人间书》，看看一路聊过些什么吧。"}]
    if (query := live_visit_query(text, aliases))[0]:
        return query
    if value in {"本馆留念", "领取赠礼", "收下赠礼", "查看赠礼", "本馆赠礼"}:
        return "gift", [{"speaker_id": "qianlong", "text": "这张观物凭笺，赠你这位未来来客，留作纪念。"}]
    value = re.sub(r"^(?:StackChan|小智)", "", value, flags=re.I)
    if re.fullmatch(r"(?:请|能不能|可以)?你?(?:带我|带我们|我想|开始|一起)?(?:去|来)?(?:参观|游览|逛逛|进入|打开|重温|播放|看看)(?:一下)?(?:北京)?(?:故宫|留光境|序章|开场动画)(?:博物院)?(?:吧|吗|好吗)?", value) or re.fullmatch(r"(?:请)?带我(?:们)?去故宫(?:参观|看看|逛逛)?吧?", value):
        return "opening", [
            {"speaker_id": "stackchan", "text": line, "intro_index": i, "intro_encounter": False}
            for i, line in enumerate(intro["opening"]["lines"])
        ] + [
            {"speaker_id": line["character_id"], "intro_index": i, "intro_encounter": True,
             "text": line.get("device_text", line["text"])}
            for i, line in enumerate(intro["encounter"]["lines"])
        ]
    if value in {"跳过介绍", "跳过开场", "跳过序章", "打开地图", "回到地图", "返回地图"}:
        return "map", [{"speaker_id": "stackchan", "text": "好，咱们直接看看故宫地图。"}]
    if previous.get("scene_action") not in {"opening", "encounter", "reply"}:
        return None, None
    lines = intro.get("encounter", {}).get("lines", [])
    if not any(line.get("visitor_prompt") for line in lines):
        return None, None
    index = next(i for i, line in enumerate(lines) if line.get("visitor_prompt"))
    phase = previous["scene_action"]
    if phase == "encounter" and (re.match(r"^(我|先|更|外观|手艺|工艺|设计|选|都|[ABCabc])", value)
                                  or value in {"继续", "下一句", "先听下去"}):
        return "reply", [
            {"speaker_id": lines[index]["character_id"], "intro_index": index,
             "text": lines[index]["visitor_prompt"]["acknowledgement"], "acknowledgement": True},
            *[{"speaker_id": line["character_id"], "intro_index": i, "text": line["text"]}
              for i, line in enumerate(lines) if i > index],
        ]
    if value in {"继续", "下一句", "继续参观", "去打个招呼", "去见见他们", "出发", "一起出发"}:
        if phase == "opening" and any(line.get("intro_encounter") for line in previous.get("turns", [])):
            return "map", [{"speaker_id": "stackchan", "text": "想先去哪一馆？你告诉我馆名，我带你过去。"}]
        if phase == "opening":
            return "encounter", [{"speaker_id": line["character_id"], "intro_index": i, "text": line["text"]}
                                 for i, line in enumerate(lines[:index + 1])]
        return "map", [{"speaker_id": "stackchan", "text": "我们出发吧！"}]
    return None, None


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
    prefix = r"^(?:(?:能不能|可不可以|可以|帮我|麻烦|请问|请让|请|让|找|叫|问|换成|换|切换到|我想听|我想问|我是问|我想跟|我想和|我要听|我要问|现在请|现在由)[\s，,]*)*"
    for alias in sorted(aliases, key=len, reverse=True):
        if alias and re.search(prefix + re.escape(alias) + r"(?:[，,:：、。.!！?？\s]|你|来|说|讲|回|答|看|在|能|可|现在|此刻|这会儿|请|帮|$)", question.strip(), re.IGNORECASE):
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
    if web_state.get("active") and web_state.get("gallery_id") and re.search(r"不要去|不想去|别去|不去|不用去|先不去|比较|相比|区别", question):
        return web_state["gallery_id"], web_state.get("artifact_id"), "web_state"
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
