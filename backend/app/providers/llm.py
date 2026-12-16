"""Modular LLM provider interface, Groq OpenAI-compatible HTTP client, and Fake test provider."""

import json
import logging
import math
import re
import threading
import time
from abc import ABC, abstractmethod
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Literal

import httpx

from backend.app.core.config import Settings
from backend.app.core.errors import AppError

logger = logging.getLogger(__name__)

_EVIDENCE_BLOCK_RE = re.compile(
    r'<evidence id="(E\d+)"[^>]*>\s*(.*?)\s*</evidence>',
    re.DOTALL,
)
_QUERY_WORD_RE = re.compile(r"[a-z0-9][a-z0-9_-]*")
_STOPWORDS = frozenset(
    {
        "the",
        "a",
        "an",
        "and",
        "or",
        "of",
        "to",
        "in",
        "on",
        "for",
        "with",
        "by",
        "is",
        "are",
        "was",
        "were",
        "what",
        "which",
        "who",
        "when",
        "where",
        "why",
        "how",
        "does",
        "do",
        "did",
        "can",
        "its",
        "their",
        "this",
        "that",
        "these",
        "from",
        "into",
        "about",
    }
)


@dataclass(frozen=True, slots=True)
class GroqModelCapabilities:
    """Verified capabilities for supported Groq production models."""

    context_window: int
    max_completion_tokens: int
    supports_json_schema_strict: bool


SUPPORTED_GROQ_MODELS: dict[str, GroqModelCapabilities] = {
    "openai/gpt-oss-20b": GroqModelCapabilities(
        context_window=131_072,
        max_completion_tokens=65_536,
        supports_json_schema_strict=True,
    ),
    "openai/gpt-oss-120b": GroqModelCapabilities(
        context_window=131_072,
        max_completion_tokens=65_536,
        supports_json_schema_strict=True,
    ),
    "llama-3.3-70b-versatile": GroqModelCapabilities(
        context_window=131_072,
        max_completion_tokens=32_768,
        supports_json_schema_strict=False,
    ),
    "llama-3.1-8b-instant": GroqModelCapabilities(
        context_window=131_072,
        max_completion_tokens=131_072,
        supports_json_schema_strict=False,
    ),
}


def get_model_capabilities(model: str, *, fallback_context_window: int) -> GroqModelCapabilities:
    """Return known model capabilities or conservative fallback defaults."""
    known = SUPPORTED_GROQ_MODELS.get(model)
    if known is not None:
        return known
    return GroqModelCapabilities(
        context_window=fallback_context_window,
        max_completion_tokens=4096,
        supports_json_schema_strict=False,
    )


