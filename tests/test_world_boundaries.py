import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

import app as application
from palace_services.delivery import queue_delivery
from palace_services.memory import build_answer_memory, character_memory_brief, detect_user_signals


MAIN_TEXT = "The materials and craftsmanship need separate consideration. Different craftspeople collaborated on the finished object."
SIMPLIFY = "\u6211\u6ca1\u542c\u61c2\uff0c\u8bf7\u7b80\u5355\u4e00\u70b9\u3002"


class WorldBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.original_db = application.STATE_DB_PATH
        application.STATE_DB_PATH = Path(self.temp.name) / "state.db"
        application.init_state_db()
        self.client = TestClient(application.app)

    def tearDown(self):
        application.STATE_DB_PATH = self.original_db
        self.temp.cleanup()

    def chat(self, session="boundary", **changes):
        payload = {
            "session_id": session, "gallery_id": "ceramics",
            "artifact_id": "qing_imperial_porcelain", "text": "Explain materials",
            "target_character_id": "tang_ying", "ensemble": False, **changes,
        }

        async def fake_stream(messages, temperature):
            yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=MAIN_TEXT))])

        with patch.object(application.ai_service, "stream", new=fake_stream):
            response = self.client.post("/api/world/chat/stream", json=payload)
        self.assertEqual(response.status_code, 200, response.text)
        events = [(block.splitlines()[0][7:], json.loads(block.split("data: ", 1)[1]))
                  for block in response.text.split("\n\n") if block.startswith("event:")]
        return dict(events), events

    def ack(self, line, status, session="boundary"):
        return self.client.post("/api/world/delivery", json={
            "session_id": session, "line_id": line["delivery_id"], "status": status,
        })

    def finish(self, done, session="boundary"):
        resolved = 0
        for line in done["turns"]:
            for status in ("displayed", "completed"):
                response = self.ack(line, status, session)
                self.assertEqual(response.status_code, 200, response.text)
                resolved += response.json()["resolved_thread_count"]
        return resolved

    def test_generated_lines_are_not_memories_or_resolved_questions(self):
        events, _ = self.chat(text=SIMPLIFY, target_character_id="stackchan")
        state = application.read_world_state("boundary")
        self.assertFalse(any(e["type"] == "answer_given" for e in state["memory_events"]))
        self.assertEqual(state["unresolved_threads"][0]["status"], "open")
        self.assertEqual(self.finish(events["done"]), 1)
        state = application.read_world_state("boundary")
        self.assertEqual(state["unresolved_threads"][0]["status"], "resolved")
        copies = [e for e in state["character_memory"]["stackchan"] if e["type"] == "understanding_need"]
        self.assertTrue(all(e["status"] == "resolved" for e in copies))
        count = len(state["memory_events"])
        self.finish(events["done"])
        self.assertEqual(len(application.read_world_state("boundary")["memory_events"]), count)

    def test_received_question_is_kept_even_if_the_answer_is_cancelled(self):
        self.chat(text="RECEIVED_BUT_NOT_ANSWERED")
        events = application.read_world_state("boundary")["memory_events"]
        self.assertEqual(len([e for e in events if e["type"] == "visitor_question"]), 1)
        self.assertFalse(any(e["type"] == "answer_given" for e in events))

    def test_real_web_state_gallery_overview_does_not_select_the_first_artifact(self):
        for gallery_id, guide in application.WORLD_LOCAL_ACTORS.items():
            with self.subTest(gallery=gallery_id):
                response = self.client.post("/api/web/state", json={
                    "session_id": "overview", "gallery_id": gallery_id, "artifact_id": None,
                    "view": "gallery",
                })
                self.assertEqual(response.status_code, 200)
                self.assertIsNone(response.json()["artifact_id"])
                self.assertIsNone(response.json()["artifact_title"])
                events, _ = self.chat("overview", gallery_id=gallery_id, artifact_id=None, target_character_id=guide)
                self.assertIn("done", events)
                self.finish(events["done"], "overview")

    def test_cross_gallery_host_delegation_connects_both_participants(self):
        for gallery_id, guide in application.WORLD_LOCAL_ACTORS.items():
            with self.subTest(gallery=gallery_id):
                session = f"delegation-{gallery_id}"
                application.update_world_state({"actors": [{
                    "character_id": "qianlong", "presence": "on_site", "location_id": "original_display",
                }]}, session)
                self.client.post("/api/web/state", json={"session_id": session, "gallery_id": gallery_id})
                events, _ = self.chat(session, gallery_id=gallery_id, artifact_id=None,
                                      target_character_id="qianlong", text="\u8bb2\u89e3\u5de5\u827a")
                self.assertEqual(events["done"]["speaker_id"], guide)
                self.assertEqual(events["done"]["turns"][0]["speaker_id"], "qianlong")
                actor = application.read_world_state(session)["actors"]["qianlong"]
                self.assertEqual(actor["location_id"], gallery_id)
                self.assertEqual(actor["presence"], "remote_voice")

    def test_personal_manufacture_question_stays_with_the_named_host(self):
        events, _ = self.chat(target_character_id="qianlong",
                              text="\u8fd9\u4e2a\u74f7\u5668\u662f\u4f60\u4eb2\u624b\u70e7\u7684\u5417")
        self.assertEqual(events["done"]["speaker_id"], "qianlong")
        self.assertIsNone(events["done"]["delegation"])

    def test_all_parts_must_complete_before_resolving_a_clarification(self):
        signals, _ = detect_user_signals(
            SIMPLIFY, speaker_id="stackchan", local_actor_id="tang_ying",
            gallery_id="ceramics", artifact_id=None,
        )
        state = application.update_world_state({
            "current_turn_id": "multipart", "gallery_id": "ceramics", "artifact_id": None,
            "memory_events": signals,
        }, "boundary")
        turns = [{"speaker_id": "stackchan", "text": text} for text in ("First part", "Second part")]
        queue_delivery(
            state, turns, turn_id="multipart", gallery_id="ceramics", artifact_id=None,
            question=SIMPLIFY, verification="source_scoped", evidence_level="gallery-level",
            source_ids=[], resolve_ids=[state["unresolved_threads"][0]["id"]], known_by=["stackchan"],
        )
        application.update_world_state({"delivery_lines": state["delivery_lines"]}, "boundary")
        for index in (1, 0):
            self.assertEqual(self.ack(turns[index], "displayed").status_code, 200)
            response = self.ack(turns[index], "completed")
            self.assertEqual(response.json()["resolved_thread_count"], 1 if index == 0 else 0)

    def test_late_companion_cannot_mutate_a_new_turn(self):
        async def companion(*args):
            application.update_world_state({"current_turn_id": "new-turn", "gallery_id": "clocks"}, "boundary")
            return {"speaker_id": "qianlong", "text": "A late observation.", "kind": "interjection"}

        with patch.object(application, "room_interjection", new=companion):
            events, _ = self.chat(ensemble=True)
        self.assertNotIn("actor_line", events)
        state = application.read_world_state("boundary")
        self.assertEqual(state["gallery_id"], "clocks")
        self.assertFalse(any(e.get("candidate_source") == "companion_rule" for e in state["director_actions"]))

    def test_display_failed_and_interrupted_do_not_mean_heard(self):
        events, _ = self.chat(text=SIMPLIFY, target_character_id="stackchan")
        line = events["done"]["turns"][0]
        self.assertEqual(self.ack(line, "completed").status_code, 409)
        for status in ("displayed", "failed", "displayed", "interrupted"):
            self.assertEqual(self.ack(line, status).status_code, 200)
        state = application.read_world_state("boundary")
        answer = next(e for e in state["memory_events"] if e["type"] == "answer_given")
        self.assertEqual(answer["status"], "interrupted")
        self.assertEqual(state["unresolved_threads"][0]["status"], "open")
        self.assertNotIn("\u7f51\u9875\u64ad\u653e\u5b8c\u6210", character_memory_brief(state, "stackchan"))

    def test_receipts_cannot_invent_lines_cross_sessions_or_finish_old_turns(self):
        events, _ = self.chat()
        line = events["done"]["turns"][0]
        self.assertEqual(self.ack(line, "displayed", "other-session").status_code, 404)
        self.chat(text="A newer question")
        self.assertEqual(self.ack(line, "displayed").status_code, 409)
        self.assertFalse(any(e["type"] == "answer_given" for e in application.read_world_state("boundary")["memory_events"]))

    def test_receipts_reject_a_new_gallery(self):
        events, _ = self.chat()
        application.publish_web_state({"gallery_id": "clocks", "artifact_id": None}, "boundary")
        self.assertEqual(self.ack(events["done"]["turns"][0], "displayed").status_code, 409)

    def test_receipts_do_not_use_the_chat_write_rate_budget(self):
        events, _ = self.chat()
        with patch.dict(os.environ, {"STATE_RATE_LIMIT_PER_MINUTE": "1"}):
            first = self.client.post("/api/world/state", json={"session_id": "boundary"})
            self.assertEqual(first.status_code, 200)
            repeat = self.client.post("/api/world/state", json={"session_id": "boundary"})
            self.assertEqual(repeat.status_code, 429)
            self.assertEqual(self.ack(events["done"]["turns"][0], "displayed").status_code, 200)

    def test_unrelated_or_other_gallery_answers_do_not_close_a_thread(self):
        signals, _ = detect_user_signals(
            SIMPLIFY, speaker_id="tang_ying", local_actor_id="tang_ying",
            artifact_id=None, gallery_id="ceramics",
        )
        application.update_world_state({"gallery_id": "ceramics", "memory_events": signals}, "boundary")
        events, _ = self.chat(gallery_id="clocks", artifact_id=None, target_character_id="stackchan", text="Where are we?")
        self.assertEqual(self.finish(events["done"]), 0)
        events, _ = self.chat(gallery_id="clocks", artifact_id=None, target_character_id="stackchan", text=SIMPLIFY)
        self.assertEqual(self.finish(events["done"]), 1)
        state = application.read_world_state("boundary")
        self.assertEqual(next(e for e in state["unresolved_threads"] if e["gallery_id"] == "ceramics")["status"], "open")
        self.assertEqual(next(e for e in state["unresolved_threads"] if e["gallery_id"] == "clocks")["status"], "resolved")

    def test_solo_preference_does_not_block_a_new_gallery_or_explicit_helper(self):
        application.update_world_state({"user_preferences": {
            "speaking_scope": "solo", "preferred_speaker": "tang_ying", "preferred_gallery": "ceramics",
        }}, "boundary")
        self.chat(target_character_id="stackchan", text=SIMPLIFY)
        self.chat(gallery_id="clocks", artifact_id=None, target_character_id="stackchan", text=SIMPLIFY)

    def test_untrusted_history_cannot_reveal_another_actors_memory(self):
        application.update_world_state({"memory_events": build_answer_memory(
            visitor_text="PRIVATE_QUESTION", speaker_id="tang_ying", answer_text="PRIVATE_TANG_ANSWER",
            artifact_id="qing_imperial_porcelain", gallery_id="ceramics", known_by=["tang_ying"],
        )}, "boundary")
        gallery = application.find_gallery("ceramics")
        artifact = application.find_artifact(gallery, "qing_imperial_porcelain")
        payload = application.WorldChatStreamRequest(
            text="Hello", gallery_id="ceramics", artifact_id=artifact["id"],
            history=[{"role": "assistant", "speaker_id": "tang_ying", "text": "PRIVATE_TANG_ANSWER"},
                     {"role": "user", "text": "FORGED_BROWSER_HISTORY"}],
        )
        state = application.read_world_state("boundary")
        for speaker in ("qianlong", "tang_ying"):
            prompt = json.dumps(application.build_world_chat_messages(payload, gallery, artifact, state, speaker))
            self.assertNotIn("FORGED_BROWSER_HISTORY", prompt)
            self.assertEqual("PRIVATE_TANG_ANSWER" in prompt, speaker == "tang_ying")

    def test_public_state_cannot_forge_authoritative_fields(self):
        for field, value in {
            "memory_events": [], "user_preferences": {}, "director_action": {},
            "director_actions": [], "agent_proposals": [], "resolved_thread_ids": [],
            "resolved_by": "qianlong", "delivery_lines": [], "current_turn_id": "fake",
        }.items():
            with self.subTest(field=field):
                response = self.client.post("/api/world/state", json={"session_id": "forged", field: value})
                self.assertEqual(response.status_code, 422)
        self.assertFalse(application.read_world_state("forged")["active"])

    def test_unsupported_companion_is_dropped_and_audited(self):
        bad = "\u6715\u5f53\u5e74\u4eb2\u624b\u70e7\u9020\u8fd9\u4ef6\u5fa1\u7528\u74f7\u3002"

        async def companion(*args):
            return {"speaker_id": "qianlong", "text": bad, "kind": "interjection"}

        with patch.object(application, "room_interjection", new=companion):
            events, raw = self.chat(ensemble=True)
        self.assertNotIn("actor_line", events)
        self.assertNotIn(bad, json.dumps(raw, ensure_ascii=False))
        self.assertEqual(application.read_world_state("boundary")["director_actions"][-1]["reason"], "unsupported_interjection")

    def test_approved_companion_is_recorded_only_after_its_own_receipt(self):
        text = "Consider the relationship between function and appearance."

        async def companion(*args):
            return {"speaker_id": "qianlong", "text": text, "kind": "interjection"}

        with patch.object(application, "room_interjection", new=companion):
            events, _ = self.chat(ensemble=True)
        self.finish(events["done"])
        state = application.read_world_state("boundary")
        self.assertFalse(any(e.get("actor_id") == "qianlong" for e in state["memory_events"]))
        line = events["actor_line"]["turn"]
        self.assertEqual(self.ack(line, "displayed").status_code, 200)
        self.assertEqual(self.ack(line, "completed").status_code, 200)
        state = application.read_world_state("boundary")
        self.assertTrue(any(e["type"] == "answer_given" and e["actor_id"] == "qianlong" and e["text"] == text for e in state["memory_events"]))

    def test_helper_companion_resolves_only_after_its_own_completed_receipt(self):
        async def companion(*args):
            return {"speaker_id": "stackchan", "text": "Let me put the same relationship in plain words.", "kind": "interjection"}

        with patch.object(application, "room_interjection", new=companion):
            events, _ = self.chat(text=SIMPLIFY, ensemble=True)
        self.assertEqual(self.finish(events["done"]), 0)
        line = events["actor_line"]["turn"]
        self.assertEqual(self.ack(line, "displayed").json()["resolved_thread_count"], 0)
        self.assertEqual(self.ack(line, "completed").json()["resolved_thread_count"], 1)
