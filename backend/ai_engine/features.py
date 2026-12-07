"""Feature registration: what an AI feature declares (see docs/architecture/ai-engine-contract.md).

Feature modules live in ``backend/ai_features/`` (every module there is imported once, on first registry access) or
call ``register_feature`` themselves. They never touch providers, credentials, budgets or prompt envelopes.
"""

from __future__ import annotations

import importlib
import json
import logging
import pkgutil
import re
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

from ai_engine import catalog
from ai_engine.schema import SchemaError, check_schema, check_strict_output_schema
from shared.logs import get_logger, log

logger = get_logger("ai_engine.features")
NAME_RE = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$")
TEMPLATE_RE = re.compile(r"^[a-z][a-z0-9_.\-]{0,79}$")
VERSION_RE = re.compile(r"^[0-9A-Za-z][0-9A-Za-z.\-]{0,31}$")
SNAPSHOT_KINDS = (
    "project",
    "requirements",
    "tasks",
    "dependencies",
    "milestones",
    "agents",
    "host_availability",
    "execution_history",
    "github_activity",
    "qa_results",
    "defects",
    "release_readiness",
    "budget",
    "workflow_recommendations",
)
ENGINE_KINDS = ("knowledge", "account_projects")
CONTEXT_KINDS = SNAPSHOT_KINDS + ENGINE_KINDS
# Parameters a feature may pass to a snapshot function (anything else is refused at registration).
CONTEXT_PARAMS: dict[str, dict[str, type]] = {
    "tasks": {"status": str},
    "defects": {"open_only": bool},
    "knowledge": {"query": str},
}
LIMITLESS = ("project", "qa_results", "release_readiness", "budget")
# Context truncation priority (0..100, higher is kept longer). Undeclared needs and builder blocks get the default;
# ties are truncated last-declared first (the builder block counts as declared after every need).
DEFAULT_CONTEXT_PRIORITY = 50
MAX_CONTEXT_PRIORITY = 100
MAX_OUTPUT_TOKENS = 32000
MAX_CONTEXT_TOKENS = 200000
MAX_INPUT_BYTES = 16 * 1024
FEATURE_PACKAGE = "ai_features"


@dataclass(frozen=True)
class PromptTemplate:
    """Trusted instruction text. Never interpolate run input or data into it; the engine delivers those as
    untrusted data blocks."""

    template_id: str
    version: str
    system: str
    task: str


@dataclass(frozen=True)
class ContextNeed:
    kind: str
    limit: int | None = None
    params: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))
    required: bool = False
    priority: int | None = None  # truncation priority 0..100 (None: DEFAULT_CONTEXT_PRIORITY); required needs go last


@dataclass(frozen=True)
class ContextItem:
    """One piece of context. ``ref`` is what output ``evidence_refs`` cite (``task:tsk_…``)."""

    ref: str
    kind: str
    source: str
    data: dict[str, Any]
    project_id: str | None = None
    data_as_of: str | None = None
    link: str | None = None


@dataclass(frozen=True)
class ContextRequest:
    account_id: str  # the authenticated account; a context_builder must read only this account's data
    project_id: str | None
    input: dict[str, Any]
    feature: str


@dataclass(frozen=True)
class SimulationInput:
    feature: str
    input: dict[str, Any]
    refs: tuple[str, ...]
    seed: str
    project_id: str | None


@dataclass(frozen=True)
class RunOutcome:
    account_id: str
    run_id: str
    feature: str
    project_id: str | None
    output: dict[str, Any]
    simulated: bool
    provider: str
    model: str
    refs: tuple[str, ...]
    actor: str
    mode: str  # account operating mode: advisory | assisted | policy


@dataclass(frozen=True)
class FeatureSpec:
    name: str
    title: str
    input_schema: dict[str, Any]
    output_schema: dict[str, Any]
    prompt: PromptTemplate
    context: tuple[ContextNeed, ...] = ()
    route_class: str = "balanced"
    max_output_tokens: int = 2000
    max_context_tokens: int = 24000
    requires_project: bool = True
    evidence_field: str = "evidence_refs"
    simulated_output: Callable[[SimulationInput], dict[str, Any]] | None = None
    context_builder: Callable[[ContextRequest], list[ContextItem]] | None = None
    context_builder_priority: int = DEFAULT_CONTEXT_PRIORITY  # truncation priority of the builder block (0..100)
    on_result: Callable[[RunOutcome], dict[str, Any] | None] | None = None
    scheduled_allowed: bool = False
    subsystem: str = "general"
    description: str = ""
    internal: bool = False  # engine-internal (provider tests): not listed, not runnable through POST /v1/ai/runs

    def public(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "title": self.title,
            "description": self.description,
            "subsystem": self.subsystem,
            "route_class": self.route_class,
            "requires_project": self.requires_project,
            "max_output_tokens": self.max_output_tokens,
            "context": [n.kind for n in self.context],
            "prompt": {"template_id": self.prompt.template_id, "version": self.prompt.version},
            "input_schema": self.input_schema,
            "scheduled_allowed": self.scheduled_allowed,
        }