class LLMProviderError(AppError):
    """Explicit provider failure base carrying safe status and error classification."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int = 503,
        error_code: str = "LLM_PROVIDER_UNAVAILABLE",
        retryable: bool = False,
    ) -> None:
        super().__init__(message, status_code=status_code, error_code=error_code)
        self.retryable = retryable


class ProviderRateLimitError(LLMProviderError):
    def __init__(self, message: str = "LLM provider rate limit reached.") -> None:
        super().__init__(
            message,
            status_code=429,
            error_code="LLM_PROVIDER_RATE_LIMITED",
            retryable=False,
        )


class ProviderTimeoutError(LLMProviderError):
    def __init__(self, message: str = "LLM provider request timed out.") -> None:
        super().__init__(
            message,
            status_code=504,
            error_code="LLM_PROVIDER_TIMEOUT",
            retryable=True,
        )


class ProviderModelUnavailableError(LLMProviderError):
    def __init__(
        self, message: str = "Configured LLM model is unavailable or unsupported."
    ) -> None:
        super().__init__(
            message,
            status_code=502,
            error_code="LLM_MODEL_UNAVAILABLE",
            retryable=False,
        )


class ProviderStructuredOutputError(LLMProviderError):
    """A strict-output request was rejected; the caller may try JSON object mode once."""

    def __init__(self) -> None:
        super().__init__(
            "Groq rejected strict structured output.",
            status_code=502,
            error_code="LLM_STRUCTURED_OUTPUT_REJECTED",
            retryable=True,
        )


class ProviderUnavailableError(LLMProviderError):
    def __init__(self, message: str = "LLM provider is currently unavailable.") -> None:
        super().__init__(
            message,
            status_code=503,
            error_code="LLM_PROVIDER_UNAVAILABLE",
            retryable=True,
        )


@dataclass(frozen=True, slots=True)
class LLMMessage:
    """Single prompt message sent to an LLM provider."""

    role: Literal["system", "user", "assistant"]
    content: str


@dataclass(frozen=True, slots=True)
class LLMGenerationRequest:
    """Typed generation request specifying schema, temperature, and token ceiling."""

    messages: Sequence[LLMMessage]
    response_schema_name: str
    response_json_schema: dict[str, Any]
    temperature: float = 0.1
    max_tokens: int = 700
    prefer_json_object: bool = False


@dataclass(frozen=True, slots=True)
class LLMGenerationResponse:
    """Typed response returned by a single outbound LLM call."""

    raw_text: str
    provider: str
    model: str
    prompt_tokens: int | None
    completion_tokens: int | None
    total_tokens: int | None
    latency_ms: float
    used_structured_output: bool


class LLMProvider(ABC):
    """Abstract interface for grounded answer generation providers."""

    provider_name: str
    model_name: str
    is_external: bool = False

    @abstractmethod
    def generate(self, request: LLMGenerationRequest) -> LLMGenerationResponse:
        """Execute a single outbound LLM generation call without hidden retries."""

    def close(self) -> None:
        """Release any underlying HTTP clients cleanly."""
        return None


class GroqLLMProvider(LLMProvider):
    """Groq OpenAI-compatible Chat Completions client with zero hidden retries."""

    provider_name = "groq"
    is_external = True

    def __init__(
        self,
        *,
        api_key: str | None,
        model_name: str = "openai/gpt-oss-20b",
        base_url: str = "https://api.groq.com/openai/v1",
        timeout_seconds: float = 15.0,
        client: httpx.Client | None = None,
    ) -> None:
        self._api_key = api_key
        self.model_name = model_name
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self._client = client
        self._lock = threading.Lock()

    def _get_client(self) -> httpx.Client:
        if self._client is not None:
            return self._client
        with self._lock:
            if self._client is None:
                self._client = httpx.Client(
                    base_url=self.base_url,
                    timeout=httpx.Timeout(self.timeout_seconds),
                    follow_redirects=False,
                    transport=httpx.HTTPTransport(retries=0),
                )
            return self._client

    def generate(self, request: LLMGenerationRequest) -> LLMGenerationResponse:
        if not self._api_key or not self._api_key.strip():
            raise ProviderUnavailableError("GROQ_API_KEY is not configured.")

        caps = SUPPORTED_GROQ_MODELS.get(self.model_name)
        use_strict_schema = bool(
            caps and caps.supports_json_schema_strict and not request.prefer_json_object
        )
        if use_strict_schema:
            response_format: dict[str, Any] = {
                "type": "json_schema",
                "json_schema": {
                    "name": request.response_schema_name,
                    "strict": True,
                    "schema": request.response_json_schema,
                },
            }
        else:
            response_format = {"type": "json_object"}

        payload: dict[str, Any] = {
            "model": self.model_name,
            "messages": [{"role": m.role, "content": m.content} for m in request.messages],
            "temperature": request.temperature,
            "max_completion_tokens": request.max_tokens,
            "response_format": response_format,
        }
        # GPT-OSS includes reasoning in its completion allowance. Keep the
        # effort low for bounded, citation-grounded extraction tasks.
        if self.model_name in ("openai/gpt-oss-20b", "openai/gpt-oss-120b"):
            payload["reasoning_effort"] = "low"
        headers = {
            "Authorization": f"Bearer {self._api_key.strip()}",
            "Content-Type": "application/json",
        }

        client = self._get_client()
        started = time.perf_counter()
        try:
            resp = client.post("/chat/completions", json=payload, headers=headers)
        except httpx.TimeoutException as exc:
            raise ProviderTimeoutError() from exc
        except httpx.HTTPError as exc:
            raise ProviderUnavailableError("Failed to connect to Groq API.") from exc

        latency_ms = round((time.perf_counter() - started) * 1000.0, 2)

        if resp.status_code != 200:
            # Never log provider messages or failed_generation: they can echo
            # prompts, document text, or user content. Classify only known codes.
            try:
                error = resp.json().get("error", {})
                upstream_code = error.get("code") if isinstance(error, dict) else None
            except (ValueError, AttributeError, TypeError):
                upstream_code = None
            safe_code = (
                upstream_code
                if isinstance(upstream_code, str)
                and upstream_code
                in {
                    "json_validate_failed",
                    "invalid_json_schema",
                    "invalid_request_error",
                    "context_length_exceeded",
                    "model_not_found",
                    "model_decommissioned",
                    "rate_limit_exceeded",
                    "invalid_api_key",
                    "tool_use_failed",
                }
                else "unclassified"
            )
            logger.warning(
                "Groq request rejected status=%s response_format=%s provider_code=%s",
                resp.status_code,
                response_format["type"],
                safe_code,
            )
            # A single caller-budgeted downgrade is safe: JSON and quotes are
            # still verified locally. Do not misclassify 404/429/auth or known
            # model/context errors; retrying those immediately is not useful.
            if (
                resp.status_code == 400
                and use_strict_schema
                and safe_code
                not in {
                    "context_length_exceeded",
                    "model_not_found",
                    "model_decommissioned",
                    "invalid_api_key",
                    "rate_limit_exceeded",
                }
            ):
                raise ProviderStructuredOutputError()
        if resp.status_code == 429:
            raise ProviderRateLimitError()
        if resp.status_code in (401, 403):
            raise ProviderUnavailableError("Groq authentication failed.")
        if resp.status_code in (400, 404, 422):
            raise ProviderModelUnavailableError(
                f"Groq rejected request or model configuration (HTTP {resp.status_code})."
            )
        if resp.status_code >= 500:
            raise ProviderUnavailableError(f"Groq upstream returned HTTP {resp.status_code}.")
        if resp.status_code != 200:
            raise ProviderUnavailableError(f"Unexpected Groq status code {resp.status_code}.")

        try:
            data = resp.json()
            choices = data["choices"]
            raw_text = str(choices[0]["message"]["content"])
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise ProviderUnavailableError("Groq returned an unreadable response payload.") from exc

        usage = data.get("usage") or {}
        return LLMGenerationResponse(
            raw_text=raw_text,
            provider=self.provider_name,
            model=str(data.get("model") or self.model_name),
            prompt_tokens=(
                int(usage["prompt_tokens"]) if usage.get("prompt_tokens") is not None else None
            ),
            completion_tokens=(
                int(usage["completion_tokens"])
                if usage.get("completion_tokens") is not None
                else None
            ),
            total_tokens=(
                int(usage["total_tokens"]) if usage.get("total_tokens") is not None else None
            ),
            latency_ms=latency_ms,
            used_structured_output=use_strict_schema,
        )

    def close(self) -> None:
        if self._client is not None:
            try:
                self._client.close()
            except Exception:
                pass


class FakeLLMProvider(LLMProvider):
    """Deterministic zero-network LLM provider for offline CI tests and generation eval."""

    provider_name = "fake"
    is_external = False

    def __init__(
        self,
        *,
        model_name: str = "fake-grounded-v1",
        responder: Callable[[LLMGenerationRequest], LLMGenerationResponse] | None = None,
    ) -> None:
        self.model_name = model_name
        self._responder = responder
        self.call_count = 0

    @staticmethod
    def _unescape_xml_text(escaped: str) -> str:
        return (
            escaped.replace("&lt;", "<")
            .replace("&gt;", ">")
            .replace("&quot;", '"')
            .replace("&amp;", "&")
        )

    def generate(self, request: LLMGenerationRequest) -> LLMGenerationResponse:
        self.call_count += 1
        started = time.perf_counter()
        if self._responder is not None:
            return self._responder(request)

        user_prompt = ""
        for msg in reversed(request.messages):
            if msg.role == "user" and "<question>" in msg.content:
                user_prompt = msg.content
                break
        if not user_prompt:
            for msg in reversed(request.messages):
                if msg.role == "user":
                    user_prompt = msg.content
                    break

        q_match = re.search(
            r"<question>\s*(.*?)\s*</question>",
            user_prompt,
            re.DOTALL,
        )
        question_text = q_match.group(1) if q_match else user_prompt
        q_terms = {
            tok
            for tok in _QUERY_WORD_RE.findall(question_text.lower())
            if tok not in _STOPWORDS and len(tok) >= 2
        }

        evidence_matches = _EVIDENCE_BLOCK_RE.findall(user_prompt)
        scored_blocks: list[tuple[int, str, str]] = []
        for ev_id, raw_body in evidence_matches:
            body = self._unescape_xml_text(raw_body.strip())
            body_lower = body.lower()
            overlap = sum(1 for term in q_terms if term in body_lower)
            min_required = max(2, min(len(q_terms), math.ceil(len(q_terms) * 0.5)))
            if overlap >= min_required:
                scored_blocks.append((overlap, ev_id, body))

        scored_blocks.sort(key=lambda item: (-item[0], item[1]))
        if not scored_blocks:
            body_obj = {
                "status": "insufficient_evidence",
                "segments": [],
            }
        else:
            segments: list[dict[str, Any]] = []
            for _, ev_id, ev_text in scored_blocks[:2]:
                raw_segments = [
                    " ".join(s.split())
                    for s in re.split(r"(?<=[.!?])\s+|\r?\n+", ev_text)
                    if s.strip()
                ]
                best_sent = max(
                    raw_segments or [" ".join(ev_text.split())],
                    key=lambda s: sum(1 for term in q_terms if term in s.lower()),
                )
                if len(best_sent) <= 220:
                    quote = best_sent
                else:
                    # Center 220-char quote window around highest-density matching token
                    words = best_sent.split()
                    best_idx = max(
                        range(len(words)),
                        key=lambda i: sum(1 for term in q_terms if term in words[i].lower()),
                    )
                    start_w = max(0, best_idx - 10)
                    quote = " ".join(words[start_w : start_w + 28])[:220].strip()
                    if len(quote) >= 200 and " " in quote:
                        quote = quote.rsplit(" ", 1)[0]
                segments.append(
                    {
                        "claim": f"Based on retrieved evidence ({ev_id}): {quote}",
                        "citations": [{"evidence_id": ev_id, "quote": quote}],
                    }
                )
            body_obj = {
                "status": "answered",
                "segments": segments,
            }

        raw_json = json.dumps(body_obj)
        prompt_tokens = max(1, sum(len(m.content) for m in request.messages) // 4)
        completion_tokens = max(1, len(raw_json) // 4)
        return LLMGenerationResponse(
            raw_text=raw_json,
            provider=self.provider_name,
            model=self.model_name,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=prompt_tokens + completion_tokens,
            latency_ms=round((time.perf_counter() - started) * 1000.0, 2),
            used_structured_output=True,
        )


def build_llm_provider(settings: Settings) -> LLMProvider:
    """Build configured LLM provider without making network calls at import time."""
    if settings.llm_provider == "fake":
        return FakeLLMProvider()
    return GroqLLMProvider(
        api_key=settings.groq_api_key.get_secret_value() if settings.groq_api_key else None,
        model_name=settings.groq_model,
        base_url=settings.groq_base_url,
        timeout_seconds=settings.groq_timeout_seconds,
    )
