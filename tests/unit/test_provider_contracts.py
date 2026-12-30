"""Contract tests for OpenAI, Anthropic, and Gemini providers and proxy routes."""
from __future__ import annotations

from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from guardian_runtime.core.engine import GuardianRuntimeEngine
from guardian_runtime.core.policy import Policy
from guardian_runtime.core.storage import LocalStorage
from guardian_runtime.logging.local import LocalLogger
from guardian_runtime.providers.anthropic_provider import AnthropicProvider
from guardian_runtime.providers.gemini_provider import GeminiProvider
from guardian_runtime.providers.openai_provider import OpenAIProvider
from guardian_runtime.proxy.server import create_proxy_app


def _consume_generator(gen):
    chunks = []
    try:
        while True:
            chunks.append(next(gen))
    except StopIteration as stop:
        return chunks, stop.value


# ---------------------------------------------------------------------------
# 1. Normal & Streaming Provider Contracts
# ---------------------------------------------------------------------------


def test_openai_provider_complete_and_stream():
    fake_completion = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content="Hello from OpenAI"))],
        usage=SimpleNamespace(prompt_tokens=12, completion_tokens=5),
    )
    fake_stream_chunks = [
        SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content="Hello "))], usage=None),
        SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content="world"))], usage=None),
        SimpleNamespace(choices=[], usage=SimpleNamespace(prompt_tokens=10, completion_tokens=4)),
    ]

    mock_client = MagicMock()
    mock_client.chat.completions.create.side_effect = [fake_completion, iter(fake_stream_chunks)]

    provider = OpenAIProvider(client=mock_client)
    res = provider.complete("gpt-4o-mini", [{"role": "user", "content": "hi"}])
    assert res.content == "Hello from OpenAI"
    assert res.input_tokens == 12
    assert res.output_tokens == 5

    chunks, stream_res = _consume_generator(provider.stream("gpt-4o-mini", [{"role": "user", "content": "hi"}]))
    assert chunks == ["Hello ", "world"]
    assert stream_res.content == "Hello world"
    assert stream_res.input_tokens == 10
    assert stream_res.output_tokens == 4


def test_anthropic_provider_complete_and_stream():
    fake_response = SimpleNamespace(
        content=[SimpleNamespace(type="text", text="Hello from Claude")],
        usage=SimpleNamespace(input_tokens=15, output_tokens=6),
    )

    class _FakeStreamCtx:
        def __init__(self):
            self.text_stream = iter(["Hi ", "Claude"])

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def get_final_message(self):
            return SimpleNamespace(usage=SimpleNamespace(input_tokens=15, output_tokens=2))

    mock_client = MagicMock()
    mock_client.messages.create.return_value = fake_response
    mock_client.messages.stream.return_value = _FakeStreamCtx()

    provider = AnthropicProvider(client=mock_client)
    res = provider.complete(
        "claude-3-5-sonnet-latest",
        [{"role": "system", "content": "Be brief"}, {"role": "user", "content": "hi"}],
    )
    assert res.content == "Hello from Claude"
    assert res.input_tokens == 15
    assert res.output_tokens == 6

    chunks, stream_res = _consume_generator(
        provider.stream("claude-3-5-sonnet-latest", [{"role": "user", "content": "hi"}])
    )
    assert chunks == ["Hi ", "Claude"]
    assert stream_res.content == "Hi Claude"
    assert stream_res.input_tokens == 15
    assert stream_res.output_tokens == 2


def test_gemini_provider_complete_and_stream():
    fake_response = SimpleNamespace(
        text="Hello from Gemini",
        usage_metadata=SimpleNamespace(prompt_token_count=9, candidates_token_count=4),
    )
    fake_stream = [
        SimpleNamespace(text="Gem", usage_metadata=None),
        SimpleNamespace(
            text="ini",
            usage_metadata=SimpleNamespace(prompt_token_count=9, candidates_token_count=2),
        ),
    ]

    mock_client = MagicMock()
    mock_client.models.generate_content.return_value = fake_response
    mock_client.models.generate_content_stream.return_value = iter(fake_stream)

    provider = GeminiProvider()
    provider._client = mock_client
    res = provider.complete("gemini-2.5-flash", [{"role": "user", "content": "hi"}])
    assert res.content == "Hello from Gemini"
    assert res.input_tokens == 9
    assert res.output_tokens == 4

    chunks, stream_res = _consume_generator(provider.stream("gemini-2.5-flash", [{"role": "user", "content": "hi"}]))
    assert chunks == ["Gem", "ini"]
    assert stream_res.content == "Gemini"
    assert stream_res.input_tokens == 9
    assert stream_res.output_tokens == 2


# ---------------------------------------------------------------------------
# 2. Failure & Timeout Paths
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "provider_cls,attr_path",
    [
        (OpenAIProvider, ("chat", "completions", "create")),
        (AnthropicProvider, ("messages", "create")),
        (GeminiProvider, ("models", "generate_content")),
    ],
)
def test_provider_upstream_timeout_propagates(provider_cls, attr_path):
    mock_client = MagicMock()
    target = mock_client
    for part in attr_path[:-1]:
        target = getattr(target, part)
    getattr(target, attr_path[-1]).side_effect = TimeoutError("upstream timeout")

    provider = provider_cls()
    provider._client = mock_client
    with pytest.raises(TimeoutError, match="upstream timeout"):
        provider.complete("test-model", [{"role": "user", "content": "hi"}])


# ---------------------------------------------------------------------------
# 3. Engine Blocked & Redacted Paths
# ---------------------------------------------------------------------------


