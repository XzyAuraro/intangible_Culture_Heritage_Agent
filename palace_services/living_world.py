from __future__ import annotations

import hashlib
import random
import re
import uuid
from copy import deepcopy
from typing import Any


LIVING_WORLD_VERSION = 2
DEFAULT_NEEDS = {
    "curiosity": 52,
    "social": 36,
    "expression": 46,
    "duty": 58,
    "energy": 72,
}
NEGATED_ACTION = re.compile(
    r"(?:不|未|没|无|未曾|并未|从未|不会|岂能|何曾|不知|不懂|不认得)"
    r"[^，。！？]{0,8}$"
)


def _stable_int(*parts: Any) -> int:
    value = "\0".join(str(part) for part in parts)
    return int(hashlib.sha256(value.encode("utf-8")).hexdigest()[:16], 16)


def _clamp(value: float, low: float = 0, high: float = 100) -> float:
    return max(low, min(high, value))


def period_rule(config: dict[str, Any], actor_id: str) -> dict[str, Any]:
    profile = (config.get("actors") or {}).get(actor_id) or {}
    period = str(profile.get("period") or "historical")
    rule = (config.get("period_rules") or {}).get(period) or {}
    return {"period": period, **rule}


def self_reference_term(
    config: dict[str, Any],
    actor_id: str,
    addressee_id: str | None = "visitor",
) -> str:
    profile = (config.get("actors") or {}).get(actor_id) or {}
    rule = profile.get("self_reference") or {}
    if addressee_id == "qianlong":
        value = rule.get("to_qianlong")
    elif addressee_id == "visitor":
        value = rule.get("to_visitor")
    else:
        value = None
    return str(value or rule.get("default") or "我")


def normalize_self_reference(
    config: dict[str, Any],
    actor_id: str,
    text: str,
    addressee_id: str | None = "visitor",
) -> str:
    """Rewrite explicit first-person habits to the speaker's period role."""
    term = self_reference_term(config, actor_id, addressee_id)
    if term == "我":
        return text
    value = text
    if actor_id == "qianlong":
        value = value.replace("我们", "朕与诸位").replace("我朝", "大清").replace("我国", "大清")
        if term != "我":
            value = re.sub(r"我", term, value)
        return value
    if term in {"臣", "下官", "小人"}:
        value = re.sub(r"我们", f"{term}等", value)
        value = re.sub(
            r"我(?=(?:认为|觉得|想|正|先|来|听见|方才|看|只|会|不|也|愿|要|敢|能|曾|与|同))",
            term,
            value,
        )
    return value


def temporal_action_violation(
    config: dict[str, Any],
    actor_id: str,
    text: str,
) -> str | None:
    """Reject historical characters performing actions from another era."""
    rule = period_rule(config, actor_id)
    if rule.get("period") != "historical":
        return None
    value = str(text or "")
    for action in rule.get("forbidden_actions") or []:
        phrase = str(action).strip()
        if not phrase:
            continue
        start = value.find(phrase)
        while start >= 0:
            prefix = value[max(0, start - 18):start]
            if not NEGATED_ACTION.search(prefix):
                return phrase
            start = value.find(phrase, start + len(phrase))
    return None


