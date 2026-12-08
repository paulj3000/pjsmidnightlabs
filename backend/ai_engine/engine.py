"""Run execution (the AI worker calls ``execute_run``; tests may call it directly or use ``run_feature_sync``).

Per run: start (conditional, leased) -> re-check AI enabled -> context (tenant-scoped, bounded, redacted) -> prompt
(trusted/untrusted separation) -> route -> for each candidate: reserve budget -> call provider (bounded retries of
transient errors with the same reservation) -> settle with actual usage -> validate (schema + evidence refs) -> one
repair call if invalid -> on_result hook -> finalize (run record, body record, in-flight slot) -> audit.

Hard limits per run: at most ``MAX_PROVIDER_CALLS`` provider calls (fallbacks + one repair), at most
``MAX_TRANSIENT_RETRIES`` retries per call, a wall-clock deadline below the worker timeout. Every reservation is
settled or released before the run ends, including on unexpected errors.
"""

from __future__ import annotations

import json
import logging
import random
import re
import time
from typing import Any

from ai_engine import budgets, catalog, context, credentials, features, pricing, prompts, routing, runs
from ai_engine.errors import AiEngineError, ProviderError, output_invalid
from ai_engine.providers import get_provider
from ai_engine.schema import provider_schema, validate
from ai_engine.settings import get_settings, plain
from ai_engine.types import GenerateRequest, GenerateResponse, Usage
from shared.errors import ApiError
from shared.logs import get_logger, log
from shared.timeutil import iso, now

logger = get_logger("ai_engine.engine")
MAX_PROVIDER_CALLS = 4
MAX_TRANSIENT_RETRIES = 2
MAX_BACKOFF_SECONDS = 8.0
DEFAULT_DEADLINE_SECONDS = 540.0
MIN_CALL_SECONDS = 20.0
MAX_STORED_TEXT = 60_000
# The run body (prompt and responses kept for owner review) is one DynamoDB item: at most 400 KB of UTF-8, not
# characters. Each part is bounded by bytes as well, with an explicit marker where it was cut.
MAX_BODY_SYSTEM_BYTES = 40_000
MAX_BODY_MESSAGES_BYTES = 160_000
MAX_BODY_RESPONSES_BYTES = 80_000
TRUNCATION_MARKER = "\n[truncated: the stored copy of this text is limited to {limit} bytes]"
CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_sleep = time.sleep


class _Deadline:
    def __init__(self, seconds: float) -> None:
        self.until = time.monotonic() + seconds

    def remaining(self) -> float:
        return self.until - time.monotonic()


def clip_bytes(text: str, max_chars: int, max_bytes: int) -> str:
    """``text`` cut to ``max_chars`` characters and ``max_bytes`` UTF-8 bytes (marker included) for storage; a cut is
    always marked, never silent."""
    marker = TRUNCATION_MARKER.format(limit=max_bytes)
    if len(text) <= max_chars and len(text.encode("utf-8")) <= max_bytes:
        return text
    room = max(0, max_bytes - len(marker.encode("utf-8")))
    return text[:max_chars].encode("utf-8")[:room].decode("utf-8", "ignore") + marker


def stored_body(built: Any, responses: list[str]) -> dict[str, Any]:
    """System prompt, messages and up to four responses, bounded so that the body item always fits in DynamoDB."""
    messages = list(built.messages)
    per_message = MAX_BODY_MESSAGES_BYTES // max(1, len(messages))
    kept = responses[:4]
    per_response = MAX_BODY_RESPONSES_BYTES // max(1, len(kept))
    return {
        "system": clip_bytes(built.system, MAX_STORED_TEXT, MAX_BODY_SYSTEM_BYTES),
        "messages": [{"role": m.role, "text": clip_bytes(m.text, MAX_STORED_TEXT * 2, per_message)} for m in messages],
        "responses": [clip_bytes(r, MAX_STORED_TEXT, per_response) for r in kept],
    }


def sanitize(value: Any) -> Any:
    """Output strings are data: control characters removed, nothing interpreted (no HTML/Markdown rendering here or
    in the UI)."""
    if isinstance(value, str):
        return CONTROL_RE.sub("", value)
    if isinstance(value, dict):
        return {k: sanitize(v) for k, v in value.items()}
    if isinstance(value, list):
        return [sanitize(v) for v in value]
    return value