def test_engine_blocks_secret_before_calling_provider(tmp_path):
    policy = Policy.model_validate(
        {
            "version": "1.0",
            "name": "block-test",
            "agents": {
                "default": {
                    "llm": {"provider": "openai", "default_model": "gpt-4o-mini"},
                    "input_guard": {
                        "scanner_enabled": True,
                        "detect_entities": ["secret"],
                        "scanner_action": "block",
                    },
                }
            },
        }
    )
    mock_provider = MagicMock()
    mock_provider.name = "openai"
    runtime = GuardianRuntimeEngine(
        policy,
        logger=LocalLogger(tmp_path),
        providers={"openai": mock_provider},
    )

    resp = runtime.complete(
        model="gpt-4o-mini",
        messages=[{"role": "user", "content": "My key is ghp_1234567890abcdef1234567890abcdef1234"}],
        raise_on_block=False,
    )
    assert resp.blocked is True
    assert len(resp.violations) >= 1
    mock_provider.complete.assert_not_called()


@pytest.fixture
def redact_runtime(tmp_path):
    policy = Policy.model_validate(
        {
            "version": "1.0",
            "name": "redact-test",
            "agents": {
                "default": {
                    "llm": {"provider": "openai", "default_model": "gpt-4o-mini"},
                    "optimizer": {"enabled": False},
                    "input_guard": {
                        "scanner_enabled": True,
                        "detect_entities": ["email", "credit_card"],
                        "scanner_action": "redact",
                    },
                }
            },
        }
    )
    mock_provider = MagicMock()
    mock_provider.name = "openai"
    mock_provider.complete.return_value = SimpleNamespace(
        content="ok",
        raw_response=None,
        input_tokens=5,
        output_tokens=1,
    )
    runtime = GuardianRuntimeEngine(
        policy,
        storage=LocalStorage(tmp_path),
        logger=LocalLogger(tmp_path),
        providers={"openai": mock_provider},
    )

    return runtime, mock_provider


def test_engine_redacts_pii_before_calling_provider(redact_runtime):
    runtime, mock_provider = redact_runtime
    resp = runtime.complete(
        model="gpt-4o-mini",
        messages=[{"role": "user", "content": "Email me at alice@example.com"}],
    )
    assert resp.blocked is False
    sent_messages = mock_provider.complete.call_args.args[1]
    assert "alice@example.com" not in sent_messages[0]["content"]


@pytest.mark.parametrize("method", ["complete", "stream"])
def test_redaction_preserves_history_and_content_blocks(redact_runtime, method):
    runtime, provider = redact_runtime
    messages = [
        {"role": "system", "content": "Owner: owner@example.com"},
        {"role": "user", "content": "First line\nalice@example.com"},
        {"role": "assistant", "content": "Reply to alice@example.com"},
        {"role": "user", "content": [
            {"type": "text", "text": "Copy bob@example.com", "id": "a"},
            {"type": "image_url", "image_url": {"url": "https://example.org/photo"}},
            {"type": "text", "text": "  "},
            {"type": "text", "text": "Then continue"},
        ]},
    ]
    original = deepcopy(messages)
    if method == "stream":
        provider.stream.return_value = iter(["ok"])
        list(runtime.stream(messages=messages))
    else:
        runtime.complete(messages=messages)

    assert messages == original
    expected = deepcopy(original)
    expected[0]["content"] = "Owner: [EMAIL_REDACTED]"
    expected[1]["content"] = "First line\n[EMAIL_REDACTED]"
    expected[2]["content"] = "Reply to [EMAIL_REDACTED]"
    expected[3]["content"][0]["text"] = "Copy [EMAIL_REDACTED]"
    assert getattr(provider, method).call_args.args[1] == expected


def test_redaction_covers_a_match_across_messages(redact_runtime):
    runtime, provider = redact_runtime
    runtime.complete(messages=[
        {"role": "user", "content": "Card: 4111 1111"},
        {"role": "user", "content": "1111 1111 ends here"},
    ])
    assert provider.complete.call_args.args[1] == [
        {"role": "user", "content": "Card: [CREDIT_CARD_REDACTED]"},
        {"role": "user", "content": "[CREDIT_CARD_REDACTED] ends here"},
    ]


# ---------------------------------------------------------------------------
# 4. Proxy HTTP Contract Tests
# ---------------------------------------------------------------------------


def test_proxy_health_and_blocked_routes(tmp_path):
    policy_file = tmp_path / "policy.yaml"
    policy_file.write_text(
        """
version: "1.0"
name: "proxy-contract"
agents:
  default:
    llm:
      provider: openai
      default_model: gpt-4o-mini
    input_guard:
      scanner_enabled: true
      detect_entities: [secret]
      scanner_action: block
""".strip(),
        encoding="utf-8",
    )
    app = create_proxy_app(policy_path=str(policy_file))
    client = TestClient(app, raise_server_exceptions=False)

    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"

    secret_payload = "ghp_1234567890abcdef1234567890abcdef1234"

    r_openai = client.post(
        "/v1/chat/completions",
        json={"model": "gpt-4o-mini", "messages": [{"role": "user", "content": secret_payload}]},
    )
    assert r_openai.status_code in (200, 400, 403)
    assert r_openai.json()

    r_anthropic = client.post(
        "/v1/messages",
        json={"model": "claude-3-5-sonnet-latest", "messages": [{"role": "user", "content": secret_payload}]},
    )
    assert r_anthropic.status_code in (200, 400, 403)
    assert r_anthropic.json()

    r_gemini = client.post(
        "/v1beta/models/gemini-2.5-flash:generateContent",
        json={"contents": [{"role": "user", "parts": [{"text": secret_payload}]}]},
    )
    assert r_gemini.status_code in (200, 400, 403)
    assert r_gemini.json()

    r_malformed = client.post("/v1/chat/completions", content="{not-json")
    assert r_malformed.status_code in (400, 422, 500)
