"""Small, dependency-free JSON Schema validator for AI inputs and structured outputs.

The Lambda package stays lean (no ``jsonschema``), so this module implements the subset the engine uses:

``type`` (string or list), ``properties``, ``required``, ``additionalProperties`` (bool or schema), ``items``,
``enum``, ``const``, ``anyOf``, ``maxLength``/``minLength``, ``maxItems``/``minItems``, ``minimum``/``maximum``,
``pattern`` (input schemas only) and the annotations ``title``/``description``/``default``.

Output schemas must additionally be in the **strict subset** (``check_strict_output_schema``) that every provider can
enforce natively (Bedrock's structured-output subset, which also satisfies OpenAI strict mode). Constraints providers
reject (lengths, bounds, item counts) are stripped from the copy sent to providers (``provider_schema``) and enforced
here instead, so validation is never weaker than the declared schema.
"""

from __future__ import annotations

import copy
import re
from typing import Any

MAX_ERRORS = 50
MAX_DEPTH = 10
MAX_UNION_PROPERTIES = 16
TYPES = ("object", "array", "string", "number", "integer", "boolean", "null")
ANNOTATIONS = frozenset({"title", "description", "default", "$comment", "examples"})
KEYWORDS = frozenset(
    {
        "type",
        "properties",
        "required",
        "additionalProperties",
        "items",
        "enum",
        "const",
        "anyOf",
        "maxLength",
        "minLength",
        "maxItems",
        "minItems",
        "minimum",
        "maximum",
        "pattern",
    }
)
# Keywords removed from the copy of an output schema sent to providers (enforced server-side instead).
PROVIDER_STRIPPED = frozenset({"maxLength", "minLength", "maxItems", "minimum", "maximum", "default", "examples"})


class SchemaError(ValueError):
    """The schema itself is invalid (a programming error in a feature declaration)."""


def _type_ok(value: Any, expected: str) -> bool:
    if expected == "object":
        return isinstance(value, dict)
    if expected == "array":
        return isinstance(value, list)
    if expected == "string":
        return isinstance(value, str)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "null":
        return value is None
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, int | float) and not isinstance(value, bool)
    return False


def _types(schema: dict[str, Any]) -> list[str]:
    raw = schema.get("type")
    if raw is None:
        return []
    return [raw] if isinstance(raw, str) else list(raw)


def validate(instance: Any, schema: dict[str, Any]) -> list[dict[str, str]]:
    """Return a list of ``{"path", "message"}`` errors (empty when valid). Never raises for bad *instances*."""
    errors: list[dict[str, str]] = []
    _validate(instance, schema, "$", errors, 0)
    return errors[:MAX_ERRORS]


def is_valid(instance: Any, schema: dict[str, Any]) -> bool:
    return not validate(instance, schema)


def _err(errors: list[dict[str, str]], path: str, message: str) -> None:
    if len(errors) < MAX_ERRORS:
        errors.append({"path": path, "message": message})


