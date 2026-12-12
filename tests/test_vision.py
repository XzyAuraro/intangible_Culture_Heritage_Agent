import asyncio
import io
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient
from PIL import Image

import app as application
import stackchan_mcp_server as adapter
from palace_services.vision import MAX_IMAGE_BYTES, ground_visual_reply, sanitize_image


class CameraContractTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.previous_db = application.STATE_DB_PATH
        application.STATE_DB_PATH = Path(self.temp.name) / "state.db"
        application.init_state_db()
        self.client = TestClient(application.app)
        self.headers = {"X-Device-Token": "camera-fixture"}
        self.env = patch.dict(os.environ, {"DEVICE_API_TOKEN": "camera-fixture", "STACKCHAN_SESSION_ID": ""})
        self.env.start()
        self.client.post("/api/web/state", json={"session_id": "camera", "gallery_id": "ceramics"})
        self.image = io.BytesIO()
        Image.new("RGB", (64, 64), "blue").save(self.image, "PNG")

    def tearDown(self):
        self.env.stop()
        application.STATE_DB_PATH = self.previous_db
        self.temp.cleanup()

    def issue(self, source="stackchan_snapshot"):
        path = "/api/world/camera/request" if source == "browser_upload" else "/api/stackchan/camera/request"
        return self.client.post(path, headers=self.headers, json={"session_id": "camera", "question": "Look at the cup", "source": source})

    def consent(self, state, approved=True, headers=None):
        return self.client.post("/api/stackchan/camera/consent", headers=self.headers if headers is None else headers, json={"session_id": "camera", "request_id": state["request_id"], "approved": approved})

    def upload(self, state, data=None):
        source = state["source"]
        headers = self.headers if source == "stackchan_snapshot" else {"X-Camera-Consent": "single-photo"}
        path = "/api/stackchan/camera/upload" if source == "stackchan_snapshot" else "/api/world/camera/upload"
        return self.client.post(path, params={"session_id": "camera", "request_id": state["request_id"]}, headers=headers, content=self.image.getvalue() if data is None else data)

    def vision_model(self, callback=None, content=None):
        async def complete(messages, temperature, **options):
            self.assertIsInstance(messages[1]["content"], list)
            self.assertTrue(messages[1]["content"][1]["image_url"]["url"].startswith("data:image/jpeg;base64,"))
            self.assertFalse(options["thinking"])
            if callback:
                callback()
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content or json.dumps({"visible_details": ["蓝色表面", "圆形器口"], "uncertainties": ["底部不可见"], "follow_up": "能再看一下底部吗？"})))])
        return complete

    def configured_vision(self):
        return patch.multiple(application.ai_service, api_key="fixture", provider="deepseek", model="deepseek-flash")

    def test_device_camera_requires_token_but_browser_cannot_request_hardware(self):
        response = self.client.post("/api/stackchan/camera/request", json={"session_id": "camera", "question": "look"})
        self.assertEqual(response.status_code, 401)
        response = self.client.post("/api/world/camera/request", json={"session_id": "camera", "question": "look"})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.issue("browser_upload").status_code, 200)

    def test_request_does_not_capture_or_grant_consent_and_is_serialized(self):
        state = self.issue().json()
        self.assertEqual(state["status"], "awaiting_consent")
        self.assertFalse(state["approved"])
        self.assertFalse(state["image_seen"])
        self.assertEqual(self.issue().status_code, 409)
        command = self.client.get("/api/stackchan/camera/commands?session_id=camera", headers=self.headers).json()
        self.assertEqual(command["command"], "idle")
        self.assertFalse(command["remote_capture_verified"])

    def test_consent_must_come_from_authenticated_device_not_mcp_model(self):
        state = self.issue().json()
        self.assertEqual(self.consent(state, headers={}).status_code, 401)
        self.assertEqual(self.upload(state).status_code, 403)
        self.assertEqual(self.consent(state).status_code, 200)
        command = self.client.get("/api/stackchan/camera/commands?session_id=camera", headers=self.headers).json()
        self.assertEqual(command["command"], "capture_once")
        self.assertNotIn("consent", " ".join(tool.name for tool in asyncio.run(adapter.mcp.list_tools())))

    def test_denied_request_never_accepts_an_image(self):
        state = self.issue().json()
        self.consent(state, False)
        self.assertEqual(self.upload(state).status_code, 409)

    def test_authorized_image_is_analyzed_once_and_original_is_not_persisted(self):
        state = self.issue().json()
        self.consent(state)
        with self.configured_vision(), patch.object(application.ai_service, "complete", new=self.vision_model()):
            response = self.upload(state)
        self.assertEqual(response.status_code, 200, response.text)
        observed = response.json()
        self.assertTrue(observed["image_seen"])
        self.assertEqual(observed["observation"]["source"], "stackchan_snapshot")
        self.assertEqual(observed["observation"]["image"]["width"], 64)
        self.assertEqual(self.upload(state).status_code, 409)
        encoded = json.dumps(application.read_persisted_state("camera_state", "camera"))
        self.assertNotIn("base64", encoded)
        self.assertNotIn("data:image", encoded)
        self.assertFalse(any(Path(self.temp.name).glob("*.jpg")))

    def test_browser_photo_has_its_own_explicit_consent_and_provenance(self):
        state = self.issue("browser_upload").json()
        response = self.client.post("/api/world/camera/upload", params={"session_id": "camera", "request_id": state["request_id"]}, content=self.image.getvalue())
        self.assertEqual(response.status_code, 403)
        with self.configured_vision(), patch.object(application.ai_service, "complete", new=self.vision_model()):
            result = self.upload(state).json()
        self.assertTrue(result["image_seen"])
        self.assertEqual(result["observation"]["source"], "browser_upload")

    def test_reported_text_is_never_claimed_as_received_image(self):
        state = self.issue().json()
        response = self.client.post("/api/stackchan/camera/report", headers=self.headers, json={"session_id": "camera", "request_id": state["request_id"], "description": "A blue cup."})
        self.assertEqual(response.status_code, 200)
        observation = response.json()["observation"]
        self.assertFalse(observation["image_seen"])
        self.assertEqual(observation["source"], "device_reported_text")
        self.assertEqual(self.upload(state).status_code, 409)
        public = self.client.get("/api/world/camera/state?session_id=camera").json()
        self.assertNotIn("observation", public)

    def test_old_gallery_image_is_rejected_even_if_role_asks_for_it(self):
        state = self.issue("browser_upload").json()
        with self.configured_vision(), patch.object(application.ai_service, "complete", new=self.vision_model()):
            result = self.upload(state).json()
        self.client.post("/api/web/state", json={"session_id": "camera", "gallery_id": "clocks"})
        with self.assertRaises(application.HTTPException):
            application.authorized_observation("camera", result["observation"]["id"], "ceramics", None)
        self.assertEqual(self.client.get("/api/world/camera/state?session_id=camera").json()["status"], "idle")

    def test_context_change_while_model_runs_discards_result(self):
        state = self.issue("browser_upload").json()
        def callback():
            application.publish_web_state({"gallery_id": "clocks", "artifact_id": None}, "camera")
        with self.configured_vision(), patch.object(application.ai_service, "complete", new=self.vision_model(callback)):
            self.assertEqual(self.upload(state).status_code, 409)

    def test_expired_request_drops_observation_instead_of_reusing_old_frame(self):
        state = self.issue().json()
        state["expires_at"] = int(time.time() * 1000) - 1
        application.save_camera_state(state, "camera")
        self.assertEqual(self.upload(state).status_code, 409)
        self.assertFalse(application.read_camera_state("camera")["active"])

    def test_invalid_image_and_model_payload_do_not_create_observation(self):
        for data, model_content in [(b"not an image", None), (self.image.getvalue(), '{"identity":"someone"}')]:
            with self.subTest(data=len(data)):
                state = self.issue("browser_upload").json()
                with self.configured_vision(), patch.object(application.ai_service, "complete", new=self.vision_model(content=model_content)):
                    self.assertEqual(self.upload(state, data).status_code, 422)
                self.assertIsNone(application.read_camera_state("camera")["observation"])

    def test_image_limits_and_metadata_stripping(self):
        for data in (b"", b"x" * (MAX_IMAGE_BYTES + 1)):
            with self.assertRaises(ValueError):
                sanitize_image(data)
        output = io.BytesIO()
        image = Image.new("RGB", (64, 64), "white")
        exif = Image.Exif()
        exif[270] = "PRIVATE-EXIF-FIXTURE"
        image.save(output, "JPEG", exif=exif)
        clean, _ = sanitize_image(output.getvalue())
        self.assertNotIn(b"PRIVATE-EXIF-FIXTURE", clean)

    def test_cloud_readiness_is_not_reported_as_physical_online(self):
        result = self.client.get("/api/stackchan/status?session_id=camera", headers=self.headers).json()
        self.assertTrue(result["cloud_ready"])
        self.assertIsNone(result["physical_device_online"])
        self.assertFalse(result["remote_capture_verified"])

    def test_role_requests_one_photo_without_using_model_or_capturing(self):
        with patch.object(application.ai_service, "stream") as model:
            response = self.client.post("/api/stackchan/guide", headers=self.headers, json={"session_id": "camera", "text": "唐英，看看我手里的杯子。"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json()["needs_observation"])
        self.assertFalse(response.json()["image_seen"])
        self.assertIn("同意", response.json()["text"])
        self.assertFalse(application.read_camera_state("camera")["approved"])
        model.assert_not_called()

    def test_leaving_and_reentering_same_gallery_cannot_revive_old_frame(self):
        state = self.issue().json()
        self.client.post("/api/web/state", json={"session_id": "camera", "gallery_id": "clocks"})
        self.client.post("/api/web/state", json={"session_id": "camera", "gallery_id": "ceramics"})
        self.assertEqual(self.consent(state).status_code, 409)

    def test_role_receives_scoped_observation_and_preserves_provenance(self):
        state = self.issue().json()
        reported = self.client.post("/api/stackchan/camera/report", headers=self.headers, json={"session_id": "camera", "request_id": state["request_id"], "description": "A blue cup."}).json()
        captured = []

        async def stream(messages, temperature):
            captured.extend(messages)
            yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content="据设备转述，杯口呈圆形，具体年代还需核对资料。"))])

        with patch.object(application.ai_service, "stream", new=stream):
            response = self.client.post("/api/stackchan/guide", headers=self.headers, json={"session_id": "camera", "text": "What do you see?", "observation_id": reported["observation"]["id"]})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn("没有收到原图", json.dumps(captured, ensure_ascii=False))
        self.assertIn("网页选品只是比较参考", json.dumps(captured, ensure_ascii=False))
        self.assertFalse(response.json()["image_seen"])
        self.assertEqual(response.json()["observation_source"], "device_reported_text")
        self.assertNotIn("据设备转述", response.json()["speech_text"])

    def test_camera_keeps_named_guest_across_report(self):
        async def stream(messages, temperature):
            yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content="杯口呈圆形。"))])

        with patch.object(application.ai_service, "stream", new=stream):
            for name, actor in (("乾隆皇帝", "qianlong"), ("钟表匠", "clockmaker"), ("唐英", "tang_ying")):
                job = self.client.post("/api/stackchan/camera/request", headers=self.headers, json={
                    "session_id": "camera", "question": f"拍张照让{name}看看材质",
                }).json()
                report = self.client.post("/api/stackchan/camera/report", headers=self.headers, json={
                    "session_id": "camera", "request_id": job["request_id"], "description": "圆口杯",
                }).json()
                answer = self.client.post("/api/stackchan/guide", headers=self.headers, json={
                    "session_id": "camera", "text": "这是什么材质？", "target_character_id": "tang_ying",
                    "observation_id": report["observation"]["id"],
                })
                self.assertEqual(answer.status_code, 200, answer.text)
                self.assertEqual(answer.json()["character_id"], actor)
                self.assertFalse(answer.json()["image_seen"])

    def test_visual_mcp_refuses_to_invent_observation(self):
        with patch.dict(os.environ, {"STACKCHAN_SESSION_ID": "camera"}), patch.object(adapter, "observation_status_result", return_value={"active": False}):
            result = asyncio.run(adapter.palace_visual_guide("what is here"))
        self.assertFalse(result.structuredContent["success"])
        self.assertFalse(result.structuredContent["image_seen"])

    def test_visual_reply_does_not_identify_current_object_as_imperial_artifact(self):
        observation = {"image_seen": True, "visible_details": ["圆形器口", "蓝色表面"]}
        text = ground_visual_reply("照片中的这件就是清宫御用瓷。", observation)
        self.assertNotIn("就是清宫御用瓷", text)
        self.assertIn("不能判断年代或真伪", text)

    def test_native_camera_result_reuses_pending_request_and_keeps_text_provenance(self):
        pending = {"request_id": "waiting", "status": "awaiting_consent"}
        reported = {"request_id": "waiting", "observation": {"id": "text-result", "source": "device_reported_text", "image_seen": False}}
        with patch.dict(os.environ, {"STACKCHAN_SESSION_ID": "camera"}), \
                patch.object(adapter, "observation_status_result", return_value=pending), \
                patch.object(adapter, "camera_backend", return_value=reported) as backend, \
                patch.object(adapter, "museum_guide_result", return_value={"success": True, "text": "杯口呈圆形。"}) as guide:
            result = asyncio.run(adapter.palace_visual_guide("look", observed_details="Blue surface", target_character_id="tang_ying"))
        self.assertFalse(result.structuredContent["image_seen"])
        self.assertEqual(result.content[0].text, "杯口呈圆形。")
        self.assertEqual(backend.call_args.args[1]["request_id"], "waiting")
        self.assertEqual(guide.call_args.kwargs["observation_id"], "text-result")
