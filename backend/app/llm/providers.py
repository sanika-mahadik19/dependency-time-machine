from __future__ import annotations

import json
import logging
import re
import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx
from openai import OpenAI

from app.config import Settings

logger = logging.getLogger(__name__)

GROQ_BASE_URL = "https://api.groq.com/openai/v1"
HF_BASE_URL = "https://router.huggingface.co/v1"

_SECRET_PATTERN = re.compile(
    r"(?:sk-[A-Za-z0-9_-]{8,}|gsk_[A-Za-z0-9_-]{8,}|hf_[A-Za-z0-9_-]{8,}|Bearer\s+[A-Za-z0-9._-]+)",
    re.IGNORECASE,
)


def redact_secrets(text: str) -> str:
    """Strip common credential token prefixes or Bearer headers before logging/surfacing."""
    if not text:
        return ""
    return _SECRET_PATTERN.sub("[REDACTED]", text)


class ProviderError(RuntimeError):
    """Base error for normalized LLM provider failures."""


class ProviderConfigError(ProviderError):
    """Raised when the selected LLM provider is missing credentials or disabled."""


class ProviderRateLimitError(ProviderError):
    """Raised when the upstream LLM provider returns HTTP 429."""


class ProviderTimeoutError(ProviderError):
    """Raised when the upstream LLM request times out."""


class ProviderAuthError(ProviderError):
    """Raised when the upstream LLM rejects provider credentials."""


class ProviderUnsupportedCapabilityError(ProviderError):
    """Raised when a provider/model rejects tool calling or requested capabilities."""


@dataclass(frozen=True)
class NormalizedToolCall:
    id: str
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class NormalizedUsage:
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0


@dataclass(frozen=True)
class NormalizedChatResponse:
    provider: str
    model: str
    text: str
    tool_calls: list[NormalizedToolCall] = field(default_factory=list)
    usage: NormalizedUsage = field(default_factory=NormalizedUsage)
    response_id: str | None = None


def _parse_tool_arguments(raw: Any) -> dict[str, Any]:
    parsed, err = _parse_tool_arguments_strict(raw)
    return parsed if err is None else {}


def _parse_tool_arguments_strict(raw: Any) -> tuple[dict[str, Any], str | None]:
    if raw is None:
        return {}, None
    if isinstance(raw, dict):
        return raw, None
    if isinstance(raw, str):
        stripped = raw.strip()
        if not stripped:
            return {}, None
        try:
            parsed = json.loads(stripped)
        except ValueError:
            return {}, "Malformed tool arguments: invalid JSON."
        if not isinstance(parsed, dict):
            return {}, "Malformed tool arguments: expected a JSON object."
        return parsed, None
    return {}, "Malformed tool arguments: expected an object or JSON string."


def _sum_usage(left: NormalizedUsage, right: NormalizedUsage) -> NormalizedUsage:
    inp = left.input_tokens + right.input_tokens
    out = left.output_tokens + right.output_tokens
    tot = left.total_tokens + right.total_tokens
    return NormalizedUsage(
        input_tokens=inp,
        output_tokens=out,
        total_tokens=tot if tot >= inp + out else inp + out,
    )


class BaseChatProvider(ABC):
    """Provider-independent interface normalizing chat turns, tool execution, errors, and usage."""

    provider_name: str
    model: str

    @abstractmethod
    def generate_turn(
        self,
        *,
        instructions: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        tool_executor: Callable[[str, dict[str, Any]], str],
        max_tool_rounds: int,
        timeout_seconds: int,
        allowlisted_tools: frozenset[str] | None = None,
    ) -> tuple[NormalizedChatResponse, list[str]]:
        """Execute a complete assistant turn including up to `max_tool_rounds` tool loops."""


