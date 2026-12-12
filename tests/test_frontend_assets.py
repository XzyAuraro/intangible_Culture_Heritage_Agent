import re
import json
import hashlib
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_frontend_is_split_and_csp_safe():
    html = (ROOT / "index.html").read_text(encoding="utf-8")
    assert "<style>" not in html
    assert "<script>" not in html
    assert "/web/styles.css" in html
    assert "/web/app.js" in html
    assert not re.search(r"\son[a-z]+=", html, flags=re.IGNORECASE)


def test_shared_entry_and_optional_reply_assets_are_bundled():
    html = (ROOT / "index.html").read_text(encoding="utf-8")
    worker = (ROOT / "sw.js").read_text(encoding="utf-8")
    assert 'id="storyEntryBtn"' not in html
    assert 'id="wiVisitorReplies"' in html
    assert 'id="roomVisitorReplies"' in html
    assert html.index('/web/visitor-replies.js') < html.index('/web/world-intro.js')
    for asset in ('web/visitor-replies.js', 'web/visitor-replies.css'):
        assert asset in html and asset in worker
        assert (ROOT / asset).is_file()
    intro = json.loads((ROOT / 'data/world_intro.json').read_text(encoding='utf-8'))
    assert '连接时空的机器人' in intro['opening']['lines'][0]
    prompt = next(line['visitor_prompt'] for line in intro['encounter']['lines'] if 'visitor_prompt' in line)
    assert len(prompt['choices']) == 2


def test_frontend_local_references_exist():
    html = (ROOT / "index.html").read_text(encoding="utf-8")
    references = re.findall(r"(?:src|href)=\"(/[^\"?#]+)", html)
    for reference in references:
        assert (ROOT / reference.lstrip("/")).is_file(), reference


def test_service_worker_precaches_split_frontend():
    source = (ROOT / "sw.js").read_text(encoding="utf-8")
    assert "./web/styles.css" in source
    assert "./web/app.js" in source
    assert 'event.request.headers.has("range")' in source
    assert 'event.request.destination === "audio"' in source
    assert "Promise.allSettled(CRITICAL_ASSETS.map" in source
    assert "Promise.allSettled(DEFERRED_ASSETS.map" not in source


def test_javascript_has_no_dynamic_inner_html():
    source = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    assert "innerHTML" not in source
    assert "replaceChildren" in source


def test_referenced_character_assets_exist():
    frontend = "\n".join(
        (ROOT / path).read_text(encoding="utf-8")
        for path in ("index.html", "web/app.js", "web/styles.css", "sw.js")
    )
    references = set(re.findall(r"assets/characters/[A-Za-z0-9_.-]+", frontend))
    for reference in references:
        assert (ROOT / reference).is_file(), reference


def test_approved_characters_have_consistent_portraits_in_all_states():
    registry = json.loads((ROOT / "data/character_registry.json").read_text(encoding="utf-8"))
    for character_id in ("qianlong", "tang_ying", "visitor", "stackchan"):
        character = registry["characters"][character_id]
        assert character["portrait"].endswith("-approved.webp")
        assert (ROOT / character["portrait"]).is_file()
        assert set(character["portrait_states"].values()) == {character["portrait"]}
    assert registry["characters"]["visitor"]["can_speak"] is False


def test_default_api_uses_page_origin_and_characters_are_precached():
    frontend = (ROOT / "web/app.js").read_text(encoding="utf-8")
    worker = (ROOT / "sw.js").read_text(encoding="utf-8")
    assert 'window.location.protocol.startsWith("http") ? window.location.origin' in frontend
    for name in ("qianlong", "tangying", "visitor", "stackchan"):
        assert f"{name}-approved.webp" in worker


def test_story_player_and_background_are_bundled():
    html = (ROOT / "index.html").read_text(encoding="utf-8")
    worker = (ROOT / "sw.js").read_text(encoding="utf-8")
    for asset in ("web/story-stage.js", "web/story-stage.css"):
        assert asset in html
        assert asset in worker
        assert (ROOT / asset).is_file()
    assert (ROOT / "assets/palace-story-room-v1.webp").is_file()


