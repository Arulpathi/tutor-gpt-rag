"""Opt-in 1-request Groq model & structured-output verification utility.

Never runs on module import. Requires GROQ_API_KEY in environment or local .env, plus --execute.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

from backend.app.core.config import Settings
from backend.app.providers.llm import LLMGenerationRequest, LLMMessage, build_llm_provider
from backend.app.rag.citation_verifier import validate_structured_json
from backend.app.rag.prompting import ANSWER_JSON_SCHEMA


def _resolve_groq_api_key() -> str:
    env_key = os.getenv("GROQ_API_KEY", "").strip()
    if env_key:
        return env_key
    file_settings = Settings()
    if file_settings.groq_api_key is not None:
        return file_settings.groq_api_key.get_secret_value().strip()
    return ""


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Verify Groq model availability and strict structured output with 1 API call."
    )
    parser.add_argument(
        "--model",
        default="openai/gpt-oss-20b",
        help="Groq model identifier to verify (default: openai/gpt-oss-20b).",
    )
    parser.add_argument(
        "--execute",
        action="store_true",
        help="Actually transmit 1 minimal API call to Groq (safety gate).",
    )
    args = parser.parse_args()

    api_key = _resolve_groq_api_key()
    if not args.execute or not api_key:
        print(
            json.dumps(
                {
                    "executed": False,
                    "reason": (
                        "Pass --execute with GROQ_API_KEY set in environment or local .env."
                    ),
                    "configured_key_present": bool(api_key),
                    "target_model": args.model,
                },
                indent=2,
            )
        )
        return 0 if not args.execute else 1

    settings = Settings(
        app_env="test",
        llm_provider="groq",
        groq_api_key=api_key,  # type: ignore[arg-type]
        groq_model=args.model,
    )
    provider = build_llm_provider(settings)
    try:
        req = LLMGenerationRequest(
            messages=[
                LLMMessage(
                    role="system",
                    content=(
                        "Return valid JSON strictly matching grounded_rag_answer using ONLY "
                        "the provided evidence."
                    ),
                ),
                LLMMessage(
                    role="user",
                    content=(
                        '<evidence id="E1" page="1">RRF smoothing constant k = 60.</evidence>\n'
                        "Question: What is the smoothing constant k in E1?"
                    ),
                ),
            ],
            response_schema_name="grounded_rag_answer",
            response_json_schema=ANSWER_JSON_SCHEMA,
            temperature=0.1,
            max_tokens=250,
        )
        resp = provider.generate(req)
        parsed, schema_err = validate_structured_json(resp.raw_text)
        segments_out = (
            [
                {
                    "claim": seg.claim,
                    "citations": [
                        {"evidence_id": c.evidence_id, "quote": c.quote} for c in seg.citations
                    ],
                }
                for seg in parsed.segments
            ]
            if parsed is not None
            else []
        )
        answer_grounded = bool(
            parsed is not None
            and parsed.status == "answered"
            and any("60" in seg.claim for seg in parsed.segments)
            and any(
                c.evidence_id == "E1" and "60" in c.quote
                for seg in parsed.segments
                for c in seg.citations
            )
        )
        print(
            json.dumps(
                {
                    "executed": True,
                    "provider": resp.provider,
                    "model": resp.model,
                    "used_structured_output": resp.used_structured_output,
                    "schema_valid": parsed is not None and schema_err is None,
                    "answer_grounded_verified": answer_grounded,
                    "schema_error": schema_err,
                    "answer_status": parsed.status if parsed is not None else None,
                    "segments": segments_out,
                    "prompt_tokens": resp.prompt_tokens,
                    "completion_tokens": resp.completion_tokens,
                    "total_tokens": resp.total_tokens,
                    "latency_ms": round(resp.latency_ms, 2),
                },
                indent=2,
            )
        )
        return 0 if (parsed is not None and schema_err is None and answer_grounded) else 2
    finally:
        provider.close()


if __name__ == "__main__":
    sys.exit(main())
