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
    assert bindings["tribute_treasure"] == "内务府总管"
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
