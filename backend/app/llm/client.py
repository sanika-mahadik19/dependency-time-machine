from __future__ import annotations

import hashlib
import json
import logging
from typing import Any
from uuid import UUID

import httpx

from app.config import get_settings
from app.llm.grounding import verify_and_filter_citations
from app.llm.prompts import (
    SYSTEM_PROMPT_V1,
    build_deterministic_fallback_report,
    build_failure_user_prompt,
)
from app.llm.schemas import FailureReportLLMOutput

logger = logging.getLogger(__name__)


def generate_grounded_failure_report(
    evidence_bundle: dict[str, Any],
    valid_evidence_ids: set[UUID],
) -> dict[str, Any]:
    """Invoke provider-agnostic LLM with JSON schema + citation verification + deterministic fallback."""
    settings = get_settings()
    if settings.llm_provider == "none" or not settings.llm_api_key:
        return build_deterministic_fallback_report(evidence_bundle)

    canonical = json.dumps(evidence_bundle, sort_keys=True, default=str)
    cache_key = "dtm:llm:" + hashlib.sha256(
        f"v1:{settings.llm_model}:{canonical}".encode()
    ).hexdigest()

    cached = _redis_get(settings.redis_url, cache_key)
    if cached:
        return cached

    user_prompt = build_failure_user_prompt(evidence_bundle)
    try:
        raw_json = _call_provider_json(
            provider=settings.llm_provider,
            model=settings.llm_model,
            api_key=settings.llm_api_key,
            system_prompt=SYSTEM_PROMPT_V1,
            user_prompt=user_prompt,
            timeout=settings.llm_timeout_seconds,
        )
        parsed = FailureReportLLMOutput.model_validate_json(raw_json)
        verified, rejected = verify_and_filter_citations(parsed, valid_evidence_ids)
        if verified is None:
            logger.warning("LLM report failed grounding verification: %s", rejected)
            return build_deterministic_fallback_report(evidence_bundle)
        result = verified.model_dump(mode="json")
        result["fallback"] = False
        result["grounding_warnings"] = rejected
        _redis_set(settings.redis_url, cache_key, result)
        return result
    except Exception as exc:
        logger.warning("LLM failure investigation failed; using fallback: %s", exc)
        return build_deterministic_fallback_report(evidence_bundle)


def _call_provider_json(
    *,
    provider: str,
    model: str,
    api_key: str,
    system_prompt: str,
    user_prompt: str,
    timeout: int,
) -> str:
    if provider == "openai":
        resp = httpx.post(
            "https://api.openai.com/v1/chat/completions",
            headers={"Authorization": f"Bearer {api_key}"},
            json={
                "model": model,
                "temperature": 0.1,
                "max_tokens": 1200,
                "response_format": {"type": "json_object"},
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            },
            timeout=timeout,
        )
        resp.raise_for_status()
        return str(resp.json()["choices"][0]["message"]["content"])

    if provider == "gemini":
        resp = httpx.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
            params={"key": api_key},
            json={
                "systemInstruction": {"parts": [{"text": system_prompt}]},
                "contents": [{"parts": [{"text": user_prompt}]}],
                "generationConfig": {
                    "temperature": 0.1,
                    "maxOutputTokens": 1200,
                    "responseMimeType": "application/json",
                },
            },
            timeout=timeout,
        )
        resp.raise_for_status()
        return str(resp.json()["candidates"][0]["content"]["parts"][0]["text"])

    raise ValueError(f"Unsupported LLM_PROVIDER: {provider}")


def _redis_get(redis_url: str, key: str) -> dict[str, Any] | None:
    try:
        from redis import Redis

        r = Redis.from_url(redis_url, socket_connect_timeout=1)
        val = r.get(key)
        r.close()
        if val:
            return json.loads(val)
    except Exception:
        return None
    return None


def _redis_set(redis_url: str, key: str, payload: dict[str, Any]) -> None:
    try:
        from redis import Redis

        r = Redis.from_url(redis_url, socket_connect_timeout=1)
        r.setex(key, 60 * 60 * 24 * 7, json.dumps(payload))
        r.close()
    except Exception:
        pass