def test_world_intro_player_and_three_layered_backdrops_are_bundled():
    html = (ROOT / "index.html").read_text(encoding="utf-8")
    worker = (ROOT / "sw.js").read_text(encoding="utf-8")
    intro_source = (ROOT / "web/world-intro.js").read_text(encoding="utf-8")
    for asset in ("web/world-intro.js", "web/world-intro.css"):
        assert asset in html
        assert asset in worker
        assert (ROOT / asset).is_file()
    for asset in (
        "assets/intro/palace-night-fast.webp",
        "assets/intro/liuguang-realm-fast.webp",
        "assets/intro/between-worlds-fast.webp",
    ):
        assert asset in html
        assert asset in worker
        assert (ROOT / asset).is_file()
    assert 'this.setPhase("transition")' in intro_source
    assert "this.waitForData(7000)" in intro_source
    assert "wi-palace" in (ROOT / "web/world-intro.css").read_text(encoding="utf-8")
    assert "wi-realm" in (ROOT / "web/world-intro.css").read_text(encoding="utf-8")
    assert "wi-passage" in (ROOT / "web/world-intro.css").read_text(encoding="utf-8")

def test_mobile_assets_use_lightweight_variants_and_portrait_thumbnails():
    html = (ROOT / "index.html").read_text(encoding="utf-8")
    game_css = (ROOT / "web/game-world.css").read_text(encoding="utf-8")
    app = (ROOT / "web/app.js").read_text(encoding="utf-8")
    assert 'stackchan-approved-thumb.webp' in html
    assert 'qianlong-approved-thumb.webp' in html
    assert 'palace-map-generated-mobile.webp' not in game_css
    assert 'url("/assets/palace-map-generated.webp") center / contain no-repeat' in game_css
    assert 'replace(/-fast\\.webp$/i, "-mobile.webp")' in app
    assert 'replace(/\\.webp$/i, "-thumb.webp")' in app
    for asset in (
        "assets/liuguang-entry-mobile.webp",
        "assets/scenes/architecture-room-v1-mobile.webp",
        "assets/characters/qianlong-approved-thumb.webp",
    ):
        assert (ROOT / asset).is_file(), asset


def test_css_3d_game_layer_and_map_depth_are_bundled():
    html = (ROOT / "index.html").read_text(encoding="utf-8")
    worker = (ROOT / "sw.js").read_text(encoding="utf-8")
    css = (ROOT / "web/game-world.css").read_text(encoding="utf-8")
    assert "/web/game-world.css" in html
    assert "web/game-world.css" in worker
    assert 'class="map-world"' in html
    assert 'id="roomHotspots"' in html
    assert 'id="roomGameHud"' in html
    assert "transform: none" in css
    life_css = (ROOT / "web" / "world-life.css").read_text(encoding="utf-8")
    assert ".map-building3d" in life_css
    assert "translateZ(var(--hotspot-depth))" in css
    assert ".story-actors.is-walkable" in css
    app = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    assert "map-building3d" in app
    assert "setupMapDepth" not in app
    visit = (ROOT / "web" / "visit-room.js").read_text(encoding="utf-8")
    assert "enableAutoStaging" in visit
    assert "renderHotspots" in visit
    stage = (ROOT / "web" / "story-stage.js").read_text(encoding="utf-8")
    assert "waitUntilPlayable" in stage
    assert "playbackToken" in stage
    assert 'id="worldLifeOverlay"' in html
    assert 'id="stackchanCompanion"' in html
    assert "/web/world-life.js" in html and "web/world-life.js" in worker
    assert "/web/world-life.css" in html and "web/world-life.css" in worker
    life_source = (ROOT / "web" / "world-life.js").read_text(encoding="utf-8")
    assert "openHub" in life_source
    assert "openLivingPlace" in life_source
    assert "storyBeat" not in life_source
    assert 'id="roomExploreBtn"' not in html
    assert 'id="liuguangStationBtn"' not in html
    assert html.count(">故人动态</button>") == 2
    assert 'id="worldLifeBtn"' in html
    assert "renderMemory" in life_source
    assert "enableAutoStaging" in stage


