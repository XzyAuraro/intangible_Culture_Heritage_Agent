import copy
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

import app as application
from palace_services.living_world import (
    advance_living_world,
    fallback_living_utterance,
    initialize_living_world,
    living_snapshot,
    normalize_self_reference,
    self_reference_term,
    temporal_action_violation,
)


ROOT = Path(__file__).resolve().parents[1]
START_MS = 1_800_000_000_000


class LivingWorldEngineTests(unittest.TestCase):
    def setUp(self):
        self.config = json.loads(
            (ROOT / "data" / "living_world.json").read_text(encoding="utf-8")
        )
        self.characters = application.load_character_registry()["characters"]

    def test_beijing_clock_and_legacy_rebase(self):
        world = initialize_living_world("clock", self.config, self.characters, START_MS)
        expected = (START_MS // 60000 + 480) % 1440
        self.assertEqual(world["sim_minute"], expected)
        del world["day_zero"]
        for minute in [0, 1, 4, 5, 6, 1500]:
            advance_living_world(world, self.config, self.characters, START_MS + minute * 60000)
            self.assertEqual(world["sim_minute"] % 1440, (expected + minute) % 1440)

    def test_time_changes_activity_without_story_beats(self):
        living = initialize_living_world(
            "living-engine",
            self.config,
            self.characters,
            START_MS,
        )
        before = copy.deepcopy(living["actors"])
        self.assertNotIn("story_beat", living)
        self.assertNotIn("stories", living)
        advance_living_world(
            living,
            self.config,
            self.characters,
            START_MS + 600_000,
            force_minutes=600,
        )
        after = living["actors"]
        self.assertGreater(living["sim_minute"], 490)
        self.assertTrue(
            any(
                before[actor_id]["activity_id"] != actor["activity_id"]
                for actor_id, actor in after.items()
            )
            or any(event["type"] in {"activity", "move", "encounter"} for event in living["events"])
        )
        self.assertTrue(living["events"])
        self.assertGreater(len(living["letters"]), 2)
        snapshot = living_snapshot(living, self.config, self.characters)
        self.assertEqual(snapshot["history"]["window_hours"], 24)
        self.assertGreater(len(snapshot["history"]["activity_segments"]), 12)

    def test_each_session_develops_its_own_state(self):
        left = initialize_living_world("independent-left", self.config, self.characters, START_MS)
        right = initialize_living_world("independent-right", self.config, self.characters, START_MS)
        advance_living_world(left, self.config, self.characters, START_MS + 180_000)
        advance_living_world(right, self.config, self.characters, START_MS + 180_000)
        left_state = {
            actor_id: (actor["location_id"], actor["activity_id"])
            for actor_id, actor in left["actors"].items()
        }
        right_state = {
            actor_id: (actor["location_id"], actor["activity_id"])
            for actor_id, actor in right["actors"].items()
        }
        self.assertNotEqual(left_state, right_state)
        self.assertEqual(living_snapshot(left, self.config, self.characters)["session_id"], "independent-left")

    def test_appearance_question_uses_project_costume_description(self):
        living = initialize_living_world("appearance", self.config, self.characters, START_MS)
        appearance = {
            actor_id: actor.get("appearance") or {}
            for actor_id, actor in self.characters.items()
        }
        text = fallback_living_utterance(
            living,
            self.characters,
            appearance,
            actor_id="qianlong",
            location_id="yushang_zhai",
            user_text="为什么穿这件衣服？",
            trigger="residence_question",
        )
        self.assertIn("项目形象", text)
        self.assertIn("明黄", text)

    def test_historical_people_cannot_perform_modern_actions(self):
        self.assertEqual(
            temporal_action_violation(
                self.config,
                "qianlong",
                "朕刚拿起手机看了看，又自拍了一张。",
            ),
            "拿起手机",
        )
        self.assertIsNone(
            temporal_action_violation(
                self.config,
                "qianlong",
                "朕不知手机为何物，也不会拍照。",
            )
        )
        self.assertIsNone(
            temporal_action_violation(
                self.config,
                "stackchan",
                "我整理了一条设备记录。",
            )
        )
        for actor_id, actor in self.config["actors"].items():
            for activity in actor["activities"]:
                self.assertIsNone(
                    temporal_action_violation(
                        self.config,
                        actor_id,
                        activity["label"],
                    ),
                    activity,
                )

    def test_fallback_does_not_use_novelistic_narration(self):
        living = initialize_living_world("natural-speech", self.config, self.characters, START_MS)
        appearance = {
            actor_id: actor.get("appearance") or {}
            for actor_id, actor in self.characters.items()
        }
        text = fallback_living_utterance(
            living,
            self.characters,
            appearance,
            actor_id="qianlong",
            location_id="yushang_zhai",
            user_text="",
            trigger="observation_room",
        )
        self.assertNotIn("你若愿意", text)
        self.assertNotIn("看这件事会往哪里去", text)
        self.assertIn("朕", text)
        self.assertNotIn("我", text)

    def test_self_reference_matches_identity_and_addressee(self):
        self.assertEqual(self_reference_term(self.config, "qianlong"), "朕")
        self.assertEqual(self_reference_term(self.config, "tang_ying", "qianlong"), "臣")
        self.assertEqual(self_reference_term(self.config, "treasure_keeper"), "下官")
        self.assertEqual(
            normalize_self_reference(
                self.config,
                "qianlong",
                "我正看题跋，你告诉我你在想什么。",
            ),
            "朕正看题跋，你告诉朕你在想什么。",
        )
        self.assertEqual(
            normalize_self_reference(
                self.config,
                "tang_ying",
                "我认为还得再看一次火色。",
                "qianlong",
            ),
            "臣认为还得再看一次火色。",
        )
        self.assertEqual(
            normalize_self_reference(
                self.config,
                "treasure_keeper",
                "我方才正在核对登记。",
            ),
            "下官方才正在核对登记。",
        )


class LivingWorldApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.original_db = application.STATE_DB_PATH
        application.STATE_DB_PATH = Path(self.temp.name) / "state.db"
        application.init_state_db()
        self.client = TestClient(application.app)

    def tearDown(self):
        application.STATE_DB_PATH = self.original_db
        self.temp.cleanup()

    def test_snapshot_advances_and_actions_generate_situated_dialogue(self):
        with patch.object(application.ai_service, "api_key", ""):
            first = self.client.get("/api/world/living?session_id=living-api")
            self.assertEqual(first.status_code, 200, first.text)
            payload = first.json()
            self.assertEqual(len(payload["actors"]), 12)
            self.assertTrue(payload["clock"]["label"])
            self.assertTrue(payload["letters"])
            self.assertEqual(payload["history"]["window_hours"], 24)
            self.assertGreaterEqual(len(payload["history"]["activity_segments"]), 12)
            qianlong_location = payload["actors"]["qianlong"]["location_id"]
            letter_id = payload["letters"][0]["id"]
            opened = self.client.post(
                "/api/world/living/action",
                json={
                    "session_id": "living-api",
                    "action": "read_letter",
                    "letter_id": letter_id,
                },
            )
            self.assertEqual(opened.status_code, 200, opened.text)
            self.assertTrue(next(item for item in opened.json()["living"]["letters"] if item["id"] == letter_id)["read"])
            acted = self.client.post(
                "/api/world/living/action",
                json={
                    "session_id": "living-api",
                    "action": "ask",
                    "location_id": qianlong_location,
                    "character_id": "qianlong",
                    "text": "为什么穿这件衣服？",
                    "trigger": "residence_question",
                },
            )
            self.assertEqual(acted.status_code, 200, acted.text)
            body = acted.json()
            self.assertEqual(body["utterance"]["actor_id"], "qianlong")
            self.assertEqual(body["utterance"]["source"], "simulation")
            self.assertIn("项目形象", body["utterance"]["text"])
            self.assertEqual(len(body["turns"]), 1)
            state = application.read_world_state("living-api")
            self.assertFalse(state["story_progress"])
            self.assertEqual(state["living_world"]["visitor"]["location_id"], qianlong_location)
            self.assertTrue(
                any(event["type"] == "living_dialogue" for event in state["memory_events"])
            )
            self.assertGreaterEqual(len(state["living_world"]["conversation"]), 2)

    def test_wait_advances_only_preview(self):
        before = self.client.get("/api/world/living?session_id=living-wait").json()
        after = self.client.post(
            "/api/world/living/action",
            json={
                "session_id": "living-wait",
                "action": "wait",
                "location_id": "guren_ting",
            },
        )
        self.assertEqual(after.status_code, 200, after.text)
        actual = self.client.get("/api/world/living?session_id=living-wait").json()
        self.assertLess(actual["sim_minute"], after.json()["living"]["sim_minute"])
        self.assertGreater(
            after.json()["living"]["clock"]["day"] * 1440
            + after.json()["living"]["clock"]["minute_of_day"],
            before["clock"]["day"] * 1440 + before["clock"]["minute_of_day"],
        )

    @patch.dict("os.environ", AI_RATE_LIMIT_PER_MINUTE="1", RATE_LIMIT_PER_MINUTE="2")
    def test_presence_and_dialogue_have_separate_limits(self):
        def post(action):
            return self.client.post("/api/world/living/action", json={
                "action": action, "session_id": "presence-limit", "location_id": "ceramics",
                "character_id": "tang_ying",
            })
        self.assertEqual(post("hover").status_code, 200)
        self.assertEqual(post("host").status_code, 200)
        self.assertEqual(post("host").status_code, 429)
        self.assertEqual(post("wait").status_code, 200)
        self.assertEqual(post("wait").status_code, 429)

    def test_visit_is_persisted_and_scoped(self):
        request = dict(session_id="hosting", action="host", character_id="tang_ying",
                       location_id="ceramics")
        response = self.client.post("/api/world/living/action", json=request)
        self.assertEqual(response.status_code, 200, response.text)
        saved = self.client.get("/api/world/living?session_id=hosting").json()
        actor = saved["actors"]["tang_ying"]
        self.assertEqual((actor["location_id"], actor["activity_id"]), ("ceramics", "hosting"))
        request["location_id"] = "map"
        self.assertEqual(self.client.post("/api/world/living/action", json=request).status_code, 422)

    def test_model_output_with_anachronistic_action_is_rejected(self):
        with patch.object(application.ai_service, "api_key", "test-key"):
            first = self.client.get("/api/world/living?session_id=period-guard").json()
            location = first["actors"]["qianlong"]["location_id"]

            async def fake_complete(*_args, **_kwargs):
                return SimpleNamespace(
                    choices=[
                        SimpleNamespace(
                            message=SimpleNamespace(
                                content="朕刚拿起手机看了看，又自拍了一张。"
                            )
                        )
                    ]
                )

            with patch.object(application.ai_service, "complete", new=fake_complete):
                response = self.client.post(
                    "/api/world/living/action",
                    json={
                        "session_id": "period-guard",
                        "action": "observe",
                        "location_id": location,
                        "character_id": "qianlong",
                    },
                )
        self.assertEqual(response.status_code, 200, response.text)
        utterance = response.json()["utterance"]
        self.assertEqual(utterance["source"], "period_guard")
        self.assertNotIn("手机", utterance["text"])
        self.assertNotIn("自拍", utterance["text"])

    def test_novelistic_style_guard_replaces_unnatural_line(self):
        with patch.object(application.ai_service, "api_key", "test-key"):
            first = self.client.get("/api/world/living?session_id=style-guard").json()
            location = first["actors"]["qianlong"]["location_id"]

            async def fake_complete(*_args, **_kwargs):
                return SimpleNamespace(
                    choices=[
                        SimpleNamespace(
                            message=SimpleNamespace(
                                content="你若愿意，可以留一会儿，看这件事会往哪里去。"
                            )
                        )
                    ]
                )

            with patch.object(application.ai_service, "complete", new=fake_complete):
                response = self.client.post(
                    "/api/world/living/action",
                    json={
                        "session_id": "style-guard",
                        "action": "observe",
                        "location_id": location,
                        "character_id": "qianlong",
                    },
                )
        self.assertEqual(response.status_code, 200, response.text)
        utterance = response.json()["utterance"]
        self.assertEqual(utterance["source"], "style_guard")
        self.assertNotIn("你若愿意", utterance["text"])
        self.assertNotIn("往哪里去", utterance["text"])

    def test_timeout_uses_grounded_palace_answer_instead_of_activity_loop(self):
        with patch.object(application.ai_service, "api_key", "test-key"):
            first = self.client.get("/api/world/living?session_id=grounded-fallback").json()
            location = first["actors"]["qianlong"]["location_id"]

            async def timed_out(*_args, **_kwargs):
                raise TimeoutError("fixture timeout")

            with patch.object(application.ai_service, "complete", new=timed_out):
                response = self.client.post(
                    "/api/world/living/action",
                    json={
                        "session_id": "grounded-fallback",
                        "action": "ask",
                        "location_id": location,
                        "character_id": "qianlong",
                        "text": "你能给我介绍一下宫中的生活吗？",
                        "trigger": "free_dialogue",
                    },
                )
        self.assertEqual(response.status_code, 200, response.text)
        utterance = response.json()["utterance"]
        self.assertEqual(utterance["source"], "local_rag")
        self.assertNotIn("你这句话", utterance["text"])
        self.assertTrue(any(token in utterance["text"] for token in ("宫", "殿", "起居", "陈设")))

    def test_stackchan_can_relay_an_arbitrary_question(self):
        with patch.object(application.ai_service, "api_key", "test-key"):
            first = self.client.get("/api/world/living?session_id=relay-freeform").json()
            location = first["actors"]["qianlong"]["location_id"]
            prompts = []

            async def fake_complete(messages, **_kwargs):
                prompts.append(messages[1]["content"])
                if "StackChan" in messages[0]["content"]:
                    text = "我替今客问一句：你是否愿意说说刚才的停顿？"
                else:
                    text = "朕听见了。你问的是一个自由的问题，朕正按眼下的心绪回答。"
                return SimpleNamespace(
                    choices=[SimpleNamespace(message=SimpleNamespace(content=text))]
                )

            with patch.object(application.ai_service, "complete", new=fake_complete):
                response = self.client.post(
                    "/api/world/living/action",
                    json={
                        "session_id": "relay-freeform",
                        "action": "ask",
                        "location_id": location,
                        "character_id": "qianlong",
                        "text": "你愿意说说刚才那次停顿吗？",
                        "trigger": "stackchan_relay",
                        "via_stackchan": True,
                    },
                )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual([turn["actor_id"] for turn in body["turns"]], ["stackchan", "qianlong"])
        self.assertEqual(body["turns"][-1]["source"], "ai")
        self.assertEqual(len(prompts), 2)
        self.assertIn("你愿意说说刚才那次停顿吗", prompts[0])
        conversation = body["living"]["conversation"]
        self.assertEqual(
            [item["speaker_id"] for item in conversation],
            ["visitor", "stackchan", "qianlong"],
        )

    def test_existing_session_is_migrated_away_from_stale_unnatural_line(self):
        session = "legacy-natural-speech"
        config = application.load_living_world_config()
        characters = application.load_character_registry()["characters"]
        living = initialize_living_world(
            session,
            config,
            characters,
            1_800_000_000_000,
        )
        stale = "带着图纸去故人庭坐坐。你若愿意，可以留一会儿，看这件事会往哪里去。"
        living["conversation"] = [
            {
                "id": "legacy-line",
                "speaker_id": "yangshi_lei_craftsman",
                "to": "visitor",
                "location_id": "guren_ting",
                "text": stale,
            },
            {
                "id": "legacy-repeat",
                "speaker_id": "qianlong",
                "to": "visitor",
                "location_id": "yushang_zhai",
                "text": "你这句话朕听见了。朕眼下正看题跋，你想知道的可以接着问。",
            },
        ]
        living["utterances"] = [
            {
                "id": "legacy-line",
                "actor_id": "yangshi_lei_craftsman",
                "text": stale,
                "source": "simulation",
            },
            {
                "id": "legacy-repeat",
                "actor_id": "qianlong",
                "text": "你这句话朕听见了。朕眼下正看题跋，你想知道的可以接着问。",
                "source": "simulation",
            },
        ]
        state = application.default_world_state(session)
        state["active"] = True
        state["living_world"] = living
        application.publish_persisted_state("world_state", "updated_at", state, session)

        response = self.client.get(f"/api/world/living?session_id={session}")
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        serialized = json.dumps(payload, ensure_ascii=False)
        self.assertNotIn("你若愿意", serialized)
        self.assertNotIn("看这件事会往哪里去", serialized)
        self.assertNotIn("你想知道的可以接着问", serialized)
        self.assertTrue(payload["conversation"][0]["text"])
        stored = json.dumps(application.read_world_state(session), ensure_ascii=False)
        self.assertNotIn("你若愿意", stored)
        self.assertNotIn("看这件事会往哪里去", stored)
        self.assertNotIn("你想知道的可以接着问", stored)


if __name__ == "__main__":
    unittest.main()
