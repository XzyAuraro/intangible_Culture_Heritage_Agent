import importlib.util
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "validate_data.py"


def load_validator():
    spec = importlib.util.spec_from_file_location("validate_data", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_static_data_contract():
    errors = load_validator().validate()
    assert errors == []


def test_canonical_institution_personas_and_artifact_bindings():
    persona = json.loads(
        (ROOT / "data" / "palace_persona_corpus.json").read_text(encoding="utf-8")
    )
    roles = persona["institution_personas"]
    assert roles["qianlong"]["name"] == "乾隆皇帝"
    assert roles["neiwufu_manager"]["name"] == "内务府总管"
    assert roles["zaobanchu_officer"]["name"] == "造办处总管"

    bindings = {
        artifact_id: update["persona"]["name"]
        for artifact_id, update in persona["artifact_updates"].items()
    }
    assert bindings["taihe_hall"] == "乾隆皇帝"
    assert bindings["qianqing_palace"] == "乾隆皇帝"
    assert bindings["yangxin_hall"] == "乾隆皇帝"
    assert bindings["yangshi_lei_drawings"] == "内务府总管"
    assert bindings["tribute_treasure"] == "藏宝臣"
    assert bindings["red_lacquer_table"] == "内务府总管"
    assert bindings["western_clock"] == "造办处总管"
    assert bindings["court_clockmaking"] == "造办处总管"
    assert bindings["landscape_painting_tradition"] == "《石渠宝笈》编修官"
    assert bindings["han_tang_figurines"] == "曲阳白石匠师"
    assert bindings["pre_qin_ritual_bronzes"] == "《西清古鉴》编修官"

    palace = json.loads(
        (ROOT / "data" / "palace_museum_demo.json").read_text(encoding="utf-8")
    )
    galleries = {gallery["id"]: gallery for gallery in palace["galleries"]}
    for gallery_id in ("calligraphy", "sculpture", "bronzes"):
        image_path = ROOT / galleries[gallery_id]["image"]
        assert image_path.is_file(), f"{gallery_id} image is missing"
        for artifact in galleries[gallery_id]["artifacts"]:
            artifact_image = ROOT / artifact["image"]
            assert artifact_image.is_file(), f"{artifact['id']} image is missing"
            assert artifact.get("image_note"), f"{artifact['id']} image note is missing"

    registry = json.loads(
        (ROOT / "data" / "character_registry.json").read_text(encoding="utf-8")
    )
    assert registry["alias_to_id"]["御窑厂督陶官"] == "tang_ying"
    assert registry["alias_to_id"]["乾隆"] == "qianlong"
    assert registry["alias_to_id"]["皇上"] == "qianlong"
    assert registry["alias_to_id"]["钟表匠"] == "clockmaker"
    assert registry["characters"]["qianlong"]["goal"]
    assert registry["characters"]["stackchan"]["portrait"].endswith("stackchan-approved.webp")
    assert registry["alias_to_id"]["造办处钟表匠"] == "clockmaker"
    assert (ROOT / registry["characters"]["clockmaker"]["portrait"]).is_file()
    for view in ("front", "side", "back"):
        assert (ROOT / "assets" / "characters" / f"qianlong-{view}.webp").is_file()
        assert (ROOT / "assets" / "characters" / f"visitor-{view}.webp").is_file()

    fact_cards = json.loads(
        (ROOT / "data" / "palace_fact_cards.json").read_text(encoding="utf-8")
    )
    assert fact_cards["version"] == 2
    assert set(fact_cards["gallery_ids"]) == set(galleries)
    assert len(fact_cards["artifacts"]) == 27
    assert set(fact_cards["artifacts"]) == {
        artifact["id"]
        for gallery in galleries.values()
        for artifact in gallery["artifacts"]
    }
    for card in fact_cards["artifacts"].values():
        assert card["scope_type"] in {
            "category",
            "object_model",
            "document_set",
            "named_object",
            "space",
        }
        assert card["evidence_level"] == "gallery-level"
        assert card["claims"]
        assert all(claim["source_ids"] for claim in card["claims"])
        assert all(claim["status"] == "source-scoped" for claim in card["claims"])
        assert card["unsupported_patterns"]
        assert card["safe_fallback"]

    stories = json.loads(
        (ROOT / "data" / "world_story_templates.json").read_text(encoding="utf-8")
    )
    assert stories["opening_chapter"] == "ceramics"
    assert stories["max_beats_per_scene"] <= 10
    assert stories["default_first_round_beats"] == 5
    assert len(stories["scenes"]) == 9
    for scene_id, scene in stories["scenes"].items():
        assert scene["status"] == "implemented", scene_id
        assert scene["story_graph"], scene_id
        assert scene["start_beat"] in scene["story_graph"], scene_id


def test_world_intro_has_a_complete_three_scene_transition():
    intro = json.loads(
        (ROOT / "data" / "world_intro.json").read_text(encoding="utf-8")
    )
    assert intro["status"] == "implemented"
    assert intro["title"] == "故人有约"
    assert intro["world_name"] == "留光境"
    assert intro["visitor_name"] == "今客"
    transition = intro["transition"]
    assert 1800 <= transition["duration_ms"] <= 4000
    for key in ("palace_image", "realm_image", "passage_image"):
        assert (ROOT / transition[key]).is_file(), key
    assert len(intro["opening"]["lines"]) == 3
    assert [rule["title"] for rule in intro["rules"]] == [
        "故人长居",
        "旧事不改",
        "器物为信",
    ]
    assert intro["places"] == []
    assert (ROOT / intro["encounter"]["background"]).is_file()
    assert {actor["id"] for actor in intro["encounter"]["cast"]} == {
        "qianlong", "tang_ying", "clockmaker", "calligrapher_editor", "stackchan",
    }
    assert len(intro["encounter"]["lines"]) == 6
    assert "人间书" in intro["opening"]["lines"][1]
    assert intro["main_quest"]["title"] == "未寄出的人间书"


def test_game_world_building_history_appearance_and_hotspots_are_complete():
    palace = json.loads(
        (ROOT / "data" / "palace_museum_demo.json").read_text(encoding="utf-8")
    )
    galleries = {gallery["id"]: gallery for gallery in palace["galleries"]}
    artifacts = {
        artifact["id"]: gallery["id"]
        for gallery in galleries.values()
        for artifact in gallery["artifacts"]
    }
    gameplay = json.loads(
        (ROOT / "data" / "gallery_gameplay.json").read_text(encoding="utf-8")
    )
    assert gameplay["status"] == "implemented"
    assert set(gameplay["galleries"]) == set(galleries)
    for gallery_id, game in gameplay["galleries"].items():
        assert game["chapter"]
        assert game["mission"]
        assert game["accent"].startswith("#")
        assert len(game["hotspots"]) >= 2
        for hotspot in game["hotspots"]:
            assert artifacts[hotspot["artifact_id"]] == gallery_id
            assert 0 <= hotspot["x"] <= 1
            assert 0 <= hotspot["y"] <= 1
            assert 0 < hotspot["width"] <= 1
            assert 0 < hotspot["height"] <= 1
            assert hotspot["depth"] >= 0

    buildings = json.loads(
        (ROOT / "data" / "building_history.json").read_text(encoding="utf-8")
    )
    assert set(buildings["galleries"]) == set(galleries)
    for gallery_id, building in buildings["galleries"].items():
        assert building["building_name"]
        assert building["historical_uses"]
        assert building["current_exhibition"]
        assert building["source_ids"]
        assert building["answer_boundary"]
    assert len(buildings["galleries"]["original_display"]["subspaces"]) == 3

    appearances = json.loads(
        (ROOT / "data" / "character_appearance.json").read_text(encoding="utf-8")
    )
    assert appearances["status"] == "implemented"
    required_roles = {
        gallery["persona"]["name"]
        for gallery in galleries.values()
    }
    assert required_roles <= {
        profile_name
        for profile_name in [
            "乾隆皇帝",
            "唐英",
            "藏宝臣",
            "陈设官",
            "造办处钟表匠",
            "造办处总管",
            "样式雷匠师",
            "《石渠宝笈》编修官",
            "曲阳白石匠师",
            "《西清古鉴》编修官",
        ]
    }
    for character_id in (
        "qianlong",
        "tang_ying",
        "treasure_keeper",
        "display_officer",
        "clockmaker",
        "yangshi_lei_craftsman",
        "calligrapher_editor",
        "sculptor",
        "bronze_editor",
        "stackchan",
        "visitor",
    ):
        appearance = appearances["characters"][character_id]
        assert appearance["visible_features"]
        assert appearance["costume_description"]
        assert appearance["costume_design_reason"]
        assert appearance["knowledge_boundaries"]


def test_world_life_separates_residences_stories_station_and_memory():
    life = json.loads(
        (ROOT / "data" / "world_life.json").read_text(encoding="utf-8")
    )
    registry = json.loads(
        (ROOT / "data" / "character_registry.json").read_text(encoding="utf-8")
    )
    palace = json.loads(
        (ROOT / "data" / "palace_museum_demo.json").read_text(encoding="utf-8")
    )
    assert life["status"] == "implemented"
    assert {item["name"] for item in life["residences"]} == {
        "御赏斋",
        "窑火居",
        "故人庭",
        "留光驿",
    }
    assert set(life["gallery_status"]) == {
        gallery["id"] for gallery in palace["galleries"]
    }
    for statuses in life["gallery_status"].values():
        for item in statuses:
            assert item["character_id"] in registry["characters"]
            assert item["status"]
    assert {"qianlong_mind", "tang_ying_fire", "guren_courtyard", "station_letters"} <= set(
        life["stories"]
    )
    for story in life["stories"].values():
        assert story["title"]
        assert story["residence"]
        assert story["start"] in story["beats"]
        for beat in story["beats"].values():
            assert beat["ambient"]
            assert beat["lines"]
    assert len(life["letters"]) >= 3
    assert any("陛下昨天又在一幅画上题诗" in item for item in life["stackchan_thoughts"])


def test_living_world_has_time_actors_locations_and_activity_space():
    living = json.loads(
        (ROOT / "data" / "living_world.json").read_text(encoding="utf-8")
    )
    registry = json.loads(
        (ROOT / "data" / "character_registry.json").read_text(encoding="utf-8")
    )
    assert living["status"] == "implemented"
    assert living["clock"]["minutes_per_real_second"] > 0
    assert living["clock"]["minutes_per_real_second"] <= 0.25
    assert living["clock"]["history_hours"] == 24
    assert {"qianlong", "tang_ying", "stackchan"} <= set(living["actors"])
    for actor_id, actor in living["actors"].items():
        assert actor_id in registry["characters"]
        assert actor["period"] in living["period_rules"]
        assert actor["self_reference"]["default"]
        assert actor["self_reference"]["to_visitor"]
        assert actor["self_reference"]["to_qianlong"]
        assert actor["home_id"] in living["locations"]
        assert len(actor["activities"]) >= 3
        for activity in actor["activities"]:
            assert activity["location_id"] in living["locations"]
            assert activity["label"]
            assert activity["duration"][0] <= activity["duration"][1]
    assert living["actors"]["qianlong"]["self_reference"]["default"] == "朕"
    assert living["actors"]["tang_ying"]["self_reference"]["to_qianlong"] == "臣"
    assert living["actors"]["treasure_keeper"]["self_reference"]["to_visitor"] == "下官"
