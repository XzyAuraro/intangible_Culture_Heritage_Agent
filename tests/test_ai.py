import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from palace_services.ai import AIClient
from palace_services.config import AISettings


class AISettingsTests(unittest.TestCase):
    def test_deepseek_key_selects_its_model_without_reusing_dashscope_settings(self):
        settings = AISettings.from_env({
            "DEEPSEEK_API_KEY": "private-deepseek-key",
            "CULTURE_AGENT_DASHSCOPE_API_KEY": "private-dashscope-key",
            "DASHSCOPE_MODEL": "qwen-plus", "DASHSCOPE_BASE_URL": "https://legacy.example/v1",
        })
        self.assertEqual(settings.provider, "deepseek")
        self.assertEqual(settings.model, "deepseek-flash")
        self.assertEqual(settings.base_url, "https://api.deepseek.com")
        self.assertEqual(settings.api_key, "private-deepseek-key")
        self.assertTrue(settings.thinking)
        self.assertEqual(settings.reasoning_effort, "high")
        self.assertEqual(settings.timeout_seconds, 60)
        self.assertNotIn(settings.api_key, repr(settings))

    def test_explicit_dashscope_selection_is_a_rollback_path(self):
        settings = AISettings.from_env({
            "LLM_PROVIDER": "dashscope", "DEEPSEEK_API_KEY": "other-provider-key",
            "CULTURE_AGENT_DASHSCOPE_API_KEY": "project-key", "DASHSCOPE_API_KEY": "general-key",
        })
        self.assertEqual(settings.provider, "dashscope")
        self.assertEqual(settings.model, "qwen-plus")
        self.assertEqual(settings.api_key, "project-key")
        self.assertEqual(settings.timeout_seconds, 35)
        self.assertFalse(settings.thinking)

    def test_explicit_deepseek_without_its_key_does_not_send_a_legacy_key(self):
        settings = AISettings.from_env({
            "LLM_PROVIDER": "deepseek", "DASHSCOPE_API_KEY": "legacy-key",
        })
        self.assertEqual(settings.provider, "deepseek")
        self.assertEqual(settings.api_key, "")

    def test_legacy_deployments_and_empty_environment_remain_supported(self):
        self.assertEqual(AISettings.from_env({"ALIYUN_API_KEY": "legacy-key"}).api_key, "legacy-key")
        self.assertEqual(AISettings.from_env({}).provider, "dashscope")
        self.assertEqual(AISettings.from_env({}).api_key, "")

    def test_generic_openai_compatible_endpoint_uses_its_own_model_and_key(self):
        settings = AISettings.from_env({
            "LLM_BASE_URL": "https://tokenhub.tencentmaas.com/v1",
            "LLM_MODEL": "minimax-m4",
            "LLM_API_KEY": "private-openai-key",
            "CULTURE_AGENT_DASHSCOPE_API_KEY": "unrelated-legacy-key",
        })
        self.assertEqual(settings.provider, "openai")
        self.assertEqual(settings.base_url, "https://tokenhub.tencentmaas.com/v1")
        self.assertEqual(settings.model, "minimax-m4")
        self.assertEqual(settings.api_key, "private-openai-key")
        self.assertFalse(settings.thinking)

    def test_deepseek_only_accepts_its_official_https_endpoint(self):
        for endpoint in (
            "http://api.deepseek.com", "https://untrusted.example/v1",
            "https://user@api.deepseek.com", "https://api.deepseek.com?key=secret",
            "https://api.deepseek.com/chat/completions", "https://api.deepseek.com:8443",
        ):
            with self.subTest(endpoint=endpoint), self.assertRaises(ValueError):
                AISettings.from_env({"LLM_PROVIDER": "deepseek", "DEEPSEEK_BASE_URL": endpoint})
        self.assertEqual(AISettings.from_env({
            "LLM_PROVIDER": "deepseek", "DEEPSEEK_BASE_URL": "https://api.deepseek.com/v1",
        }).base_url, "https://api.deepseek.com/v1")

    def test_thinking_and_budgets_are_configurable_and_validated(self):
        settings = AISettings.from_env({
            "LLM_PROVIDER": "deepseek", "DEEPSEEK_THINKING": "disabled",
            "DEEPSEEK_REASONING_EFFORT": "low", "LLM_MAX_OUTPUT_TOKENS": "2048",
            "LLM_TIMEOUT_SECONDS": "45", "LLM_MAX_RETRIES": "0",
        })
        self.assertFalse(settings.thinking)
        self.assertEqual(settings.reasoning_effort, "low")
        self.assertEqual(settings.max_output_tokens, 2048)
        self.assertEqual(settings.max_retries, 0)
        for key, value in (
            ("LLM_PROVIDER", "unknown"), ("DEEPSEEK_THINKING", "maybe"),
            ("DEEPSEEK_REASONING_EFFORT", "medium"), ("LLM_MAX_OUTPUT_TOKENS", "0"),
            ("LLM_TIMEOUT_SECONDS", "-1"), ("LLM_MAX_RETRIES", "-1"),
        ):
            with self.subTest(key=key), self.assertRaises(ValueError):
                AISettings.from_env({"LLM_PROVIDER": "deepseek", key: value})


