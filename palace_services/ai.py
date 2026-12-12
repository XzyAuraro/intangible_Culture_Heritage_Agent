import json
import logging
import os
import threading
import time
from typing import Any, AsyncIterator

from openai import (
    APIConnectionError,
    APITimeoutError,
    AsyncOpenAI,
    AuthenticationError,
    PermissionDeniedError,
    RateLimitError,
)


logger = logging.getLogger("palace_agent.ai")


class AICircuitOpenError(RuntimeError):
    """Raised while repeated model failures are cooling down."""


class AIClient:
    def __init__(
        self,
        api_key: str | None,
        *,
        provider: str = "dashscope",
        model: str,
        base_url: str,
        timeout_seconds: float,
        max_retries: int,
        thinking: bool = True,
        reasoning_effort: str = "high",
        max_output_tokens: int = 4096,
    ):
        self.api_key = api_key or ""
        self.model = model
        self.provider = provider
        self.thinking = provider == "deepseek" and thinking
        self.reasoning_effort = reasoning_effort
        self.max_output_tokens = max_output_tokens
        self.client = AsyncOpenAI(
            api_key=self.api_key or "missing-key",
            base_url=base_url,
            timeout=timeout_seconds,
            max_retries=max_retries,
        )
        self._lock = threading.Lock()
        self._circuit_until = 0.0
        self._failure_count = 0
        self._last_error: dict[str, Any] = {}

    def classify_error(self, exc: Exception) -> dict[str, Any]:
        text = str(exc)
        status_code = getattr(exc, "status_code", None)
        provider_code = str(getattr(exc, "code", "") or "")
        combined = f"{provider_code} {text}"
        if isinstance(exc, AICircuitOpenError):
            if not self.api_key:
                return {
                    "code": "not_configured",
                    "message": "当前未配置 AI 服务，正在使用本地馆藏资料讲解。",
                    "retryable": False,
                }
            return {
                "code": str(self._last_error.get("code") or "circuit_open"),
                "message": "AI 服务正在自动恢复中，当前继续使用本地资料讲解。",
                "retryable": True,
            }
        if "AllocationQuota.FreeTierOnly" in combined or "insufficient_quota" in combined:
            return {
                "code": "quota_exhausted",
                "message": "AI 服务额度已用完，当前使用本地资料讲解；请在模型平台补充额度或开通按量付费。",
                "retryable": False,
            }
        if status_code == 402 or "credit_balance_exhausted" in combined or "no credits remaining" in combined.lower():
            return {
                "code": "quota_exhausted",
                "message": "AI 服务账户余额不足，当前使用本地资料讲解。",
                "retryable": False,
            }
        if isinstance(exc, AuthenticationError) or status_code == 401:
            return {
                "code": "authentication_failed",
                "message": "AI 服务密钥无效，请检查当前模型提供商对应的 API Key。",
                "retryable": False,
            }
        if isinstance(exc, RateLimitError) or status_code == 429:
            return {
                "code": "rate_limited",
                "message": "AI 服务请求过于频繁，已自动切换到本地资料讲解。",
                "retryable": True,
            }
        if isinstance(exc, PermissionDeniedError) or status_code == 403:
            return {
                "code": "permission_denied",
                "message": "AI 服务权限不足或模型尚未开通，当前使用本地资料讲解。",
                "retryable": False,
            }
        if isinstance(exc, APITimeoutError):
            return {
                "code": "timeout",
                "message": "AI 服务响应超时，已自动切换到本地资料讲解。",
                "retryable": True,
            }
        if isinstance(exc, APIConnectionError):
            return {
                "code": "connection_error",
                "message": "AI 服务暂时无法连接，已自动切换到本地资料讲解。",
                "retryable": True,
            }
        return {
            "code": "provider_error",
            "message": "AI 服务暂时不可用，当前使用本地资料讲解。",
            "retryable": True,
        }

    def record_failure(self, exc: Exception) -> dict[str, Any]:
        info = self.classify_error(exc)
        if isinstance(exc, AICircuitOpenError):
            return info
        cooldown = max(1.0, float(os.getenv("AI_CIRCUIT_BREAKER_SECONDS", "120")))
        fatal = info["code"] in {
            "quota_exhausted",
            "permission_denied",
            "authentication_failed",
        }
        if fatal:
            cooldown = max(cooldown, 300.0)
        threshold = 1 if fatal else max(
            2,
            int(os.getenv("AI_CIRCUIT_FAILURE_THRESHOLD", "2")),
        )
        with self._lock:
            self._failure_count += 1
            self._last_error = {
                **info,
                "at": int(time.time() * 1000),
                "exception": type(exc).__name__,
            }
            circuit_open = self._failure_count >= threshold
            self._circuit_until = time.monotonic() + cooldown if circuit_open else 0.0
            failure_count = self._failure_count
        logger.warning(
            json.dumps(
                {
                    "event": "ai_provider_failure",
                    "code": info["code"],
                    "exception": type(exc).__name__,
                    "cooldown_seconds": cooldown,
                    "consecutive_failures": failure_count,
                    "circuit_open": circuit_open,
                },
                ensure_ascii=False,
            )
        )
        return info

    def record_success(self) -> None:
        with self._lock:
            self._circuit_until = 0.0
            self._failure_count = 0
            self._last_error = {}

    def reset(self) -> None:
        self.record_success()

    def public_config(self) -> dict[str, Any]:
        return {
            "configured": bool(self.api_key),
            "provider": self.provider,
            "model": self.model,
            "thinking": self.thinking if self.provider == "deepseek" else None,
            "reasoning_effort": self.reasoning_effort if self.thinking else None,
            "interjection_thinking": False if self.provider == "deepseek" else None,
        }

    def health(self) -> dict[str, Any]:
        now = time.monotonic()
        with self._lock:
            remaining = max(0, int(self._circuit_until - now))
            last_error = dict(self._last_error)
        return {
            **self.public_config(),
            "circuit_open": remaining > 0,
            "cooldown_remaining_seconds": remaining,
            "consecutive_failures": self._failure_count,
            "last_error": last_error or None,
        }

    def request_options(
        self, temperature: float, *, thinking: bool | None = None, max_tokens: int | None = None,
    ) -> dict[str, Any]:
        if self.provider != "deepseek":
            return {"temperature": temperature}
        enabled = self.thinking if thinking is None else thinking
        options: dict[str, Any] = {
            "max_tokens": min(max_tokens, self.max_output_tokens) if max_tokens else self.max_output_tokens,
            "extra_body": {"thinking": {"type": "enabled" if enabled else "disabled"}},
        }
        if enabled:
            options["reasoning_effort"] = self.reasoning_effort
        else:
            options["temperature"] = temperature
        return options

    async def complete(
        self, messages: list[dict[str, Any]], temperature: float,
        *, thinking: bool | None = None, max_tokens: int | None = None,
        response_format: dict[str, str] | None = None,
    ):
        if not self.api_key:
            raise AICircuitOpenError("AI provider is not configured")
        now = time.monotonic()
        with self._lock:
            circuit_until = self._circuit_until
        if circuit_until > now:
            raise AICircuitOpenError("AI provider circuit is open")
        try:
            completion = await self.client.chat.completions.create(
                model=self.model,
                messages=messages,
                **self.request_options(temperature, thinking=thinking, max_tokens=max_tokens),
                **({"response_format": response_format} if response_format else {}),
            )
        except Exception as exc:
            self.record_failure(exc)
            raise
        self.record_success()
        return completion

    async def stream(
        self,
        messages: list[dict[str, str]],
        temperature: float,
    ) -> AsyncIterator[Any]:
        if not self.api_key:
            raise AICircuitOpenError("AI provider is not configured")
        now = time.monotonic()
        with self._lock:
            circuit_until = self._circuit_until
        if circuit_until > now:
            raise AICircuitOpenError("AI provider circuit is open")
        try:
            completion = await self.client.chat.completions.create(
                model=self.model,
                messages=messages,
                stream=True,
                **self.request_options(temperature),
            )
            try:
                async for chunk in completion:
                    yield chunk
            finally:
                await completion.close()
        except Exception as exc:
            self.record_failure(exc)
            raise
        self.record_success()
