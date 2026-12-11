import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from urllib.parse import urlsplit


@dataclass(frozen=True)
class AISettings:
    provider: str
    model: str
    base_url: str
    api_key: str = field(repr=False)
    thinking: bool = True
    reasoning_effort: str = "high"
    max_output_tokens: int = 4096
    timeout_seconds: float = 60
    max_retries: int = 1

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "AISettings":
        values = os.environ if env is None else env
        provider = (values.get("LLM_PROVIDER") or (
            "deepseek" if values.get("DEEPSEEK_API_KEY", "").strip()
            else "openai" if values.get("LLM_BASE_URL", "").strip()
            else "dashscope"
        )).strip().lower()
        if provider not in {"deepseek", "dashscope", "openai"}:
            raise ValueError("LLM_PROVIDER must be deepseek, dashscope or openai")
        if provider == "deepseek":
            base_url = values.get("DEEPSEEK_BASE_URL") or "https://api.deepseek.com"
            url = urlsplit(base_url)
            if (
                url.scheme != "https" or url.hostname != "api.deepseek.com"
                or url.port not in {None, 443} or url.username or url.password
                or url.query or url.fragment or url.path not in {"", "/", "/v1", "/v1/"}
            ):
                raise ValueError("DeepSeek requires its official HTTPS API endpoint")
            model = values.get("DEEPSEEK_MODEL") or "deepseek-flash"
            api_key = values.get("DEEPSEEK_API_KEY", "").strip()
        elif provider == "openai":
            base_url = (values.get("LLM_BASE_URL") or "").strip()
            model = (values.get("LLM_MODEL") or "").strip()
            if not base_url or not model:
                raise ValueError(
                    "OpenAI-compatible endpoints require LLM_BASE_URL and LLM_MODEL"
                )
            parsed = urlsplit(base_url)
            if (
                parsed.scheme != "https" or not parsed.hostname
                or parsed.username or parsed.password
                or parsed.query or parsed.fragment
            ):
                raise ValueError("LLM_BASE_URL must be a credential-free HTTPS endpoint")
            api_key = (
                values.get("LLM_API_KEY")
                or values.get("CULTURE_AGENT_DASHSCOPE_API_KEY")
                or values.get("DASHSCOPE_API_KEY")
                or values.get("ALIYUN_API_KEY") or ""
            ).strip()
        else:
            base_url = values.get("DASHSCOPE_BASE_URL") or "https://dashscope.aliyuncs.com/compatible-mode/v1"
            model = values.get("DASHSCOPE_MODEL") or "qwen-plus"
            api_key = (
                values.get("CULTURE_AGENT_DASHSCOPE_API_KEY")
                or values.get("DASHSCOPE_API_KEY") or values.get("ALIYUN_API_KEY") or ""
            ).strip()
        thinking = values.get("DEEPSEEK_THINKING", "enabled").strip().lower()
        if thinking not in {"enabled", "disabled", "true", "false", "1", "0"}:
            raise ValueError("DEEPSEEK_THINKING must be enabled or disabled")
        effort = values.get("DEEPSEEK_REASONING_EFFORT", "high").strip().lower()
        if effort not in {"low", "high", "max"}:
            raise ValueError("DEEPSEEK_REASONING_EFFORT must be low, high or max")
        max_tokens = int(values.get("LLM_MAX_OUTPUT_TOKENS") or "4096")
        timeout = float(values.get("LLM_TIMEOUT_SECONDS") or ("60" if provider == "deepseek" else "35"))
        retries = int(values.get("LLM_MAX_RETRIES") or "1")
        if max_tokens <= 0 or timeout <= 0 or retries < 0:
            raise ValueError("AI token limit and timeout must be positive; retries cannot be negative")
        return cls(
            provider=provider, model=model, base_url=base_url, api_key=api_key,
            thinking=provider == "deepseek" and thinking in {"enabled", "true", "1"},
            reasoning_effort=effort, max_output_tokens=max_tokens,
            timeout_seconds=timeout, max_retries=retries,
        )
