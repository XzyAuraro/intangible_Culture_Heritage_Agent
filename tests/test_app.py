import asyncio
import json
import os
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

import app as application
from palace_services.agent_runtime import build_turn_candidates
from palace_services.ai import AICircuitOpenError
from palace_services.director import scene_actions, validate_scene_action
from palace_services.facts import fact_card_for, ground_with_fact_card
from palace_services.memory import (
    apply_memory_events,
    build_answer_memory,
    character_memory_brief,
    detect_user_signals,
    retrieve_character_memory,
    retrieve_visit_memory,
    visit_memory_brief,
)


class PalaceAppTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_db_path = application.STATE_DB_PATH
        application.STATE_DB_PATH = Path(self.temp_dir.name) / "state.db"
        application.init_state_db()
        self.saved_tts_locks = application._tts_locks.copy()
        application._tts_locks.clear()
        application._tts_semaphore = None
        application.reset_palace_cache()
        application.reset_ai_circuit_breaker()
        self.client = TestClient(application.app)

    def tearDown(self):
        application.STATE_DB_PATH = self.original_db_path
        application.reset_palace_cache()
        application._tts_locks.clear()
        application._tts_locks.update(self.saved_tts_locks)
        application._tts_semaphore = None
        application.reset_ai_circuit_breaker()
        self.temp_dir.cleanup()

    def test_playback_can_clear_current_speaker_without_losing_location(self):
        self.client.post("/api/world/state", json={
            "session_id": "speaker-clear", "gallery_id": "ceramics",
            "artifact_id": "song_ceramic", "current_speaker": "tang_ying",
        })
        updated = self.client.post("/api/world/state", json={
            "session_id": "speaker-clear", "current_speaker": None,
            "playback": {"status": "interrupted", "line_id": None},
        }).json()
        self.assertIsNone(updated["current_speaker"])
        self.assertEqual(updated["artifact_id"], "song_ceramic")

    def test_state_connection_is_closed_after_transaction(self):
        with application.state_connection() as connection:
            connection.execute("SELECT 1")
        with self.assertRaises(sqlite3.ProgrammingError) as error:
            connection.execute("SELECT 1")
        self.assertIn("closed", str(error.exception))

    def test_health_and_palace_data(self):
        health = self.client.get("/api/health")
        self.assertEqual(health.status_code, 200)
        self.assertEqual(health.json()["state_store"], "sqlite")

        app_js = self.client.get("/web/app.js")
        app_css = self.client.get("/web/styles.css")
        self.assertEqual(app_js.status_code, 200)
        self.assertEqual(app_css.status_code, 200)
        self.assertEqual(app_js.headers["content-type"].split(";")[0], "text/javascript")

        palace = self.client.get("/api/palace")
        self.assertEqual(palace.status_code, 200)
        galleries = palace.json()["galleries"]
        self.assertTrue(galleries)
        self.assertEqual(len({gallery["id"] for gallery in galleries}), len(galleries))
        self.assertEqual(
            palace.json()["world_local_actors"]["original_display"],
            "display_officer",
        )
        self.assertEqual(palace.json()["world_intro"]["world_name"], "留光境")
        self.assertEqual(
            palace.json()["world_intro"]["transition"]["realm_image"],
            "assets/intro/liuguang-realm-fast.webp",
        )
        self.assertEqual(
            palace.json()["character_registry"]["characters"]["treasure_keeper"]["appearance"]["portrait_version"],
            "treasure_keeper-q-v1.webp",
        )
        self.assertEqual(
            palace.json()["gallery_gameplay"]["galleries"]["calligraphy"]["chapter"],
            "纸上留痕",
        )
        self.assertEqual(
            palace.json()["building_history"]["galleries"]["clocks"]["building_name"],
            "奉先殿",
        )
        self.assertEqual(
            palace.json()["world_life"]["stories"]["qianlong_mind"]["title"],
            "百年之后，谁解朕意",
        )
        self.assertEqual(
            palace.json()["world_life"]["residences"][-1]["name"],
            "留光驿",
        )

    def test_local_deepseek_config_does_not_override_server_environment(self):
        root = Path(self.temp_dir.name)
        (root / ".env.local").write_text("CULTURE_AGENT_DASHSCOPE_API_KEY=legacy-test-key\n", encoding="utf-8")
        (root / ".env.deepseek.local").write_text(
            'DEEPSEEK_API_KEY="local-test-key"\nDEEPSEEK_MODEL=deepseek-flash\n', encoding="utf-8",
        )
        with patch.object(application, "ROOT", root), patch.dict(os.environ, {"DEEPSEEK_API_KEY": "server-test-key"}, clear=True):
            application.load_local_env()
            self.assertEqual(os.environ["DEEPSEEK_API_KEY"], "server-test-key")
            self.assertEqual(os.environ["DEEPSEEK_MODEL"], "deepseek-flash")
            self.assertEqual(os.environ["CULTURE_AGENT_DASHSCOPE_API_KEY"], "legacy-test-key")

    def test_local_preview_styles_and_shell_do_not_use_http_cache(self):
        for path in ("/", "/index.html", "/sw.js", "/web/app.js", "/web/story-stage.css"):
            response = self.client.get(f"http://127.0.0.1{path}")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers.get("Cache-Control"), "no-store")
        self.assertNotEqual(self.client.get("https://museum.example/web/app.js").headers.get("Cache-Control"), "no-store")

    def test_production_static_assets_are_cacheable_at_the_cdn(self):
        frontend = self.client.get("https://museum.example/web/app.js")
        self.assertIn("public", frontend.headers["Cache-Control"])
        self.assertEqual(frontend.headers["CDN-Cache-Control"], frontend.headers["Cache-Control"])

        image = self.client.get("https://museum.example/assets/palace-map-generated.webp")
        self.assertEqual(image.status_code, 200)
        self.assertIn("max-age=604800", image.headers["Cache-Control"])
        self.assertIn("stale-while-revalidate=86400", image.headers["Cache-Control"])

        worker = self.client.get("https://museum.example/sw.js")
        self.assertEqual(worker.headers["Cache-Control"], "no-cache, must-revalidate")
        missing = self.client.get("https://museum.example/assets/not-a-packaged-image.webp")
        self.assertEqual(missing.status_code, 404)
        self.assertNotIn("CDN-Cache-Control", missing.headers)

    def test_shared_network_devices_rate_limit_by_session(self):
        with patch.dict(os.environ, {"STATE_RATE_LIMIT_PER_MINUTE": "1"}):
            first = self.client.post(
                "/api/world/state",
                headers={"X-Session-ID": "visitor-a"},
                json={"session_id": "visitor-a", "gallery_id": "ceramics"},
            )
            second = self.client.post(
                "/api/world/state",
                headers={"X-Session-ID": "visitor-b"},
                json={"session_id": "visitor-b", "gallery_id": "clocks"},
            )
            repeat = self.client.post(
                "/api/world/state",
                headers={"X-Session-ID": "visitor-a"},
                json={"session_id": "visitor-a", "gallery_id": "treasures"},
            )
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(repeat.status_code, 429)

    def test_story_opening_accepts_four_audio_lines_but_stays_bounded(self):
        turns = [{"speaker_id": "stackchan", "text": "我们到了。"},
                 {"speaker_id": "qianlong", "text": "这是何物？"}] * 2
        with patch.object(application, "synthesize_with_timeout", new=AsyncMock(return_value="/static/test.mp3")) as speech:
            response = self.client.post("/api/world/tts", json={"turns": turns})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "ready")
        self.assertEqual(speech.await_count, 4)
        self.assertEqual(self.client.post("/api/world/tts", json={"turns": turns + turns[:1]}).status_code, 422)

    def test_shared_network_rate_limit_retains_an_aggregate_ceiling(self):
        with patch.dict(os.environ, {"STATE_RATE_LIMIT_PER_MINUTE": "1"}):
            statuses = [
                self.client.post("/api/world/state", headers={"X-Session-ID": f"visitor-{i}"},
                                 json={"session_id": f"visitor-{i}", "gallery_id": "ceramics"}).status_code
                for i in range(21)
            ]
        self.assertEqual(statuses, [200] * 20 + [429])

    def test_edge_tts_transient_failure_is_retried(self):
        attempts = 0

        class FakeCommunicate:
            def __init__(self, text, voice):
                self.text = text
                self.voice = voice

            async def save(self, path):
                nonlocal attempts
                attempts += 1
                if attempts == 1:
                    raise RuntimeError("temporary edge failure")
                Path(path).write_bytes(b"ID3-retry-fixture")

        audio_dir = Path(self.temp_dir.name) / "audio"
        audio_dir.mkdir()
        with (
            patch.object(application, "AUDIO_DIR", audio_dir),
            patch.object(application.edge_tts, "Communicate", FakeCommunicate),
            patch.dict(os.environ, {"TTS_SYNTHESIS_RETRIES": "2"}),
        ):
            result = asyncio.run(application.synthesize("重试测试", "zh-CN-YunxiNeural"))
        self.assertEqual(attempts, 2)
        self.assertTrue(result.startswith("/static/response_"))

    def test_unknown_ids_return_404(self):
        state = self.client.post(
            "/api/web/state",
            json={"gallery_id": "unknown", "artifact_id": "unknown"},
        )
        self.assertEqual(state.status_code, 404)

        search = self.client.get(
            "/api/palace/search",
            params={"q": "钟表", "gallery_id": "clocks", "artifact_id": "wrong"},
        )
        self.assertEqual(search.status_code, 404)

    def test_web_state_is_isolated_by_session(self):
        first = self.client.post(
            "/api/web/state",
            json={
                "session_id": "visitor-a",
                "gallery_id": "clocks",
                "artifact_id": "automaton_clock",
                "view": "detail",
            },
        )
        second = self.client.post(
            "/api/web/state",
            json={
                "session_id": "visitor-b",
                "gallery_id": "ceramics",
                "artifact_id": "song_ceramic",
                "view": "detail",
            },
        )
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)

        state_a = self.client.get(
            "/api/web/state",
            params={"session_id": "visitor-a"},
        ).json()
        state_b = self.client.get(
            "/api/web/state",
            params={"session_id": "visitor-b"},
        ).json()
        self.assertEqual(state_a["gallery_id"], "clocks")
        self.assertEqual(state_b["gallery_id"], "ceramics")
        self.assertNotEqual(state_a["event_id"], state_b["event_id"])

    def test_character_registry_is_joined_into_palace_personas(self):
        palace = self.client.get("/api/palace").json()
        galleries = {gallery["id"]: gallery for gallery in palace["galleries"]}
        self.assertEqual(galleries["ceramics"]["persona"]["character_id"], "tang_ying")
        self.assertEqual(galleries["ceramics"]["persona"]["name"], "唐英")
        self.assertEqual(galleries["bronzes"]["persona"]["character_id"], "bronze_editor")
        self.assertTrue(galleries["bronzes"]["persona"]["goal"])
        self.assertTrue(galleries["bronzes"]["persona"]["knowledge_scope"])

    def test_world_state_persists_events_and_is_isolated(self):
        first = self.client.post(
            "/api/world/state",
            json={
                "session_id": "world-a",
                "scene_id": "ceramics-chapter",
                "gallery_id": "ceramics",
                "artifact_id": "qing_imperial_porcelain",
                "story_beat": "tang_ying_intro",
                "question": "这件也是唐英亲手做的吗？",
                "correction": "督陶与亲手制器需要区分。",
                "relationship_character_id": "tang_ying",
                "relationship_delta": 1,
                "event": {
                    "type": "user_question",
                    "text": "这件也是唐英亲手做的吗？",
                    "character_id": "tang_ying",
                },
            },
        )
        second = self.client.post(
            "/api/world/state",
            json={
                "session_id": "world-b",
                "scene_id": "clocks-chapter",
                "gallery_id": "clocks",
                "artifact_id": "automaton_clock",
                "story_beat": "idle",
            },
        )
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)

        state_a = self.client.get(
            "/api/world/state",
            params={"session_id": "world-a"},
        ).json()
        state_b = self.client.get(
            "/api/world/state",
            params={"session_id": "world-b"},
        ).json()
        self.assertEqual(state_a["scene_id"], "ceramics-chapter")
        self.assertEqual(state_a["story_beat"], "tang_ying_intro")
        self.assertEqual(state_a["relationships"]["tang_ying"]["score"], 2)
        self.assertEqual(state_a["event_log"][-1]["type"], "user_question")
        self.assertEqual(state_b["gallery_id"], "clocks")
        self.assertEqual(state_b["event_log"], [])

        reset = self.client.delete(
            "/api/world/state",
            params={"session_id": "world-a"},
        )
        self.assertEqual(reset.status_code, 200)
        self.assertFalse(reset.json()["active"])
        self.assertFalse(
            self.client.get(
                "/api/world/state",
                params={"session_id": "world-a"},
            ).json()["active"]
        )

    def test_world_state_keeps_progress_for_each_story_chapter(self):
        response = self.client.post(
            "/api/world/state",
            json={
                "session_id": "multi-chapter",
                "scene_id": "clocks-chapter",
                "gallery_id": "clocks",
                "artifact_id": "automaton_clock",
                "story_beat": "briefing",
                "story_progress": {
                    "clocks-chapter": "briefing",
                    "calligraphy-chapter": "artifact_choice",
                },
            },
        )
        self.assertEqual(response.status_code, 200)
        state = response.json()
        self.assertEqual(state["version"], application.WORLD_STATE_VERSION)
        self.assertEqual(state["story_progress"]["clocks-chapter"], "briefing")
        self.assertEqual(
            state["story_progress"]["calligraphy-chapter"],
            "artifact_choice",
        )

    def test_world_memory_is_injected_into_prompts(self):
        gallery = application.find_gallery("ceramics")
        artifact = application.find_artifact(gallery, "qing_imperial_porcelain")
        bundle = {
            "museum": application.load_palace()["museum"],
            "gallery": gallery,
            "artifact": artifact,
            "contexts": application.retrieve_palace_contexts("御用瓷", gallery, artifact),
            "world_state": {
                "active": True,
                "story_beat": "correction",
                "question_log": [{"text": "这是否由唐英亲手制作？"}],
                "choice_log": [{"text": "请唐英讲解"}],
                "correction_log": [{"text": "督陶不等于亲手制器。"}],
                "relationships": {"tang_ying": {"score": 3}},
            },
        }
        messages = application.build_palace_prompt("继续讲讲", bundle, "chat", 3)
        self.assertIn("世界记忆", messages[0]["content"])
        self.assertIn("世界记忆", messages[1]["content"])
        self.assertIn("督陶不等于亲手制器", messages[1]["content"])
        self.assertIn("资料不足", messages[0]["content"])
        self.assertIn("纠错规则", messages[1]["content"])
        self.assertIn("恶意辱骂", messages[0]["content"])

    def test_named_character_routes_answer_to_registered_speaker(self):
        with (
            patch.object(application, "call_palace_llm", side_effect=RuntimeError("offline")),
            patch.object(application, "synthesize_with_timeout", new=AsyncMock(return_value="")),
        ):
            response = self.client.post(
                "/api/palace/chat",
                json={
                    "question": "唐英，你怎么看这件御用瓷的分工？",
                    "gallery_id": "ceramics",
                    "artifact_id": "qing_imperial_porcelain",
                    "mode": "chat",
                    "session_id": "named-role",
                },
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["persona"]["character_id"], "tang_ying")
        self.assertEqual(response.json()["persona"]["name"], "唐英")

    def test_world_turn_is_structured_and_uses_scene_etiquette(self):
        response = self.client.post(
            "/api/world/turn",
            json={
                "session_id": "world-turn-a",
                "event_type": "location_enter",
                "gallery_id": "ceramics",
                "artifact_id": "qing_imperial_porcelain",
                "channel_id": "stackchan",
            },
        )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertGreaterEqual(len(body["turns"]), 2)
        speakers = [turn["speaker_id"] for turn in body["turns"]]
        self.assertIn("qianlong", speakers)
        self.assertIn("tang_ying", speakers)
        local_turn = next(turn for turn in body["turns"] if turn["speaker_id"] == "tang_ying")
        self.assertTrue(local_turn["etiquette"]["bow"])
        self.assertEqual(local_turn["channel_id"], "stackchan")
        self.assertNotEqual(local_turn["speaker_id"], local_turn["channel_id"])

    def test_world_turn_routes_named_question_and_handles_insult(self):
        named = self.client.post(
            "/api/world/turn",
            json={
                "session_id": "world-turn-b",
                "event_type": "user_question",
                "gallery_id": "ceramics",
                "artifact_id": "qing_imperial_porcelain",
                "text": "唐英，这件是你亲手做的吗？",
            },
        ).json()
        self.assertEqual([turn["speaker_id"] for turn in named["turns"]], ["tang_ying"])
        self.assertIn("督陶", named["turns"][0]["text"])

        insulting = self.client.post(
            "/api/world/turn",
            json={
                "session_id": "world-turn-c",
                "event_type": "user_question",
                "gallery_id": "ceramics",
                "artifact_id": "qing_imperial_porcelain",
                "text": "你这个蠢货，闭嘴。",
            },
        ).json()
        self.assertEqual(insulting["turns"][0]["speaker_id"], "qianlong")
        self.assertEqual(insulting["turns"][0]["emotion"], "displeased")
        self.assertIn("措辞", insulting["turns"][0]["text"])

    def test_world_turn_uses_the_local_actor_for_each_gallery(self):
        response = self.client.post(
            "/api/world/turn",
            json={
                "session_id": "clock-turn",
                "event_type": "location_enter",
                "gallery_id": "clocks",
                "artifact_id": "automaton_clock",
            },
        )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        delegated = body["turns"][0]["text"]
        self.assertIn("造办处钟表匠", delegated)
        self.assertNotIn("唐英", delegated)
        self.assertEqual(body["host"]["delegated_to"], "clockmaker")

    def test_world_turn_can_return_character_audio(self):
        with patch.object(
            application,
            "synthesize_with_timeout",
            new=AsyncMock(return_value="/static/response_test.mp3"),
        ):
            response = self.client.post(
                "/api/world/turn",
                json={
                    "session_id": "world-audio",
                    "event_type": "user_question",
                    "gallery_id": "clocks",
                    "artifact_id": "automaton_clock",
                    "text": "乾隆，你怎么看这座钟？",
                    "with_audio": True,
                },
            )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["audio_status"], "ready")
        self.assertTrue(body["turns"])
        self.assertTrue(all(turn["audio_url"] == "/static/response_test.mp3" for turn in body["turns"]))

    def test_world_tts_endpoint_returns_per_character_audio(self):
        with patch.object(
            application,
            "synthesize_with_timeout",
            new=AsyncMock(return_value="/static/world_voice.mp3"),
        ) as synthesize:
            response = self.client.post(
                "/api/world/tts",
                json={
                    "turns": [
                        {"speaker_id": "qianlong", "text": "朕先说器物。"},
                        {"speaker_id": "tang_ying", "text": "先看胎釉和烧成。"},
                    ]
                },
            )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["status"], "ready")
        self.assertEqual(len(body["turns"]), 2)
        self.assertTrue(all(turn["audio_url"] == "/static/world_voice.mp3" for turn in body["turns"]))
        self.assertEqual(synthesize.await_count, 2)
        for call in synthesize.await_args_list:
            self.assertEqual(len(call.args), 1)
            self.assertIn("voice_id", call.kwargs)
            self.assertNotIn("timeout_seconds", call.kwargs)
        self.assertNotEqual(synthesize.await_args_list[0].kwargs["voice_id"], synthesize.await_args_list[1].kwargs["voice_id"])

    def test_room_speaker_is_deterministic_and_does_not_turn_every_object_into_emperor(self):
        gallery = application.find_gallery("ceramics")
        artifact = application.find_artifact(gallery, "qing_imperial_porcelain")
        for _ in range(10):
            self.assertEqual(application.select_world_chat_speaker("为什么烧造这么复杂？", gallery, artifact), "tang_ying")
        self.assertEqual(application.select_world_chat_speaker("乾隆时期的瓷器怎么烧？", gallery, artifact), "tang_ying")
        self.assertEqual(application.select_world_chat_speaker("宋瓷的釉色怎么理解？", gallery, application.find_artifact(gallery, "song_ceramic")), "tang_ying")

    def test_all_galleries_keep_canonical_identity_and_rag_has_no_role_configuration(self):
        retired = {"song_ceramic_connoisseur", "neolithic_potter"}
        for gallery in application.load_palace()["galleries"]:
            for artifact in gallery["artifacts"]:
                persona = application.get_artifact_persona(gallery, artifact)
                self.assertNotIn(persona["character_id"], retired)
                registry = application.world_turn_persona(persona["character_id"])
                self.assertEqual(persona["name"], registry["name"])
                self.assertEqual(persona["voice_id"], registry["voice_id"])
                self.assertEqual(persona["portrait"], registry["portrait"])
                speaker = application.select_world_chat_speaker("请解释材料与工艺", gallery, artifact)
                self.assertEqual(application.clean_world_dialogue(f"{registry['name']}：看器形与材料。", persona["character_id"]), "看器形与材料。")
                self.assertNotIn(speaker, retired)
        documents = application._build_palace_documents_uncached()
        for document in documents:
            self.assertNotIn("文物绑定讲解人物", document["text"])
            self.assertNotIn("角色ID", document["text"])
            self.assertNotIn("角色触发原因", document["text"])

    def test_dialogue_cleaning_rejects_cross_role_lines_and_handles_old_labels(self):
        self.assertEqual(application.clean_world_dialogue("宋人鉴赏者：先看釉色。", "tang_ying"), "先看釉色。")
        self.assertEqual(application.clean_world_dialogue("唐英：先看釉色。\n乾隆：朕很喜欢。", "tang_ying"), "先看釉色。")
        self.assertEqual(application.clean_world_dialogue("乾隆皇帝：朕看器形。", "clockmaker"), "")
        self.assertEqual(application.clean_world_dialogue("钟表匠：看齿轮。", "clockmaker"), "看齿轮。")
        self.assertEqual(application.clean_world_dialogue("宋人鉴", "tang_ying", partial=True), "")
        self.assertEqual(application.clean_world_dialogue("釉色：青白。", "tang_ying"), "釉色：青白。")
        self.assertEqual(application.clean_world_dialogue("朕当年把玩此物，最爱晨光。", "qianlong"), "")

    def test_retired_ceramic_roles_redirect_to_tang_ying(self):
        gallery = application.find_gallery("ceramics")
        for artifact_id, legacy_id in (("song_ceramic", "song_ceramic_connoisseur"), ("neolithic_pottery", "neolithic_potter")):
            artifact = application.find_artifact(gallery, artifact_id)
            self.assertEqual(application.get_artifact_persona(gallery, artifact)["character_id"], "tang_ying")
            request = application.WorldChatStreamRequest(text="讲解这件器物", artifact_id=artifact_id, target_character_id=legacy_id)
            self.assertEqual(application.world_chat_assignment(request, gallery, artifact), ("tang_ying", None))

    def test_room_interjections_have_a_purpose_and_respect_solo_requests(self):
        request = application.WorldChatStreamRequest(text="讲讲这件瓷器的制作工艺", ensemble=True)
        text = "先看胎釉，再看工序。" * 10
        self.assertEqual(application.room_interjection_speaker(request, "tang_ying", text, None), "qianlong")
        request.text = "我听不懂，能用现代生活打比方吗？"
        self.assertEqual(application.room_interjection_speaker(request, "tang_ying", text, None), "stackchan")
        request.text = "只让唐英讲工艺，不要插话"
        self.assertIsNone(application.room_interjection_speaker(request, "tang_ying", text, None))
        request.text = "你好"
        self.assertIsNone(application.room_interjection_speaker(request, "tang_ying", text, None))

    def test_room_stream_returns_bounded_separate_turns_and_counts_one_question(self):
        text = "唐英：先看胎釉与器形，它们共同影响器物的观看效果。再看烧成与彩绘，各个工种相互配合，并不是一位督陶官亲手完成每一道工序。"
        async def fake_stream(_messages, temperature):
            for part in (text[:3], text[3:20], text[20:]):
                yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=part))])
        completion = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="乾隆皇帝：唐英这话倒提醒朕，来客也不妨先说说看中了哪处。"))])
        with patch.object(application.ai_service, "stream", new=fake_stream), patch.object(application.ai_service, "complete", new=AsyncMock(return_value=completion)):
            response = self.client.post("/api/world/chat/stream", json={"session_id": "ensemble", "gallery_id": "ceramics", "artifact_id": "song_ceramic", "text": "讲讲制作工艺", "ensemble": True})
        blocks = [block for block in response.text.split("\n\n") if block.strip()]
        event_names = [block.splitlines()[0].split(":", 1)[1].strip() for block in blocks]
        events = [
            json.loads(next(line[6:] for line in block.splitlines() if line.startswith("data: ")))
            for block in blocks
        ]
        done = events[event_names.index("done")]
        actor_line = events[event_names.index("actor_line")]
        self.assertLess(event_names.index("done"), event_names.index("actor_line"))
        self.assertEqual(done["speaker_id"], "tang_ying")
        self.assertEqual([turn["speaker_id"] for turn in done["turns"]], ["tang_ying", "tang_ying"])
        self.assertEqual(actor_line["turn"]["speaker_id"], "qianlong")
        self.assertLessEqual(len(done["turns"]), 4)
        self.assertFalse(any(turn["text"].startswith(("唐英：", "乾隆皇帝：")) for turn in done["turns"]))
        self.assertEqual(len(application.read_world_state("ensemble")["question_log"]), 1)

    def test_optional_interjection_failure_keeps_the_primary_answer(self):
        async def fake_stream(_messages, temperature):
            yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content="看材料和工序。" * 12))])
        with patch.object(application.ai_service, "stream", new=fake_stream), patch.object(application.ai_service, "complete", new=AsyncMock(side_effect=TimeoutError)):
            response = self.client.post("/api/world/chat/stream", json={"gallery_id": "ceramics", "text": "讲讲制作工艺", "ensemble": True})
        done = json.loads([line[6:] for line in response.text.splitlines() if line.startswith("data: ")][-1])
        self.assertEqual(done["source"], "llm")
        self.assertEqual(len(done["turns"]), 2)
        self.assertNotIn("event: actor_line", response.text)

    def test_interjection_explicitly_disables_thinking(self):
        payload = application.WorldChatStreamRequest(text="换个角度讲讲", ensemble=True)
        gallery = application.find_gallery("ceramics")
        completion = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="朕倒想听来客说说自己的看法。"))])
        with patch.object(application.ai_service, "complete", new=AsyncMock(return_value=completion)) as generate:
            result = asyncio.run(application.room_interjection(payload, "qianlong", "看工艺的分工。", gallery, gallery["artifacts"][0]))
        self.assertIsNotNone(result)
        self.assertFalse(generate.await_args.kwargs["thinking"])
        self.assertEqual(generate.await_args.kwargs["max_tokens"], 128)

    def test_nine_galleries_use_the_same_provider_and_never_expose_reasoning(self):
        async def fake_stream(_messages, temperature):
            yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=None, reasoning_content="PRIVATE_REASONING_CANARY"))])
            yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content="具体细节需要结合资料核对。"))])
        with (
            patch.object(application.ai_service, "provider", "deepseek"),
            patch.object(application.ai_service, "model", "deepseek-flash"),
            patch.object(application.ai_service, "thinking", True),
            patch.object(application.ai_service, "stream", new=fake_stream),
        ):
            for gallery in application.load_palace()["galleries"]:
                response = self.client.post("/api/world/chat/stream", json={
                    "session_id": f"provider-{gallery['id']}", "gallery_id": gallery["id"],
                    "artifact_id": gallery["artifacts"][0]["id"], "text": "请介绍一下",
                })
                self.assertEqual(response.status_code, 200)
                self.assertNotIn("PRIVATE_REASONING_CANARY", response.text)
                done = json.loads([line[6:] for line in response.text.splitlines() if line.startswith("data: ")][-1])
                self.assertEqual(done["source"], "llm")
                self.assertEqual(done["ai_status"]["provider"], "deepseek")
                self.assertEqual(done["ai_status"]["model"], "deepseek-flash")
                self.assertTrue(done["ai_status"]["thinking"])
            public = self.client.get("/api/config").json()["ai"]
            self.assertEqual(public["provider"], "deepseek")
            self.assertEqual(public["model"], "deepseek-flash")
            self.assertFalse(public["interjection_thinking"])

    def test_tts_uses_the_assigned_identity_without_reading_role_labels(self):
        with patch.object(application, "synthesize_with_timeout", new=AsyncMock(return_value="/static/test.mp3")) as synthesize:
            response = self.client.post("/api/world/tts", json={"turns": [{"speaker_id": "song_ceramic_connoisseur", "text": "宋人鉴赏者：看釉色与器形。"}]})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["turns"][0]["speaker_id"], "tang_ying")
        self.assertEqual(synthesize.await_args.args[0], "看釉色与器形。")

    def test_room_emperor_delegates_craft_but_answers_his_own_greetings_and_taste(self):
        gallery = application.find_gallery("ceramics")
        artifact = application.find_artifact(gallery, "qing_imperial_porcelain")
        request = application.WorldChatStreamRequest(gallery_id="ceramics", artifact_id=artifact["id"], target_character_id="qianlong", text="请讲解这件瓷器的制作工艺")
        speaker, delegation = application.world_chat_assignment(request, gallery, artifact)
        self.assertEqual(speaker, "tang_ying")
        self.assertEqual(delegation["speaker_id"], "qianlong")
        for question in ("你喜欢这种花纹吗？", "你好，你听见了吗？"):
            request.text = question
            self.assertEqual(application.world_chat_assignment(request, gallery, artifact), ("qianlong", None))

    def test_room_cannot_generate_speech_for_the_visitors_avatar(self):
        response = self.client.post("/api/world/chat/stream", json={"text": "你好", "gallery_id": "ceramics", "target_character_id": "visitor"})
        self.assertEqual(response.status_code, 422)

    def test_room_gallery_scope_includes_all_exhibits_without_inventing_selection(self):
        gallery = application.find_gallery("ceramics")
        request = application.WorldChatStreamRequest(text="这个馆有什么值得看？", gallery_id="ceramics")
        messages = application.build_world_chat_messages(request, gallery, gallery["artifacts"][0], {}, "tang_ying")
        for artifact in gallery["artifacts"]:
            self.assertIn(artifact["title"], messages[0]["content"])
        self.assertIn("尚未选定文物", messages[0]["content"])

    def test_room_selection_can_be_cleared_when_changing_galleries(self):
        self.client.post("/api/world/state", json={"session_id": "room-clear", "gallery_id": "ceramics", "artifact_id": "song_ceramic"})
        state = self.client.post("/api/world/state", json={"session_id": "room-clear", "gallery_id": "clocks", "artifact_id": None}).json()
        self.assertEqual(state["gallery_id"], "clocks")
        self.assertIsNone(state["artifact_id"])

    def test_room_current_selection_is_reasserted_after_old_dialogue(self):
        gallery = application.find_gallery("ceramics")
        artifact = application.find_artifact(gallery, "qing_imperial_porcelain")
        payload = application.WorldChatStreamRequest(
            gallery_id=gallery["id"], artifact_id=artifact["id"], text="这件有什么特点？",
            history=[{"role": "assistant", "speaker_id": "tang_ying", "text": "上一件是新石器时代陶器。"}],
        )
        messages = application.build_world_chat_messages(payload, gallery, artifact, {}, "tang_ying")
        self.assertNotIn("上一件是新石器时代陶器", json.dumps(messages, ensure_ascii=False))
        self.assertIn("当前选中：清宫御用瓷", messages[-1]["content"])
        self.assertIn("不能沿用历史对话中另一件文物的指代", messages[-1]["content"])
        self.assertIn("观察线索不等于观察结论", messages[0]["content"])
        self.assertIn("共同参与生产", messages[-1]["content"])
        self.assertIn(payload.text, messages[-1]["content"])

    def test_room_gallery_prompt_does_not_reassert_a_default_selection(self):
        gallery = application.find_gallery("original_display")
        payload = application.WorldChatStreamRequest(gallery_id=gallery["id"], text="这里怎么看？")
        messages = application.build_world_chat_messages(payload, gallery, gallery["artifacts"][0], {}, "display_officer")
        self.assertIn("当前未选定文物，是整馆交流", messages[-1]["content"])

    def test_room_category_does_not_invent_an_exact_reign_mark(self):
        artifact = application.find_artifact(application.find_gallery("ceramics"), "qing_imperial_porcelain")
        invented = "请看器底大清乾隆年制六字款。"
        grounded = application.ground_world_reply(invented, artifact, "请介绍这件御用瓷")
        self.assertNotIn("大清乾隆年制", grounded)
        self.assertEqual(grounded, "".join(artifact["content_notes"][:2]))
        self.assertEqual(application.ground_world_reply("御窑需要分工。", artifact, "介绍一下"), "御窑需要分工。")
        self.assertEqual(application.ground_world_reply("大清乾隆年制是年款字样。", artifact, "大清乾隆年制是什么意思？"), "大清乾隆年制是年款字样。")
        documented = {**artifact, "description": "此件底部书大清乾隆年制款。"}
        self.assertEqual(application.ground_world_reply(invented, documented, "请介绍"), invented)

    def test_emperor_response_is_shorter_than_specialist_response(self):
        text = "这是一段有关制作工艺的说明。" * 40
        emperor = application.limit_world_reply(text, "qianlong")
        specialist = application.limit_world_reply(text, "tang_ying")
        self.assertLessEqual(len(emperor), 102)
        self.assertLess(len(emperor), len(specialist))

    def test_late_room_answer_does_not_overwrite_the_new_selected_artifact(self):
        self.client.post("/api/web/state", json={"session_id": "late-room", "gallery_id": "ceramics", "artifact_id": "song_ceramic", "view": "detail"})
        self.client.post("/api/world/state", json={"session_id": "late-room", "gallery_id": "ceramics", "artifact_id": "song_ceramic"})
        async def fake_stream(_messages, temperature):
            yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content="御窑需要分工。"))])
        with patch.object(application.ai_service, "stream", new=fake_stream):
            response = self.client.post("/api/world/chat/stream", json={"session_id": "late-room", "gallery_id": "ceramics", "artifact_id": "qing_imperial_porcelain", "text": "怎么烧造？"})
        self.assertEqual(response.status_code, 200)
        state = self.client.get("/api/world/state?session_id=late-room").json()
        self.assertEqual(state["artifact_id"], "song_ceramic")

    def test_second_perspective_does_not_count_as_another_user_question(self):
        async def fake_stream(_messages, temperature):
            yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content="朕看重器形与陈设相宜。"))])
        payload = {"session_id": "one-question", "gallery_id": "ceramics", "artifact_id": "qing_imperial_porcelain", "text": "讲讲烧造工艺", "target_character_id": "tang_ying"}
        with patch.object(application.ai_service, "stream", new=fake_stream):
            self.client.post("/api/world/chat/stream", json=payload)
            response = self.client.post("/api/world/chat/stream", json={**payload, "target_character_id": "qianlong", "reply_style": "perspective", "record_question": False})
        self.assertIn('"speaker_id":"qianlong"', response.text)
        self.assertIn('"delegation":null', response.text)
        state = self.client.get("/api/world/state?session_id=one-question").json()
        self.assertEqual(len(state["question_log"]), 1)

    def test_world_turn_changes_role_and_content_with_question_intent(self):
        payload = {
            "session_id": "world-variety",
            "event_type": "user_question",
            "gallery_id": "clocks",
            "artifact_id": "automaton_clock",
            "text": "这个钟表的机械动作怎么做？",
        }
        first = self.client.post("/api/world/turn", json=payload).json()
        second = self.client.post("/api/world/turn", json=payload).json()
        self.assertEqual(first["intent"], "craft")
        self.assertEqual(first["speaker_ids"], ["clockmaker"])
        self.assertNotIn("qianlong", first["speaker_ids"])
        self.assertNotIn("唐英", first["turns"][0]["text"])
        self.assertNotEqual(first["turns"][0]["text"], second["turns"][0]["text"])
        self.assertIn("qianlong", second["speaker_ids"])

    def test_world_turn_does_not_expose_policy_instructions_as_dialogue(self):
        response = self.client.post(
            "/api/world/turn",
            json={
                "session_id": "world-policy-language",
                "event_type": "user_question",
                "gallery_id": "original_display",
                "artifact_id": "taihe_hall",
                "text": "乾隆，你怎么看这座宫城？",
            },
        )
        self.assertEqual(response.status_code, 200)
        dialogue = "\n".join(turn["text"] for turn in response.json()["turns"])
        self.assertNotIn("守住边界", dialogue)
        self.assertNotIn("不虚构", dialogue)
        self.assertNotIn("资料边界", dialogue)

    def test_world_chat_streams_model_tokens_with_conversation_history(self):
        captured = {}
        application.update_world_state({"memory_events": build_answer_memory(
            visitor_text="这里都有谁？", speaker_id="display_officer",
            artifact_id="taihe_hall", gallery_id="original_display",
            answer_text="臣在。", known_by=["display_officer", "qianlong"],
        )}, "stream-session")

        async def fake_stream(messages, temperature):
            captured["messages"] = messages
            captured["temperature"] = temperature
            for text in ("朕", "听见", "了。"):
                yield SimpleNamespace(
                    choices=[
                        SimpleNamespace(delta=SimpleNamespace(content=text))
                    ]
                )

        with patch.object(application.ai_service, "stream", new=fake_stream):
            response = self.client.post(
                "/api/world/chat/stream",
                json={
                    "session_id": "stream-session",
                    "gallery_id": "original_display",
                    "artifact_id": "taihe_hall",
                    "text": "皇上，你听见刚才那个问题了吗？",
                    "history": [
                        {"role": "user", "text": "这里都有谁？"},
                        {
                            "role": "assistant",
                            "speaker_id": "display_officer",
                            "text": "臣在。",
                        },
                    ],
                },
            )
        self.assertEqual(response.status_code, 200)
        body = response.text
        self.assertIn("event: meta", body)
        self.assertIn("event: token", body)
        self.assertIn("event: done", body)
        self.assertGreaterEqual(body.count("event: token"), 3)
        self.assertIn('"source":"llm"', body)
        self.assertEqual(captured["temperature"], 0.5)
        self.assertIn("这里都有谁？", captured["messages"][1]["content"])
        self.assertIn("陈设官：臣在。", captured["messages"][2]["content"])
        state = self.client.get(
            "/api/world/state",
            params={"session_id": "stream-session"},
        ).json()
        self.assertEqual(state["question_log"][-1]["text"], "皇上，你听见刚才那个问题了吗？")

    def test_new_topics_do_not_reuse_old_dialogue_for_any_gallery_guide(self):
        for gallery_id, speaker_id in application.WORLD_LOCAL_ACTORS.items():
            with self.subTest(gallery=gallery_id, speaker=speaker_id):
                gallery = application.find_gallery(gallery_id)
                artifact = gallery["artifacts"][0]
                state = application.default_world_state("prompt-fresh-topic")
                apply_memory_events(state, build_answer_memory(
                    visitor_text="旧问题：杯子的颜色",
                    answer_text="旧回答：这只杯子有蓝色边缘。",
                    speaker_id=speaker_id,
                    gallery_id=gallery_id,
                    artifact_id=None,
                ))
                payload = application.WorldChatStreamRequest(gallery_id=gallery_id, text="你最留意这个展馆的什么？")
                fresh = application.build_world_chat_messages(payload, gallery, artifact, state, speaker_id)
                prompt = json.dumps(fresh, ensure_ascii=False)
                self.assertNotIn("旧问题：杯子的颜色", prompt)
                self.assertNotIn("这只杯子有蓝色边缘", prompt)
                followup = payload.model_copy(update={"text": "继续说刚才那个"})
                continued = application.build_world_chat_messages(followup, gallery, artifact, state, speaker_id)
                self.assertIn("这只杯子有蓝色边缘", json.dumps(continued, ensure_ascii=False))

    def test_fact_cards_correct_unsupported_claims_across_all_galleries(self):
        registry = application.load_palace_fact_cards()
        cases = (
            ("corner_tower_model", "我亲手制作了这座角楼模型。", "display_officer"),
            ("automaton_clock", "这座钟每小时都准。", "clockmaker"),
            ("jade_treasure", "这是和田玉。", "neiwufu_manager"),
            ("qing_imperial_porcelain", "唐英亲手制作每一件御用瓷。", "tang_ying"),
            ("landscape_painting_tradition", "这幅画一定是北宋真迹。", "calligraphy_editor"),
            ("buddhist_sculpture", "惠善是宫廷中的皇室成员。", "sculpture_artisan"),
            ("inscribed_bronzes", "颂鼎铭文由乾隆皇帝亲手刻写。", "bronze_editor"),
            ("red_lacquer_table", "这张桌的木胎是紫檀。", "neiwufu_manager"),
            ("taihe_hall", "所有陈设都是明代原物。", "display_officer"),
        )
        for artifact_id, text, speaker_id in cases:
            with self.subTest(artifact_id=artifact_id):
                result = ground_with_fact_card(
                    text,
                    fact_card_for(registry, artifact_id),
                    "请介绍。",
                    speaker_id,
                )
                self.assertTrue(result["changed"])
                self.assertEqual(result["status"], "corrected")
                self.assertEqual(result["evidence_level"], "gallery-level")
                self.assertTrue(result["source_ids"])
                self.assertNotEqual(result["text"], text)

    def test_legacy_answer_endpoints_apply_all_gallery_fact_cards(self):
        cases = (
            ("architecture", "corner_tower_model", "我亲手制作了这座角楼模型。"),
            ("clocks", "automaton_clock", "这座钟每小时都准。"),
            ("treasures", "jade_treasure", "这是和田玉。"),
            ("ceramics", "qing_imperial_porcelain", "唐英亲手制作每一件御用瓷。"),
            ("calligraphy", "landscape_painting_tradition", "这幅画一定是北宋真迹。"),
            ("sculpture", "buddhist_sculpture", "惠善是宫廷中的皇室成员。"),
            ("bronzes", "inscribed_bronzes", "颂鼎铭文由乾隆皇帝亲手刻写。"),
            ("furniture", "red_lacquer_table", "这张桌的木胎是紫檀。"),
            ("original_display", "taihe_hall", "所有陈设都是明代原物。"),
        )
        for gallery_id, artifact_id, unsafe_text in cases:
            with self.subTest(gallery_id=gallery_id):
                with (
                    patch.object(
                        application,
                        "call_palace_llm",
                        new=AsyncMock(return_value=unsafe_text),
                    ),
                    patch.object(
                        application,
                        "synthesize_with_timeout",
                        new=AsyncMock(return_value=""),
                    ),
                ):
                    response = self.client.post(
                        "/api/palace/chat",
                        json={
                            "question": "请介绍这件文物。",
                            "gallery_id": gallery_id,
                            "artifact_id": artifact_id,
                        },
                    )
                self.assertEqual(response.status_code, 200)
                body = response.json()
                self.assertEqual(body["verification"], "corrected")
                self.assertEqual(body["evidence_level"], "gallery-level")
                self.assertTrue(body["source_ids"])
                self.assertNotEqual(body["speech_text"], unsafe_text)

    def test_device_and_scene_endpoints_use_the_same_fact_boundary(self):
        with (
            patch.object(
                application,
                "call_palace_llm",
                new=AsyncMock(return_value="这座钟每小时都准。"),
            ),
            patch.object(
                application,
                "synthesize_with_timeout",
                new=AsyncMock(return_value=""),
            ),
        ):
            device = self.client.post(
                "/api/device/chat",
                json={
                    "device_id": "fact-device",
                    "text": "介绍这座钟。",
                    "gallery_id": "clocks",
                    "artifact_id": "automaton_clock",
                    "with_audio": False,
                },
            ).json()
        self.assertEqual(device["verification"], "corrected")
        self.assertNotIn("每小时都准", device["speech_text"])

        persona = application.world_turn_persona("qianlong")
        with (
            patch.object(
                application,
                "call_scene_llm",
                new=AsyncMock(return_value=("所有陈设都是明代原物。", [persona])),
            ),
            patch.object(
                application,
                "synthesize_with_timeout",
                new=AsyncMock(return_value=""),
            ),
        ):
            scene = self.client.post(
                "/api/palace/scene-chat",
                json={
                    "question": "介绍太和殿陈设。",
                    "gallery_id": "original_display",
                    "artifact_id": "taihe_hall",
                },
            ).json()
        self.assertEqual(scene["verification"], "corrected")
        self.assertNotIn("所有陈设都是明代原物", scene["scene_text"])

    def test_character_memory_respects_knowledge_scope(self):
        state = application.default_world_state("memory-scope")
        events, preferences = detect_user_signals(
            "我没听懂，请简单一点。",
            speaker_id="tang_ying",
            local_actor_id="tang_ying",
            artifact_id="qing_imperial_porcelain",
        )
        apply_memory_events(state, events)
        state["user_preferences"].update(preferences)
        tang_memory = character_memory_brief(state, "tang_ying")
        qianlong_memory = character_memory_brief(state, "qianlong")
        self.assertIn("游客曾表示不易理解", tang_memory)
        self.assertNotIn("游客需要更通俗的解释", qianlong_memory)
        self.assertNotIn("我没听懂，请简单一点", qianlong_memory)
        self.assertEqual(state["user_preferences"]["explanation_depth"], "simple")

    def test_memory_events_carry_scope_and_relevant_items_rank_above_noise(self):
        state = application.default_world_state("weighted-memory")
        events, _ = detect_user_signals(
            "宋瓷的釉色我还是没听懂。",
            speaker_id="tang_ying",
            local_actor_id="tang_ying",
            artifact_id="song_ceramic",
            gallery_id="ceramics",
        )
        apply_memory_events(state, events)
        stored_count = len(state["memory_events"])
        apply_memory_events(state, events)
        self.assertEqual(len(state["memory_events"]), stored_count)
        noise = []
        for index in range(8):
            noise.append(
                {
                    "id": f"clock-noise-{index}",
                    "at": int(time.time() * 1000) + index,
                    "type": "visitor_question",
                    "text": "钟表的齿轮如何装配？",
                    "artifact_id": "automaton_clock",
                    "gallery_id": "clocks",
                    "topic": "本轮提问",
                    "status": "recorded",
                    "importance": 2,
                    "visibility": "direct_participants",
                    "known_by": ["tang_ying"],
                }
            )
        apply_memory_events(state, noise)
        relevant = retrieve_character_memory(
            state,
            "tang_ying",
            gallery_id="ceramics",
            artifact_id="song_ceramic",
            question="釉色为什么和火候有关？",
            limit=3,
        )
        self.assertTrue(relevant)
        self.assertEqual(relevant[0]["artifact_id"], "song_ceramic")
        self.assertEqual(relevant[0]["gallery_id"], "ceramics")
        self.assertEqual(relevant[0]["importance"], 5)
        self.assertEqual(relevant[0]["visibility"], "direct_participants")
        self.assertLessEqual(
            sum(item["gallery_id"] == "clocks" for item in relevant),
            1,
        )

    def test_cross_gallery_visit_memory_finds_prior_question_and_answer(self):
        state = application.default_world_state("cross-gallery-memory")
        apply_memory_events(state, [
            {
                "id": "calligraphy-question",
                "at": 1_800_000_000_000,
                "type": "visitor_question",
                "text": "文华殿以前举行经筵时怎样使用？",
                "artifact_id": "calligraphy_masterworks",
                "gallery_id": "calligraphy",
                "topic": "本轮提问",
                "status": "recorded",
                "importance": 4,
                "known_by": ["calligrapher_editor", "stackchan"],
            },
            {
                "id": "calligraphy-answer",
                "at": 1_800_000_001_000,
                "type": "answer_given",
                "text": "先区分文华殿的经筵讲学用途与今天的书画展陈。",
                "artifact_id": "calligraphy_masterworks",
                "gallery_id": "calligraphy",
                "topic": "已实际说出的回答",
                "status": "delivered",
                "importance": 3,
                "known_by": ["calligrapher_editor", "stackchan"],
            },
            {
                "id": "clock-noise",
                "at": 1_800_000_002_000,
                "type": "visitor_question",
                "text": "钟表的齿轮怎样装配？",
                "artifact_id": "automaton_clock",
                "gallery_id": "clocks",
                "topic": "本轮提问",
                "status": "recorded",
                "importance": 2,
                "known_by": ["clockmaker", "stackchan"],
            },
        ])
        entries = retrieve_visit_memory(
            state,
            "刚才在文华殿提到的经筵问题，再解释一下",
            current_gallery_id="original_display",
            gallery_names={
                "calligraphy": "书画馆",
                "clocks": "钟表馆",
                "original_display": "原状陈列",
            },
        )
        self.assertEqual(entries[0]["gallery_id"], "calligraphy")
        self.assertTrue(any(item["type"] == "answer_given" for item in entries))
        brief = visit_memory_brief(
            state,
            "刚才在文华殿提到的经筵问题，再解释一下",
            current_gallery_id="original_display",
            gallery_names={"calligraphy": "书画馆 文华殿"},
        )
        self.assertIn("[书画馆]", brief)
        self.assertIn("经筵", brief)
        self.assertNotIn("钟表", brief)

    def test_world_prompt_contains_cross_gallery_memory_and_current_costume(self):
        gallery = application.find_gallery("original_display")
        artifact = application.find_artifact(gallery, "taihe_hall")
        state = application.default_world_state("prompt-cross-hall")
        apply_memory_events(state, [
            {
                "id": "prompt-calligraphy-question",
                "at": int(time.time() * 1000) - 2000,
                "type": "visitor_question",
                "text": "文华殿的经筵和今天的书画展陈有什么区别？",
                "artifact_id": "landscape_painting_tradition",
                "gallery_id": "calligraphy",
                "topic": "本轮提问",
                "status": "recorded",
                "importance": 4,
                "known_by": ["calligrapher_editor", "stackchan"],
            },
            {
                "id": "prompt-calligraphy-answer",
                "at": int(time.time() * 1000) - 1000,
                "type": "answer_given",
                "text": "经筵是宫廷讲学活动，今日书画馆是展览空间。",
                "artifact_id": "landscape_painting_tradition",
                "gallery_id": "calligraphy",
                "topic": "已实际说出的回答",
                "status": "delivered",
                "importance": 3,
                "known_by": ["calligrapher_editor", "stackchan"],
            },
        ])
        payload = application.WorldChatStreamRequest(
            session_id="prompt-cross-hall",
            gallery_id="original_display",
            artifact_id="taihe_hall",
            text="刚才在文华殿说的经筵问题，我现在还想再问一次。",
            target_character_id="display_officer",
            history=[],
        )
        messages = application.build_world_chat_messages(
            payload, gallery, artifact, state, "display_officer"
        )
        self.assertNotIn("文华殿的经筵和今天的书画展陈有什么区别", messages[0]["content"])
        self.assertNotIn("经筵是宫廷讲学活动，今日书画馆是展览空间", messages[0]["content"])
        witnessed = application.build_world_chat_messages(payload, gallery, artifact, state, "stackchan")
        self.assertIn("文华殿的经筵", witnessed[0]["content"])
        self.assertIn("经筵是宫廷讲学活动", witnessed[0]["content"])

        treasure_gallery = application.find_gallery("treasures")
        treasure_artifact = application.find_artifact(treasure_gallery, "tribute_treasure")
        appearance_payload = application.WorldChatStreamRequest(
            session_id="prompt-costume",
            gallery_id="treasures",
            artifact_id="tribute_treasure",
            text="你为什么穿这件衣服？这身衣服是什么颜色？",
            target_character_id="treasure_keeper",
            history=[],
        )
        appearance_messages = application.build_world_chat_messages(
            appearance_payload,
            treasure_gallery,
            treasure_artifact,
            application.default_world_state("prompt-costume"),
            "treasure_keeper",
        )
        self.assertIn("桑红", appearance_messages[0]["content"])
        self.assertIn("先说明画面中确实可见的部分", appearance_messages[0]["content"])

    def test_agent_runtime_proposes_bounded_actions_before_generation(self):
        proposals = build_turn_candidates(
            question="宋瓷的釉色和烧制条件有什么关系？",
            speaker_id="tang_ying",
            delegation=None,
            local_actor_id="tang_ying",
            gallery_id="ceramics",
            artifact_id="song_ceramic",
            memory_ids=["memory-1"],
            fact_ids=["song-aesthetic"],
        )
        selected = [item for item in proposals if item["selected"]]
        self.assertEqual(len(selected), 1)
        self.assertEqual(selected[0]["agent_id"], "tang_ying")
        self.assertEqual(selected[0]["action"], "answer")
        self.assertTrue(all(
            item["action"] in {
                "answer",
                "clarify",
                "delegate",
                "interject",
                "silence",
            }
            for item in proposals
        ))
        self.assertEqual(selected[0]["fact_ids"], ["song-aesthetic"])
        self.assertEqual(selected[0]["memory_ids"], ["memory-1"])

        delegated = build_turn_candidates(
            question="乾隆，请讲讲这件瓷器的制作工艺。",
            speaker_id="tang_ying",
            delegation={"speaker_id": "qianlong", "text": "唐英，你来说明。"},
            local_actor_id="tang_ying",
            gallery_id="ceramics",
            artifact_id="qing_imperial_porcelain",
        )
        self.assertEqual(
            {(item["agent_id"], item["action"]) for item in delegated if item["selected"]},
            {
                ("qianlong", "delegate"),
                ("tang_ying", "answer"),
            },
        )

    def test_director_blocks_interjection_when_visitor_requests_one_speaker(self):
        state = application.default_world_state("director-solo")
        state["user_preferences"].update(
            {"speaking_scope": "solo", "preferred_speaker": "tang_ying"}
        )
        characters = application.load_character_registry()["characters"]
        decision = validate_scene_action(
            action="interject",
            speaker_id="qianlong",
            target_id="tang_ying",
            characters=characters,
            state=state,
            artifact_id="qing_imperial_porcelain",
        )
        self.assertFalse(decision["approved"])
        self.assertEqual(decision["reason"], "visitor_requested_solo_speaker")

    def test_director_rejects_absent_and_cooling_down_speakers(self):
        characters = application.load_character_registry()["characters"]
        state = application.default_world_state("presence")
        state["actors"]["qianlong"]["presence"] = "memory_only"
        absent = validate_scene_action(
            action="interject",
            speaker_id="qianlong",
            target_id="tang_ying",
            characters=characters,
            state=state,
            artifact_id="qing_imperial_porcelain",
            gallery_id="ceramics",
        )
        self.assertFalse(absent["approved"])
        self.assertEqual(absent["reason"], "speaker_not_present")

        state = application.default_world_state("cooldown")
        now_ms = int(time.time() * 1000)
        state["director_actions"] = [
            {
                "action": "interject",
                "speaker_id": "qianlong",
                "approved": True,
                "at": now_ms - 1000,
            }
        ]
        cooling = validate_scene_action(
            action="interject",
            speaker_id="qianlong",
            target_id="tang_ying",
            characters=characters,
            state=state,
            artifact_id="qing_imperial_porcelain",
            gallery_id="ceramics",
            now_ms=now_ms,
        )
        self.assertFalse(cooling["approved"])
        self.assertEqual(cooling["reason"], "speaker_cooldown")

    def test_director_enforces_role_scope_across_gallery_changes(self):
        characters = application.load_character_registry()["characters"]
        decision = validate_scene_action(
            action="answer",
            speaker_id="tang_ying",
            target_id="visitor",
            characters=characters,
            state=application.default_world_state("role-scope"),
            artifact_id="automaton_clock",
            gallery_id="clocks",
        )
        self.assertFalse(decision["approved"])
        self.assertEqual(decision["reason"], "speaker_outside_scene")

        state = application.default_world_state("role-scope-preference")
        state["user_preferences"].update(
            {
                "speaking_scope": "solo",
                "preferred_speaker": "tang_ying",
                "preferred_gallery": "ceramics",
            }
        )
        actions = scene_actions(
            local_actor_id="clockmaker",
            has_artifact=True,
            artifact_id="automaton_clock",
            gallery_id="clocks",
            state=state,
        )
        self.assertEqual(
            next(item for item in actions if item["label"] == "只听本馆讲解者")["target"],
            "clockmaker",
        )

        response = self.client.post(
            "/api/world/chat/stream",
            json={
                "gallery_id": "clocks",
                "artifact_id": "automaton_clock",
                "text": "唐英，你来讲这座钟。",
                "target_character_id": "tang_ying",
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        done = next(block for block in response.text.split("\n\n") if block.startswith("event: done"))
        result = json.loads(done.split("data:", 1)[1])
        self.assertEqual(result["speaker_id"], "clockmaker")
        self.assertEqual(result["delegation"]["speaker_id"], "tang_ying")

    def test_world_chat_records_scoped_memory_and_returns_scene_actions(self):
        async def fake_stream(messages, temperature):
            for text in ("先看器形与釉色，", "再考虑分工和验收。"):
                yield SimpleNamespace(
                    choices=[SimpleNamespace(delta=SimpleNamespace(content=text))]
                )

        with patch.object(application.ai_service, "stream", new=fake_stream):
            response = self.client.post(
                "/api/world/chat/stream",
                json={
                    "session_id": "memory-stream",
                    "gallery_id": "ceramics",
                    "artifact_id": "qing_imperial_porcelain",
                    "text": "我没听懂，请简单一点。",
                    "target_character_id": "stackchan",
                    "ensemble": False,
                },
            )
        self.assertEqual(response.status_code, 200)
        done_block = next(
            block
            for block in response.text.split("\n\n")
            if block.startswith("event: done")
        )
        done = json.loads(done_block.split("data:", 1)[1])
        self.assertTrue(done["scene_actions"])
        self.assertEqual(done["verification"], "source_scoped")
        self.assertEqual(done["resolved_thread_count"], 0)
        pending = application.read_world_state("memory-stream")
        self.assertEqual(pending["unresolved_threads"][-1]["status"], "open")
        self.assertFalse(any(item["type"] == "answer_given" for item in pending["memory_events"]))
        resolved_count = 0
        for turn in done["turns"]:
            for status in ("displayed", "completed"):
                receipt = self.client.post("/api/world/delivery", json={
                    "session_id": "memory-stream", "line_id": turn["delivery_id"], "status": status,
                })
                self.assertEqual(receipt.status_code, 200)
                resolved_count += receipt.json()["resolved_thread_count"]
        self.assertEqual(resolved_count, 1)
        self.assertEqual(done["director_actions"][0]["action"], "clarify")
        state = self.client.get(
            "/api/world/state",
            params={"session_id": "memory-stream"},
        ).json()
        self.assertEqual(state["version"], application.WORLD_STATE_VERSION)
        self.assertEqual(
            state["user_preferences"]["explanation_depth"],
            "simple",
        )
        self.assertTrue(state["unresolved_threads"])
        self.assertEqual(
            state["unresolved_threads"][-1]["status"],
            "resolved",
        )
        self.assertEqual(
            state["unresolved_threads"][-1]["resolved_by"],
            "stackchan",
        )
        self.assertTrue(state["director_actions"])
        self.assertEqual(state["director_actions"][-1]["action"], "clarify")
        self.assertTrue(state["director_actions"][-1]["approved"])
        self.assertEqual(
            state["director_actions"][-1]["candidate_source"],
            "agent_policy",
        )
        self.assertTrue(state["director_actions"][-1]["fact_ids"])
        self.assertTrue(state["agent_proposals"])
        self.assertTrue(any(item["selected"] for item in state["agent_proposals"]))
        self.assertGreaterEqual(state["world_clock"]["tick"], 1)
        self.assertTrue(state["event_queue"])
        self.assertEqual(state["actors"]["stackchan"]["intent"], "clarify")
        self.assertTrue(any(
            item["label"] == "继续上次没解决的问题"
            for item in done["scene_actions"]
        ))
        self.assertIn("answer_given", {
            item["type"] for item in state["character_memory"]["stackchan"]
        })
        self.assertNotIn(
            "我没听懂，请简单一点。",
            json.dumps(state["character_memory"].get("qianlong", []), ensure_ascii=False),
        )

    def test_fallback_does_not_close_a_question_it_could_not_clarify(self):
        async def failing_stream(messages, temperature):
            if False:
                yield None
            raise RuntimeError("model unavailable")

        with patch.object(application.ai_service, "stream", new=failing_stream):
            response = self.client.post(
                "/api/world/chat/stream",
                json={
                    "session_id": "memory-fallback-open",
                    "gallery_id": "ceramics",
                    "artifact_id": "song_ceramic",
                    "text": "我没听懂，请简单一点。",
                    "target_character_id": "stackchan",
                    "ensemble": False,
                },
            )
        self.assertEqual(response.status_code, 200)
        done_block = next(
            block
            for block in response.text.split("\n\n")
            if block.startswith("event: done")
        )
        done = json.loads(done_block.split("data:", 1)[1])
        self.assertEqual(done["source"], "fallback")
        self.assertEqual(done["resolved_thread_count"], 0)
        state = self.client.get(
            "/api/world/state",
            params={"session_id": "memory-fallback-open"},
        ).json()
        self.assertEqual(state["unresolved_threads"][-1]["status"], "open")

    def test_rejected_interjection_is_written_to_director_audit(self):
        application.update_world_state(
            {
                "gallery_id": "ceramics",
                "artifact_id": "qing_imperial_porcelain",
                "user_preferences": {
                    "speaking_scope": "solo",
                    "preferred_speaker": "tang_ying",
                },
            },
            "director-audit",
        )

        async def fake_stream(messages, temperature):
            yield SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        delta=SimpleNamespace(
                            content=(
                                "御用瓷要分别看样稿、烧造、彩绘与验收，不能只归功于一个人。"
                                "这些环节由不同职责的人共同承担，观看时也应把制度、工序和成品放在一起理解。"
                            )
                        )
                    )
                ]
            )

        async def fake_interjection(payload, speaker_id, text, gallery, artifact):
            return {"speaker_id": "qianlong", "text": "朕也想说一句。", "kind": "interjection"}

        with (
            patch.object(application.ai_service, "stream", new=fake_stream),
            patch.object(application, "room_interjection", new=fake_interjection),
        ):
            response = self.client.post(
                "/api/world/chat/stream",
                json={
                    "session_id": "director-audit",
                    "gallery_id": "ceramics",
                    "artifact_id": "qing_imperial_porcelain",
                    "text": "请完整讲解这件御用瓷的分工。",
                    "target_character_id": "tang_ying",
                    "ensemble": True,
                },
            )
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("朕也想说一句", response.text)
        state = self.client.get(
            "/api/world/state",
            params={"session_id": "director-audit"},
        ).json()
        rejected = [
            item
            for item in state["director_actions"]
            if item["action"] == "interject" and not item["approved"]
        ]
        self.assertTrue(rejected)
        self.assertEqual(rejected[-1]["speaker_id"], "qianlong")
        self.assertEqual(
            rejected[-1]["reason"],
            "visitor_requested_solo_speaker",
        )

    def test_repeating_a_named_question_produces_a_new_evidence_path(self):
        payload = {
            "session_id": "world-repeat",
            "event_type": "user_question",
            "gallery_id": "sculpture",
            "artifact_id": "buddhist_sculpture",
            "text": "乾隆，你怎么看这尊造像？",
        }
        first = self.client.post("/api/world/turn", json=payload).json()
        second = self.client.post("/api/world/turn", json=payload).json()
        self.assertEqual(first["speaker_ids"], ["qianlong"])
        self.assertEqual(second["speaker_ids"], ["qianlong"])
        self.assertTrue(second["repeated_question"])
        self.assertNotEqual(first["turns"][0]["text"], second["turns"][0]["text"])

    def test_each_gallery_voice_has_a_distinct_personality_signature(self):
        cases = (
            ("clocks", "automaton_clock", "这钟得按机关顺序说"),
            ("calligraphy", "calligraphy_masterworks", "按编修的办法"),
            ("sculpture", "buddhist_sculpture", "先别只看正面"),
            ("bronzes", "inscribed_bronzes", "器形、纹饰、铭文、图录"),
            ("architecture", "corner_tower_model", "先看梁架"),
            ("treasures", "jade_treasure", "先登记来历"),
            ("furniture", "study_furnishing", "先量地方"),
        )
        for index, (gallery_id, artifact_id, signature) in enumerate(cases):
            response = self.client.post(
                "/api/world/turn",
                json={
                    "session_id": f"voice-{index}",
                    "event_type": "user_question",
                    "gallery_id": gallery_id,
                    "artifact_id": artifact_id,
                    "text": "这件器物怎么做？",
                },
            )
            self.assertEqual(response.status_code, 200)
            body = response.json()
            self.assertEqual(len(body["turns"]), 1, gallery_id)
            self.assertIn(signature, body["turns"][0]["text"], gallery_id)

    def test_device_relationship_is_persistent_and_capped(self):
        self.assertEqual(application.get_device_relationship("device-a", "song_ceramic", "匠师"), 1)
        self.assertEqual(application.advance_device_relationship("device-a", "song_ceramic", "匠师"), 2)
        self.assertEqual(application.advance_device_relationship("device-a", "song_ceramic", "匠师"), 3)

    def test_stackchan_payload_uses_character_registry_identity(self):
        gallery = application.find_gallery("ceramics")
        artifact = application.find_artifact(gallery, "qing_imperial_porcelain")
        persona = application.get_artifact_persona(gallery, artifact)
        payload = application.stackchan_payload("测试台词", artifact, persona)
        self.assertEqual(payload["arguments"]["character_id"], persona["character_id"])
        self.assertTrue(payload["arguments"]["voice_id"])
        self.assertFalse(payload["execute"])

    def test_stackchan_playback_ack_preserves_original_event(self):
        published = application.publish_stackchan_state(
            {"text": "设备台词", "gallery_id": "ceramics"},
            "ack-session",
        )
        response = self.client.post(
            "/api/stackchan/playback-ack",
            json={
                "session_id": "ack-session",
                "event_id": published["event_id"],
                "line_id": "line-1",
                "status": "started",
            },
        )
        self.assertEqual(response.status_code, 200)
        state = self.client.get(
            "/api/stackchan/state",
            params={"session_id": "ack-session"},
        ).json()
        self.assertEqual(state["event_id"], published["event_id"])
        self.assertEqual(state["playback_ack"]["status"], "started")
        self.assertEqual(state["playback_ack"]["line_id"], "line-1")

    def test_palace_documents_have_required_fields(self):
        documents = application.build_palace_documents()
        palace = application.load_palace()
        expected_count = 1 + len(palace["galleries"]) + len(
            palace["building_history"]["galleries"]
        ) + sum(
            len(gallery["artifacts"]) for gallery in palace["galleries"]
        )
        self.assertEqual(len(documents), expected_count)
        for document in documents:
            for field in ("id", "type", "title", "source", "text"):
                self.assertTrue(document.get(field), f"{document.get('id')} missing {field}")

    def test_scene_partners_use_the_three_institution_roles(self):
        palace = application.load_palace()
        galleries = {gallery["id"]: gallery for gallery in palace["galleries"]}

        clock_gallery = galleries["clocks"]
        clock_artifact = application.find_artifact(clock_gallery, "automaton_clock")
        clock_primary = application.get_artifact_persona(clock_gallery, clock_artifact)
        clock_partner = application.scene_partner_persona(
            clock_gallery, clock_artifact, clock_primary
        )
        self.assertEqual(clock_primary["name"], "乾隆皇帝")
        self.assertEqual(clock_partner["name"], "造办处总管")

        treasure_gallery = galleries["treasures"]
        treasure_artifact = application.find_artifact(treasure_gallery, "tribute_treasure")
        treasure_primary = application.get_artifact_persona(treasure_gallery, treasure_artifact)
        treasure_partner = application.scene_partner_persona(
            treasure_gallery, treasure_artifact, treasure_primary
        )
        self.assertEqual(treasure_primary["name"], "藏宝臣")
        self.assertEqual(treasure_partner["name"], "乾隆皇帝")

    def test_scene_panel_adds_a_distinct_third_institution_voice(self):
        palace = application.load_palace()
        gallery = application.find_gallery("bronzes")
        artifact = application.find_artifact(gallery, "pre_qin_ritual_bronzes")
        primary = application.get_artifact_persona(gallery, artifact)
        partner = application.scene_partner_persona(gallery, artifact, primary)
        third = application.scene_third_persona(gallery, artifact, [primary, partner])
        messages, personas = application.build_scene_prompt("请会审这件器物", {
            "museum": palace["museum"],
            "gallery": gallery,
            "artifact": artifact,
            "contexts": application.retrieve_palace_contexts("青铜器", gallery, artifact),
        })
        self.assertEqual(len(personas), 3)
        self.assertEqual(len({persona["name"] for persona in personas}), 3)
        self.assertEqual(third["name"], "内务府总管")
        self.assertIn("三席会审", messages[0]["content"])

    def test_scene_fallback_uses_three_registered_roles(self):
        palace = application.load_palace()
        gallery = application.find_gallery("clocks")
        artifact = application.find_artifact(gallery, "automaton_clock")
        scene_text, personas = application.build_scene_fallback(
            {
                "museum": palace["museum"],
                "gallery": gallery,
                "artifact": artifact,
                "contexts": application.retrieve_palace_contexts(
                    "机械钟怎样报时",
                    gallery,
                    artifact,
                ),
            }
        )
        self.assertEqual(len(personas), 3)
        self.assertEqual(len({persona["name"] for persona in personas}), 3)
        for persona in personas:
            self.assertIn(f"{persona['name']}：", scene_text)

    def test_palace_index_is_cached_and_invalidated_by_signature(self):
        with patch.object(
            application,
            "_build_palace_documents_uncached",
            wraps=application._build_palace_documents_uncached,
        ) as build:
            first_documents, first_frequency = application._get_palace_index()
            second_documents, second_frequency = application._get_palace_index()
            self.assertIs(first_documents, second_documents)
            self.assertIs(first_frequency, second_frequency)
            self.assertEqual(build.call_count, 1)

            with patch.object(
                application,
                "_catalog_signature",
                return_value=(("changed", 1, 1),),
            ):
                application._get_palace_index()
            self.assertEqual(build.call_count, 2)

    def test_expired_sessions_are_removed_but_recent_state_is_kept(self):
        application.publish_web_state(
            {"gallery_id": "clocks"},
            session_id="recent",
        )
        stale = int((time.time() - 2 * 3600) * 1000)
        stale_relationship = int((time.time() - 400 * 86400) * 1000)
        payload = '{"active":true,"gallery_id":"clocks"}'
        with application.state_connection() as conn:
            conn.execute(
                "INSERT INTO web_state (session_id, payload, updated_at) VALUES (?, ?, ?)",
                ("stale", payload, stale),
            )
            conn.execute(
                "INSERT INTO stackchan_state (session_id, payload, created_at) VALUES (?, ?, ?)",
                ("stale", payload, stale),
            )
            conn.execute(
                """
                INSERT INTO device_relationships
                    (device_id, artifact_id, persona_name, score, updated_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                ("old-device", "song_ceramic", "匠师", 5, stale_relationship),
            )

        removed = application.cleanup_expired_state(ttl_hours=1)

        self.assertEqual(removed, 3)
        self.assertFalse(application.read_web_state("stale")["active"])
        self.assertFalse(application.read_stackchan_state("stale")["active"])
        self.assertTrue(application.read_web_state("recent")["active"])

    def test_runtime_cleanup_drops_stale_buckets_and_idle_locks(self):
        application._tts_locks["idle"] = asyncio.Lock()
        with application.state_connection() as conn:
            conn.execute(
                "INSERT INTO rate_limit_events (bucket_key, observed_at) VALUES (?, ?)",
                ("stale", time.time() - 61),
            )
            conn.execute(
                "INSERT INTO rate_limit_events (bucket_key, observed_at) VALUES (?, ?)",
                ("active", time.time()),
            )

        removed_buckets, removed_locks = application.cleanup_runtime_caches()
        application.cleanup_expired_state(ttl_hours=1)

        self.assertEqual(removed_buckets, 0)
        self.assertEqual(removed_locks, 1)
        self.assertNotIn("idle", application._tts_locks)
        with application.state_connection() as conn:
            buckets = {
                row[0] for row in conn.execute("SELECT bucket_key FROM rate_limit_events")
            }
        self.assertNotIn("stale", buckets)
        self.assertIn("active", buckets)

    def test_ai_rate_limit_returns_retry_after(self):
        with patch.dict(os.environ, {"AI_RATE_LIMIT_PER_MINUTE": "1"}):
            first = self.client.post(
                "/api/palace/chat",
                json={"question": ""},
            )
            second = self.client.post(
                "/api/palace/chat",
                json={"question": ""},
            )

        self.assertEqual(first.status_code, 422)
        self.assertEqual(second.status_code, 429)
        self.assertIn("Retry-After", second.headers)

    def test_security_headers_are_present(self):
        response = self.client.get(
            "/api/health",
            headers={"x-forwarded-proto": "https"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn("default-src 'self'", response.headers["Content-Security-Policy"])
        self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(response.headers["X-Frame-Options"], "SAMEORIGIN")
        self.assertIn("camera=(self)", response.headers["Permissions-Policy"])
        self.assertIn("max-age=31536000", response.headers["Strict-Transport-Security"])

    def test_ai_quota_failure_has_actionable_fallback_status(self):
        with (
            patch.object(
                application,
                "call_palace_llm",
                side_effect=RuntimeError("AllocationQuota.FreeTierOnly"),
            ),
            patch.object(
                application,
                "synthesize_with_timeout",
                new=AsyncMock(return_value=""),
            ),
        ):
            response = self.client.post(
                "/api/palace/chat",
                json={
                    "question": "请介绍这件文物",
                    "gallery_id": "clocks",
                    "artifact_id": "automaton_clock",
                },
            )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertTrue(body["degraded"])
        self.assertEqual(body["ai_status"]["status"], "fallback")
        self.assertEqual(body["ai_status"]["code"], "quota_exhausted")
        self.assertIn("额度", body["warnings"][0])
        self.assertNotIn("RuntimeError", body["warnings"][0])

    def test_ai_circuit_breaker_stops_repeated_provider_calls(self):
        provider_call = AsyncMock(side_effect=RuntimeError("AllocationQuota.FreeTierOnly"))
        with (
            patch.object(application.ai_service, "api_key", "test-key"),
            patch.object(
                application.ai_service.client.chat.completions,
                "create",
                new=provider_call,
            ),
        ):
            with self.assertRaises(RuntimeError):
                asyncio.run(
                    application.request_completion(
                        [{"role": "user", "content": "test"}],
                        0.0,
                    )
                )
            with self.assertRaises(AICircuitOpenError):
                asyncio.run(
                    application.request_completion(
                        [{"role": "user", "content": "test"}],
                        0.0,
                    )
                )

        self.assertEqual(provider_call.await_count, 1)
        self.assertEqual(application.ai_health_snapshot()["last_error"]["code"], "quota_exhausted")

    def test_one_transient_ai_failure_does_not_open_the_circuit(self):
        provider_call = AsyncMock(side_effect=RuntimeError("temporary provider error"))
        with (
            patch.object(application.ai_service, "api_key", "test-key"),
            patch.object(
                application.ai_service.client.chat.completions,
                "create",
                new=provider_call,
            ),
        ):
            with self.assertRaises(RuntimeError):
                asyncio.run(
                    application.request_completion(
                        [{"role": "user", "content": "test"}],
                        0.0,
                    )
                )
            first_health = application.ai_health_snapshot()
            self.assertFalse(first_health["circuit_open"])
            self.assertEqual(first_health["consecutive_failures"], 1)

            with self.assertRaises(RuntimeError):
                asyncio.run(
                    application.request_completion(
                        [{"role": "user", "content": "test"}],
                        0.0,
                    )
                )
            second_health = application.ai_health_snapshot()
            self.assertTrue(second_health["circuit_open"])
            self.assertEqual(second_health["consecutive_failures"], 2)

            with self.assertRaises(AICircuitOpenError):
                asyncio.run(
                    application.request_completion(
                        [{"role": "user", "content": "test"}],
                        0.0,
                    )
                )

        self.assertEqual(provider_call.await_count, 2)

    def test_public_config_exposes_session_pairing_without_secrets(self):
        with patch.dict(
            os.environ,
            {
                "DEFAULT_SESSION_ID": "hall-default",
                "STACKCHAN_SESSION_ID": "hall-device",
            },
        ):
            response = self.client.get("/api/config")

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["default_session_id"], "hall-default")
        self.assertEqual(body["stackchan_session_id"], "hall-device")
        self.assertEqual(body["ai"]["provider"], application.AI_SETTINGS.provider)
        self.assertEqual(body["ai"]["model"], application.AI_SETTINGS.model)
        self.assertNotIn("api_key", body)

    def test_health_reports_ai_circuit_and_request_id(self):
        with application.ai_service._lock:
            application.ai_service._circuit_until = time.monotonic() + 60
            application.ai_service._last_error = {
                "code": "quota_exhausted",
                "message": "quota",
                "retryable": False,
            }

        response = self.client.get("/api/health")

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.headers["X-Request-ID"])
        self.assertTrue(response.json()["ai"]["circuit_open"])
        self.assertEqual(response.json()["ai"]["last_error"]["code"], "quota_exhausted")

    def test_optional_device_token_rejects_unauthenticated_requests(self):
        with patch.dict(os.environ, {"DEVICE_API_TOKEN": "device-secret"}):
            rejected = self.client.post(
                "/api/device/chat",
                json={"device_id": "device-a", "with_audio": False},
            )

        self.assertEqual(rejected.status_code, 401)
        self.assertNotIn("device-secret", rejected.text)


if __name__ == "__main__":
    unittest.main()
