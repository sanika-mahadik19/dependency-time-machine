from __future__ import annotations

import json
import logging
from types import SimpleNamespace

import httpx
import pytest

from app.config import Settings
from app.llm import providers
from app.llm.providers import (
    GROQ_BASE_URL,
    HF_BASE_URL,
    OpenAICompatibleChatCompletionsProvider,
    OpenAIResponsesProvider,
    ProviderAuthError,
    ProviderConfigError,
    ProviderError,
    ProviderRateLimitError,
    ProviderTimeoutError,
    ProviderUnsupportedCapabilityError,
    resolve_chat_provider,
)


def _dummy_tools() -> list[dict]:
    return [
        {
            "type": "function",
            "name": "list_repositories",
            "description": "List repos",
            "parameters": {"type": "object", "properties": {}},
        },
        {
            "type": "function",
            "name": "get_repository_summary",
            "description": "Get summary",
            "parameters": {"type": "object", "properties": {"repository_id": {"type": "string"}}},
        },
    ]


def test_provider_resolution_and_per_provider_key_isolation() -> None:
    s_none = Settings(
        _env_file=None,
        llm_provider="none",
        openai_api_key="sk-openai-only-secret",
        groq_api_key="gsk_groq-only-secret",
        hf_token="hf_token-only-secret",
    )
    with pytest.raises(ProviderConfigError):
        resolve_chat_provider(s_none)

    s_openai = Settings(
        _env_file=None,
        llm_provider="openai",
        openai_api_key="sk-openai-key",
        openai_chat_model="gpt-4o",
        groq_api_key="gsk_should-not-use",
        groq_chat_model="llama-3.3-70b-versatile",
    )
    p_openai = resolve_chat_provider(s_openai)
    assert isinstance(p_openai, OpenAIResponsesProvider)
    assert p_openai.provider_name == "openai"
    assert p_openai.model == "gpt-4o"
    assert p_openai._api_key == "sk-openai-key"

    s_groq = Settings(
        _env_file=None,
        llm_provider="groq",
        openai_api_key="sk-should-not-use",
        groq_api_key="gsk_groq-key",
        groq_chat_model="llama-3.1-8b-instant",
    )
    p_groq = resolve_chat_provider(s_groq)
    assert isinstance(p_groq, OpenAICompatibleChatCompletionsProvider)
    assert p_groq.provider_name == "groq"
    assert p_groq.base_url == GROQ_BASE_URL
    assert p_groq.model == "llama-3.1-8b-instant"
    assert p_groq._api_key == "gsk_groq-key"

    s_hf = Settings(
        _env_file=None,
        llm_provider="hf",
        openai_api_key="sk-should-not-use",
        groq_api_key="gsk_should-not-use",
        hf_token="hf_my_secret_token",
        hf_chat_model="Qwen/Qwen2.5-72B-Instruct",
    )
    p_hf = resolve_chat_provider(s_hf)
    assert isinstance(p_hf, OpenAICompatibleChatCompletionsProvider)
    assert p_hf.provider_name == "huggingface"
    assert p_hf.base_url == HF_BASE_URL
    assert p_hf.model == "Qwen/Qwen2.5-72B-Instruct"
    assert p_hf._api_key == "hf_my_secret_token"


@pytest.mark.parametrize(
    ("provider", "kwargs"),
    [
        ("openai", {"groq_api_key": "gsk_other", "hf_token": "hf_other", "llm_api_key": "sk-legacy"}),
        ("groq", {"openai_api_key": "sk-other", "hf_token": "hf_other", "llm_api_key": "sk-legacy"}),
        ("huggingface", {"openai_api_key": "sk-other", "groq_api_key": "gsk_other", "llm_api_key": "sk-legacy"}),
        ("gemini", {"llm_api_key": "AIza-not-supported-for-chat"}),
    ],
)
def test_missing_credentials_and_no_cross_provider_key_leak(provider: str, kwargs: dict) -> None:
    settings = Settings(_env_file=None, llm_provider=provider, **kwargs)
    with pytest.raises(ProviderConfigError):
        resolve_chat_provider(settings)