def _validate(value: Any, schema: dict[str, Any], path: str, errors: list, depth: int) -> None:
    if depth > MAX_DEPTH * 2:
        _err(errors, path, "value is nested too deeply")
        return
    if not isinstance(schema, dict):
        return
    if "anyOf" in schema:
        options = schema["anyOf"]
        if not any(not validate_quiet(value, opt) for opt in options):
            _err(errors, path, "value does not match any allowed shape")
            return
    types = _types(schema)
    if types and not any(_type_ok(value, t) for t in types):
        _err(errors, path, f"expected {' or '.join(types)}")
        return
    if "const" in schema and value != schema["const"]:
        _err(errors, path, "value is not the required constant")
    if "enum" in schema and value not in schema["enum"]:
        allowed = ", ".join(str(v) for v in schema["enum"][:10])
        _err(errors, path, f"value must be one of: {allowed}")
    if isinstance(value, str):
        if "maxLength" in schema and len(value) > int(schema["maxLength"]):
            _err(errors, path, f"text longer than {schema['maxLength']} characters")
        if "minLength" in schema and len(value) < int(schema["minLength"]):
            _err(errors, path, f"text shorter than {schema['minLength']} characters")
        if "pattern" in schema and len(value) <= 10000 and not re.search(schema["pattern"], value):
            _err(errors, path, "text does not match the required format")
    if isinstance(value, int | float) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            _err(errors, path, f"value below {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            _err(errors, path, f"value above {schema['maximum']}")
    if isinstance(value, list):
        if "maxItems" in schema and len(value) > int(schema["maxItems"]):
            _err(errors, path, f"more than {schema['maxItems']} items")
        if "minItems" in schema and len(value) < int(schema["minItems"]):
            _err(errors, path, f"fewer than {schema['minItems']} items")
        item_schema = schema.get("items")
        if isinstance(item_schema, dict):
            for idx, item in enumerate(value):
                _validate(item, item_schema, f"{path}[{idx}]", errors, depth + 1)
    if isinstance(value, dict):
        props = schema.get("properties") or {}
        for name in schema.get("required") or []:
            if name not in value:
                _err(errors, f"{path}.{name}", "required field is missing")
        extra = schema.get("additionalProperties", True)
        for key, item in value.items():
            if not isinstance(key, str):
                _err(errors, path, "object keys must be strings")
                continue
            if key in props:
                _validate(item, props[key], f"{path}.{key}", errors, depth + 1)
            elif extra is False:
                _err(errors, f"{path}.{key[:64]}", "field is not allowed")
            elif isinstance(extra, dict):
                _validate(item, extra, f"{path}.{key[:64]}", errors, depth + 1)


def validate_quiet(value: Any, schema: dict[str, Any]) -> list[dict[str, str]]:
    errors: list[dict[str, str]] = []
    _validate(value, schema, "$", errors, 0)
    return errors


# ---------------------------------------------------------------- schema checks


def check_schema(schema: Any, *, where: str = "schema") -> None:
    """Structural check of any schema the engine accepts (inputs and outputs). Raises ``SchemaError``."""
    _check(schema, where, 0, strict=False, counters={"unions": 0})


def check_strict_output_schema(schema: Any, *, where: str = "output_schema") -> None:
    """Raise ``SchemaError`` unless ``schema`` is in the strict, provider-enforceable subset (see module doc)."""
    if not isinstance(schema, dict) or schema.get("type") != "object":
        raise SchemaError(f"{where}: the root must be an object schema")
    _check(schema, where, 0, strict=True, counters={"unions": 0})


def _check(schema: Any, path: str, depth: int, *, strict: bool, counters: dict[str, int]) -> None:
    if not isinstance(schema, dict):
        raise SchemaError(f"{path}: must be an object")
    if depth > MAX_DEPTH:
        raise SchemaError(f"{path}: nested deeper than {MAX_DEPTH} levels")
    unknown = set(schema) - KEYWORDS - ANNOTATIONS
    if unknown:
        raise SchemaError(f"{path}: unsupported keyword(s) {sorted(unknown)}")
    if strict and "pattern" in schema:
        raise SchemaError(f"{path}: 'pattern' is not allowed in output schemas")
    types = _types(schema)
    for t in types:
        if t not in TYPES:
            raise SchemaError(f"{path}: unknown type {t!r}")
    if strict and len(types) > 1:
        counters["unions"] += 1
        if counters["unions"] > MAX_UNION_PROPERTIES:
            raise SchemaError(f"{path}: more than {MAX_UNION_PROPERTIES} union-typed properties")
    if strict and not types and "anyOf" not in schema and "enum" not in schema and "const" not in schema:
        raise SchemaError(f"{path}: every output schema node needs a type")
    if strict and "minItems" in schema and schema["minItems"] not in (0, 1):
        raise SchemaError(f"{path}: minItems may only be 0 or 1 in output schemas")
    if "anyOf" in schema:
        if not isinstance(schema["anyOf"], list) or not schema["anyOf"]:
            raise SchemaError(f"{path}: anyOf must be a non-empty list")
        for idx, option in enumerate(schema["anyOf"]):
            _check(option, f"{path}.anyOf[{idx}]", depth + 1, strict=strict, counters=counters)
    if "object" in types or "properties" in schema:
        props = schema.get("properties") or {}
        if not isinstance(props, dict):
            raise SchemaError(f"{path}: properties must be an object")
        required = schema.get("required") or []
        if not isinstance(required, list) or not all(isinstance(r, str) for r in required):
            raise SchemaError(f"{path}: required must be a list of names")
        if strict:
            if schema.get("additionalProperties") is not False:
                raise SchemaError(f"{path}: output objects must set additionalProperties: false")
            if set(required) != set(props):
                raise SchemaError(f"{path}: output objects must list every property in required (use null types)")
        for name, sub in props.items():
            _check(sub, f"{path}.{name}", depth + 1, strict=strict, counters=counters)
        extra = schema.get("additionalProperties")
        if isinstance(extra, dict):
            _check(extra, f"{path}.additionalProperties", depth + 1, strict=strict, counters=counters)
    if "items" in schema:
        _check(schema["items"], f"{path}[]", depth + 1, strict=strict, counters=counters)
    elif strict and "array" in types:
        raise SchemaError(f"{path}: output arrays need an items schema")
    if "pattern" in schema:
        try:
            re.compile(schema["pattern"])
        except re.error as exc:
            raise SchemaError(f"{path}: invalid pattern") from exc


def provider_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Copy of a strict output schema without the constraints providers reject (enforced by ``validate``)."""

    def strip(node: Any) -> Any:
        if isinstance(node, dict):
            out = {}
            for key, val in node.items():
                if key in PROVIDER_STRIPPED:
                    continue
                if key == "properties" and isinstance(val, dict):
                    out[key] = {name: strip(sub) for name, sub in val.items()}
                elif key in ("items", "additionalProperties") and isinstance(val, dict):
                    out[key] = strip(val)
                elif key == "anyOf" and isinstance(val, list):
                    out[key] = [strip(v) for v in val]
                else:
                    out[key] = copy.deepcopy(val)
            return out
        return node

    return strip(schema)


def minimal_instance(schema: dict[str, Any]) -> Any:
    """Smallest value that satisfies a strict schema (used by the simulated provider when a feature has no fixture)."""
    if "const" in schema:
        return copy.deepcopy(schema["const"])
    if "enum" in schema:
        return copy.deepcopy(schema["enum"][0])
    if "anyOf" in schema:
        return minimal_instance(schema["anyOf"][0])
    types = _types(schema)
    kind = types[0] if types else "null"
    if "null" in types and kind != "null" and kind not in ("object", "array", "string"):
        kind = "null"
    if kind == "object":
        props = schema.get("properties") or {}
        return {name: minimal_instance(sub) for name, sub in props.items() if name in (schema.get("required") or [])}
    if kind == "array":
        count = int(schema.get("minItems") or 0)
        return [minimal_instance(schema.get("items") or {"type": "null"}) for _ in range(count)]
    if kind == "string":
        return "Simulated result."[: int(schema.get("maxLength", 10_000))] or "s"
    if kind in ("number", "integer"):
        low = schema.get("minimum", 0)
        return int(low) if kind == "integer" else float(low)
    if kind == "boolean":
        return False
    return None