def _clock(absolute_minute: int) -> dict[str, Any]:
    day = max(0, int(absolute_minute) // 1440)
    minute_of_day = int(absolute_minute) % 1440
    hour, minute = divmod(minute_of_day, 60)
    branches = ("子", "丑", "寅", "卯", "辰", "巳", "午", "未", "申", "酉", "戌", "亥")
    branch = branches[((hour + 1) // 2) % 12]
    if 5 <= hour < 8:
        phase = "晨光"
    elif 8 <= hour < 11:
        phase = "上午"
    elif 11 <= hour < 14:
        phase = "日午"
    elif 14 <= hour < 18:
        phase = "斜阳"
    elif 18 <= hour < 21:
        phase = "灯下"
    else:
        phase = "夜深"
    return {
        "day": day + 1,
        "minute_of_day": minute_of_day,
        "hour": hour,
        "minute": minute,
        "branch": f"{branch}时",
        "phase": phase,
        "label": f"{hour:02d}:{minute:02d} {branch}时",
    }


def _actor_name(character_id: str, characters: dict[str, Any]) -> str:
    return str((characters.get(character_id) or {}).get("name") or character_id)


def _location_name(location_id: str, config: dict[str, Any]) -> str:
    return str((config.get("locations", {}).get(location_id) or {}).get("name") or location_id)


def _choose_activity(
    actor_id: str,
    actor: dict[str, Any],
    profile: dict[str, Any],
    absolute_minute: int,
    session_id: str,
) -> dict[str, Any]:
    activities = profile.get("activities") or []
    if not activities:
        return {}
    needs = actor.get("needs") or DEFAULT_NEEDS
    previous_activity = actor.get("activity_id")
    candidates: list[tuple[float, dict[str, Any]]] = []
    for index, activity in enumerate(activities):
        drive = str(activity.get("drive") or "curiosity")
        need = float(needs.get(drive, 40))
        score = 12.0 + need * (0.9 if drive == "social" else 0.55)
        if activity.get("location_id") != actor.get("location_id"):
            score += 2.0
        if activity.get("id") == previous_activity:
            score -= 18.0
        if drive == "energy" and float(needs.get("energy", 70)) < 45:
            score += 28.0
        if drive == "social" and float(needs.get("social", 30)) > 62:
            score += 22.0
        minute_of_day = absolute_minute % 1440
        night = 23 * 60 <= minute_of_day or minute_of_day < 6 * 60
        if drive == "energy" and night:
            score += 18.0
        if drive == "social" and night:
            score -= 15.0
        score += _stable_int(session_id, actor_id, absolute_minute, activity.get("id"), index) % 13
        candidates.append((max(1.0, score), activity))
    total = sum(score for score, _activity in candidates)
    pick = random.Random(_stable_int(session_id, actor_id, absolute_minute, "activity")).uniform(0, total)
    cursor = 0.0
    selected = candidates[-1][1]
    for score, activity in candidates:
        cursor += score
        if pick <= cursor:
            selected = activity
            break
    return deepcopy(selected)


def _start_activity(
    living: dict[str, Any],
    config: dict[str, Any],
    characters: dict[str, Any],
    actor_id: str,
    activity: dict[str, Any],
) -> dict[str, Any] | None:
    if not activity:
        return None
    actor = living["actors"][actor_id]
    old_location = actor.get("location_id")
    new_location = str(activity.get("location_id") or profile_home(config, actor_id))
    duration_range = activity.get("duration") or [20, 40]
    low = max(1, int(duration_range[0]))
    high = max(low, int(duration_range[1]))
    duration = random.Random(
        _stable_int(living.get("session_id"), actor_id, living["sim_minute"], activity.get("id"))
    ).randint(low, high)
    history = living.setdefault("activity_history", [])
    for segment in reversed(history):
        if segment.get("actor_id") == actor_id and segment.get("end_minute") is None:
            segment["end_minute"] = living["sim_minute"]
            break
    actor.update(
        {
            "activity_id": activity.get("id"),
            "activity_label": activity.get("label"),
            "location_id": new_location,
            "mood": activity.get("mood") or "平静",
            "activity_started_minute": living["sim_minute"],
            "activity_until_minute": living["sim_minute"] + duration,
            "last_changed_minute": living["sim_minute"],
        }
    )
    effect = activity.get("effect") or {}
    for need, delta in effect.items():
        if need in actor["needs"]:
            actor["needs"][need] = round(_clamp(float(actor["needs"][need]) - float(delta)), 1)
    history.append(
        {
            "id": uuid.uuid4().hex,
            "actor_id": actor_id,
            "location_id": new_location,
            "activity_id": activity.get("id"),
            "activity_label": activity.get("label"),
            "mood": activity.get("mood") or "平静",
            "start_minute": living["sim_minute"],
            "end_minute": None,
        }
    )
    living["activity_history"] = history[-2400:]
    if old_location != new_location:
        return _event(
            living,
            "move",
            actor_id=actor_id,
            location_id=new_location,
            target_id=old_location,
            label=f"{_actor_name(actor_id, characters)}去了{_location_name(new_location, config)}",
            importance=3,
        )
    return None


def profile_home(config: dict[str, Any], actor_id: str) -> str:
    return str((config.get("actors", {}).get(actor_id) or {}).get("home_id") or "map")


def _event(
    living: dict[str, Any],
    event_type: str,
    *,
    actor_id: str,
    label: str,
    location_id: str | None = None,
    target_id: str | None = None,
    importance: int = 2,
    data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    event = {
        "id": uuid.uuid4().hex,
        "at_minute": living["sim_minute"],
        "type": event_type,
        "actor_id": actor_id,
        "target_id": target_id,
        "location_id": location_id,
        "label": str(label)[:240],
        "importance": max(0, min(5, int(importance))),
        "data": data or {},
    }
    living.setdefault("events", []).append(event)
    living["events"] = living["events"][-1200:]
    return event


def _letter_for_actor(
    living: dict[str, Any],
    actor_id: str,
    profile: dict[str, Any],
    characters: dict[str, Any],
    config: dict[str, Any],
    source_event: dict[str, Any] | None = None,
) -> dict[str, Any]:
    actor = living["actors"][actor_id]
    name = _actor_name(actor_id, characters)
    location = _location_name(actor.get("location_id"), config)
    activity = str(actor.get("activity_label") or "暂坐")
    intent = str(profile.get("private_intent") or "想请来客一起看看眼前事物。")
    event_note = f"驿站新记下：{source_event['label']}。" if source_event else ""
    text = f"{event_note}我此刻在{location}，{activity}。{intent}你若有空，来{location}坐坐。"
    term = self_reference_term(config, actor_id)
    if term != "我":
        text = text.replace("我此刻", f"{term}此刻")
    letter = {
        "id": uuid.uuid4().hex,
        "from_id": actor_id,
        "from_name": name,
        "title": f"{name} · {location}口信",
        "text": text,
        "created_minute": living["sim_minute"],
        "read": False,
        "source_event_id": source_event.get("id") if source_event else None,
    }
    living.setdefault("letters", []).append(letter)
    living["letters"] = living["letters"][-40:]
    actor["last_letter_minute"] = living["sim_minute"]
    return letter


def _maybe_create_letter(
    living: dict[str, Any],
    config: dict[str, Any],
    characters: dict[str, Any],
    actor_id: str,
    source_event: dict[str, Any] | None,
) -> None:
    if not source_event or source_event.get("importance", 0) < 4:
        return
    actor = living["actors"].get(actor_id)
    profile = (config.get("actors") or {}).get(actor_id)
    if not actor or not profile:
        return
    if any(
        int(living["sim_minute"]) - int(letter.get("created_minute") or 0) < 90
        for letter in living.get("letters") or []
    ):
        return
    if int(living["sim_minute"]) - int(actor.get("last_letter_minute") or -999) < 180:
        return
    if _stable_int(
        living.get("session_id"),
        actor_id,
        living["sim_minute"],
        source_event.get("id"),
    ) % 3:
        return
    _letter_for_actor(living, actor_id, profile, characters, config, source_event)


def initialize_living_world(
    session_id: str,
    config: dict[str, Any],
    characters: dict[str, Any],
    now_ms: int,
) -> dict[str, Any]:
    local = now_ms // 60000 + 480
    start_minute = local % 1440
    living: dict[str, Any] = {
        "version": LIVING_WORLD_VERSION,
        "session_id": session_id,
        "last_real_ms": int(now_ms),
        "sim_minute": start_minute,
        "day_zero": local - start_minute,
        "actors": {},
        "events": [],
        "activity_history": [],
        "letters": [],
        "interactions": [],
        "visitor": {"location_id": "map", "last_interaction_id": None},
        "stackchan": {"focus_location_id": "map", "last_announced_event_id": None},
    }
    for actor_id, profile in (config.get("actors") or {}).items():
        seed = _stable_int(session_id, actor_id, "needs")
        needs = {
            key: round(_clamp(base + ((seed >> index) % 23) - 11), 1)
            for index, (key, base) in enumerate(DEFAULT_NEEDS.items())
        }
        living["actors"][actor_id] = {
            "character_id": actor_id,
            "name": _actor_name(actor_id, characters),
            "period": profile.get("period") or "historical",
            "self_reference": deepcopy(profile.get("self_reference") or {"default": "我"}),
            "period_label": (
                ((config.get("period_rules") or {}).get(profile.get("period") or "historical") or {})
                .get("label")
                or "时代边界待定"
            ),
            "location_id": profile.get("home_id") or "map",
            "activity_id": None,
            "activity_label": "刚刚安顿下来",
            "activity_started_minute": start_minute,
            "activity_until_minute": start_minute,
            "mood": "平静",
            "attention": None,
            "needs": needs,
            "relationships": {},
            "last_interaction_minute": None,
            "last_letter_minute": start_minute,
            "last_changed_minute": start_minute,
        }
        _start_activity(
            living,
            config,
            characters,
            actor_id,
            _choose_activity(actor_id, living["actors"][actor_id], profile, start_minute, session_id),
        )
    for actor_id in ("qianlong", "tang_ying"):
        profile = (config.get("actors") or {}).get(actor_id)
        if profile:
            _letter_for_actor(living, actor_id, profile, characters, config)
    _event(
        living,
        "world_awake",
        actor_id="stackchan",
        location_id="liuguang_yi",
        label="留光境的钟继续走了，人物开始各自忙手上的事",
        importance=2,
    )
    return living


def _simulate_step(
    living: dict[str, Any],
    config: dict[str, Any],
    characters: dict[str, Any],
) -> None:
    living["sim_minute"] = int(living.get("sim_minute") or 0) + int(
        (config.get("clock") or {}).get("step_minutes") or 5
    )
    session_id = str(living.get("session_id") or "public-demo")
    for actor_id, profile in (config.get("actors") or {}).items():
        actor = living["actors"].get(actor_id)
        if not actor:
            continue
        for need, value in list(actor.get("needs", {}).items()):
            drift = 0.55 if need in {"curiosity", "social", "expression", "duty"} else -0.45
            actor["needs"][need] = round(_clamp(float(value) + drift), 1)
        if int(actor.get("activity_until_minute") or 0) > living["sim_minute"]:
            continue
        activity = _choose_activity(actor_id, actor, profile, living["sim_minute"], session_id)
        move_event = _start_activity(living, config, characters, actor_id, activity)
        if move_event:
            continue
        _event(
            living,
            "activity",
            actor_id=actor_id,
            location_id=actor["location_id"],
            label=f"{actor['name']}{actor.get('activity_label') or '忙自己的事'}",
            importance=2,
        )
    grouped: dict[str, list[str]] = {}
    for actor_id, actor in living["actors"].items():
        grouped.setdefault(str(actor.get("location_id")), []).append(actor_id)
    for location_id, actor_ids in grouped.items():
        if len(actor_ids) < 2 or location_id == "map":
            continue
        for left_index, left_id in enumerate(actor_ids):
            for right_id in actor_ids[left_index + 1:]:
                pair_key = ":".join(sorted((left_id, right_id)))
                if _stable_int(session_id, living["sim_minute"], pair_key) % 9 != 0:
                    continue
                left = living["actors"][left_id]
                right = living["actors"][right_id]
                left_relation = left.setdefault("relationships", {})
                right_relation = right.setdefault("relationships", {})
                left_relation[right_id] = max(-100, min(100, int(left_relation.get(right_id, 0)) + 1))
                right_relation[left_id] = max(-100, min(100, int(right_relation.get(left_id, 0)) + 1))
                left["needs"]["social"] = round(_clamp(float(left["needs"]["social"]) - 8), 1)
                right["needs"]["social"] = round(_clamp(float(right["needs"]["social"]) - 8), 1)
                _event(
                    living,
                    "encounter",
                    actor_id=left_id,
                    target_id=right_id,
                    location_id=location_id,
                    label=f"{left['name']}与{right['name']}在{_location_name(location_id, config)}碰了面",
                    importance=4,
                )
                _maybe_create_letter(
                    living,
                    config,
                    characters,
                    left_id,
                    living["events"][-1],
                )


def advance_living_world(
    living: dict[str, Any],
    config: dict[str, Any],
    characters: dict[str, Any],
    now_ms: int,
    *,
    force_minutes: float = 0,
) -> bool:
    if not living:
        return False
    clock = config.get("clock") or {}
    local = now_ms // 60000 + 480
    previous = int(living["sim_minute"])
    migrated = "day_zero" not in living
    if migrated:
        # Preserve legacy intervals and identities, rebasing the old accelerated clock once.
        delta = local % 1440 - previous % 1440
        if previous + delta < 1440:
            delta += 1440
        for group in (living["actors"].values(), living.get("events", []),
                      living.get("activity_history", []), living.get("letters", []),
                      living.get("interactions", []), living.get("conversation", [])):
            for item in group:
                for key, value in item.items():
                    if key.endswith("_minute") and isinstance(value, int):
                        item[key] += delta
        previous += delta
        living["sim_minute"] = previous
        living["day_zero"] = local - previous
        living["legacy_before"] = previous
    target = previous + int(force_minutes) if force_minutes else local - living["day_zero"]
    if target <= previous:
        return migrated
    step = max(1, int(clock.get("step_minutes") or 5))
    max_steps = max(1, int(clock.get("max_catchup_steps") or 144))
    steps = min(max_steps, target // step - previous // step)
    living["sim_minute"] = (target // step - steps) * step
    for _ in range(steps):
        _simulate_step(living, config, characters)
    living["sim_minute"] = target
    living["last_real_ms"] = int(now_ms)
    return True


def host_visitor(living, config, characters, actor_id, gallery_id):
    actor = living["actors"][actor_id]
    if actor.get("activity_id") == "hosting" and actor["location_id"] == gallery_id:
        actor["activity_until_minute"] = living["sim_minute"] + 5
        return
    _start_activity(living, config, characters, actor_id, {
        "id": "hosting", "location_id": gallery_id, "duration": [5, 5],
        "label": "正陪来客看展", "mood": "专注",
    })


def release_departed_hosts(living, config, characters, gallery_id):
    changed = False
    for actor_id, actor in living["actors"].items():
        if actor.get("activity_id") != "hosting" or actor.get("location_id") == gallery_id:
            continue
        activity = _choose_activity(actor_id, actor, config["actors"][actor_id],
                                    living["sim_minute"], living["session_id"])
        _start_activity(living, config, characters, actor_id, activity)
        changed = True
    return changed


def choose_living_actor(
    living: dict[str, Any], location_id: str | None, character_id: str | None = None
) -> str | None:
    requested = living.get("actors", {}).get(character_id or "")
    if requested and (not location_id or requested.get("location_id") == location_id):
        return character_id
    candidates = [
        actor_id
        for actor_id, actor in (living.get("actors") or {}).items()
        if not location_id or actor.get("location_id") == location_id
    ]
    if not candidates:
        return None
    if location_id == "map" and "stackchan" in candidates:
        return "stackchan"
    candidates.sort(key=lambda actor_id: (actor_id != "stackchan", actor_id))
    return candidates[0]


def record_living_action(
    living: dict[str, Any],
    config: dict[str, Any],
    *,
    action: str,
    location_id: str | None,
    character_id: str | None,
    text: str,
    trigger: str,
) -> dict[str, Any]:
    location = location_id or "map"
    living["visitor"]["location_id"] = location
    actor_id = choose_living_actor(living, location, character_id)
    interaction = {
        "id": uuid.uuid4().hex,
        "at_minute": living["sim_minute"],
        "action": action,
        "trigger": trigger,
        "location_id": location,
        "character_id": actor_id,
        "text": str(text or "")[:600],
    }
    living.setdefault("interactions", []).append(interaction)
    living["interactions"] = living["interactions"][-60:]
    living["visitor"]["last_interaction_id"] = interaction["id"]
    if actor_id:
        actor = living["actors"][actor_id]
        actor["attention"] = "visitor"
        actor["last_interaction_minute"] = living["sim_minute"]
        if actor_id != "stackchan":
            actor["needs"]["social"] = round(_clamp(float(actor["needs"]["social"]) - 7), 1)
    event = _event(
        living,
        "visitor_action",
        actor_id=actor_id or "stackchan",
        target_id="visitor",
        location_id=location,
        label=f"来客在{_location_name(location, config)}留下了一次互动",
        importance=3,
        data={"action": action, "trigger": trigger, "text": str(text or "")[:300]},
    )
    return {"actor_id": actor_id, "event": event, "interaction": interaction}


def _recent_events_for(
    living: dict[str, Any], actor_id: str | None, location_id: str | None, limit: int = 4
) -> list[dict[str, Any]]:
    events = [
        event
        for event in reversed(living.get("events") or [])
        if (not actor_id or actor_id in {event.get("actor_id"), event.get("target_id")})
        or (location_id and event.get("location_id") == location_id)
    ]
    return events[:limit]


def _first_person_event_note(
    event: dict[str, Any] | None,
    actor_id: str,
    characters: dict[str, Any],
    self_term: str,
) -> str:
    if not event:
        return ""
    event_type = event.get("type")
    actor = event.get("actor_id")
    if actor == actor_id:
        return {
            "move": f"{self_term}刚才换了个地方",
            "activity": f"{self_term}方才才把手头这一段收住",
            "encounter": f"{self_term}方才刚和人碰过面",
            "world_awake": f"{self_term}方才刚把手边的事理好",
            "visitor_action": f"{self_term}方才听见你来了",
        }.get(event_type, f"{self_term}方才正忙着这里的事")
    other_name = _actor_name(str(actor), characters)
    if event_type == "encounter" and actor_id == event.get("target_id"):
        return f"{self_term}方才刚和{other_name}碰过面"
    if event_type in {"move", "activity", "encounter"}:
        return f"方才{other_name}在附近有动静"
    return "方才这里有人来过"


def living_prompt_context(
    living: dict[str, Any],
    config: dict[str, Any],
    characters: dict[str, Any],
    appearance: dict[str, Any],
    *,
    actor_id: str,
    location_id: str | None,
    user_text: str,
    trigger: str,
    relay_to_id: str | None = None,
) -> dict[str, Any]:
    actor = living["actors"][actor_id]
    persona = characters.get(actor_id) or {}
    boundary = period_rule(config, actor_id)
    self_term = self_reference_term(config, actor_id)
    recent = _recent_events_for(living, actor_id, location_id)
    recent_interactions = [
        item for item in reversed(living.get("interactions") or []) if item.get("character_id") == actor_id
    ][:4]
    return {
        "角色": _actor_name(actor_id, characters),
        "身份": persona.get("role"),
        "目标": persona.get("goal"),
        "说话方式": persona.get("voice"),
        "朝代与行为边界": boundary,
        "自称规则": {
            "对游客": self_term,
            "对乾隆": self_reference_term(config, actor_id, "qianlong"),
            "正式程度": (config.get("actors", {}).get(actor_id) or {}).get("self_reference") or {},
        },
        "外观边界": (appearance.get(actor_id) or {}).get("knowledge_boundaries"),
        "外观": (appearance.get(actor_id) or {}).get("costume_description"),
        "当前时刻": _clock(int(living.get("sim_minute") or 0))["label"],
        "当前位置": location_id,
        "正在做": actor.get("activity_label"),
        "心情": actor.get("mood"),
        "需求": actor.get("needs"),
        "最近事件": [item.get("label") for item in recent],
        "与来客最近互动": recent_interactions,
        "最近对话": [
            {
                "说话者": item.get("speaker_id"),
                "对谁说": item.get("to"),
                "内容": item.get("text"),
            }
            for item in [
                message for message in living.get("conversation") or []
                if actor_id in (
                    message["known_by"] if "known_by" in message
                    else [message.get("speaker_id"), message.get("to"), "stackchan"]
                )
            ][-8:]
        ],
        "来客刚说": str(user_text or "")[:600],
        "触发": trigger,
        "需要转达给": _actor_name(relay_to_id, characters) if relay_to_id else None,
    }


def fallback_living_utterance(
    living: dict[str, Any],
    characters: dict[str, Any],
    appearance: dict[str, Any],
    *,
    actor_id: str,
    location_id: str | None,
    user_text: str,
    trigger: str,
    relay_to_id: str | None = None,
) -> str:
    actor = living["actors"].get(actor_id) or living["actors"].get("stackchan")
    if not actor:
        return "留光境里暂时没有人应声。"
    activity = str(actor.get("activity_label") or "做着手边的事")
    self_rule = (living.get("actors", {}).get(actor_id) or {}).get("self_reference") or {}
    self_term = str(self_rule.get("to_visitor") or self_rule.get("default") or "我")
    recent = _recent_events_for(living, actor_id, location_id, 3)
    latest_event = next(
        (event for event in recent if event.get("type") != "visitor_action"),
        None,
    )
    latest = _first_person_event_note(latest_event, actor_id, characters, self_term)
    ask = str(user_text or "").strip()
    asks_costume = bool(re.search(r"(衣服|服饰|帽子|袍|为什么穿|这身)", ask))
    asks_now = bool(re.search(r"(做什么|干什么|忙什么|在忙|此刻|现在)", ask))
    asks_recent = bool(re.search(r"(刚才|刚刚|发生|遇见|去了哪)", ask))
    if trigger == "relay_question" and relay_to_id:
        target = _actor_name(relay_to_id, characters)
        return f"我替今客把这些话带到{target}面前：“{ask}”"
    if asks_costume:
        detail = (appearance.get(actor_id) or {}).get("costume_description")
        if detail:
            return f"这是{self_term}在留光境里的项目形象：{detail}"
    if asks_recent and latest:
        return f"{latest}。眼下{self_term}正{activity}。"
    if asks_now:
        return f"{self_term}正{activity}。你来得不算打断，只是{self_term}得先把这一步做完。"
    if ask and trigger in {"free_question", "relay_answer"}:
        return f"这个问题{self_term}得先核对记录，不能只凭眼前动作随口编。"
    if actor_id == "stackchan":
        if latest:
            return f"{latest}。我顺手记了一笔，现在正{activity}。"
        return f"我正在{activity}。今天暂时没出什么岔子。"
    if latest:
        if actor_id == "qianlong":
            return f"{latest}。朕眼下正{activity}。来客若有事，直说便是。"
        return f"{latest}。{self_term}眼下正{activity}。"
    if actor_id == "qianlong":
        return f"{self_term}正{activity}。来客若有事，直说便是。"
    if actor_id == "tang_ying":
        return f"{self_term}正{activity}。等这手弄完，再慢慢说。"
    return f"{self_term}正{activity}。你有话直说便是。"


def living_snapshot(
    living: dict[str, Any],
    config: dict[str, Any],
    characters: dict[str, Any],
) -> dict[str, Any]:
    clock = _clock(int(living.get("sim_minute") or 0))
    locations: dict[str, Any] = {}
    for location_id, definition in (config.get("locations") or {}).items():
        present = [
            {
                "character_id": actor_id,
                "name": actor.get("name") or _actor_name(actor_id, characters),
                "activity_id": actor.get("activity_id"),
                "activity_label": actor.get("activity_label"),
                "mood": actor.get("mood"),
                "needs": actor.get("needs"),
            }
            for actor_id, actor in (living.get("actors") or {}).items()
            if actor.get("location_id") == location_id
        ]
        locations[location_id] = {
            **definition,
            "id": location_id,
            "actors": present,
        }
    recent_events = list(reversed((living.get("events") or [])[-24:]))
    current_minute = int(living.get("sim_minute") or 0)
    history_hours = max(
        1,
        int((config.get("clock") or {}).get("history_hours") or 24),
    )
    history_cutoff = current_minute - history_hours * 60
    activity_history = []
    for segment in reversed(living.get("activity_history") or []):
        segment_end = segment.get("end_minute")
        effective_end = int(segment_end if segment_end is not None else current_minute)
        if effective_end < history_cutoff:
            continue
        actor = living.get("actors", {}).get(segment.get("actor_id")) or {}
        activity_history.append(
            {
                **segment,
                "actor_name": actor.get("name") or _actor_name(str(segment.get("actor_id")), characters),
                "location_name": _location_name(str(segment.get("location_id")), config),
                "start_label": _clock(int(segment.get("start_minute") or 0))["label"],
                "end_label": (
                    _clock(int(segment_end))["label"]
                    if segment_end is not None
                    else "至今"
                ),
                "duration_minutes": max(
                    0,
                    effective_end - int(segment.get("start_minute") or 0),
                ),
            }
        )
        if len(activity_history) >= 600:
            break
    history_events = [
        {
            **event,
            "clock": _clock(int(event.get("at_minute") or 0))["label"],
        }
        for event in reversed(living.get("events") or [])
        if int(event.get("at_minute") or 0) >= history_cutoff
    ][:240]
    letters = [
        {
            **letter,
            "clock": _clock(int(letter.get("created_minute") or 0))["label"],
        }
        for letter in reversed((living.get("letters") or [])[-20:])
    ]
    stackchan = living["actors"].get("stackchan") or {}
    latest = next(
        (event for event in recent_events if event.get("actor_id") != "visitor_action" and event.get("actor_id") != "stackchan"),
        recent_events[0] if recent_events else None,
    )
    return {
        "version": LIVING_WORLD_VERSION,
        "session_id": living.get("session_id"),
        "sim_minute": current_minute,
        "clock": clock,
        "locations": locations,
        "actors": deepcopy(living.get("actors") or {}),
        "recent_events": recent_events,
        "history": {
            "window_hours": history_hours,
            "cutoff_minute": history_cutoff,
            "from": _clock(history_cutoff)["label"],
            "to": clock["label"],
            "activity_segments": activity_history,
            "events": history_events,
        },
        "letters": letters,
        "conversation": deepcopy((living.get("conversation") or [])[-20:]),
        "unread_count": len([letter for letter in letters if not letter.get("read")]),
        "visitor": deepcopy(living.get("visitor") or {}),
        "stackchan": {
            **deepcopy(living.get("stackchan") or {}),
            "activity_label": stackchan.get("activity_label"),
            "location_id": stackchan.get("location_id"),
            "latest_observation": latest.get("label") if latest else None,
            "latest_event_id": latest.get("id") if latest else None,
        },
    }