class OpenAIResponsesProvider(BaseChatProvider):
    """OpenAI adapter using the official Responses API (`client.responses.create`)."""

    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        openai_client: Any = None,
    ) -> None:
        self.provider_name = "openai"
        self.model = model
        self._api_key = api_key
        self._client = openai_client

    @staticmethod
    def _extract_text(response: Any) -> str:
        text = getattr(response, "output_text", None)
        if isinstance(text, str) and text.strip():
            return text.strip()
        parts: list[str] = []
        for item in getattr(response, "output", []) or []:
            if getattr(item, "type", None) == "message":
                for block in getattr(item, "content", []) or []:
                    btext = getattr(block, "text", None)
                    if isinstance(btext, str) and btext.strip():
                        parts.append(btext.strip())
        return "\n\n".join(parts).strip()

    @staticmethod
    def _extract_usage(response: Any) -> NormalizedUsage:
        usage = getattr(response, "usage", None)
        if usage is None:
            return NormalizedUsage()
        inp = int(getattr(usage, "input_tokens", 0) or 0)
        out = int(getattr(usage, "output_tokens", 0) or 0)
        tot = int(getattr(usage, "total_tokens", inp + out) or (inp + out))
        return NormalizedUsage(input_tokens=inp, output_tokens=out, total_tokens=tot)

    @staticmethod
    def _classify_exception(exc: Exception) -> ProviderError:
        if isinstance(exc, ProviderError):
            return exc
        status_code = getattr(exc, "status_code", None)
        exc_name = type(exc).__name__.lower()
        if isinstance(exc, TimeoutError) or "timeout" in exc_name:
            return ProviderTimeoutError("OpenAI request timed out.")
        if status_code == 429 or "ratelimit" in exc_name:
            return ProviderRateLimitError("OpenAI rate limit exceeded.")
        if status_code in {401, 403} or "authentication" in exc_name or "permission" in exc_name:
            return ProviderAuthError("OpenAI API key was rejected.")
        if status_code in {400, 422}:
            body_lower = str(exc).lower()
            if any(tok in body_lower for tok in ("tool", "function", "unsupported")):
                return ProviderUnsupportedCapabilityError(
                    "Configured OpenAI model rejected tool calling."
                )
        return ProviderError(f"OpenAI request failed ({type(exc).__name__}).")

    def generate_turn(
        self,
        *,
        instructions: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        tool_executor: Callable[[str, dict[str, Any]], str],
        max_tool_rounds: int,
        timeout_seconds: int,
        allowlisted_tools: frozenset[str] | None = None,
    ) -> tuple[NormalizedChatResponse, list[str]]:
        client = self._client or OpenAI(api_key=self._api_key, timeout=timeout_seconds)
        tools_used: list[str] = []
        total_usage = NormalizedUsage()
        max_rounds = max(1, max_tool_rounds)
        allowed = (
            allowlisted_tools
            if allowlisted_tools is not None
            else frozenset(str(t.get("name", "")) for t in tools if isinstance(t, dict) and t.get("name"))
        )

        try:
            create_kwargs: dict[str, Any] = {
                "model": self.model,
                "instructions": instructions,
                "input": messages,
            }
            if tools:
                create_kwargs["tools"] = tools

            response = client.responses.create(**create_kwargs)
            if response is None:
                raise ProviderError("OpenAI returned a null response.")
            total_usage = _sum_usage(total_usage, self._extract_usage(response))

            for round_idx in range(max_rounds):
                output_items = getattr(response, "output", []) or []
                function_calls = [
                    item for item in output_items if getattr(item, "type", None) == "function_call"
                ]
                if not function_calls:
                    break

                tool_outputs: list[dict[str, Any]] = []
                for tc_idx, fc in enumerate(function_calls):
                    fname = str(getattr(fc, "name", "") or "").strip()
                    raw_cid = getattr(fc, "call_id", None)
                    call_id = (
                        str(raw_cid).strip()
                        if raw_cid is not None and str(raw_cid).strip()
                        else f"call_{round_idx}_{tc_idx}"
                    )
                    parsed_args, arg_err = _parse_tool_arguments_strict(getattr(fc, "arguments", None))

                    if not fname or (allowed and fname not in allowed):
                        result_str = json.dumps({"error": f"Unknown or unallowlisted tool: {fname or 'empty'}"})
                    elif arg_err is not None:
                        result_str = json.dumps({"error": arg_err})
                    else:
                        tools_used.append(fname)
                        result_str = tool_executor(fname, parsed_args)

                    tool_outputs.append(
                        {
                            "type": "function_call_output",
                            "call_id": call_id,
                            "output": result_str,
                        }
                    )

                next_kwargs: dict[str, Any] = {
                    "model": self.model,
                    "instructions": instructions,
                    "previous_response_id": getattr(response, "id", None),
                    "input": tool_outputs,
                }
                # Only keep offering tools when another tool round remains.
                if round_idx + 1 < max_rounds and tools:
                    next_kwargs["tools"] = tools

                response = client.responses.create(**next_kwargs)
                if response is None:
                    raise ProviderError("OpenAI returned a null response.")
                total_usage = _sum_usage(total_usage, self._extract_usage(response))
        except Exception as exc:
            raise self._classify_exception(exc) from exc

        text = self._extract_text(response)
        if not text:
            raise ProviderError("OpenAI returned an empty response.")
        return (
            NormalizedChatResponse(
                provider=self.provider_name,
                model=self.model,
                text=text,
                usage=total_usage,
                response_id=getattr(response, "id", None),
            ),
            list(dict.fromkeys(tools_used)),
        )