class FakeStream:
    def __init__(self):
        self.closed = False

    def __aiter__(self):
        return self.chunks()

    async def chunks(self):
        for content in ("first", "second"):
            yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=content))])

    async def close(self):
        self.closed = True


class AIClientTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.service = AIClient(
            "private-test-key", provider="deepseek", model="deepseek-flash",
            base_url="https://api.deepseek.com", timeout_seconds=60, max_retries=0,
        )

    async def asyncTearDown(self):
        await self.service.client.close()

    async def test_primary_completion_enables_high_thinking_without_temperature(self):
        create = AsyncMock(return_value=SimpleNamespace(choices=[]))
        with patch.object(self.service.client.chat.completions, "create", new=create):
            await self.service.complete([{"role": "user", "content": "question"}], 0.5)
        options = create.await_args.kwargs
        self.assertEqual(options["model"], "deepseek-flash")
        self.assertEqual(options["extra_body"], {"thinking": {"type": "enabled"}})
        self.assertEqual(options["reasoning_effort"], "high")
        self.assertEqual(options["max_tokens"], 4096)
        self.assertNotIn("temperature", options)

    async def test_short_interjection_disables_thinking_with_a_separate_budget(self):
        create = AsyncMock(return_value=SimpleNamespace(choices=[]))
        with patch.object(self.service.client.chat.completions, "create", new=create):
            await self.service.complete([], 0.8, thinking=False, max_tokens=128)
        options = create.await_args.kwargs
        self.assertEqual(options["extra_body"], {"thinking": {"type": "disabled"}})
        self.assertEqual(options["max_tokens"], 128)
        self.assertEqual(options["temperature"], 0.8)
        self.assertNotIn("reasoning_effort", options)

    async def test_stream_enables_thinking_and_closes_the_response(self):
        stream = FakeStream()
        create = AsyncMock(return_value=stream)
        with patch.object(self.service.client.chat.completions, "create", new=create):
            chunks = [chunk async for chunk in self.service.stream([], 0.5)]
        self.assertEqual(len(chunks), 2)
        self.assertTrue(stream.closed)
        self.assertTrue(create.await_args.kwargs["stream"])
        self.assertEqual(create.await_args.kwargs["reasoning_effort"], "high")

    async def test_cancelled_stream_closes_the_response(self):
        stream = FakeStream()
        with patch.object(self.service.client.chat.completions, "create", new=AsyncMock(return_value=stream)):
            iterator = self.service.stream([], 0.5)
            await anext(iterator)
            await iterator.aclose()
        self.assertTrue(stream.closed)

    async def test_dashscope_does_not_receive_deepseek_only_parameters(self):
        self.service.provider = "dashscope"
        self.assertEqual(self.service.request_options(0.5, thinking=False, max_tokens=128), {"temperature": 0.5})

    async def test_public_status_does_not_contain_credentials_or_endpoint(self):
        public = self.service.health()
        self.assertEqual(public["provider"], "deepseek")
        self.assertTrue(public["thinking"])
        self.assertFalse(public["interjection_thinking"])
        self.assertNotIn(self.service.api_key, json.dumps(public))
        self.assertNotIn("base_url", public)
        self.assertNotIn("api_key", public)

    async def test_deepseek_payment_and_authentication_errors_are_classified(self):
        self.assertEqual(self.service.classify_error(SimpleNamespace(status_code=402))["code"], "quota_exhausted")
        self.assertEqual(self.service.classify_error(SimpleNamespace(status_code=401))["code"], "authentication_failed")


if __name__ == "__main__":
    unittest.main()