def test_story_player_uses_speech_endpoint_and_has_cancellation():
    source = (ROOT / "web/story-stage.js").read_text(encoding="utf-8")
    assert "/api/world/tts" in source
    assert "this.controller?.abort()" in source
    assert "epoch === this.epoch && token === this.lineToken" in source
    assert "this.onLine(line)" in source
    assert "/api/device" not in source
    assert "/api/stackchan" not in source


def test_seven_specialists_use_unique_generated_fronts_and_keep_turnarounds():
    registry = json.loads((ROOT / "data/character_registry.json").read_text(encoding="utf-8"))["characters"]
    manifest = json.loads((ROOT / "assets/characters/designs/asset-manifest.json").read_text(encoding="utf-8"))
    source = json.loads((ROOT / "data/character_art_sources.json").read_text(encoding="utf-8"))
    worker = (ROOT / "sw.js").read_text(encoding="utf-8")
    expected = {"clockmaker", "display_officer", "treasure_keeper", "yangshi_lei_craftsman", "calligrapher_editor", "sculptor", "bronze_editor"}
    assert {item["id"] for item in manifest["characters"]} == expected
    assert {item["id"] for item in source["characters"]} == expected
    fronts = set()
    for item in manifest["characters"]:
        character = registry[item["id"]]
        front = item["views"]["front"]["file"]
        fronts.add(front)
        assert character["portrait"] == front
        assert set(character["portrait_states"].values()) == {front}
        assert front in worker
        assert character["design_sheet"] == item["sheet"]
        assert (ROOT / item["sheet"]).read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
        for view in ("front", "side", "back"):
            image = item["views"][view]
            assert character["portrait_views"][view] == image["file"]
            assert (ROOT / image["file"]).is_file()
            assert image["width"] == 512 and image["height"] == 768
            assert image["bounds"]["transparent"] > 100000
            assert image["bounds"]["top"] >= 16
            assert image["bounds"]["top"] + image["bounds"]["height"] <= 750
    assert len(fronts) == 7


def test_nine_galleries_have_distinct_complete_scene_assets_and_arrival_templates():
    scenes = json.loads((ROOT / "data/gallery_experience.json").read_text(encoding="utf-8"))["scenes"]
    galleries = json.loads((ROOT / "data/palace_museum_demo.json").read_text(encoding="utf-8"))["galleries"]
    assert set(scenes) == {gallery["id"] for gallery in galleries}
    assert len({scene["image"] for scene in scenes.values()}) == 9
    assert len({scene["source_sha256"] for scene in scenes.values()}) == 9
    worker = (ROOT / "sw.js").read_text(encoding="utf-8")
    for scene in scenes.values():
        assert scene["fit"] == "contain"
        assert 1.6 < scene["aspect_ratio"] <= 2.1
        assert scene["image"] in worker
        assert (ROOT / scene["image"]).is_file()
        assert hashlib.sha256((ROOT / scene["original"]).read_bytes()).hexdigest() == scene["source_sha256"]
        assert not scene["image"].endswith(".jpg")
        assert "palace-map" not in scene["image"]
        for key in ("first", "transition", "revisit"):
            assert len(scene["arrival"][key]) >= 2
    html = (ROOT / "index.html").read_text(encoding="utf-8")
    assert 'id="roomBackdrop"' in html
    assert "/web/visit-arrival.js" in html and "/web/visit-arrival.js" in worker
    assert "assets/scenes/palace-colonnade-v1.webp" not in worker
    css = (ROOT / "web/story-stage.css").read_text(encoding="utf-8")
    assert 'object-fit: contain' in css
    assert 'background: var(--scene-floor, #97a699);' in css
    assert 'palace-colonnade-v1.webp' not in css