class OpenAICompatibleChatCompletionsProvider(BaseChatProvider):
    """Adapter for OpenAI-compatible Chat Completions providers (Groq, Hugging Face)."""

    def __init__(
        self,
        *,
        provider_name: str,
        base_url: str,
        api_key: str,
        model: str,
        max_retries: int = 2,
    ) -> None:
        self.provider_name = provider_name
        self.base_url = base_url.rstrip("/")
        self._api_key = api_key
        self.model = model
        self._max_retries = max(1, max_retries)

    @staticmethod
    def _to_chat_completions_tools(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
        converted: list[dict[str, Any]] = []
        for t in tools:
            if "function" in t:
                converted.append(t)
            else:
                converted.append(
                    {
                        "type": "function",
                        "function": {
                            "name": t["name"],
                            "description": t.get("description", ""),
                            "parameters": t.get("parameters", {"type": "object", "properties": {}}),
                        },
                    }
                )
        return converted

    @staticmethod
    def _extract_message_text(msg: dict[str, Any]) -> str:
        content = msg.get("content")
        if isinstance(content, str):
            return content.strip()
        if isinstance(content, list):
            parts: list[str] = []
            for block in content:
                if isinstance(block, dict) and isinstance(block.get("text"), str):
                    parts.append(block["text"].strip())
                elif isinstance(block, str):
                    parts.append(block.strip())
            return "\n\n".join(p for p in parts if p).strip()
        return ""

    @staticmethod
    def _extract_compat_usage(data: dict[str, Any]) -> NormalizedUsage:
        usage = data.get("usage")
        if not isinstance(usage, dict):
            return NormalizedUsage()
        inp = int(usage.get("prompt_tokens", 0) or 0)
        out = int(usage.get("completion_tokens", 0) or 0)
        tot = int(usage.get("total_tokens", inp + out) or (inp + out))
        return NormalizedUsage(input_tokens=inp, output_tokens=out, total_tokens=tot)

    def _extract_first_message(self, data: dict[str, Any]) -> dict[str, Any]:
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            raise ProviderError(f"{self.provider_name} returned no choices.")
        first = choices[0]
        if not isinstance(first, dict):
            raise ProviderError(f"{self.provider_name} returned a malformed choice object.")
        msg = first.get("message")
        if not isinstance(msg, dict):
            raise ProviderError(f"{self.provider_name} returned a malformed message object.")
        return msg

    def _post_completions(
        self,
        payload: dict[str, Any],
        *,
        timeout_seconds: int,
    ) -> dict[str, Any]:
        url = f"{self.base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        last_exc: Exception | None = None
        for attempt in range(self._max_retries):
            try:
                resp = httpx.post(
                    url,
                    headers=headers,
                    json=payload,
                    timeout=float(timeout_seconds),
                )
                if resp.status_code in {401, 403}:
                    raise ProviderAuthError(
                        f"{self.provider_name} authentication failed (HTTP {resp.status_code})."
                    )
                if resp.status_code in {400, 422}:
                    body_lower = (resp.text or "").lower()
                    if any(tok in body_lower for tok in ("tool", "function", "unsupported")):
                        raise ProviderUnsupportedCapabilityError(
                            f"{self.provider_name} model '{self.model}' rejected tool calling."
                        )
                    raise ProviderError(
                        f"{self.provider_name} rejected the request (HTTP {resp.status_code})."
                    )
                if resp.status_code == 429:
                    if attempt + 1 < self._max_retries:
                        time.sleep(0.25 * (attempt + 1))
                        continue
                    raise ProviderRateLimitError(
                        f"{self.provider_name} rate limit exceeded (HTTP 429)."
                    )
                if resp.status_code >= 500:
                    if attempt + 1 < self._max_retries:
                        time.sleep(0.25 * (attempt + 1))
                        continue
                    raise ProviderError(
                        f"{self.provider_name} upstream error (HTTP {resp.status_code})."
                    )
                resp.raise_for_status()
                data = resp.json()
                if not isinstance(data, dict) or not isinstance(data.get("choices"), list):
                    raise ProviderError(f"{self.provider_name} returned malformed JSON response.")
                return data
            except ProviderError:
                raise
            except (httpx.TimeoutException, TimeoutError) as exc:
                last_exc = exc
                if attempt + 1 < self._max_retries:
                    time.sleep(0.25 * (attempt + 1))
                    continue
                raise ProviderTimeoutError(f"{self.provider_name} request timed out.") from exc
            except httpx.TransportError as exc:
                last_exc = exc
                if attempt + 1 < self._max_retries:
                    time.sleep(0.25 * (attempt + 1))
                    continue
                raise ProviderError(
                    f"{self.provider_name} transport error ({type(exc).__name__})."
                ) from exc
            except ValueError as exc:
                raise ProviderError(f"{self.provider_name} returned invalid JSON.") from exc

        assert last_exc is not None
        raise ProviderError(f"{self.provider_name} failed after retries.") from last_exc

    def generate_turn(
        self,
        *,
        instructions: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        tool_executor: Callable[[str, dict[str, Any]], str],
        max_tool_rounds: int,
        timeout_seconds: int,
        allowlisted_tools: frozenset[str] | None = None,
    ) -> tuple[NormalizedChatResponse, list[str]]:
        chat_messages: list[dict[str, Any]] = [
            {"role": "system", "content": instructions},
            *[
                {"role": m.get("role", "user"), "content": m.get("content", "")}
                for m in messages
            ],
        ]
        compat_tools = self._to_chat_completions_tools(tools)
        tools_used: list[str] = []
        total_usage = NormalizedUsage()
        max_rounds = max(1, max_tool_rounds)
        allowed = (
            allowlisted_tools
            if allowlisted_tools is not None
            else frozenset(
                str(t["function"].get("name", ""))
                for t in compat_tools
                if isinstance(t.get("function"), dict) and t["function"].get("name")
            )
        )

        # Allow at most `max_rounds` tool-execution rounds before switching to a no-tools final pass.
        for round_idx in range(max_rounds):
            payload: dict[str, Any] = {
                "model": self.model,
                "messages": chat_messages,
                "temperature": 0.1,
            }
            if compat_tools:
                payload["tools"] = compat_tools
                payload["tool_choice"] = "auto"

            data = self._post_completions(payload, timeout_seconds=timeout_seconds)
            total_usage = _sum_usage(total_usage, self._extract_compat_usage(data))
            msg = self._extract_first_message(data)

            raw_tool_calls_val = msg.get("tool_calls")
            if raw_tool_calls_val is None:
                raw_tool_calls: list[dict[str, Any]] = []
            elif isinstance(raw_tool_calls_val, list):
                raw_tool_calls = raw_tool_calls_val
            else:
                raise ProviderError(f"{self.provider_name} returned malformed tool_calls field.")

            if not raw_tool_calls:
                text = self._extract_message_text(msg)
                if not text:
                    raise ProviderError(f"{self.provider_name} returned an empty message.")
                return (
                    NormalizedChatResponse(
                        provider=self.provider_name,
                        model=self.model,
                        text=text,
                        usage=total_usage,
                        response_id=str(data.get("id") or "") or None,
                    ),
                    list(dict.fromkeys(tools_used)),
                )

            normalized_assistant_tcs: list[dict[str, Any]] = []
            pending_tool_msgs: list[dict[str, Any]] = []
            for tc_idx, tc in enumerate(raw_tool_calls):
                if not isinstance(tc, dict):
                    raise ProviderError(f"{self.provider_name} returned a non-object tool call.")
                fn = tc.get("function")
                if not isinstance(fn, dict):
                    raise ProviderError(f"{self.provider_name} returned tool call missing function.")
                raw_id = tc.get("id")
                tc_id = (
                    str(raw_id).strip()
                    if raw_id is not None and str(raw_id).strip()
                    else f"call_{round_idx}_{tc_idx}"
                )
                fname = str(fn.get("name") or "").strip()
                raw_args = fn.get("arguments")
                normalized_assistant_tcs.append(
                    {
                        "id": tc_id,
                        "type": "function",
                        "function": {
                            "name": fname,
                            "arguments": raw_args if isinstance(raw_args, str) else json.dumps(raw_args or {}),
                        },
                    }
                )
                fargs, arg_err = _parse_tool_arguments_strict(raw_args)
                if not fname or (allowed and fname not in allowed):
                    result_str = json.dumps({"error": f"Unknown or unallowlisted tool: {fname or 'empty'}"})
                elif arg_err is not None:
                    result_str = json.dumps({"error": arg_err})
                else:
                    tools_used.append(fname)
                    result_str = tool_executor(fname, fargs)
                pending_tool_msgs.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc_id,
                        "content": result_str,
                    }
                )

            chat_messages.append(
                {
                    "role": "assistant",
                    "content": msg.get("content") or "",
                    "tool_calls": normalized_assistant_tcs,
                }
            )
            chat_messages.extend(pending_tool_msgs)

        # Final request without tools after exhausting max_rounds — never executes further tools.
        final_data = self._post_completions(
            {"model": self.model, "messages": chat_messages, "temperature": 0.1},
            timeout_seconds=timeout_seconds,
        )
        total_usage = _sum_usage(total_usage, self._extract_compat_usage(final_data))
        final_msg = self._extract_first_message(final_data)
        text = self._extract_message_text(final_msg)
        if not text:
            raise ProviderError(f"{self.provider_name} failed to produce final answer.")
        return (
            NormalizedChatResponse(
                provider=self.provider_name,
                model=self.model,
                text=text,
                usage=total_usage,
                response_id=str(final_data.get("id") or "") or None,
            ),
            list(dict.fromkeys(tools_used)),
        )