def check_evidence(output: Any, field: str, refs: set[str]) -> list[dict[str, str]]:
    """Every value under ``field`` (anywhere in the output) must be a ref of this run's context."""
    errors: list[dict[str, str]] = []

    def walk(value: Any, path: str) -> None:
        if isinstance(value, dict):
            for key, val in value.items():
                if key == field and isinstance(val, list):
                    for idx, ref in enumerate(val):
                        if not isinstance(ref, str) or ref not in refs:
                            errors.append({"path": f"{path}.{key}[{idx}]", "message": "unknown evidence ref"})
                else:
                    walk(val, f"{path}.{key}")
        elif isinstance(value, list):
            for idx, val in enumerate(value):
                walk(val, f"{path}[{idx}]")

    walk(output, "$")
    return errors[:20]


def parse_output(response: GenerateResponse, spec: features.FeatureSpec, refs: set[str]) -> tuple[Any, list]:
    if response.tool_call_attempted:
        return None, [{"path": "$", "message": "the model attempted a tool call; tools are disabled"}]
    if response.stop_reason in ("refusal", "content_filter"):
        return None, [{"path": "$", "message": f"the provider stopped the response ({response.stop_reason})"}]
    if response.stop_reason == "length":
        return None, [{"path": "$", "message": "the response was cut off at the output token limit"}]
    text = (response.text or "").strip()
    if text.startswith("```"):
        text = text.strip("`")
        text = text[text.find("{") :] if "{" in text else text
    try:
        data = json.loads(text)
    except ValueError:
        return None, [{"path": "$", "message": "the response is not valid JSON"}]
    errors = validate(data, spec.output_schema)
    if errors:
        return None, errors
    errors = check_evidence(data, spec.evidence_field, refs)
    if errors:
        return None, errors
    return sanitize(data), []


def _usage_sum(total: Usage, add: Usage) -> None:
    total.input_tokens += add.input_tokens
    total.output_tokens += add.output_tokens
    total.cache_read_tokens += add.cache_read_tokens
    total.cache_write_tokens += add.cache_write_tokens
    total.reasoning_tokens += add.reasoning_tokens
    total.reported = total.reported and add.reported


class _Run:
    """Mutable state of one execution (kept out of logs)."""

    def __init__(self, item: dict[str, Any], spec: features.FeatureSpec) -> None:
        self.item = item
        self.spec = spec
        self.account_id: str = item["account_id"]
        self.run_id: str = item["run_id"]
        self.attempt = 0
        self.attempts: list[dict[str, Any]] = []
        self.usage = Usage()
        self.cost = budgets.ZERO
        self.cost_kinds: set[str] = set()
        self.prices: list[dict[str, Any]] = []
        self.responses: list[str] = []
        self.open: dict[str, Any] | None = None  # reservation of the call in flight
        self.call_started = False


def _call(state: _Run, candidate: routing.Candidate, request: GenerateRequest, deadline: _Deadline) -> GenerateResponse:
    """One reserved provider call with bounded transient retries. Settles or releases its reservation."""
    if state.attempt >= MAX_PROVIDER_CALLS:
        raise AiEngineError(409, "ai_call_limit", "The run reached its maximum number of provider calls.")
    state.attempt += 1
    est_input = get_provider(candidate.provider).estimate_tokens(
        request.system + "".join(m.text for m in request.messages)
    )
    price = None if candidate.simulated else candidate.price
    amount = pricing.reservation_amount(price, est_input, request.max_output_tokens)
    res = budgets.reserve(
        state.account_id,
        run_id=state.run_id,
        attempt=state.attempt,
        feature=state.spec.name,
        provider=candidate.provider,
        model=candidate.model,
        project_id=state.item.get("project_id"),
        amount=amount,
        simulated=candidate.simulated,
        estimated_input_tokens=est_input,
        max_output_tokens=request.max_output_tokens,
    )
    state.open = res
    provider = get_provider(candidate.provider)
    credential = credentials.load(state.account_id, candidate.provider)
    retries = 0
    while True:
        remaining = deadline.remaining()
        if remaining < MIN_CALL_SECONDS:
            budgets.release(state.account_id, res, "deadline")
            state.open = None
            raise AiEngineError(504, "ai_timeout", "The run ran out of time before the provider call.")
        request.timeout_seconds = min(120.0, remaining - 10.0)
        state.call_started = True
        try:
            response = provider.generate(request, credential)
        except ProviderError as err:
            state.call_started = False
            if err.retryable and retries < MAX_TRANSIENT_RETRIES and not err.billed:
                retries += 1
                delay = err.retry_after if err.retry_after is not None else 2**retries
                _sleep(min(MAX_BACKOFF_SECONDS, delay) + random.uniform(0, 0.5))  # noqa: S311 - jitter only
                continue
            if err.billed:
                budgets.settle(state.account_id, res, price=price, usage=None, outcome_detail=err.kind)
                state.cost_kinds.add("estimated")
                state.cost += budgets.money(res.get("amount_usd")) or budgets.ZERO
            else:
                budgets.release(state.account_id, res, err.kind)
            state.open = None
            state.attempts.append(
                {
                    "provider": candidate.provider,
                    "model": candidate.model,
                    "outcome": f"error:{err.kind}",
                    "retries": retries,
                }
            )
            raise
        state.call_started = False
        settled = budgets.settle(
            state.account_id, res, price=price, usage=response.usage, latency_ms=response.latency_ms
        ) or {"cost_usd": budgets.ZERO, "cost_kind": "simulated" if candidate.simulated else "estimated"}
        state.open = None
        state.cost += settled["cost_usd"]
        state.cost_kinds.add(settled["cost_kind"])
        if price:
            state.prices.append(pricing.price_source(price))
        _usage_sum(state.usage, response.usage)
        state.responses.append(response.text[:MAX_STORED_TEXT])
        state.attempts.append(
            {
                "provider": candidate.provider,
                "model": candidate.model,
                "outcome": "ok",
                "retries": retries,
                "latency_ms": response.latency_ms,
                "stop_reason": response.stop_reason,
                "native_structured": response.structured,
            }
        )
        return response


