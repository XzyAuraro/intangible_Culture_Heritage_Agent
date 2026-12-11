"""Validate the static museum catalog, persona overlay, and PWA references."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Iterable

import yaml


ROOT = Path(__file__).resolve().parents[1]
PALACE_PATH = ROOT / "data" / "palace_museum_demo.json"
PERSONA_PATH = ROOT / "data" / "palace_persona_corpus.json"
CHARACTER_REGISTRY_PATH = ROOT / "data" / "character_registry.json"
WORLD_STORY_TEMPLATES_PATH = ROOT / "data" / "world_story_templates.json"
SOURCE_MANIFEST_PATH = ROOT / "data" / "source_manifest.json"
FACT_CARDS_PATH = ROOT / "data" / "palace_fact_cards.json"
BUILDING_HISTORY_PATH = ROOT / "data" / "building_history.json"
GALLERY_GAMEPLAY_PATH = ROOT / "data" / "gallery_gameplay.json"
CHARACTER_APPEARANCE_PATH = ROOT / "data" / "character_appearance.json"
CORPUS_MANIFEST_PATH = ROOT / "data" / "corpus_manifest.json"
MANIFEST_PATH = ROOT / "manifest.json"
INDEX_PATH = ROOT / "index.html"
SW_PATH = ROOT / "sw.js"
RENDER_PATH = ROOT / "render.yaml"

REQUIRED_GALLERY_FIELDS = (
    "id",
    "name",
    "zone",
    "summary",
    "source",
    "source_id",
    "persona",
    "x",
    "y",
)
REQUIRED_ARTIFACT_FIELDS = (
    "id",
    "title",
    "period",
    "image_hint",
    "description",
    "source",
    "source_id",
    "personaTrigger",
)


def _read_json(path: Path) -> Any:
    try:
        return json.loads(
            path.read_text(encoding="utf-8"),
            object_pairs_hook=_reject_duplicate_keys,
        )
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        raise ValueError(f"{path.relative_to(ROOT)}: invalid JSON: {exc}") from exc


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def _duplicates(values: Iterable[str]) -> set[str]:
    seen: set[str] = set()
    duplicates: set[str] = set()
    for value in values:
        if value in seen:
            duplicates.add(value)
        seen.add(value)
    return duplicates


def _require_fields(item: dict[str, Any], fields: Iterable[str], label: str) -> list[str]:
    errors: list[str] = []
    for field in fields:
        value = item.get(field)
        if value is None or value == "" or value == []:
            errors.append(f"{label}: missing required field {field}")
    return errors


def _local_reference_exists(reference: str) -> bool:
    if reference in {"./", "."}:
        return True
    path = reference.removeprefix("./").lstrip("/").split("?", 1)[0].split("#", 1)[0]
    return bool(path) and (ROOT / path).is_file()


def validate() -> list[str]:
    errors: list[str] = []
    palace = _read_json(PALACE_PATH)
    persona = _read_json(PERSONA_PATH)
    character_registry = _read_json(CHARACTER_REGISTRY_PATH)
    story_templates = _read_json(WORLD_STORY_TEMPLATES_PATH)
    source_manifest = _read_json(SOURCE_MANIFEST_PATH)
    fact_cards = _read_json(FACT_CARDS_PATH)
    building_history = _read_json(BUILDING_HISTORY_PATH)
    gallery_gameplay = _read_json(GALLERY_GAMEPLAY_PATH)
    character_appearance = _read_json(CHARACTER_APPEARANCE_PATH)
    corpus_manifest = _read_json(CORPUS_MANIFEST_PATH)
    manifest = _read_json(MANIFEST_PATH)

    museum = palace.get("museum")
    galleries = palace.get("galleries")
    if not isinstance(museum, dict):
        errors.append("palace_museum_demo.json: museum must be an object")
        museum = {}
    if not isinstance(galleries, list):
        errors.append("palace_museum_demo.json: galleries must be a list")
        galleries = []

    errors.extend(_require_fields(museum, ("id", "title", "opening"), "museum"))
    if not galleries:
        errors.append("palace_museum_demo.json: at least one gallery is required")
    route = museum.get("route")
    if not isinstance(route, list) or len(route) < 3:
        errors.append("palace_museum_demo.json: museum.route must contain at least three points")
        route = []
    for index, point in enumerate(route):
        if not isinstance(point, dict):
            errors.append(f"museum.route[{index}] must be an object")
            continue
        for coordinate in ("x", "y"):
            value = point.get(coordinate)
            if not isinstance(value, (int, float)) or not 0 <= value <= 100:
                errors.append(f"museum.route[{index}].{coordinate} must be 0..100")
    for branch_index, branch in enumerate(museum.get("branch_routes") or []):
        points = branch.get("points") if isinstance(branch, dict) else None
        if not isinstance(points, list) or len(points) < 2:
            errors.append(f"museum.branch_routes[{branch_index}] must have at least two points")

    gallery_ids: list[str] = []
    artifact_ids: list[str] = []
    all_gallery_personas: dict[str, dict[str, Any]] = {}
    all_artifacts: dict[str, dict[str, Any]] = {}
    source_ids: set[str] = set()

    for gallery_index, gallery in enumerate(galleries):
        if not isinstance(gallery, dict):
            errors.append(f"gallery[{gallery_index}]: must be an object")
            continue
        gallery_id = str(gallery.get("id") or f"gallery[{gallery_index}]")
        gallery_ids.append(gallery_id)
        source_ids.add(str(gallery.get("source_id") or ""))
        all_gallery_personas[gallery_id] = gallery.get("persona") or {}
        errors.extend(_require_fields(gallery, REQUIRED_GALLERY_FIELDS, gallery_id))
        errors.extend(
            _require_fields(
                gallery.get("persona") or {},
                ("name", "role", "voice"),
                f"{gallery_id}.persona",
            )
        )
        for coordinate in ("x", "y"):
            value = gallery.get(coordinate)
            if not isinstance(value, (int, float)) or not 0 <= value <= 100:
                errors.append(f"{gallery_id}: {coordinate} must be a number from 0 to 100")
        if not 28 <= float(gallery.get("x", 0)) <= 82:
            errors.append(f"{gallery_id}: x is outside the calibrated palace area")
        if not 12 <= float(gallery.get("y", 0)) <= 90:
            errors.append(f"{gallery_id}: y is outside the calibrated palace area")

        artifacts = gallery.get("artifacts")
        if not isinstance(artifacts, list) or not artifacts:
            errors.append(f"{gallery_id}: artifacts must be a non-empty list")
            continue
        for artifact_index, artifact in enumerate(artifacts):
            if not isinstance(artifact, dict):
                errors.append(f"{gallery_id}.artifacts[{artifact_index}]: must be an object")
                continue
            artifact_id = str(artifact.get("id") or f"artifact[{artifact_index}]")
            artifact_ids.append(artifact_id)
            source_ids.add(str(artifact.get("source_id") or ""))
            all_artifacts[artifact_id] = artifact
            errors.extend(_require_fields(artifact, REQUIRED_ARTIFACT_FIELDS, artifact_id))
            trigger = artifact.get("personaTrigger") or {}
            persona_spec = trigger.get("persona") or {}
            errors.extend(
                _require_fields(
                    persona_spec,
                    ("name", "role", "voice"),
                    f"{artifact_id}.personaTrigger.persona",
                )
            )

    if not artifact_ids:
        errors.append("palace_museum_demo.json: at least one artifact is required")
    for duplicate in sorted(_duplicates(gallery_ids)):
        errors.append(f"palace_museum_demo.json: duplicate gallery id {duplicate}")
    for duplicate in sorted(_duplicates(artifact_ids)):
        errors.append(f"palace_museum_demo.json: duplicate artifact id {duplicate}")
    numeric_route_orders = [
        gallery.get("route_order")
        for gallery in galleries
        if isinstance(gallery, dict) and isinstance(gallery.get("route_order"), int)
    ]
    if len(numeric_route_orders) != len(set(numeric_route_orders)):
        errors.append("palace_museum_demo.json: route_order values must be unique")
    if sorted(numeric_route_orders) != list(range(1, len(numeric_route_orders) + 1)):
        errors.append("palace_museum_demo.json: main route orders must be consecutive from 1")

    gameplay_galleries = gallery_gameplay.get("galleries") or {}
    building_galleries = building_history.get("galleries") or {}
    if set(gameplay_galleries) != set(gallery_ids):
        errors.append("gallery_gameplay.json: gallery ids must match palace galleries")
    if set(building_galleries) != set(gallery_ids):
        errors.append("building_history.json: gallery ids must match palace galleries")
    for gallery_id, game in gameplay_galleries.items():
        if not isinstance(game, dict):
            errors.append(f"gallery_gameplay.{gallery_id}: must be an object")
            continue
        errors.extend(
            _require_fields(
                game,
                ("chapter", "mission", "reward", "accent", "hotspots"),
                f"gallery_gameplay.{gallery_id}",
            )
        )
        for hotspot in game.get("hotspots") or []:
            artifact_id = hotspot.get("artifact_id") if isinstance(hotspot, dict) else None
            if artifact_id not in artifact_ids:
                errors.append(
                    f"gallery_gameplay.{gallery_id}: unknown hotspot artifact {artifact_id}"
                )
    for gallery_id, building in building_galleries.items():
        if not isinstance(building, dict):
            errors.append(f"building_history.{gallery_id}: must be an object")
            continue
        errors.extend(
            _require_fields(
                building,
                (
                    "building_name",
                    "space_type",
                    "historical_uses",
                    "current_exhibition",
                    "source_ids",
                    "answer_boundary",
                ),
                f"building_history.{gallery_id}",
            )
        )

    appearances = character_appearance.get("characters") or {}
    for character_id, character in (character_registry.get("characters") or {}).items():
        if character.get("can_speak") and character_id not in appearances:
            errors.append(
                f"character_appearance.json: missing speaking character {character_id}"
            )

    persona_galleries = persona.get("gallery_personas")
    persona_artifacts = persona.get("artifact_updates")
    artifact_aliases = persona.get("artifact_aliases", {})
    institution_personas = persona.get("institution_personas", {})
    if not isinstance(persona_galleries, dict):
        errors.append("palace_persona_corpus.json: gallery_personas must be an object")
        persona_galleries = {}
    if not isinstance(persona_artifacts, dict):
        errors.append("palace_persona_corpus.json: artifact_updates must be an object")
        persona_artifacts = {}
    if not isinstance(artifact_aliases, dict):
        errors.append("palace_persona_corpus.json: artifact_aliases must be an object")
        artifact_aliases = {}
    if not isinstance(institution_personas, dict):
        errors.append("palace_persona_corpus.json: institution_personas must be an object")
        institution_personas = {}

    canonical_roles = {
        "qianlong": ("乾隆皇帝", "qianlong"),
        "neiwufu_manager": ("内务府总管", "neiwufu"),
        "zaobanchu_officer": ("造办处总管", "zaobanchu"),
    }
    for role_key, (expected_name, portrait_key) in canonical_roles.items():
        role = institution_personas.get(role_key)
        if not isinstance(role, dict):
            errors.append(f"palace_persona_corpus.json: missing institution persona {role_key}")
            continue
        errors.extend(
            _require_fields(
                role,
                (
                    "name",
                    "role",
                    "voice",
                    "identity",
                    "stance",
                    "knowledge_focus",
                    "interaction_rules",
                    "boundaries",
                    "source_basis",
                    "explanation_moves",
                    "portrait_key",
                ),
                f"institution_personas.{role_key}",
            )
        )
        if role.get("name") != expected_name:
            errors.append(
                f"institution_personas.{role_key}: expected name {expected_name!r}, got {role.get('name')!r}"
            )
        if role.get("portrait_key") != portrait_key:
            errors.append(
                f"institution_personas.{role_key}: expected portrait_key {portrait_key!r}"
            )
        portrait_path = ROOT / "assets" / "characters" / {
            "qianlong": "qianlong.svg",
            "neiwufu": "neiwufu-manager.svg",
            "zaobanchu": "zaobanchu-officer.svg",
        }[portrait_key]
        if not portrait_path.is_file():
            errors.append(f"institution_personas.{role_key}: missing portrait {portrait_path.name}")

    obsolete_persona_names = {
        "紫禁城宫城主人",
        "宫殿主人",
        "清代皇帝",
        "雍正皇帝",
        "乾隆朝鉴藏宝臣",
        "造办处钟表匠",
        "内廷西洋钟表通事",
        "内廷礼制官",
        "清宫家具主人",
        "内廷起居注官",
        "清宫家具陈设官",
    }
    for gallery_id, gallery_persona in all_gallery_personas.items():
        if gallery_persona.get("name") in obsolete_persona_names:
            errors.append(f"{gallery_id}.persona: obsolete persona name {gallery_persona.get('name')!r}")
    for artifact_id, artifact in all_artifacts.items():
        name = ((artifact.get("personaTrigger") or {}).get("persona") or {}).get("name")
        if name in obsolete_persona_names:
            errors.append(f"{artifact_id}.personaTrigger.persona: obsolete persona name {name!r}")
    for gallery_id, gallery_persona in persona_galleries.items():
        if isinstance(gallery_persona, dict) and gallery_persona.get("name") in obsolete_persona_names:
            errors.append(f"gallery_personas.{gallery_id}: obsolete persona name")
    for artifact_id, artifact_update in persona_artifacts.items():
        name = ((artifact_update or {}).get("persona") or {}).get("name")
        if name in obsolete_persona_names:
            errors.append(f"artifact_updates.{artifact_id}: obsolete persona name {name!r}")

    for gallery_id in sorted(set(persona_galleries) - set(gallery_ids)):
        errors.append(f"palace_persona_corpus.json: unknown gallery {gallery_id}")
    for artifact_id in sorted(set(persona_artifacts) - set(artifact_ids)):
        errors.append(f"palace_persona_corpus.json: unknown artifact update {artifact_id}")
    for artifact_id in sorted(set(artifact_aliases) - set(artifact_ids)):
        errors.append(f"palace_persona_corpus.json: unknown artifact alias {artifact_id}")
    for gallery_id in sorted(set(gallery_ids) - set(persona_galleries)):
        errors.append(f"palace_persona_corpus.json: missing gallery persona {gallery_id}")
    for artifact_id in sorted(set(artifact_ids) - set(persona_artifacts)):
        errors.append(f"palace_persona_corpus.json: missing artifact update {artifact_id}")

    characters = (
        character_registry.get("characters")
        if isinstance(character_registry, dict)
        else None
    )
    alias_to_id = (
        character_registry.get("alias_to_id")
        if isinstance(character_registry, dict)
        else None
    )
    if not isinstance(characters, dict) or not characters:
        errors.append("character_registry.json: characters must be a non-empty object")
        characters = {}
    if not isinstance(alias_to_id, dict) or not alias_to_id:
        errors.append("character_registry.json: alias_to_id must be a non-empty object")
        alias_to_id = {}
    referenced_persona_names = set()
    for gallery in galleries:
        if not isinstance(gallery, dict):
            continue
        referenced_persona_names.add(((gallery.get("persona") or {}).get("name")))
        for artifact in gallery.get("artifacts") or []:
            referenced_persona_names.add(
                ((((artifact or {}).get("personaTrigger") or {}).get("persona") or {}).get("name"))
            )
    for name in sorted(value for value in referenced_persona_names if value):
        if name not in alias_to_id:
            errors.append(f"character_registry.json: missing alias for persona {name!r}")
        elif alias_to_id[name] not in characters:
            errors.append(
                f"character_registry.json: alias {name!r} points to unknown character {alias_to_id[name]!r}"
            )
    for character_id, character in characters.items():
        if not isinstance(character, dict):
            errors.append(f"character_registry.json: {character_id} must be an object")
            continue
        errors.extend(
            _require_fields(
                character,
                (
                    "name",
                    "role",
                    "goal",
                    "stance",
                    "knowledge_scope",
                    "boundaries",
                    "correction_policy",
                    "voice",
                    "can_speak",
                ),
                f"characters.{character_id}",
            )
        )
        portrait = character.get("portrait")
        if portrait and not _local_reference_exists(str(portrait)):
            errors.append(f"character_registry.json: missing portrait {portrait}")
        for state_name, state_asset in (character.get("portrait_states") or {}).items():
            if not _local_reference_exists(str(state_asset)):
                errors.append(
                    f"character_registry.json: missing portrait state {character_id}.{state_name}"
                )

    fact_artifacts = (
        fact_cards.get("artifacts")
        if isinstance(fact_cards, dict)
        else None
    )
    source_ids = set((source_manifest.get("sources") or {}).keys())
    if not isinstance(fact_artifacts, dict) or not fact_artifacts:
        errors.append("palace_fact_cards.json: artifacts must be a non-empty object")
        fact_artifacts = {}
    fact_gallery_ids = fact_cards.get("gallery_ids")
    if not isinstance(fact_gallery_ids, list) or set(fact_gallery_ids) != set(gallery_ids):
        errors.append("palace_fact_cards.json: gallery_ids must cover every gallery")
    missing_cards = sorted(set(artifact_ids) - set(fact_artifacts))
    unexpected_cards = sorted(set(fact_artifacts) - set(artifact_ids))
    if missing_cards:
        errors.append(
            "palace_fact_cards.json: missing artifact cards "
            + ", ".join(missing_cards)
        )
    if unexpected_cards:
        errors.append(
            "palace_fact_cards.json: unknown artifact cards "
            + ", ".join(unexpected_cards)
        )
    for artifact_id, card in fact_artifacts.items():
        if artifact_id not in artifact_ids:
            errors.append(
                f"palace_fact_cards.json: unknown artifact {artifact_id}"
            )
            continue
        if not isinstance(card, dict):
            errors.append(f"palace_fact_cards.json: {artifact_id} must be an object")
            continue
        errors.extend(
            _require_fields(
                card,
                (
                    "scope_type",
                    "evidence_level",
                    "title",
                    "claims",
                    "unsupported_patterns",
                    "safe_fallback",
                ),
                f"fact_cards.{artifact_id}",
            )
        )
        for pattern in card.get("unsupported_patterns") or []:
            try:
                re.compile(str(pattern))
            except re.error as exc:
                errors.append(
                    f"palace_fact_cards.json: {artifact_id} invalid pattern {pattern!r}: {exc}"
                )
        for claim in card.get("claims") or []:
            if not isinstance(claim, dict):
                errors.append(
                    f"palace_fact_cards.json: {artifact_id} claim must be an object"
                )
                continue
            errors.extend(
                _require_fields(
                    claim,
                    ("id", "text", "status", "source_ids"),
                    f"fact_cards.{artifact_id}.claim",
                )
            )
            if claim.get("status") not in {"verified", "source-scoped"}:
                errors.append(
                    f"palace_fact_cards.json: {artifact_id} claim has invalid status"
                )
            for source_id in claim.get("source_ids") or []:
                if source_id not in source_ids:
                    errors.append(
                        f"palace_fact_cards.json: {artifact_id} references unknown source {source_id}"
                    )

    story_scenes = (
        story_templates.get("scenes")
        if isinstance(story_templates, dict)
        else None
    )
    gallery_artifacts = {
        gallery.get("id"): {
            artifact.get("id")
            for artifact in gallery.get("artifacts") or []
            if isinstance(artifact, dict)
        }
        for gallery in galleries
        if isinstance(gallery, dict)
    }
    if not isinstance(story_scenes, dict) or not story_scenes:
        errors.append("world_story_templates.json: scenes must be a non-empty object")
        story_scenes = {}
    for scene_id, scene in story_scenes.items():
        if not isinstance(scene, dict):
            errors.append(f"world_story_templates.json: scene {scene_id} must be an object")
            continue
        errors.extend(
            _require_fields(
                scene,
                ("chapter_id", "title", "actors", "initial_activity", "objective", "beats", "max_beats"),
                f"story_scenes.{scene_id}",
            )
        )
        for character_id in scene.get("actors") or []:
            if character_id not in characters:
                errors.append(
                    f"world_story_templates.json: {scene_id} references unknown character {character_id}"
                )
        if scene.get("entry_gallery") and scene["entry_gallery"] not in gallery_ids:
            errors.append(
                f"world_story_templates.json: {scene_id} references unknown gallery {scene['entry_gallery']}"
            )
        if len(scene.get("beats") or []) > int(scene.get("max_beats") or 0):
            errors.append(
                f"world_story_templates.json: {scene_id} has more beats than max_beats"
            )
        if scene.get("status") != "implemented":
            errors.append(f"world_story_templates.json: {scene_id} must be playable")
        story_graph = scene.get("story_graph")
        if not isinstance(story_graph, dict) or not story_graph:
            errors.append(f"world_story_templates.json: {scene_id} missing story_graph")
            continue
        start_beat = scene.get("start_beat")
        if start_beat not in story_graph:
            errors.append(f"world_story_templates.json: {scene_id} has invalid start_beat")
        scene_actors = set(scene.get("actors") or [])
        gallery_artifact_ids = gallery_artifacts.get(scene.get("entry_gallery"), set())
        for beat_id, beat in story_graph.items():
            if not isinstance(beat, dict):
                errors.append(f"world_story_templates.json: {scene_id}.{beat_id} must be an object")
                continue
            errors.extend(
                _require_fields(
                    beat,
                    ("ambient", "lines", "choices"),
                    f"story_scenes.{scene_id}.story_graph.{beat_id}",
                )
            )
            for line in beat.get("lines") or []:
                if not isinstance(line, dict) or not line.get("text"):
                    errors.append(
                        f"world_story_templates.json: {scene_id}.{beat_id} has an invalid line"
                    )
                    continue
                character_id = line.get("character_id")
                if character_id not in scene_actors or character_id not in characters:
                    errors.append(
                        f"world_story_templates.json: {scene_id}.{beat_id} speaker {character_id!r} is not an active character"
                    )
            choices = beat.get("choices") or []
            if not choices:
                errors.append(f"world_story_templates.json: {scene_id}.{beat_id} has no choices")
            for choice in choices:
                if not isinstance(choice, dict) or not choice.get("label"):
                    errors.append(
                        f"world_story_templates.json: {scene_id}.{beat_id} has an invalid choice"
                    )
                    continue
                next_beat = choice.get("next")
                action = choice.get("action")
                if next_beat and next_beat not in story_graph:
                    errors.append(
                        f"world_story_templates.json: {scene_id}.{beat_id} links to unknown beat {next_beat}"
                    )
                if not next_beat and action not in {"open_evidence", "ask", "close"}:
                    errors.append(
                        f"world_story_templates.json: {scene_id}.{beat_id} has no next beat or valid action"
                    )
                artifact_id = choice.get("artifact_id")
                if artifact_id and artifact_id not in gallery_artifact_ids:
                    errors.append(
                        f"world_story_templates.json: {scene_id}.{beat_id} references unknown artifact {artifact_id}"
                    )

    sources = source_manifest.get("sources") if isinstance(source_manifest, dict) else None
    if not isinstance(sources, dict) or not sources:
        errors.append("source_manifest.json: sources must be a non-empty object")
        sources = {}
    for source_id in sorted(source_ids - set(sources)):
        errors.append(f"source_manifest.json: missing source {source_id}")
    for source_id, source in sources.items():
        if not isinstance(source, dict):
            errors.append(f"source_manifest.json: {source_id} must be an object")
            continue
        errors.extend(
            _require_fields(
                source,
                ("publisher", "title", "url", "verification_status"),
                f"source_manifest.{source_id}",
            )
        )
        if not str(source.get("url") or "").startswith("https://"):
            errors.append(f"source_manifest.{source_id}: url must use HTTPS")

    if corpus_manifest.get("distribution_policy") != "local-only":
        errors.append("corpus_manifest.json: distribution_policy must be local-only")
    corpus_files = corpus_manifest.get("files")
    if not isinstance(corpus_files, list) or not corpus_files:
        errors.append("corpus_manifest.json: files must be a non-empty list")
    else:
        for item in corpus_files:
            if not isinstance(item, dict):
                errors.append("corpus_manifest.json: file entry must be an object")
                continue
            if item.get("redistributable") is not False:
                errors.append(
                    f"corpus_manifest.json: {item.get('path')} must be non-redistributable until licensed"
                )
            if item.get("license_status") not in {"unknown", "licensed", "public-domain"}:
                errors.append(
                    f"corpus_manifest.json: {item.get('path')} has invalid license status"
                )

    icons = manifest.get("icons")
    if not isinstance(icons, list) or not icons:
        errors.append("manifest.json: icons must be a non-empty list")
    else:
        for icon in icons:
            source = str((icon or {}).get("src") or "")
            if not source or not _local_reference_exists(source):
                errors.append(f"manifest.json: missing local icon {source!r}")
    if manifest.get("start_url") != "./":
        errors.append("manifest.json: start_url should be ./")

    try:
        index_source = INDEX_PATH.read_text(encoding="utf-8")
    except OSError as exc:
        errors.append(f"index.html: cannot read: {exc}")
        index_source = ""
    for reference in re.findall(r"""(?:src|href)=["'](/[^"'?#]+)""", index_source):
        if not _local_reference_exists(reference):
            errors.append(f"index.html: missing local asset {reference}")
    if "<style>" in index_source or "<script>" in index_source:
        errors.append("index.html: inline style and script blocks are not allowed")

    try:
        sw_source = SW_PATH.read_text(encoding="utf-8")
    except OSError as exc:
        errors.append(f"sw.js: cannot read: {exc}")
        sw_source = ""
    asset_lists = re.findall(
        r"const\s+(?:CRITICAL_ASSETS|OPTIONAL_ASSETS|STATIC_ASSETS)\s*=\s*\[(.*?)\];",
        sw_source,
        flags=re.S,
    )
    if not asset_lists:
        errors.append("sw.js: precache asset list not found")
    else:
        for asset_list in asset_lists:
            for reference in re.findall(r"""["']([^"']+)["']""", asset_list):
                if not _local_reference_exists(reference):
                    errors.append(f"sw.js: missing precached asset {reference}")

    try:
        render = yaml.safe_load(RENDER_PATH.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        errors.append(f"render.yaml: invalid YAML: {exc}")
        render = {}
    services = render.get("services") if isinstance(render, dict) else None
    if not isinstance(services, list) or len(services) != 1:
        errors.append("render.yaml: expected one service")
    else:
        service = services[0] or {}
        if service.get("healthCheckPath") != "/api/health":
            errors.append("render.yaml: healthCheckPath must be /api/health")
        env = {
            item.get("key"): item.get("value")
            for item in service.get("envVars", [])
            if isinstance(item, dict)
        }
        if str(env.get("TRUST_PROXY_HEADERS", "")).lower() != "true":
            errors.append("render.yaml: TRUST_PROXY_HEADERS must be true")
        if "ALLOWED_ORIGINS" in env and "*" in str(env["ALLOWED_ORIGINS"]):
            errors.append("render.yaml: ALLOWED_ORIGINS must not contain *")

    return errors


def main() -> int:
    try:
        errors = validate()
    except ValueError as exc:
        print(f"ERROR: {exc}")
        return 1
    if errors:
        print(f"Data validation failed with {len(errors)} error(s):")
        for error in errors:
            print(f"- {error}")
        return 1
    print(
        "Data validation passed: gallery/artifact counts, persona overlay, sources, "
        "PWA assets, corpus policy, and Render config are consistent."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