_registry: dict[str, FeatureSpec] = {}
_lock = threading.RLock()
_discovered = False


def _valid_priority(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= MAX_CONTEXT_PRIORITY


def validate_spec(spec: FeatureSpec) -> None:
    """Raise ``ValueError`` describing the first problem with a feature declaration."""
    if not NAME_RE.match(spec.name or ""):
        raise ValueError(f"feature name {spec.name!r} must be dotted lower case (e.g. 'pm.project_status')")
    if not spec.title or len(spec.title) > 120:
        raise ValueError(f"{spec.name}: title is required (max 120 characters)")
    if spec.route_class not in catalog.ROUTE_CLASSES:
        raise ValueError(f"{spec.name}: route_class must be one of {catalog.ROUTE_CLASSES}")
    if not 16 <= int(spec.max_output_tokens) <= MAX_OUTPUT_TOKENS:
        raise ValueError(f"{spec.name}: max_output_tokens must be 16..{MAX_OUTPUT_TOKENS}")
    if not 0 <= int(spec.max_context_tokens) <= MAX_CONTEXT_TOKENS:
        raise ValueError(f"{spec.name}: max_context_tokens must be 0..{MAX_CONTEXT_TOKENS}")
    p = spec.prompt
    if not isinstance(p, PromptTemplate) or not TEMPLATE_RE.match(p.template_id) or not VERSION_RE.match(p.version):
        raise ValueError(f"{spec.name}: prompt needs a template_id and a version")
    if not p.system.strip() or not p.task.strip() or len(p.system) + len(p.task) > 20000:
        raise ValueError(f"{spec.name}: prompt system and task text are required (max 20000 characters together)")
    try:
        check_schema(spec.input_schema, where=f"{spec.name}.input_schema")
        if spec.input_schema.get("type") != "object":
            raise SchemaError(f"{spec.name}.input_schema: the root must be an object")
        check_strict_output_schema(spec.output_schema, where=f"{spec.name}.output_schema")
    except SchemaError as exc:
        raise ValueError(str(exc)) from exc
    if len(json.dumps(spec.output_schema)) > 30000:
        raise ValueError(f"{spec.name}: output schema too large")
    if not _valid_priority(spec.context_builder_priority):
        raise ValueError(f"{spec.name}: context_builder_priority must be an integer 0..{MAX_CONTEXT_PRIORITY}")
    seen = set()
    for need in spec.context:
        if need.priority is not None and not _valid_priority(need.priority):
            raise ValueError(f"{spec.name}: context priority of {need.kind!r} must be an integer 0..100")
        if need.kind not in CONTEXT_KINDS:
            raise ValueError(f"{spec.name}: unknown context kind {need.kind!r}")
        if need.kind in seen:
            raise ValueError(f"{spec.name}: context kind {need.kind!r} listed twice")
        seen.add(need.kind)
        allowed = CONTEXT_PARAMS.get(need.kind, {})
        for key, value in dict(need.params).items():
            if key not in allowed or not isinstance(value, allowed[key]):
                raise ValueError(f"{spec.name}: context param {need.kind}.{key} is not allowed")
        if need.limit is not None and (not isinstance(need.limit, int) or not 1 <= need.limit <= 300):
            raise ValueError(f"{spec.name}: context limit must be 1..300")
        if need.kind not in ("account_projects",) and not spec.requires_project and need.kind != "knowledge":
            raise ValueError(f"{spec.name}: project context ({need.kind}) needs requires_project=True")
    if spec.requires_project is False and any(n.kind == "knowledge" for n in spec.context):
        raise ValueError(f"{spec.name}: knowledge context needs requires_project=True")


def register_feature(spec: FeatureSpec, *, replace: bool = False) -> FeatureSpec:
    validate_spec(spec)
    with _lock:
        existing = _registry.get(spec.name)
        if existing is not None and existing is not spec and not replace:
            raise ValueError(f"feature {spec.name!r} is already registered")
        _registry[spec.name] = spec
    return spec


def unregister_feature(name: str) -> None:
    """Tests only."""
    with _lock:
        _registry.pop(name, None)


def _discover() -> None:
    global _discovered
    if _discovered:
        return
    with _lock:
        if _discovered:
            return
        _discovered = True
        importlib.import_module("ai_engine.builtin")
        try:
            package = importlib.import_module(FEATURE_PACKAGE)
        except ImportError:
            return
        for module in sorted(pkgutil.iter_modules(package.__path__), key=lambda m: m.name):
            if module.name.startswith("_"):
                continue
            try:
                importlib.import_module(f"{FEATURE_PACKAGE}.{module.name}")
            except Exception:
                # A broken feature module must not take the whole AI API down; it is simply not registered.
                logger.exception("ai feature module failed to load", extra={"fields": {"module": module.name}})
                log(logger, logging.ERROR, "ai feature module skipped", module=module.name)


def get_feature(name: str) -> FeatureSpec | None:
    _discover()
    return _registry.get(name)


def list_features(*, include_internal: bool = False) -> list[FeatureSpec]:
    _discover()
    return sorted((f for f in _registry.values() if include_internal or not f.internal), key=lambda f: f.name)