def _provider_test(state: _Run) -> dict[str, Any]:
    provider_name = str((state.item.get("input") or {}).get("provider") or "")
    if provider_name not in catalog.PROVIDERS:
        raise AiEngineError(422, "ai_input_invalid", "Unknown provider.")
    settings = get_settings(state.account_id)
    if provider_name not in (settings.get("allowed_providers") or []):
        raise AiEngineError(409, "ai_provider_not_allowed", "Allow the provider in AI settings before testing it.")
    if not credentials.configured(state.account_id, provider_name):
        raise AiEngineError(409, "ai_credentials_missing", "The provider is not configured.")
    provider = get_provider(provider_name)
    try:
        result = provider.health_check(credentials.load(state.account_id, provider_name))
    except ProviderError as err:
        result = {"ok": False, "detail": str(err)[:300]}
    state.attempts.append({"provider": provider_name, "model": None, "outcome": "health_check"})
    state.item["provider"] = provider_name
    return {"ok": bool(result.get("ok")), "detail": str(result.get("detail") or "")[:300]}


def execute_run(account_id: str, run_id: str, *, deadline_seconds: float = DEFAULT_DEADLINE_SECONDS) -> dict[str, Any]:
    """Execute a queued run once. Idempotent: terminal runs and runs owned by another live worker are returned as
    they are; a run whose worker died (lease expired) is closed as interrupted, never re-executed."""
    item = runs.get_item(account_id, run_id)
    if item is None:
        raise ApiError(404, "not_found", "AI run not found.")
    if item.get("status") in runs.TERMINAL:
        return runs.public_run(item)
    if item.get("status") == "running":
        lease = item.get("lease_until")
        if lease and lease < iso(now()):
            runs.interrupt(account_id, run_id, int(item.get("worker_attempt") or 0))
        return runs.get_run(account_id, run_id)
    if runs.is_expired(item):  # queued too long (e.g. AI was switched off meanwhile): close, never execute late
        runs.finalize(
            account_id,
            run_id,
            "queued",
            "failed",
            {"error": runs._err("ai_expired", "The run waited too long in the queue and was not executed.")},
        )
        return runs.get_run(account_id, run_id)
    started = runs.start(account_id, run_id)
    if started is None:
        return runs.get_run(account_id, run_id)
    spec = features.get_feature(str(started.get("feature")))
    worker_attempt = int(started.get("worker_attempt") or 1)
    if spec is None:
        runs.finalize(
            account_id,
            run_id,
            "running",
            "failed",
            {"error": runs._err("ai_feature_unknown", "The feature is no longer registered.")},
            worker_attempt=worker_attempt,
        )
        return runs.get_run(account_id, run_id)
    state = _Run(started, spec)
    deadline = _Deadline(deadline_seconds)
    fields: dict[str, Any] = {}
    body: dict[str, Any] | None = None
    status = "failed"
    built: prompts.BuiltPrompt | None = None
    try:
        settings = get_settings(account_id)
        if not settings["effective_enabled"]:
            raise AiEngineError(409, "ai_disabled", "AI was disabled after this run was queued. Nothing was sent.")
        if spec.name == "engine.provider_test":
            fields["output"] = _provider_test(state)
            fields.update(provider=state.item.get("provider"), simulated=state.item.get("provider") == "simulated")
            status = "succeeded"
        else:
            status, fields, built = _execute(state, settings, deadline)
    except ProviderError as err:
        fields["error"] = runs._err("ai_provider_error", f"{err.provider}: {err.message}")
    except AiEngineError as err:
        fields["error"] = runs._err(err.code, err.message)
    except ApiError as err:
        fields["error"] = runs._err(err.code, err.message)
    except Exception as exc:  # never leave a run running or a reservation open
        logger.exception("ai run failed unexpectedly", extra={"fields": {"run_id": run_id}})
        fields["error"] = runs._err("ai_internal_error", f"Unexpected engine error ({type(exc).__name__}).")
    finally:
        if state.open is not None:
            if state.call_started:
                budgets.settle(account_id, state.open, price=None, usage=None, outcome_detail="unexpected error")
            else:
                budgets.release(account_id, state.open, "unexpected error")
            state.open = None
    simulated = bool(fields.get("simulated", False))
    fields.setdefault("simulated", simulated)
    fields["label"] = "Simulated" if fields["simulated"] else None
    fields["attempts"] = state.attempts
    fields["usage"] = state.usage.public() if state.attempts else Usage(reported=False).public()
    kind = "simulated" if fields["simulated"] else ("calculated" if state.cost_kinds <= {"calculated"} else "estimated")
    if not state.cost_kinds:
        kind = "simulated" if fields["simulated"] else "none"
    fields["cost"] = {
        "amount_usd": plain(state.cost),
        "kind": kind,
        "label": pricing.COST_KIND_LABELS.get(kind, "No provider call"),
        "prices": state.prices[:4],
    }
    if built is not None:
        retention = int(get_settings(account_id).get("prompt_retention_days") or 30)
        body = {
            "pk": runs.partition(account_id),
            "sk": f"BODY#{run_id}",
            "account_id": account_id,
            "run_id": run_id,
            **stored_body(built, state.responses),
            "expires_at": int(now().timestamp()) + retention * 86400,
        }
    try:
        runs.finalize(account_id, run_id, "running", status, fields, body=body, worker_attempt=worker_attempt)
    except Exception as exc:  # e.g. a record DynamoDB refuses: never leave the run running or its slot taken
        log(logger, logging.ERROR, "ai run could not be stored", run_id=run_id, error=type(exc).__name__)
        status = "failed"
        fields = {
            key: fields[key]
            for key in ("provider", "model", "simulated", "label", "attempts", "usage", "cost")
            if key in fields
        }
        fields["error"] = runs._err(
            "ai_storage_error", "The run finished but its result could not be stored. Nothing was kept."
        )
        runs.finalize(account_id, run_id, "running", status, fields, body=None, worker_attempt=worker_attempt)
    _audit(state, status, fields)
    return runs.get_run(account_id, run_id)


