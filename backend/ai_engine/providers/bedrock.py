"""Amazon Bedrock adapter: Converse API through boto3 ``bedrock-runtime`` (fully supported provider).

* Auth: the AI worker's IAM role (no stored key). Used only when the platform flag ``PML_AI_BEDROCK_ENABLED=true``
  (which also grants the scoped invoke permission) **and** the account allows Bedrock.
* Region: ``PML_AI_BEDROCK_REGION`` (default: the Lambda's region). Model ids are US cross-region inference profiles
  (``us.…``) from the catalog/owner config; ``global.…`` profiles are refused unless the owner opted in
  (``allow_global_profiles``), because they may process data outside the US.
* Structured output: ``outputConfig.textFormat`` (``json_schema``, schema as a JSON string). If the bundled botocore
  predates that field (``ParamValidationError``), the call is retried once without it and the output is validated
  server-side only (``structured=False`` on the response).
* Read timeout 120 s: the first structured-output call for a new schema can take ~90 s while Bedrock compiles it.
"""

from __future__ import annotations

import json
import os
import re
import time
from functools import lru_cache
from typing import Any

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError, ParamValidationError, ReadTimeoutError

from ai_engine.errors import ProviderError
from ai_engine.providers.base import Provider, ProviderCredential, as_int, response
from ai_engine.types import GenerateRequest, GenerateResponse, Usage

STOP = {
    "end_turn": "complete",
    "stop_sequence": "complete",
    "max_tokens": "length",
    "tool_use": "tool_call",
    "guardrail_intervened": "content_filter",
    "content_filtered": "content_filter",
    "malformed_model_output": "error",
    "malformed_tool_use": "error",
    "model_context_window_exceeded": "context_overflow",
}
RETRYABLE = {"ThrottlingException", "ServiceUnavailableException", "InternalServerException", "ModelNotReadyException"}
METADATA_RE = re.compile(r"^[A-Za-z0-9_.:\-]{1,256}$")
_client_override: Any = None


def region() -> str:
    return (
        os.environ.get("PML_AI_BEDROCK_REGION") or os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION")
    ) or "us-west-1"


@lru_cache(maxsize=4)
def _client(region_name: str, read_timeout: int):
    return boto3.client(
        "bedrock-runtime",
        region_name=region_name,
        config=Config(
            read_timeout=read_timeout, connect_timeout=5, retries={"max_attempts": 1, "mode": "standard"}
        ),  # the engine owns retries (bounded, budget-aware)
    )


def set_client(client: Any) -> Any:
    """Inject a (stubbed) client for tests. Returns the previous override."""
    global _client_override
    previous = _client_override
    _client_override = client
    return previous


def client(read_timeout: int = 120):
    return _client_override or _client(region(), read_timeout)


def check_model_id(model_id: str, *, allow_global: bool = False) -> None:
    if model_id.startswith("global.") and not allow_global:
        raise ProviderError(
            "global.* inference profiles may process data in any commercial region; the owner has not allowed them.",
            provider="bedrock",
            kind="invalid_request",
        )


