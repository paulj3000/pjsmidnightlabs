"""v0.6 AI Engine provider adapters. No network: Bedrock uses botocore's Stubber, the HTTP adapters a recorded
transport (``ai_engine.http.set_transport``). These tests check the request/response *contract* as documented; they
do not prove the real services behave this way (see docs/ai/providers.md, "verified vs mocked")."""

from __future__ import annotations

import json
import urllib.request

import boto3
import pytest
from botocore.stub import Stubber

from ai_engine import catalog, http
from ai_engine.errors import ProviderError
from ai_engine.providers import all_providers, bedrock, get_provider
from ai_engine.providers.base import ProviderCredential
from ai_engine.types import GenerateRequest, Message

SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {"summary": {"type": "string"}},
    "required": ["summary"],
}
KEY = "sk-test-" + "k" * 32


def request(provider: str, schema=SCHEMA, cls: str = "balanced") -> GenerateRequest:
    return GenerateRequest(
        model=catalog.default_model(provider, cls) or "custom-model",
        system="SYSTEM",
        messages=[Message("user", "hello")],
        max_output_tokens=256,
        output_schema=schema,
        metadata={"run_id": "airun_x", "feature": "engine.smoke_test"},
    )


class Recorder:
    """A fake transport: records requests, answers from a queue of (status, body, headers)."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests: list[http.HttpRequest] = []

    def __call__(self, req: http.HttpRequest) -> http.HttpResponse:
        self.requests.append(req)
        status, body, headers = self.responses.pop(0)
        raw = body if isinstance(body, bytes) else json.dumps(body).encode()
        return http.HttpResponse(status, raw, headers or {})

    @property
    def last_json(self):
        return json.loads(self.requests[-1].body)


@pytest.fixture
def transport(monkeypatch):
    def no_network(*a, **k):
        raise AssertionError("real network attempted")

    monkeypatch.setattr(urllib.request, "urlopen", no_network)
    holder = {}

    def install(*responses):
        rec = Recorder(*responses)
        holder["rec"] = rec
        http.set_transport(rec)
        return rec

    yield install
    http.set_transport(None)


def test_registry_flags_are_honest():
    providers = all_providers()
    assert set(providers) == set(catalog.PROVIDERS)
    assert providers["bedrock"].verified and providers["openai"].verified
    for name in ("anthropic", "gemini", "azure_openai", "openai_compatible"):
        assert providers[name].verified is False, name
        assert "not verified" in providers[name].notes.lower(), name
        assert catalog.provider_info(name)["support"] == "adapter_unverified"
    sim = providers["simulated"]
    assert sim.simulated is True and sim.capabilities().public()["simulated"] is True
    with pytest.raises(ValueError):
        get_provider("made-up")


def test_catalog_models_and_prices_carry_source_and_date():
    data = catalog.load()
    for entry in data["models"] + data["prices"]:
        assert entry["source_url"] and entry["read_date"], entry
    for entry in data["models"]:
        if entry["provider"] == "bedrock":
            assert entry["model_id"].startswith("us."), "only US geographic profiles by default"
    for provider in catalog.PROVIDERS:
        for cls in catalog.ROUTE_CLASSES:
            model = catalog.default_model(provider, cls)
            if model:
                assert catalog.model(provider, model), (provider, cls)


# ---------------------------------------------------------------- OpenAI (Responses API)


def openai_ok(text='{"summary": "ok"}', **extra):
    return {
        "id": "resp_1",
        "model": "m",
        "status": "completed",
        "output": [{"type": "message", "content": [{"type": "output_text", "text": text}]}],
        "usage": {
            "input_tokens": 120,
            "output_tokens": 30,
            "input_tokens_details": {"cached_tokens": 20},
            "output_tokens_details": {"reasoning_tokens": 5},
        },
        **extra,
    }


def test_openai_request_shape_and_usage(transport):
    rec = transport((200, openai_ok(), {}))
    resp = get_provider("openai").generate(request("openai"), ProviderCredential(KEY, {"project": "proj_1"}))
    sent = rec.last_json
    req = rec.requests[-1]
    assert req.url == "https://api.openai.com/v1/responses" and req.method == "POST"
    assert req.headers["Authorization"] == f"Bearer {KEY}" and req.headers["OpenAI-Project"] == "proj_1"
    assert sent["store"] is False and sent["instructions"] == "SYSTEM"
    assert sent["text"]["format"] == {"type": "json_schema", "name": "result", "schema": SCHEMA, "strict": True}
    assert "tools" not in sent and "tool_choice" not in sent
    assert resp.text == '{"summary": "ok"}' and resp.stop_reason == "complete" and resp.structured
    assert (resp.usage.input_tokens, resp.usage.cache_read_tokens, resp.usage.output_tokens) == (100, 20, 30)
    assert resp.usage.reasoning_tokens == 5 and resp.simulated is False


@pytest.mark.parametrize(
    "data,stop",
    [
        (openai_ok(status="incomplete", incomplete_details={"reason": "max_output_tokens"}), "length"),
        (openai_ok(status="incomplete", incomplete_details={"reason": "content_filter"}), "content_filter"),
        (
            {"status": "completed", "output": [{"type": "message", "content": [{"type": "refusal", "refusal": "no"}]}]},
            "refusal",
        ),
        ({"status": "completed", "output": [{"type": "function_call", "name": "x"}]}, "tool_call"),
    ],
)
def test_openai_stop_reasons(transport, data, stop):
    transport((200, data, {}))
    resp = get_provider("openai").generate(request("openai"), ProviderCredential(KEY))
    assert resp.stop_reason == stop


def test_openai_missing_usage_is_flagged(transport):
    data = openai_ok()
    del data["usage"]
    transport((200, data, {}))
    resp = get_provider("openai").generate(request("openai"), ProviderCredential(KEY))
    assert resp.usage.reported is False


@pytest.mark.parametrize(
    "status,body,headers,kind,retryable",
    [
        (401, {"error": {"code": "invalid_api_key"}}, {}, "auth", False),
        (429, {"error": {"code": "insufficient_quota"}}, {}, "quota", False),
        (429, {"error": {"code": "rate_limit_exceeded"}}, {"retry-after": "3"}, "rate_limited", True),
        (400, {"error": {"code": "invalid_request_error"}}, {}, "invalid_request", False),
        (404, {}, {}, "not_found", False),
        (500, {}, {}, "unavailable", True),
        (503, {}, {"x-should-retry": "false"}, "error", False),
    ],
)
def test_openai_error_mapping_never_echoes_provider_text(transport, status, body, headers, kind, retryable):
    body = {**body, "message": "your prompt was: TOP SECRET"}
    transport((status, body, headers))
    with pytest.raises(ProviderError) as exc:
        get_provider("openai").generate(request("openai"), ProviderCredential(KEY))
    assert exc.value.kind == kind and exc.value.retryable is retryable
    assert "TOP SECRET" not in exc.value.message and KEY not in exc.value.message


def test_network_failures_map_to_retryable_errors(transport):
    def boom(req):
        raise OSError("connection reset")

    http.set_transport(boom)
    with pytest.raises(ProviderError) as exc:
        get_provider("openai").generate(request("openai"), ProviderCredential(KEY))
    assert exc.value.kind == "unavailable" and exc.value.retryable

    def slow(req):
        raise TimeoutError()

    http.set_transport(slow)
    with pytest.raises(ProviderError) as exc:
        get_provider("openai").generate(request("openai"), ProviderCredential(KEY))
    assert exc.value.kind == "timeout"


def test_missing_key_is_auth_error(transport):
    transport()
    for name in ("openai", "anthropic", "gemini", "azure_openai"):
        with pytest.raises(ProviderError) as exc:
            get_provider(name).generate(
                request(name), ProviderCredential(None, {"endpoint": "https://res.openai.azure.com"})
            )
        assert exc.value.kind == "auth", name


def test_credential_repr_is_masked():
    cred = ProviderCredential(KEY, {"organization": "org"})
    assert KEY not in repr(cred) and KEY not in str(cred)


# ---------------------------------------------------------------- adapters (not verified against the real services)


def test_azure_openai_uses_v1_base_and_api_key_header(transport):
    rec = transport((200, openai_ok(), {}))
    cred = ProviderCredential(KEY, {"endpoint": "https://my-res.openai.azure.com"})
    get_provider("azure_openai").generate(request("azure_openai"), cred)
    req = rec.requests[-1]
    assert req.url == "https://my-res.openai.azure.com/openai/v1/responses"
    assert req.headers["api-key"] == KEY and "Authorization" not in req.headers
    assert rec.last_json["store"] is False


@pytest.mark.parametrize(
    "endpoint", ["http://my-res.openai.azure.com", "https://evil.example.com", "https://169.254.169.254", ""]
)
def test_azure_endpoint_is_validated(transport, endpoint):
    transport()
    with pytest.raises(ProviderError) as exc:
        get_provider("azure_openai").generate(request("azure_openai"), ProviderCredential(KEY, {"endpoint": endpoint}))
    assert exc.value.kind == "invalid_request"


def test_anthropic_request_and_usage(transport):
    rec = transport(
        (
            200,
            {
                "id": "msg_1",
                "content": [{"type": "text", "text": '{"summary": "ok"}'}],
                "stop_reason": "end_turn",
                "usage": {"input_tokens": 50, "output_tokens": 10, "cache_read_input_tokens": 7},
            },
            {},
        )
    )
    resp = get_provider("anthropic").generate(request("anthropic"), ProviderCredential(KEY))
    req, sent = rec.requests[-1], rec.last_json
    assert req.url == "https://api.anthropic.com/v1/messages"
    assert req.headers["x-api-key"] == KEY and req.headers["anthropic-version"]
    assert sent["output_config"]["format"]["type"] == "json_schema"
    assert not {"temperature", "top_p", "top_k", "tools"} & set(sent)
    assert resp.stop_reason == "complete" and resp.usage.cache_read_tokens == 7


def test_anthropic_spend_cap_429_without_retry_after_is_not_retried(transport):
    transport((429, {"error": {"type": "rate_limit_error"}}, {}))
    with pytest.raises(ProviderError) as exc:
        get_provider("anthropic").generate(request("anthropic"), ProviderCredential(KEY))
    assert exc.value.kind == "rate_limited" and exc.value.retryable is False


def test_gemini_request_and_thought_tokens_billed_as_output(transport):
    rec = transport(
        (
            200,
            {
                "candidates": [
                    {
                        "content": {"parts": [{"text": "thinking", "thought": True}, {"text": '{"summary": "ok"}'}]},
                        "finishReason": "STOP",
                    }
                ],
                "usageMetadata": {"promptTokenCount": 40, "candidatesTokenCount": 10, "thoughtsTokenCount": 15},
            },
            {},
        )
    )
    req = request("gemini")
    resp = get_provider("gemini").generate(req, ProviderCredential(KEY))
    sent = rec.last_json
    assert rec.requests[-1].url.endswith(f"/models/{req.model}:generateContent")
    assert rec.requests[-1].headers["x-goog-api-key"] == KEY and KEY not in rec.requests[-1].url
    assert sent["generationConfig"]["responseJsonSchema"] == SCHEMA
    assert resp.text == '{"summary": "ok"}' and resp.usage.output_tokens == 25


def test_gemini_rejects_path_injection_in_model(transport):
    transport()
    req = request("gemini")
    req.model = "../../v1/files?x="
    with pytest.raises(ProviderError):
        get_provider("gemini").generate(req, ProviderCredential(KEY))


def test_openai_compatible_bearer_and_local_rules(transport, monkeypatch):
    rec = transport(
        (
            200,
            {
                "choices": [{"message": {"content": '{"summary": "ok"}'}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 3},
            },
            {},
        )
    )
    cred = ProviderCredential(KEY, {"base_url": "https://openrouter.ai/api/v1"})
    req = request("openai_compatible")
    req.model = "vendor/model"
    resp = get_provider("openai_compatible").generate(req, cred)
    assert rec.requests[-1].url == "https://openrouter.ai/api/v1/chat/completions"
    assert rec.last_json["response_format"]["type"] == "json_schema" and rec.last_json["stream"] is False
    assert resp.usage.input_tokens == 10
    for base in ("http://localhost:11434/v1", "https://10.0.0.5/v1", "https://user:pw@host.example.com/v1"):
        with pytest.raises(ProviderError):
            get_provider("openai_compatible").generate(req, ProviderCredential(KEY, {"base_url": base}))
    # A local (Ollama) endpoint is only possible in a local environment with the local option set.
    monkeypatch.setenv("PML_ENVIRONMENT", "prod")
    with pytest.raises(ProviderError):
        get_provider("openai_compatible").generate(
            req,
            ProviderCredential(None, {"base_url": "http://localhost:11434/v1", "local": True, "auth_style": "none"}),
        )


# ---------------------------------------------------------------- SSRF guard


@pytest.mark.parametrize(
    "url",
    [
        "http://api.example.com/v1",
        "https://localhost/v1",
        "https://127.0.0.1/v1",
        "https://169.254.169.254/latest/meta-data",
        "https://[::1]/v1",
        "https://[::ffff:127.0.0.1]/v1",
        "https://10.1.2.3/v1",
        "https://192.168.0.1/v1",
        "https://metadata.google.internal/v1",
        "https://service.internal/v1",
        "https://printer.local/v1",
        "https://user:pass@api.example.com/v1",
        "https://api.example.com/v1#frag",
        "ftp://api.example.com",
        "https://singlelabel/v1",
        "",
    ],
)
def test_check_url_refuses_unsafe_endpoints(url):
    with pytest.raises(http.UnsafeEndpoint):
        http.check_url(url)


def test_check_url_accepts_public_https():
    assert http.check_url("https://api.openai.com/v1").startswith("https://api.openai.com")


def test_dns_resolving_to_private_address_is_refused(monkeypatch):
    import socket

    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [(socket.AF_INET, 1, 6, "", ("10.0.0.7", 443))])

    def no_network(*a, **k):
        raise AssertionError("connection attempted after a private DNS answer")

    monkeypatch.setattr(urllib.request.OpenerDirector, "open", no_network)
    with pytest.raises(http.UnsafeEndpoint):
        http.send(http.HttpRequest("GET", "https://rebind.example.com/v1/models", {}))


# ---------------------------------------------------------------- Bedrock (Converse, botocore Stubber)


@pytest.fixture
def bedrock_stub():
    client = boto3.client("bedrock-runtime", region_name="us-west-1")
    stub = Stubber(client)
    previous = bedrock.set_client(client)
    stub.activate()
    yield stub
    stub.deactivate()
    bedrock.set_client(previous)


def converse_ok(text='{"summary": "ok"}', stop="end_turn"):
    return {
        "output": {"message": {"role": "assistant", "content": [{"text": text}]}},
        "stopReason": stop,
        "usage": {"inputTokens": 80, "outputTokens": 12, "totalTokens": 92, "cacheReadInputTokens": 4},
        "metrics": {"latencyMs": 321},
    }


def test_bedrock_converse_with_structured_output(bedrock_stub):
    req = request("bedrock")
    expected = {
        "modelId": req.model,
        "system": [{"text": "SYSTEM"}],
        "messages": [{"role": "user", "content": [{"text": "hello"}]}],
        "inferenceConfig": {"maxTokens": 256},
        "requestMetadata": {"run_id": "airun_x", "feature": "engine.smoke_test"},
        "outputConfig": {
            "textFormat": {
                "type": "json_schema",
                "structure": {"jsonSchema": {"schema": json.dumps(SCHEMA), "name": "result"}},
            }
        },
    }
    bedrock_stub.add_response("converse", converse_ok(), expected)
    resp = get_provider("bedrock").generate(req, ProviderCredential())
    bedrock_stub.assert_no_pending_responses()
    assert req.model.startswith("us.")
    assert resp.text == '{"summary": "ok"}' and resp.stop_reason == "complete" and resp.latency_ms == 321
    assert resp.usage.input_tokens == 80 and resp.usage.cache_read_tokens == 4 and resp.structured


@pytest.mark.parametrize(
    "code,kind,retryable",
    [
        ("AccessDeniedException", "auth", False),
        ("ThrottlingException", "rate_limited", True),
        ("ServiceQuotaExceededException", "quota", False),
        ("ValidationException", "invalid_request", False),
        ("ResourceNotFoundException", "not_found", False),
        ("ServiceUnavailableException", "unavailable", True),
        ("ModelTimeoutException", "timeout", False),
    ],
)
def test_bedrock_error_mapping(bedrock_stub, code, kind, retryable):
    bedrock_stub.add_client_error("converse", service_error_code=code, service_message="prompt text here")
    with pytest.raises(ProviderError) as exc:
        get_provider("bedrock").generate(request("bedrock"), ProviderCredential())
    assert exc.value.kind == kind and exc.value.retryable is retryable
    assert "prompt text here" not in exc.value.message


def test_bedrock_global_profiles_need_explicit_opt_in(bedrock_stub):
    req = request("bedrock")
    req.model = "global." + req.model.split(".", 1)[1]
    with pytest.raises(ProviderError) as exc:
        get_provider("bedrock").generate(req, ProviderCredential())
    assert exc.value.kind == "invalid_request"
    bedrock_stub.add_response("converse", converse_ok())
    get_provider("bedrock").generate(req, ProviderCredential(None, {"allow_global_profiles": True}))


def test_bedrock_tool_use_and_length_are_reported(bedrock_stub):
    bedrock_stub.add_response(
        "converse",
        {
            "output": {
                "message": {"role": "assistant", "content": [{"toolUse": {"toolUseId": "t", "name": "x", "input": {}}}]}
            },
            "stopReason": "tool_use",
            "usage": {"inputTokens": 1, "outputTokens": 1, "totalTokens": 2},
            "metrics": {"latencyMs": 1},
        },
    )
    assert get_provider("bedrock").generate(request("bedrock"), ProviderCredential()).stop_reason == "tool_call"
    bedrock_stub.add_response("converse", converse_ok(stop="max_tokens"))
    assert get_provider("bedrock").generate(request("bedrock"), ProviderCredential()).stop_reason == "length"


# ---------------------------------------------------------------- simulated


def test_simulated_is_always_labelled():
    req = request("simulated")
    req.simulation = {"output": {"summary": "fixture"}}
    resp = get_provider("simulated").generate(req, ProviderCredential())
    assert resp.simulated is True and resp.provider == "simulated" and json.loads(resp.text) == {"summary": "fixture"}
    with simulated_mode("rate_limited"):
        with pytest.raises(ProviderError) as exc:
            get_provider("simulated").generate(req, ProviderCredential())
        assert exc.value.kind == "rate_limited"


def simulated_mode(mode):
    from ai_engine.testing import simulate

    return simulate(mode)
