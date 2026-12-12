import asyncio
import json
import io
import os
import tempfile
import sys
import threading
import unittest
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

import app as application
import stackchan_mcp_server as adapter
from palace_services.stackchan import named_role

EXPECTED_TOOLS = ["palace_museum_guide", "palace_request_observation", "palace_observation_status", "palace_visual_guide", "palace_device_status"]


class StackchanContractTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.previous_db = application.STATE_DB_PATH
        application.STATE_DB_PATH = Path(self.temp.name) / "state.db"
        application.init_state_db()
        self.client = TestClient(application.app)
        self.headers = {"X-Device-Token": "fixture-only-secret"}
        self.env = patch.dict(os.environ, {"DEVICE_API_TOKEN": "fixture-only-secret", "STACKCHAN_SESSION_ID": "", "AI_RATE_LIMIT_PER_MINUTE": "1000"})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        application.STATE_DB_PATH = self.previous_db
        self.temp.cleanup()

    def guide(self, session="hardware", **changes):
        payload = {"session_id": session, "gallery_id": "ceramics", "text": "Explain materials", **changes}

        async def fake_stream(messages, temperature):
            yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content="Materials and processes work together\u3002Different workers contribute to the finished object\u3002"))])

        with patch.object(application.ai_service, "stream", new=fake_stream):
            return self.client.post("/api/stackchan/guide", json=payload, headers=self.headers)

    def ack(self, result, status, index=0, headers=None):
        return self.client.post("/api/stackchan/playback-ack", headers=self.headers if headers is None else headers, json={
            "session_id": result["session_id"], "event_id": result["event_id"],
            "line_id": result["turns"][index]["delivery_id"], "status": status,
        })

    def test_device_endpoints_require_explicit_token(self):
        response = self.client.post("/api/stackchan/guide", json={"session_id": "hardware", "text": "hello"})
        self.assertEqual(response.status_code, 401)
        with patch.dict(os.environ, {"DEVICE_API_TOKEN": ""}):
            self.assertEqual(self.guide().status_code, 503)
            self.assertEqual(self.client.get("/api/stackchan/commands?session_id=hardware", headers=self.headers).status_code, 503)

    def test_token_is_scoped_to_the_configured_exhibit_session(self):
        with patch.dict(os.environ, {"STACKCHAN_SESSION_ID": "hall-01"}):
            self.assertEqual(self.guide().status_code, 403)
            self.assertEqual(self.guide("hall-01").status_code, 200)

    def test_browser_cannot_create_hardware_delivery_lines(self):
        response = self.client.post("/api/world/state", json={
            "session_id": "hardware", "delivery_lines": [{"channel": "stackchan"}],
        })
        self.assertEqual(response.status_code, 422)

    def test_gallery_overview_stays_unselected_and_uses_shared_role(self):
        self.client.post("/api/web/state", json={"session_id": "hardware", "gallery_id": "ceramics"})
        response = self.guide(gallery_id="clocks", artifact_id="automaton_clock")
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertEqual(result["schema_version"], 2)
        self.assertEqual(result["gallery_id"], "ceramics")
        self.assertIsNone(result["artifact_id"])
        self.assertEqual(result["character_id"], "tang_ying")
        self.assertEqual(result["transport"], "mcp_text")
        self.assertFalse(result["playback_acknowledged"])
        state = application.read_world_state("hardware")
        self.assertFalse(any(e["type"] == "answer_given" for e in state["memory_events"]))
        self.assertTrue(all(e["channel"] == "stackchan" for e in state["delivery_lines"]))

    def test_explicit_spoken_gallery_overrides_browser(self):
        self.client.post("/api/web/state", json={"session_id": "hardware", "gallery_id": "ceramics", "artifact_id": "song_ceramic"})
        response = self.guide(text="\u8bf7\u4ecb\u7ecd\u949f\u8868\u9986")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["gallery_id"], "clocks")
        self.assertIsNone(response.json()["artifact_id"])
        self.assertEqual(response.json()["character_id"], "clockmaker")

    def test_explicit_artifact_selects_its_gallery(self):
        result = self.guide(text="\u8bf7\u8bb2\u8bb2\u6e05\u5bab\u5fa1\u7528\u74f7").json()
        self.assertEqual(result["artifact_id"], "qing_imperial_porcelain")
        self.assertEqual(result["resolution_source"], "spoken_artifact")

    def test_missing_location_requires_user_selection(self):
        response = self.client.post("/api/stackchan/guide", json={"session_id": "hardware", "text": "this object"}, headers=self.headers)
        self.assertEqual(response.status_code, 422)

    def test_visit_recall_does_not_navigate_or_invent_a_delivered_answer(self):
        result = self.guide(text="陶瓷馆的材料有什么特点").json()
        self.ack(result, "submitted")
        self.guide(text="请带我去钟表馆")
        result = self.guide(text="刚才陶瓷馆讲了什么").json()
        self.assertEqual(result["gallery_id"], "clocks")
        self.assertEqual(result["resolution_source"], "visit_recall")
        self.assertEqual(result["character_id"], "stackchan")
        self.assertIn("还不能证明回答已经播放", result["text"])
        self.assertEqual(application.read_web_state("hardware")["gallery_id"], "clocks")
        self.assertEqual(self.guide(text="现在这个馆的机械结构呢").json()["character_id"], "clockmaker")

    def test_visit_recall_uses_receipted_memory_not_current_exhibit_evidence(self):
        result = self.guide(text="陶瓷馆的材料有什么特点").json()
        self.ack(result, "started")
        self.guide(text="请带我去钟表馆")
        result = self.guide(text="刚才陶瓷馆讲了什么").json()
        self.assertIn("Materials and processes", result["text"])
        self.assertEqual(result["verification"], "visit_record")
        other = self.guide(session="other-visit", text="刚才陶瓷馆讲了什么").json()
        self.assertIn("没有找到", other["text"])

    def test_treasure_primary_role_is_consistent_for_all_artifacts(self):
        for artifact in application.find_gallery("treasures")["artifacts"]:
            result = self.guide(session=f"treasure-{artifact['id']}", gallery_id="treasures",
                                artifact_id=artifact["id"], text="请介绍这个展品").json()
            self.assertEqual(result["character_id"], "treasure_keeper", result)

    def test_role_target_and_fact_gate_are_shared_with_browser(self):
        async def bad_stream(messages, temperature):
            yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content="\u5510\u82f1\u4eb2\u624b\u5236\u4f5c\u6bcf\u4e00\u4ef6\u5fa1\u7528\u74f7\u3002"))])

        with patch.object(application.ai_service, "stream", new=bad_stream):
            response = self.client.post("/api/stackchan/guide", headers=self.headers, json={
                "session_id": "hardware", "gallery_id": "ceramics", "artifact_id": "qing_imperial_porcelain",
                "target_character_id": "tang_ying", "text": "\u8c01\u5236\u4f5c\u7684",
            })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["verification"], "corrected")
        self.assertNotIn("\u5510\u82f1\u4eb2\u624b\u5236\u4f5c\u6bcf\u4e00\u4ef6", response.json()["text"])

    def test_chinese_role_tool_arguments_match_canonical_ids_in_every_gallery(self):
        for gallery in application.load_palace()["galleries"]:
            for target in ("qianlong", "乾隆", "乾隆皇帝", " 乾隆 "):
                with self.subTest(gallery=gallery["id"], target=target):
                    result = self.guide(session=f"aliases-{gallery['id']}", gallery_id=gallery["id"],
                                        target_character_id=target, text="你是谁？").json()
                    self.assertEqual(result.get("character_id"), "qianlong", result)
                    self.assertFalse(result["playback_acknowledged"])

    def test_qianlong_alias_can_delegate_clock_question_after_voice_navigation(self):
        self.assertEqual(self.guide(text="请带我去钟表馆").status_code, 200)
        result = self.guide(target_character_id="乾隆皇帝", text="让乾隆来讲解当前展馆").json()
        self.assertEqual(result.get("gallery_id"), "clocks", result)
        self.assertEqual({turn["speaker_id"] for turn in result["turns"] if turn.get("kind") != "invitation"},
                         {"qianlong", "clockmaker"})
        for turn in result["turns"]:
            if turn.get("kind") == "invitation":
                self.assertEqual(turn["speaker_id"], "stackchan")
                self.assertTrue(turn["walk_in"])

    def test_opening_without_gallery_delivers_full_script_before_gallery_choice(self):
        first = self.guide(gallery_id=None, text="带我参观故宫").json()
        self.assertEqual(first["scene_action"], "opening")
        self.assertIsNone(first["gallery_id"])
        self.assertIn("连接时空", first["text"])
        self.assertIn("想从哪一馆看起", first["speech_text"])
        self.assertEqual([turn["speaker_id"] for turn in first["turns"] if turn.get("intro_encounter")],
                         ["stackchan", "qianlong", "tang_ying", "clockmaker", "calligrapher_editor", "stackchan"])
        self.assertEqual(self.guide(text="我想先看钟表馆").json()["gallery_id"], "clocks")

    def test_status_questions_override_guide_and_use_courtyard_location(self):
        self.guide(text="乾隆皇帝呢")
        for question in ("我是问StackChan，帮我查一下其他人这会儿都在忙些什么", "小智，唐英现在在哪里", "故人居中现在有谁"):
            result = self.guide(text=question, target_character_id="qianlong").json()
            self.assertEqual(result["character_id"], "stackchan", result)
            self.assertIn(result["scene_action"], {"activity", "where"})
            self.assertEqual(result["role_selection"], "live_context")
        self.assertIn("故人庭", result["speech_text"])

    def test_current_gallery_is_live_and_never_guessed_from_tool_args(self):
        self.guide(text="乾隆皇帝呢")
        first = self.guide(text="StackChan，我们现在在哪个场馆？", target_character_id="qianlong").json()
        self.assertEqual((first["scene_action"], first["character_id"], first["speech_text"]),
                         ("location", "stackchan", "我们现在在陶瓷馆。"))
        self.assertEqual(self.guide(text="你是谁？").json()["character_id"], "qianlong")
        self.client.post("/api/web/state", json={"session_id": "hardware", "gallery_id": "clocks"})
        second = self.guide(text="现在网页打开的是哪个馆？").json()
        self.assertEqual(second["speech_text"], "我们现在在钟表馆。")
        self.assertEqual(self.guide(text="你是谁？").json()["character_id"], "clockmaker")
        self.client.post("/api/web/state", json={"session_id": "hardware", "view": "map"})
        on_map = self.guide(text="现在在哪个馆？").json()
        self.assertIsNone(on_map["gallery_id"])
        self.assertIn("还没进入展馆", on_map["speech_text"])

    def test_clock_question_does_not_replay_old_dynamic_question(self):
        session = "hardware"
        self.guide(text="带我去钟表馆")
        state = application.read_world_state(session)
        old = "乾隆，故人们现在在干什么？"
        recent = "钟表的报时机关怎样运转？"
        events = [
            {"id": "clock-question", "text": recent, "type": "visitor_question", "at": 1},
            {"id": "clock-answer", "text": "报时齿轮带动敲击。", "type": "answer_given", "question_text": recent, "at": 2},
            {"id": "dynamic-question", "text": old, "type": "visitor_question", "at": 3},
            {"id": "dynamic-answer", "text": "朕这里查不到他们现下的情形。", "type": "answer_given", "question_text": old, "at": 4},
        ]
        application.apply_memory_events(state, [
            {**event, "gallery_id": "clocks", "artifact_id": None, "known_by": ["qianlong"], "actor_id": "qianlong"}
            for event in events
        ])
        application.publish_persisted_state("world_state", "updated_at", state, session)

        captured = []
        async def stream(messages, temperature):
            captured.extend(messages)
            yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content="朕会先看报时是否清楚。"))])

        def ask(text):
            captured.clear()
            with patch.object(application.ai_service, "stream", new=stream):
                response = self.client.post("/api/stackchan/guide", headers=self.headers, json={
                    "session_id": session, "text": text,
                })
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["character_id"], "qianlong")
            return json.dumps(captured, ensure_ascii=False)

        context = ask("乾隆，继续讲")
        self.assertIn(recent, context)
        self.assertIn("报时齿轮带动敲击", context)
        self.assertNotIn(old, context)
        self.assertNotIn("朕这里查不到他们现下的情形", context)
        context = ask("乾隆，你最喜欢哪类钟表？")
        self.assertNotIn(old, context)
        self.assertNotIn(recent, context)
        self.assertNotIn("朕这里查不到他们现下的情形", context)

    def test_requesting_guide_by_title_stages_the_arrival(self):
        session = "hardware"
        self.client.post("/api/web/state", json={"session_id": session, "gallery_id": "clocks"})
        state, _ = application.advance_living_state(session)
        guide = state["living_world"]["actors"]["clockmaker"]
        guide["location_id"] = "guren_ting"
        guide["activity_until_minute"] = state["living_world"]["sim_minute"] + 20
        application.publish_persisted_state("world_state", "updated_at", state, session)
        for question in ("StackChan，帮我去请钟表馆的讲解人员来", "请本馆讲解员过来讲解"):
            response = self.guide(text=question, target_character_id="stackchan")
            self.assertEqual(response.status_code, 200, response.text)
            result = response.json()
            self.assertEqual(result["character_id"], "clockmaker")
            self.assertEqual(result["turns"][0].get("walk_in"), ["clockmaker"])
            self.assertEqual(result["answer_source"], "speaker_switch")

    def test_guide_titles_use_the_nine_gallery_assignments(self):
        for gallery in application.load_palace()["galleries"]:
            expected = application.WORLD_LOCAL_ACTORS[gallery["id"]]
            with self.subTest(gallery=gallery["id"]):
                self.assertEqual(application.summoned_world_character(f"小智，请{gallery['name']}的讲解员过来"), expected)
                self.assertEqual(application.summoned_world_character("麻烦帮我叫本馆的讲解人员来", gallery["id"]), expected)
        self.assertIsNone(application.summoned_world_character("钟表馆的讲解员主要讲什么？", "clocks"))

    def test_cross_gallery_guest_defers_professional_question(self):
        result = self.guide(text="能不能让唐英讲讲这件的材质", gallery_id="treasures").json()
        self.assertEqual(result["character_id"], "treasure_keeper", result)
        self.assertTrue(any(item["speaker_id"] == "tang_ying" and "藏宝臣" in item["text"] for item in result["turns"]))

    def test_departure_releases_old_hosts_without_waiting(self):
        from palace_services.living_world import host_visitor

        def host(actor, gallery):
            state, config = application.advance_living_state("hardware")
            characters, _ = application.living_character_data()
            host_visitor(state["living_world"], config, characters, actor, gallery)
            application.publish_persisted_state("world_state", "updated_at", state, "hardware")

        self.guide(text="带我去陶瓷馆")
        host("tang_ying", "ceramics")
        self.guide(text="带我去珍宝馆")
        host("treasure_keeper", "treasures")
        state = application.read_world_state("hardware")
        self.assertNotEqual(state["living_world"]["actors"]["tang_ying"]["activity_id"], "hosting")
        self.assertEqual(state["living_world"]["actors"]["treasure_keeper"]["activity_id"], "hosting")
        self.client.post("/api/web/state", json={"session_id": "hardware", "view": "map"})
        self.client.post("/api/world/living/action", json={
            "session_id": "hardware", "action": "host", "character_id": "treasure_keeper", "location_id": "treasures",
        })
        state = application.read_world_state("hardware")
        self.assertNotEqual(state["living_world"]["actors"]["treasure_keeper"]["activity_id"], "hosting")

    def test_device_travel_guest_and_scene_commands(self):
        self.client.get("/api/world/living?session_id=hardware")
        self.guide(text="乾隆皇帝呢")
        travel = self.guide(text="我想去雕塑馆").json()
        self.assertEqual(travel["turns"][0]["speaker_id"], "qianlong")
        self.assertEqual(travel["turns"][0]["text"], "好，我们去雕塑馆。")
        self.assertEqual(travel["active_role_id"], "sculptor")
        where = self.guide(text="唐英现在在哪里").json()
        self.assertEqual(where["scene_action"], "where")
        self.assertEqual(where["gallery_id"], "sculpture")
        guest = self.guide(text="能不能叫唐英来讲").json()
        self.assertEqual(guest["active_role_id"], "sculptor")
        self.assertIn("瓷胎", guest["speech_text"])
        self.assertNotIn("唐英：", guest["speech_text"])
        self.assertEqual(self.guide(text="打开人间书").json()["scene_action"], "memory")
        self.assertEqual(self.guide(text="本馆留念").json()["scene_action"], "gift")

    def test_role_aliases_do_not_bypass_speech_or_gallery_constraints(self):
        self.assertEqual(self.guide(target_character_id="唐英", text="你是谁？").json()["character_id"], "tang_ying")
        self.assertEqual(self.guide(target_character_id="not-a-role").status_code, 422)
        self.assertEqual(self.guide(target_character_id="游客").status_code, 422)
        self.client.post("/api/web/state", json={"session_id": "hardware", "gallery_id": "clocks"})
        guest = self.guide(target_character_id="唐英").json()
        self.assertEqual(guest["character_id"], "clockmaker")
        self.assertTrue(any(turn["speaker_id"] == "tang_ying" for turn in guest["turns"]))

    def test_playback_receipts_need_hardware_auth_and_start(self):
        result = self.guide().json()
        self.assertEqual(self.ack(result, "started", headers={}).status_code, 401)
        self.assertEqual(self.ack(result, "completed").status_code, 409)
        self.assertEqual(self.ack(result, "submitted").status_code, 200)
        self.assertFalse(any(e["type"] == "answer_given" for e in application.read_world_state("hardware")["memory_events"]))
        for index in range(len(result["turns"])):
            self.assertEqual(self.ack(result, "started", index).status_code, 200)
            self.assertEqual(self.ack(result, "completed", index).status_code, 200)
        state = application.read_world_state("hardware")
        answers = [e for e in state["memory_events"] if e["type"] == "answer_given"]
        self.assertEqual(len(answers), len(result["turns"]))
        self.assertTrue(all(e["status"] == "completed" for e in answers))
        self.assertEqual(application.read_stackchan_state("hardware")["event_id"], result["event_id"])
        command = self.client.get("/api/stackchan/commands?session_id=hardware", headers=self.headers).json()
        self.assertEqual(command["command"], "idle")
        self.assertEqual(command["turns"], [])

    def test_browser_cannot_acknowledge_device_voice(self):
        result = self.guide().json()
        response = self.client.post("/api/world/delivery", json={
            "session_id": "hardware", "line_id": result["turns"][0]["delivery_id"], "status": "displayed",
        })
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["detail"], "wrong_delivery_channel")

    def test_new_selection_revokes_device_lines_and_commands_stop(self):
        result = self.guide().json()
        self.client.post("/api/web/state", json={"session_id": "hardware", "gallery_id": "clocks"})
        self.assertEqual(self.ack(result, "started").status_code, 409)
        command = self.client.get("/api/stackchan/commands?session_id=hardware", headers=self.headers).json()
        self.assertEqual(command["command"], "stop")
        self.assertEqual(command["turns"], [])
        self.assertFalse(self.client.get("/api/stackchan/state?session_id=hardware").json()["active"])

    def test_browser_interrupt_revokes_device_turn_without_claiming_physical_stop(self):
        result = self.guide().json()
        self.ack(result, "started")
        self.client.post("/api/world/state", json={"session_id": "hardware", "playback": {"status": "interrupted"}})
        self.assertEqual(self.ack(result, "completed").status_code, 409)
        command = self.client.get("/api/stackchan/commands?session_id=hardware", headers=self.headers).json()
        self.assertEqual(command["command"], "stop")
        state = application.read_world_state("hardware")
        self.assertEqual(next(e for e in state["memory_events"] if e["type"] == "answer_given")["status"], "interrupted")

    def test_duplicate_request_id_reuses_issued_turn(self):
        first = self.guide(request_id="once").json()
        second = self.guide(request_id="once").json()
        self.assertEqual(first["event_id"], second["event_id"])
        self.assertEqual(first["turns"], second["turns"])
        self.assertEqual(self.guide(request_id="once", text="different").status_code, 409)

    def test_device_speech_is_dialogue_only_even_when_roles_delegate(self):
        result = self.guide(text="乾隆，请解释瓷器的烧造工艺", target_character_id="qianlong").json()
        self.assertEqual({turn["speaker_id"] for turn in result["turns"]}, {"qianlong", "tang_ying"})
        self.assertEqual(result["text"].replace("\n", ""), "".join(turn["text"] for turn in result["turns"]))
        self.assertEqual(result["speech_text"], result["text"])
        self.assertFalse(result["speak_role_names"])
        self.assertNotIn("乾隆皇帝：", result["text"])
        self.assertNotIn("唐英：", result["text"])
        self.assertEqual(result["active_role_id"], "tang_ying")
        self.assertTrue(all(turn["display_name"] for turn in result["turns"]))

    def test_followups_keep_role_until_explicit_switch_or_scene_change(self):
        first = self.guide(text="乾隆，你是谁？").json()
        self.assertEqual(first["active_role_id"], "qianlong")
        followup = self.guide(text="你是谁？", request_id="followup").json()
        self.assertEqual(followup["character_id"], "qianlong")
        self.assertEqual(followup["role_selection"], "continuation")
        duplicate = self.guide(text="你是谁？", request_id="followup").json()
        self.assertEqual(duplicate["event_id"], followup["event_id"])
        switched = self.guide(text="换唐英回答，你是谁？").json()
        self.assertEqual(switched["character_id"], "tang_ying")
        self.assertEqual(switched["role_selection"], "explicit")
        navigated = self.guide(text="请介绍钟表馆").json()
        self.assertEqual(navigated["character_id"], "clockmaker")
        self.assertEqual(navigated["role_selection"], "scene_default")

    def test_browser_reselection_resets_role_and_keeps_historical_guard(self):
        self.guide(text="乾隆，你是谁？")
        self.client.post("/api/web/state", json={"session_id": "hardware", "gallery_id": "clocks"})
        self.client.post("/api/web/state", json={"session_id": "hardware", "gallery_id": "ceramics"})
        result = self.guide(text="你是谁？").json()
        self.assertEqual(result["character_id"], "tang_ying")
        self.assertEqual(result["role_selection"], "scene_default")

    def test_embodied_prompt_does_not_change_web_prompt(self):
        captured = []

        async def stream(messages, temperature):
            captured.extend(messages)
            yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content="朕从宫廷审美讲起。"))])

        with patch.object(application.ai_service, "stream", new=stream):
            response = self.client.post("/api/stackchan/guide", headers=self.headers, json={
                "session_id": "hardware", "gallery_id": "ceramics", "text": "乾隆，你是谁？",
            })
        self.assertEqual(response.status_code, 200)
        self.assertIn("不是机器人转述", json.dumps(captured, ensure_ascii=False))
        self.assertIn("不冒充亲手制作", json.dumps(captured, ensure_ascii=False))

    def test_read_commands_does_not_create_new_voice_events(self):
        result = self.guide().json()
        for _ in range(2):
            command = self.client.get("/api/stackchan/commands?session_id=hardware", headers=self.headers).json()
            self.assertEqual(command["event_id"], result["event_id"])
            self.assertEqual(command["command"], "speak")

    def test_completed_first_line_does_not_hide_pending_second_line(self):
        result = self.guide().json()
        self.assertGreater(len(result["turns"]), 1)
        self.ack(result, "started")
        self.ack(result, "completed")
        command = self.client.get("/api/stackchan/commands?session_id=hardware", headers=self.headers).json()
        self.assertEqual(command["command"], "speak")
        self.assertEqual(command["line_statuses"][result["turns"][0]["delivery_id"]], "completed")
        self.assertEqual(command["line_statuses"][result["turns"][1]["delivery_id"]], "generated")

    def test_unknown_or_other_event_line_cannot_be_completed(self):
        result = self.guide().json()
        for line_id in (None, "made-up-line"):
            with self.subTest(line=line_id):
                response = self.client.post("/api/stackchan/playback-ack", headers=self.headers, json={
                    "session_id": "hardware", "event_id": result["event_id"], "line_id": line_id, "status": "started",
                })
                self.assertIn(response.status_code, {409, 422})


