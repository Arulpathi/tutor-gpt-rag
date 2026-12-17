"""Tests for modular LLM provider interface, Groq capability selection, and failure modes."""

import json
import socket

import httpx
import pytest

from backend.app.core.config import Settings
from backend.app.main import create_app
from backend.app.providers.llm import (
    FakeLLMProvider,
    GroqLLMProvider,
    LLMGenerationRequest,
    LLMMessage,
    ProviderModelUnavailableError,
    ProviderRateLimitError,
    ProviderTimeoutError,
    ProviderUnavailableError,
    build_llm_provider,
)
from backend.app.rag.prompting import ANSWER_JSON_SCHEMA


def _sample_request() -> LLMGenerationRequest:
    return LLMGenerationRequest(
        messages=[
            LLMMessage(role="system", content="Grounded instructions."),
            LLMMessage(role="user", content="<question>What is k?</question>"),
        ],
        response_schema_name="grounded_rag_answer",
        response_json_schema=ANSWER_JSON_SCHEMA,
        temperature=0.1,
        max_tokens=700,
    )


def test_groq_provider_payload_formats_and_token_accounting() -> None:
    captured_payloads: list[dict[str, object]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer test-groq-key"
        body = json.loads(request.content.decode("utf-8"))
        captured_payloads.append(body)
        return httpx.Response(
            200,
            json={
                "model": body["model"],
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "status": "insufficient_evidence",
                                    "segments": [],
                                }
                            )
                        }
                    }
                ],
                "usage": {"prompt_tokens": 45, "completion_tokens": 12, "total_tokens": 57},
            },
        )

    transport = httpx.MockTransport(_handler)
    with httpx.Client(transport=transport, base_url="https://api.groq.com/openai/v1") as client:
        strict_provider = GroqLLMProvider(
            api_key="test-groq-key",
            model_name="openai/gpt-oss-20b",
            client=client,
        )
        res1 = strict_provider.generate(_sample_request())
        assert res1.used_structured_output is True
        assert res1.provider == "groq"
        assert res1.prompt_tokens == 45
        assert res1.completion_tokens == 12
        assert res1.total_tokens == 57
        assert captured_payloads[0]["response_format"]["type"] == "json_schema"  # type: ignore[index]

        json_obj_provider = GroqLLMProvider(
            api_key="test-groq-key",
            model_name="llama-3.1-8b-instant",
            client=client,
        )
        res2 = json_obj_provider.generate(_sample_request())
        assert res2.used_structured_output is False
        assert captured_payloads[1]["response_format"] == {"type": "json_object"}


def test_groq_provider_maps_rate_limit_model_error_server_error_and_timeout() -> None:
    def _error_client(status_code: int) -> httpx.Client:
        return httpx.Client(
            transport=httpx.MockTransport(lambda _r: httpx.Response(status_code, json={})),
            base_url="https://api.groq.com/openai/v1",
        )

    with pytest.raises(ProviderRateLimitError):
        GroqLLMProvider(api_key="k", client=_error_client(429)).generate(_sample_request())

    with pytest.raises(ProviderModelUnavailableError):
        GroqLLMProvider(api_key="k", client=_error_client(404)).generate(_sample_request())

    with pytest.raises(ProviderUnavailableError):
        GroqLLMProvider(api_key="k", client=_error_client(503)).generate(_sample_request())

    with pytest.raises(ProviderUnavailableError):
        GroqLLMProvider(api_key=None).generate(_sample_request())

    def _timeout_handler(_r: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out")

    timeout_client = httpx.Client(
        transport=httpx.MockTransport(_timeout_handler),
        base_url="https://api.groq.com/openai/v1",
    )
    with pytest.raises(ProviderTimeoutError):
        GroqLLMProvider(api_key="k", client=timeout_client).generate(_sample_request())


def test_llm_factory_and_create_app_perform_no_network_calls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _fail_net(*_args, **_kwargs):
        raise AssertionError("Network call forbidden during create_app")

    monkeypatch.setattr(socket, "create_connection", _fail_net)
    monkeypatch.setattr(socket.socket, "connect", _fail_net)

    settings = Settings(app_env="test", llm_provider="groq", groq_model="openai/gpt-oss-20b")
    app = create_app(settings)
    assert isinstance(app.state.llm_provider, GroqLLMProvider)
    assert isinstance(
        build_llm_provider(Settings(app_env="test", llm_provider="fake")), FakeLLMProvider
    )


def test_strict_rejection_classified_without_leaking_provider_body(
    caplog: pytest.LogCaptureFixture,
) -> None:
    from dataclasses import replace

    from backend.app.providers.llm import ProviderStructuredOutputError

    requests: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(json.loads(request.content))
        return httpx.Response(
            400,
            json={
                "error": {
                    "code": "json_validate_failed",
                    "message": "private question and api key",
                    "failed_generation": "private document text",
                }
            },
        )

    with httpx.Client(
        transport=httpx.MockTransport(handler), base_url="https://api.groq.com/openai/v1"
    ) as client:
        provider = GroqLLMProvider(api_key="test-key", client=client)
        with pytest.raises(ProviderStructuredOutputError):
            provider.generate(_sample_request())
        assert len(requests) == 1  # No hidden HTTP retry.
        assert requests[0]["reasoning_effort"] == "low"
        assert "json_validate_failed" in caplog.text
        assert "private" not in caplog.text
        with pytest.raises(ProviderModelUnavailableError):
            provider.generate(replace(_sample_request(), prefer_json_object=True))
        assert requests[1]["response_format"] == {"type": "json_object"}
        assert len(requests) == 2