def _execute(state: _Run, settings: dict[str, Any], deadline: _Deadline) -> tuple[str, dict[str, Any], Any]:
    spec, item = state.spec, state.item
    project_id = item.get("project_id")
    run_input = dict(item.get("input") or {})
    bundle = context.build(state.account_id, project_id, spec, run_input)
    pschema = provider_schema(spec.output_schema)
    built = prompts.build(spec, bundle, run_input, pschema)
    est_input = max(1, built.data_chars // 3 + len(built.system) // 3)
    route = routing.resolve(
        state.account_id,
        feature_name=spec.name,
        declared_class=spec.route_class,
        project_id=project_id,
        estimated_input_tokens=est_input,
        max_output_tokens=spec.max_output_tokens,
    )
    refs = set(bundle.refs)
    fields: dict[str, Any] = {
        "route": {**route.public(), "fallback_used": False},
        "provenance": bundle.provenance(),
        "context": bundle.summary(),
    }
    last_error: ProviderError | None = None
    for index, candidate in enumerate(route.candidates):
        fields.update(provider=candidate.provider, model=candidate.model, simulated=candidate.simulated)
        if index:
            fields["route"]["fallback_used"] = True
        sim = None
        if candidate.simulated:
            sim_input = features.SimulationInput(spec.name, run_input, tuple(bundle.refs), state.run_id, project_id)
            sim = {
                "output": spec.simulated_output(sim_input) if spec.simulated_output else _minimal(spec.output_schema),
                "seed": state.run_id,
            }
        request = GenerateRequest(
            model=candidate.model,
            system=built.system,
            messages=list(built.messages),
            max_output_tokens=candidate.max_output_tokens,
            output_schema=pschema,
            schema_name=re.sub(r"[^A-Za-z0-9_]", "_", spec.name)[:64],
            metadata={"run_id": state.run_id, "feature": spec.name},
            simulation=sim,
        )
        try:
            response = _call(state, candidate, request, deadline)
        except ProviderError as err:
            last_error = err
            if err.kind in ("auth", "not_found", "invalid_request", "quota", "rate_limited", "unavailable", "timeout"):
                continue  # next allowed candidate (same or explicitly allowed fallback provider)
            raise
        output, errors = parse_output(response, spec, refs)
        repaired = False
        if errors:
            request.messages = prompts.repair_messages(built, response.text, errors)
            response = _call(state, candidate, request, deadline)
            output, errors = parse_output(response, spec, refs)
            repaired = True
        if errors:
            fields["validation"] = {"valid": False, "repaired": repaired, "errors": errors[:10]}
            raise output_invalid(
                "The AI response did not match the required structure after one repair attempt.", errors
            )
        fields["validation"] = {"valid": True, "repaired": repaired}
        fields["output"] = output
        fields["links"] = _on_result(state, spec, output, candidate, tuple(bundle.refs), settings)
        return "succeeded", fields, built
    if last_error is not None:
        raise last_error
    raise AiEngineError(409, "ai_no_route", "No AI model could serve this run.")


def _minimal(schema: dict[str, Any]) -> Any:
    from ai_engine.schema import minimal_instance

    return minimal_instance(schema)


def _on_result(state: _Run, spec, output, candidate, refs, settings) -> dict[str, Any] | None:
    if spec.on_result is None:
        return None
    outcome = features.RunOutcome(
        account_id=state.account_id,
        run_id=state.run_id,
        feature=spec.name,
        project_id=state.item.get("project_id"),
        output=output,
        simulated=candidate.simulated,
        provider=candidate.provider,
        model=candidate.model,
        refs=refs,
        actor=str(state.item.get("created_by") or "system"),
        mode=str(settings.get("mode") or "advisory"),
    )
    try:
        links = spec.on_result(outcome)
    except Exception as exc:
        log(logger, logging.WARNING, "ai on_result hook failed", run_id=state.run_id, error=type(exc).__name__)
        return {"links_error": type(exc).__name__}
    if links is None:
        return None
    text = json.dumps(links, default=str)
    return json.loads(text) if len(text) <= 8000 else {"links_error": "too_large"}


def _audit(state: _Run, status: str, fields: dict[str, Any]) -> None:
    """Audit + one structured log line per run: metadata only, never prompt or response text."""
    usage = fields.get("usage") or {}
    details = {
        "feature": state.spec.name,
        "project_id": state.item.get("project_id"),
        "provider": fields.get("provider"),
        "model": fields.get("model"),
        "simulated": bool(fields.get("simulated")),
        "input_tokens": usage.get("input_tokens"),
        "output_tokens": usage.get("output_tokens"),
        "cost_usd": (fields.get("cost") or {}).get("amount_usd"),
        "cost_kind": (fields.get("cost") or {}).get("kind"),
        "calls": len(state.attempts),
        "fallback_used": bool((fields.get("route") or {}).get("fallback_used")),
        "context_refs": [p["ref"] for p in (fields.get("provenance") or [])][:25],
        "error_code": (fields.get("error") or {}).get("code"),
    }
    try:
        from activity.service import record_audit

        record_audit(
            state.account_id,
            str(state.item.get("created_by") or "system"),
            f"ai.run.{status}",
            "ai_run",
            state.run_id,
            details,
        )
    except Exception as exc:
        log(logger, logging.WARNING, "ai run audit failed", run_id=state.run_id, error=type(exc).__name__)
    log(
        logger,
        logging.INFO,
        "ai run finished",
        run_id=state.run_id,
        status=status,
        **{k: v for k, v in details.items() if k not in ("context_refs", "project_id")},
    )


def run_feature_sync(
    account_id: str,
    *,
    actor: str,
    feature: str,
    input: dict[str, Any] | None = None,
    project_id: str | None = None,
    idempotency_key: str | None = None,
    trigger: str = "user",
) -> dict[str, Any]:
    """Enqueue and execute inline (tests, local development, evaluation). Same checks as the API path."""
    return runs.enqueue_run(
        account_id,
        actor=actor,
        feature=feature,
        input=input,
        project_id=project_id,
        idempotency_key=idempotency_key,
        trigger=trigger,
        execute_inline=True,
    )