class McpAdapterTests(unittest.TestCase):
    def test_spoken_name_selection_ignores_mentions_inside_questions(self):
        aliases = {"乾隆": "qianlong", "唐英": "tang_ying"}
        self.assertEqual(named_role("请让乾隆来说", aliases), "qianlong")
        self.assertEqual(named_role("换唐英回答", aliases), "tang_ying")
        self.assertIsNone(named_role("唐英和乾隆有什么不同？", aliases))
        self.assertIsNone(named_role("这件和乾隆有关吗？", aliases))

    def test_enabled_internal_bridge_gets_process_only_auth_and_disabled_bridge_does_not(self):
        with patch.dict(os.environ, {"ENABLE_STACKCHAN_MCP_BRIDGE": "false", "DEVICE_API_TOKEN": ""}):
            application.prepare_stackchan_bridge()
            self.assertEqual(os.environ["DEVICE_API_TOKEN"], "")
        with patch.dict(os.environ, {"ENABLE_STACKCHAN_MCP_BRIDGE": "true", "XIAOZHI_MCP_ENDPOINT": "wss://fixture.invalid", "DEVICE_API_TOKEN": "", "STACKCHAN_SESSION_ID": "hall-fixture"}):
            application.prepare_stackchan_bridge()
            token = os.environ["DEVICE_API_TOKEN"]
            self.assertGreaterEqual(len(token), 40)
            application.prepare_stackchan_bridge()
            self.assertEqual(token, os.environ["DEVICE_API_TOKEN"])

    def test_only_bounded_guide_and_observation_tools_are_exposed(self):
        tools = asyncio.run(adapter.mcp.list_tools())
        self.assertEqual([tool.name for tool in tools], EXPECTED_TOOLS)

    def test_adapter_forwards_role_to_shared_backend_without_extra_model(self):
        with patch.dict(os.environ, {"STACKCHAN_SESSION_ID": "hall-01"}), patch.object(adapter, "guide_backend", return_value={"schema_version": 2, "text": "trusted", "request_fingerprint": "private"}) as backend:
            result = asyncio.run(adapter.palace_museum_guide("question", target_character_id="qianlong", max_chars=1))
        self.assertTrue(result.structuredContent["success"])
        self.assertEqual(result.content[0].text, "trusted")
        self.assertNotIn("request_fingerprint", result.structuredContent)
        self.assertEqual(backend.call_args.args[0]["target_character_id"], "qianlong")
        self.assertEqual(backend.call_args.args[0]["session_id"], "hall-01")

    def test_adapter_cannot_access_a_different_exhibit_session(self):
        with patch.dict(os.environ, {"STACKCHAN_SESSION_ID": "hall-01"}), patch.object(adapter, "guide_backend") as backend:
            result = asyncio.run(adapter.palace_museum_guide("question", session_id="another"))
        self.assertFalse(result.structuredContent["success"])
        self.assertTrue(result.isError)
        backend.assert_not_called()

    def test_adapter_http_error_does_not_leak_response_or_url_tokens(self):
        error = urllib.error.HTTPError("https://example.test/?token=SECRET", 401, "SECRET", {}, None)
        with patch.dict(os.environ, {"STACKCHAN_SESSION_ID": "hall-01"}), patch.object(adapter, "guide_backend", side_effect=error):
            result = asyncio.run(adapter.palace_museum_guide("question"))
        self.assertFalse(result.structuredContent["success"])
        self.assertNotIn("SECRET", result.model_dump_json())

    def test_http_errors_have_safe_specific_reasons_instead_of_pairing_for_everything(self):
        cases = [
            (422, "该角色不能作为回答者。", "invalid_speaker"),
            (422, "该角色不属于当前展馆，请选择本馆讲解者。", "speaker_outside_scene"),
            (422, "请选择网页展馆，或说出要参观的展馆名称。", "gallery_required"),
            (409, "device_context_changed", "context_changed"),
            (409, "当前场景不能执行该人物行动：target_not_present", "scene_action_rejected"),
            (401, "SECRET", "device_auth_failed"),
            (403, "设备只能访问绑定的展台会话。", "session_mismatch"),
            (429, "SECRET", "rate_limited"),
            (500, "SECRET", "backend_unavailable"),
        ]
        for status, detail, reason in cases:
            with self.subTest(status=status, reason=reason):
                error = urllib.error.HTTPError("https://backend.test/?token=SECRET", status, "SECRET", {}, io.BytesIO(json.dumps({"detail": detail}).encode()))
                with patch.dict(os.environ, {"STACKCHAN_SESSION_ID": "hall-01"}), patch.object(adapter, "guide_backend", side_effect=error):
                    result = asyncio.run(adapter.palace_museum_guide("question"))
                self.assertTrue(result.isError)
                self.assertEqual(result.structuredContent["reason"], reason)
                self.assertEqual(result.structuredContent["http_status"], status)
                self.assertNotIn("SECRET", result.model_dump_json())

    def test_http_error_body_is_bounded_and_non_json_does_not_leak(self):
        body = io.BytesIO(b'SECRET' * 2000)
        error = urllib.error.HTTPError("https://backend.test", 502, "error", {}, body)
        result = adapter.guide_http_error(error)
        self.assertEqual(body.tell(), 4096)
        self.assertNotIn("SECRET", json.dumps(result))

    def test_structured_roles_are_not_audible_and_legacy_combined_text_is_ignored(self):
        result = adapter.speech_result({
            "text": "乾隆皇帝：朕先看。唐英：我讲工艺。", "event_id": "private-event",
            "turns": [{"speaker_id": "qianlong", "text": "朕先看。"}, {"speaker_id": "tang_ying", "text": "我讲工艺。"}],
            "image_seen": False, "observation_source": "device_reported_text", "playback_acknowledged": False,
        }, "unused")
        self.assertEqual(result.content[0].text, "朕先看。\n我讲工艺。")
        self.assertEqual(result.structuredContent["turns"][0]["speaker_id"], "qianlong")
        self.assertFalse(result.structuredContent["image_seen"])
        self.assertFalse(result.structuredContent["playback_acknowledged"])

    def test_camera_tools_keep_request_handle_out_of_speech(self):
        with patch.object(adapter, "request_observation_result", return_value={"request_id": "camera-handle", "status": "awaiting_consent"}):
            result = asyncio.run(adapter.palace_request_observation("look"))
        self.assertEqual(result.structuredContent["request_id"], "camera-handle")
        self.assertIn("可以", result.content[0].text)
        self.assertNotIn("camera-handle", result.content[0].text)

    def test_adapter_rejects_cleartext_remote_or_embedded_secret_urls(self):
        for url in ("http://remote.example", "https://user:secret@example.test", "https://example.test?key=secret"):
            with self.subTest(url=url), patch.dict(os.environ, {"STACKCHAN_BACKEND_URL": url}):
                with self.assertRaises(ValueError):
                    adapter.guide_backend({})


class McpStdioTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_stdio_handshake_and_tool_call_without_hardware(self):
        requests = []

        class Backend(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                requests.append({"path": self.path, "token": self.headers.get("X-Device-Token"), "body": body})
                response = json.dumps({
                    "schema_version": 2, "text": "A verified fixture line.", "event_id": "fixture-event",
                    "turns": [{"speaker_id": "tang_ying", "text": "A verified fixture line.", "delivery_id": "issued"}],
                    "playback_acknowledged": False,
                }).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(response)))
                self.end_headers()
                self.wfile.write(response)

            def log_message(self, *_args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Backend)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        env = {
            **os.environ, "STACKCHAN_SESSION_ID": "hall-stdio", "DEVICE_API_TOKEN": "stdio-fixture",
            "STACKCHAN_BACKEND_URL": f"http://127.0.0.1:{server.server_port}",
            "ENABLE_STACKCHAN_MCP_BRIDGE": "false", "PYTHONIOENCODING": "utf-8",
            "DEEPSEEK_API_KEY": "", "CULTURE_AGENT_DASHSCOPE_API_KEY": "", "DASHSCOPE_API_KEY": "",
        }

        async def verify():
            params = StdioServerParameters(command=sys.executable, args=[str(adapter.ROOT / "stackchan_mcp_server.py")], env=env)
            async with stdio_client(params) as (reader, writer):
                async with ClientSession(reader, writer) as session:
                    initialized = await session.initialize()
                    self.assertIn("不是转述员", initialized.instructions)
                    listed = await session.list_tools()
                    self.assertEqual([item.name for item in listed.tools], EXPECTED_TOOLS)
                    result = await session.call_tool("palace_museum_guide", {"question": "explain", "target_character_id": "tang_ying"})
                    self.assertFalse(result.isError)
                    text = "".join(item.text for item in result.content if item.type == "text")
                    self.assertEqual(text, "A verified fixture line.")
                    self.assertEqual(result.structuredContent["event_id"], "fixture-event")
                    self.assertFalse(result.structuredContent["playback_acknowledged"])

        try:
            await asyncio.wait_for(verify(), timeout=25)
        finally:
            await asyncio.to_thread(server.shutdown)
            server.server_close()
            thread.join(timeout=3)
        self.assertEqual(len(requests), 1)
        self.assertEqual(requests[0]["path"], "/api/stackchan/guide")
        self.assertEqual(requests[0]["token"], "stdio-fixture")
        self.assertEqual(requests[0]["body"]["session_id"], "hall-stdio")