class BedrockProvider(Provider):
    name = "bedrock"
    verified = True
    notes = "Converse API via the worker's IAM role; US cross-region inference profiles."

    def converse_params(self, request: GenerateRequest, *, structured: bool) -> dict[str, Any]:
        params: dict[str, Any] = {
            "modelId": request.model,
            "system": [{"text": request.system}],
            "messages": [{"role": m.role, "content": [{"text": m.text}]} for m in request.messages],
            "inferenceConfig": {"maxTokens": int(request.max_output_tokens)},
        }
        metadata = {k: v for k, v in request.metadata.items() if METADATA_RE.match(k) and METADATA_RE.match(v)}
        if metadata:
            params["requestMetadata"] = dict(list(metadata.items())[:16])
        if structured and request.output_schema is not None:
            params["outputConfig"] = {
                "textFormat": {
                    "type": "json_schema",
                    "structure": {
                        "jsonSchema": {"schema": json.dumps(request.output_schema), "name": request.schema_name}
                    },
                }
            }
        return params

    def generate(self, request: GenerateRequest, credential: ProviderCredential) -> GenerateResponse:
        check_model_id(request.model, allow_global=bool(credential.options.get("allow_global_profiles")))
        structured = request.output_schema is not None
        bedrock = client(int(max(10, request.timeout_seconds)))
        started = time.monotonic()
        try:
            try:
                resp = bedrock.converse(**self.converse_params(request, structured=structured))
            except ParamValidationError:
                if not structured:
                    raise
                structured = False  # old botocore without outputConfig: validate server-side only
                resp = bedrock.converse(**self.converse_params(request, structured=False))
        except ClientError as exc:
            raise self._error(exc) from exc
        except ReadTimeoutError as exc:
            raise ProviderError(
                "Bedrock did not answer in time.", provider=self.name, kind="timeout", retryable=False, billed=True
            ) from exc
        except (BotoCoreError, ParamValidationError) as exc:
            raise ProviderError(
                f"Bedrock call failed ({type(exc).__name__}).", provider=self.name, kind="unavailable", retryable=True
            ) from exc
        latency = int((resp.get("metrics") or {}).get("latencyMs") or (time.monotonic() - started) * 1000)
        texts, tool_call = [], False
        for block in ((resp.get("output") or {}).get("message") or {}).get("content") or []:
            if "text" in block:
                texts.append(str(block["text"]))
            if "toolUse" in block:
                tool_call = True
        raw = resp.get("usage")
        usage = (
            Usage(
                input_tokens=as_int(raw.get("inputTokens")),
                output_tokens=as_int(raw.get("outputTokens")),
                cache_read_tokens=as_int(raw.get("cacheReadInputTokens")),
                cache_write_tokens=as_int(raw.get("cacheWriteInputTokens")),
            )
            if isinstance(raw, dict)
            else Usage(reported=False)
        )
        return response(
            self.name,
            text="".join(texts),
            usage=usage,
            stop_reason="tool_call" if tool_call else STOP.get(str(resp.get("stopReason")), "error"),
            model=request.model,
            latency_ms=latency,
            structured=structured,
            tool_call=tool_call,
            raw_id=(resp.get("ResponseMetadata") or {}).get("RequestId"),
        )

    def _error(self, exc: ClientError) -> ProviderError:
        code = exc.response.get("Error", {}).get("Code", "")
        status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
        if code == "AccessDeniedException":
            message = (
                "Bedrock denied access. Check that model access is enabled for this account and region "
                "(the first use of a third-party model may take up to 15 minutes to propagate)."
            )
            return ProviderError(message, provider=self.name, kind="auth", http_status=status)
        if code == "ThrottlingException":
            return ProviderError(
                "Bedrock throttled the request.",
                provider=self.name,
                kind="rate_limited",
                retryable=True,
                http_status=status,
            )
        if code == "ServiceQuotaExceededException":
            return ProviderError(
                "A Bedrock service quota was exceeded.", provider=self.name, kind="quota", http_status=status
            )
        if code == "ResourceNotFoundException":
            return ProviderError(
                "The Bedrock model or inference profile was not found in this region.",
                provider=self.name,
                kind="not_found",
                http_status=status,
            )
        if code == "ValidationException":
            return ProviderError(
                "Bedrock refused the request as invalid.",
                provider=self.name,
                kind="invalid_request",
                http_status=status,
            )
        if code == "ModelTimeoutException":
            return ProviderError(
                "The Bedrock model timed out.", provider=self.name, kind="timeout", http_status=status, billed=True
            )
        return ProviderError(
            f"Bedrock failed ({code or 'error'}).",
            provider=self.name,
            kind="unavailable" if code in RETRYABLE else "error",
            retryable=code in RETRYABLE,
            http_status=status,
        )

    def health_check(self, credential: ProviderCredential) -> dict[str, Any]:
        # bedrock-runtime has no free "list" call; the worker role deliberately has no control-plane permissions.
        # A configuration check only: the platform flag and region are reported; a real call happens on first use.
        return {
            "ok": True,
            "detail": f"IAM role auth; region {region()}. Model access is verified on the first run.",
            "latency_ms": 0,
        }