def test_groq_and_huggingface_successful_responses_and_endpoints(monkeypatch: pytest.MonkeyPatch) -> None:
    recorded: list[tuple[str, dict, dict]] = []

    def fake_post(url: str, *, headers: dict, json: dict, timeout: float):
        recorded.append((url, headers, json))
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl_1",
                "choices": [{"message": {"role": "assistant", "content": "Grounded summary ready."}}],
                "usage": {"prompt_tokens": 25, "completion_tokens": 12, "total_tokens": 37},
            },
            request=httpx.Request("POST", url),
        )

    monkeypatch.setattr(providers.httpx, "post", fake_post)

    p_groq = OpenAICompatibleChatCompletionsProvider(
        provider_name="groq",
        base_url=GROQ_BASE_URL,
        api_key="gsk_test_12345",
        model="llama-3.3-70b-versatile",
    )
    resp_groq, tools_groq = p_groq.generate_turn(
        instructions="sys",
        messages=[{"role": "user", "content": "hello"}],
        tools=_dummy_tools(),
        tool_executor=lambda n, a: "{}",
        max_tool_rounds=2,
        timeout_seconds=15,
    )
    assert resp_groq.provider == "groq"
    assert resp_groq.model == "llama-3.3-70b-versatile"
    assert resp_groq.text == "Grounded summary ready."
    assert resp_groq.usage.total_tokens == 37
    assert tools_groq == []
    assert recorded[0][0] == f"{GROQ_BASE_URL}/chat/completions"
    assert recorded[0][1]["Authorization"] == "Bearer gsk_test_12345"

    p_hf = OpenAICompatibleChatCompletionsProvider(
        provider_name="huggingface",
        base_url=HF_BASE_URL,
        api_key="hf_test_67890",
        model="meta-llama/Llama-3.1-8B-Instruct",
    )
    resp_hf, _ = p_hf.generate_turn(
        instructions="sys",
        messages=[{"role": "user", "content": "hello"}],
        tools=_dummy_tools(),
        tool_executor=lambda n, a: "{}",
        max_tool_rounds=2,
        timeout_seconds=15,
    )
    assert resp_hf.provider == "huggingface"
    assert recorded[1][0] == f"{HF_BASE_URL}/chat/completions"
    assert recorded[1][1]["Authorization"] == "Bearer hf_test_67890"