def normalize_provider_name(raw_provider: str | None) -> str:
    val = (raw_provider or "").strip().lower()
    if val in {"hf", "huggingface", "hugging-face", "huggingface_hub"}:
        return "huggingface"
    if val in {"openai", "groq", "none"}:
        return val
    return val or "none"


def resolve_chat_provider(
    settings: Settings,
    *,
    openai_client: Any = None,
) -> BaseChatProvider:
    """Resolve and validate the configured chat LLM provider using per-provider credentials only."""
    selected = normalize_provider_name(settings.llm_provider)

    if selected == "none":
        if openai_client is not None:
            model = (settings.openai_chat_model or "gpt-4o-mini").strip()
            return OpenAIResponsesProvider(
                api_key=settings.openai_api_key.strip(),
                model=model,
                openai_client=openai_client,
            )
        raise ProviderConfigError("LLM provider is disabled (LLM_PROVIDER=none).")

    if selected == "openai":
        api_key = settings.openai_api_key.strip()
        if not api_key and openai_client is None:
            raise ProviderConfigError(
                "LLM_PROVIDER=openai is selected but OPENAI_API_KEY is not set."
            )
        model = (settings.openai_chat_model or "gpt-4o-mini").strip()
        return OpenAIResponsesProvider(
            api_key=api_key,
            model=model,
            openai_client=openai_client,
        )

    if selected == "groq":
        api_key = settings.groq_api_key.strip()
        if not api_key:
            raise ProviderConfigError(
                "LLM_PROVIDER=groq is selected but GROQ_API_KEY is not set."
            )
        model = (settings.groq_chat_model or "llama-3.3-70b-versatile").strip()
        return OpenAICompatibleChatCompletionsProvider(
            provider_name="groq",
            base_url=GROQ_BASE_URL,
            api_key=api_key,
            model=model,
        )

    if selected == "huggingface":
        token = settings.hf_token.strip()
        if not token:
            raise ProviderConfigError(
                "LLM_PROVIDER=huggingface is selected but HF_TOKEN is not set."
            )
        model = (settings.hf_chat_model or "meta-llama/Llama-3.1-8B-Instruct").strip()
        return OpenAICompatibleChatCompletionsProvider(
            provider_name="huggingface",
            base_url=HF_BASE_URL,
            api_key=token,
            model=model,
        )

    raise ProviderConfigError(f"Unsupported chat provider '{selected}'.")
