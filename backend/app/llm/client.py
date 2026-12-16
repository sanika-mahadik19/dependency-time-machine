from __future__ import annotations

import hashlib
import json
import logging
import time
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
from app.llm.providers import GROQ_BASE_URL, HF_BASE_URL, normalize_provider_name
from app.llm.schemas import FailureReportLLMOutput

logger = logging.getLogger(__name__)
LLM_MAX_ATTEMPTS = 2


def _resolve_failure_report_credentials(settings: Any) -> tuple[str, str, str]:
    provider = normalize_provider_name(settings.llm_provider)
    if provider == "openai":
        return (
            provider,
            (settings.openai_chat_model or settings.llm_model or "gpt-4o-mini").strip(),
            (settings.openai_api_key or settings.llm_api_key or "").strip(),
        )
    if provider == "groq":
        return (
            provider,
            (settings.groq_chat_model or settings.llm_model or "llama-3.3-70b-versatile").strip(),
            (settings.groq_api_key or "").strip(),
        )
    if provider == "huggingface":
        return (
            provider,
            (settings.hf_chat_model or settings.llm_model or "meta-llama/Llama-3.1-8B-Instruct").strip(),
            (settings.hf_token or "").strip(),
        )
    if provider == "gemini":
        return (
            provider,
            (settings.llm_model or "gemini-2.5-flash").strip(),
            (settings.llm_api_key or "").strip(),
        )
    return (provider, settings.llm_model, "")


def generate_grounded_failure_report(
    evidence_bundle: dict[str, Any],
    valid_evidence_ids: set[UUID],
) -> dict[str, Any]:
    """Invoke provider-agnostic LLM with JSON schema + citation verification + deterministic fallback."""
    settings = get_settings()
    provider, model, api_key = _resolve_failure_report_credentials(settings)
    if provider == "none" or not api_key:
        return build_deterministic_fallback_report(evidence_bundle)

    canonical = json.dumps(evidence_bundle, sort_keys=True, default=str)
    cache_key = "dtm:llm:" + hashlib.sha256(
        f"v1:{provider}:{model}:{canonical}".encode()
    ).hexdigest()

    cached = _redis_get(settings.redis_url, cache_key)
    if cached:
        return cached

    user_prompt = build_failure_user_prompt(evidence_bundle)
    try:
        raw_json = _call_provider_json(
            provider=provider,
            model=model,
            api_key=api_key,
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
        result["provider"] = provider
        result["model"] = model
        result["grounding_warnings"] = rejected
        _redis_set(settings.redis_url, cache_key, result)
        return result
    except httpx.HTTPStatusError as exc:
        logger.warning(
            "LLM provider %s returned HTTP %s; using deterministic fallback.",
            provider,
            exc.response.status_code,
        )
        return build_deterministic_fallback_report(evidence_bundle)
    except Exception as exc:
        logger.warning(
            "LLM failure investigation failed (%s); using deterministic fallback.",
            type(exc).__name__,
        )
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
    last_exc: Exception | None = None
    for attempt in range(LLM_MAX_ATTEMPTS):
        try:
            if provider in {"openai", "groq", "huggingface"}:
                url = (
                    "https://api.openai.com/v1/chat/completions"
                    if provider == "openai"
                    else f"{GROQ_BASE_URL}/chat/completions"
                    if provider == "groq"
                    else f"{HF_BASE_URL}/chat/completions"
                )
                payload: dict[str, Any] = {
                    "model": model,
                    "temperature": 0.1,
                    "max_tokens": 1200,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                }
                if provider == "openai":
                    payload["response_format"] = {"type": "json_object"}
                resp = httpx.post(
                    url,
                    headers={"Authorization": f"Bearer {api_key}"},
                    json=payload,
                    timeout=timeout,
                )
            elif provider == "gemini":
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
            else:
                raise ValueError(f"Unsupported LLM_PROVIDER: {provider}")

            if resp.status_code in {429, 500, 502, 503, 504} and attempt + 1 < LLM_MAX_ATTEMPTS:
                time.sleep(0.5 * (attempt + 1))
                continue
            resp.raise_for_status()
            if provider in {"openai", "groq", "huggingface"}:
                return str(resp.json()["choices"][0]["message"]["content"])
            return str(resp.json()["candidates"][0]["content"]["parts"][0]["text"])
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            last_exc = exc
            if attempt + 1 < LLM_MAX_ATTEMPTS:
                time.sleep(0.5 * (attempt + 1))
                continue
            raise
    assert last_exc is not None
    raise last_exc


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