def test_compat_multiple_tool_rounds_missing_id_invalid_json_unknown_tool_and_round_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payloads: list[dict] = []
    executed: list[tuple[str, dict]] = []

    responses = [
        # Round 1: returns 1 valid tool call (missing id!), 1 unknown tool, 1 invalid JSON args call
        {
            "id": "r1",
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {"type": "function", "function": {"name": "list_repositories", "arguments": "{}"}},
                            {"type": "function", "id": "tc_bad_tool", "function": {"name": "exec_shell", "arguments": "{}"}},
                            {"type": "function", "id": "tc_bad_json", "function": {"name": "get_repository_summary", "arguments": "{broken"}},
                        ],
                    }
                }
            ],
        },
        # Round 2: another valid tool call -> reaches max_tool_rounds=2
        {
            "id": "r2",
            "usage": {"prompt_tokens": 20, "completion_tokens": 8, "total_tokens": 28},
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            {"type": "function", "id": "tc_2", "function": {"name": "get_repository_summary", "arguments": '{"repository_id": "123"}'}},
                        ],
                    }
                }
            ],
        },
        # Final call (NO tools offered): returns final text (and verifies usage sums across all 3 requests)
        {
            "id": "r3",
            "usage": {"prompt_tokens": 30, "completion_tokens": 10, "total_tokens": 40},
            "choices": [{"message": {"role": "assistant", "content": "Final multi-round answer."}}],
        },
    ]

    def fake_post(url: str, *, headers: dict, json: dict, timeout: float):
        payloads.append(json)
        data = responses[len(payloads) - 1]
        return httpx.Response(200, json=data, request=httpx.Request("POST", url))

    monkeypatch.setattr(providers.httpx, "post", fake_post)

    provider = OpenAICompatibleChatCompletionsProvider(
        provider_name="groq",
        base_url=GROQ_BASE_URL,
        api_key="gsk_multi",
        model="llama-3.3-70b-versatile",
    )
    res, tools_used = provider.generate_turn(
        instructions="sys",
        messages=[{"role": "user", "content": "check"}],
        tools=_dummy_tools(),
        tool_executor=lambda n, a: executed.append((n, a)) or json.dumps({"ok": n}),
        max_tool_rounds=2,
        timeout_seconds=10,
        allowlisted_tools=frozenset({"list_repositories", "get_repository_summary"}),
    )

    # Only the two valid allowlisted calls with valid JSON executed!
    assert executed == [
        ("list_repositories", {}),
        ("get_repository_summary", {"repository_id": "123"}),
    ]
    assert tools_used == ["list_repositories", "get_repository_summary"]
    assert res.text == "Final multi-round answer."
    assert res.usage.input_tokens == 60
    assert res.usage.output_tokens == 23
    assert res.usage.total_tokens == 83

    # Verify fallback ID created for missing tool call id and error payloads sent for unknown/bad JSON
    round2_msgs = payloads[1]["messages"]
    tool_msgs = [m for m in round2_msgs if m["role"] == "tool"]
    assert tool_msgs[0]["tool_call_id"].startswith("call_0_0")
    assert "Unknown or unallowlisted tool" in tool_msgs[1]["content"]
    assert "Malformed tool arguments" in tool_msgs[2]["content"]

    # Verify final pass (payloads[2]) after exhausting max_tool_rounds did NOT pass `tools`!
    assert "tools" in payloads[0] and "tools" in payloads[1]
    assert "tools" not in payloads[2]


def test_openai_tool_round_limit_and_usage_aggregation() -> None:
    calls: list[dict] = []

    class FakeResponses:
        def create(self, **kwargs):
            calls.append(kwargs)
            if len(calls) == 1:
                return SimpleNamespace(
                    id="r1",
                    usage=SimpleNamespace(input_tokens=10, output_tokens=5, total_tokens=15),
                    output=[
                        SimpleNamespace(
                            type="function_call",
                            call_id="",
                            name="list_repositories",
                            arguments="{}",
                        )
                    ],
                    output_text="",
                )
            return SimpleNamespace(
                id="r2",
                usage=SimpleNamespace(input_tokens=20, output_tokens=7, total_tokens=27),
                output=[],
                output_text="Done within tool round limit.",
            )

    p = OpenAIResponsesProvider(
        api_key="sk-test",
        model="gpt-4o-mini",
        openai_client=SimpleNamespace(responses=FakeResponses()),
    )
    res, used = p.generate_turn(
        instructions="sys",
        messages=[{"role": "user", "content": "hi"}],
        tools=_dummy_tools(),
        tool_executor=lambda n, a: "{}",
        max_tool_rounds=1,
        timeout_seconds=10,
    )
    assert res.text == "Done within tool round limit."
    assert used == ["list_repositories"]
    assert res.usage.total_tokens == 42
    assert "tools" in calls[0]
    assert "tools" not in calls[1]
    assert calls[1]["input"][0]["call_id"] == "call_0_0"


