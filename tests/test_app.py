import asyncio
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
from palace_services.ai import AICircuitOpenError


class PalaceAppTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_db_path = application.STATE_DB_PATH
        application.STATE_DB_PATH = Path(self.temp_dir.name) / "state.db"
        application.init_state_db()
        self.saved_tts_locks = application._tts_locks.copy()
        application._tts_locks.clear()
        application.reset_palace_cache()
        application.reset_ai_circuit_breaker()
        self.client = TestClient(application.app)

    def tearDown(self):
        application.STATE_DB_PATH = self.original_db_path
        application.reset_palace_cache()
        application._tts_locks.clear()
        application._tts_locks.update(self.saved_tts_locks)
        application.reset_ai_circuit_breaker()
        self.temp_dir.cleanup()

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
        self.assertEqual(state["version"], 2)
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
                        {"speaker_id": "display_officer", "text": "臣先核对位置。"},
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
            self.assertNotIn("voice_id", call.kwargs)
            self.assertNotIn("timeout_seconds", call.kwargs)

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
                    "text": "皇上，你听见了吗？",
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
        self.assertEqual(captured["temperature"], 0.9)
        self.assertIn("这里都有谁？", captured["messages"][1]["content"])
        self.assertIn("陈设官：臣在。", captured["messages"][2]["content"])
        state = self.client.get(
            "/api/world/state",
            params={"session_id": "stream-session"},
        ).json()
        self.assertEqual(state["question_log"][-1]["text"], "皇上，你听见了吗？")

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
        expected_count = 1 + len(palace["galleries"]) + sum(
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
        self.assertEqual(treasure_primary["name"], "内务府总管")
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
        with sqlite3.connect(application.STATE_DB_PATH) as conn:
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
        with sqlite3.connect(application.STATE_DB_PATH) as conn:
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
        with sqlite3.connect(application.STATE_DB_PATH) as conn:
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