def test_http_errors_retries_and_no_secret_leak(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(providers.time, "sleep", lambda *_: None)
    url = f"{HF_BASE_URL}/chat/completions"

    # 1. Auth 401 -> zero retries, raises ProviderAuthError
    auth_calls = 0

    def post_401(u, **kwargs):
        nonlocal auth_calls
        auth_calls += 1
        return httpx.Response(401, text="Invalid token hf_secret_leak", request=httpx.Request("POST", u))

    monkeypatch.setattr(providers.httpx, "post", post_401)
    p = OpenAICompatibleChatCompletionsProvider(
        provider_name="huggingface",
        base_url=HF_BASE_URL,
        api_key="hf_secret_leak",
        model="bad-model",
        max_retries=3,
    )
    with caplog.at_level(logging.WARNING), pytest.raises(ProviderAuthError) as exc_info:
        p.generate_turn(
            instructions="sys",
            messages=[{"role": "user", "content": "hi"}],
            tools=[],
            tool_executor=lambda n, a: "{}",
            max_tool_rounds=1,
            timeout_seconds=5,
        )
    assert auth_calls == 1
    assert "hf_secret_leak" not in str(exc_info.value)
    assert "hf_secret_leak" not in caplog.text

    # 2. Unsupported tools HTTP 400 -> zero retries, ProviderUnsupportedCapabilityError
    bad_calls = 0

    def post_400_tools(u, **kwargs):
        nonlocal bad_calls
        bad_calls += 1
        return httpx.Response(400, text="Model does not support tool calling", request=httpx.Request("POST", u))

    monkeypatch.setattr(providers.httpx, "post", post_400_tools)
    with pytest.raises(ProviderUnsupportedCapabilityError):
        p.generate_turn(
            instructions="sys",
            messages=[{"role": "user", "content": "hi"}],
            tools=_dummy_tools(),
            tool_executor=lambda n, a: "{}",
            max_tool_rounds=1,
            timeout_seconds=5,
        )
    assert bad_calls == 1

    # 3. 429 retries up to max_retries and recovers on retry, or raises ProviderRateLimitError when exhausted
    rl_calls = 0

    def post_429_then_200(u, **kwargs):
        nonlocal rl_calls
        rl_calls += 1
        if rl_calls < 2:
            return httpx.Response(429, text="rate limit", request=httpx.Request("POST", u))
        return httpx.Response(
            200,
            json={"choices": [{"message": {"role": "assistant", "content": "Recovered after 429."}}]},
            request=httpx.Request("POST", u),
        )

    monkeypatch.setattr(providers.httpx, "post", post_429_then_200)
    res, _ = p.generate_turn(
        instructions="sys",
        messages=[{"role": "user", "content": "hi"}],
        tools=[],
        tool_executor=lambda n, a: "{}",
        max_tool_rounds=1,
        timeout_seconds=5,
    )
    assert rl_calls == 2 and res.text == "Recovered after 429."

    monkeypatch.setattr(
        providers.httpx,
        "post",
        lambda u, **kw: httpx.Response(429, text="still limited", request=httpx.Request("POST", u)),
    )
    with pytest.raises(ProviderRateLimitError):
        p.generate_turn(
            instructions="sys",
            messages=[{"role": "user", "content": "hi"}],
            tools=[],
            tool_executor=lambda n, a: "{}",
            max_tool_rounds=1,
            timeout_seconds=5,
        )

    # 4. Timeout retries and raises ProviderTimeoutError
    timeout_calls = 0

    def post_timeout(u, **kwargs):
        nonlocal timeout_calls
        timeout_calls += 1
        raise httpx.ReadTimeout("timed out", request=httpx.Request("POST", u))

    monkeypatch.setattr(providers.httpx, "post", post_timeout)
    with pytest.raises(ProviderTimeoutError):
        p.generate_turn(
            instructions="sys",
            messages=[{"role": "user", "content": "hi"}],
            tools=[],
            tool_executor=lambda n, a: "{}",
            max_tool_rounds=1,
            timeout_seconds=5,
        )
    assert timeout_calls == 3

    # 5. Malformed choice/message structures
    for bad_payload in [
        {},
        {"choices": []},
        {"choices": [None]},
        {"choices": [{"message": None}]},
        {"choices": [{"message": {"role": "assistant", "content": "   "}}]},
        {"choices": [{"message": {"role": "assistant", "tool_calls": "not-a-list"}}]},
    ]:
        monkeypatch.setattr(
            providers.httpx,
            "post",
            lambda u, bp=bad_payload, **kw: httpx.Response(200, json=bp, request=httpx.Request("POST", url)),
        )
        with pytest.raises(ProviderError):
            p.generate_turn(
                instructions="sys",
                messages=[{"role": "user", "content": "hi"}],
                tools=[],
                tool_executor=lambda n, a: "{}",
                max_tool_rounds=1,
                timeout_seconds=5,
            )
