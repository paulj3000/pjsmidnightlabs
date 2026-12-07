"""Safe JUnit XML parser for automated QA reports.

Produces the same normalized structure as a JSON report::

    {"suites": [{"name", "duration_ms", "results": [{"name", "classname", "file",
                 "status", "duration_ms", "message"}]}],
     "started_at": str | None, "duration_ms": int | None}

Defenses (the XML comes from untrusted CI jobs):

* any ``<!DOCTYPE`` / ``<!ENTITY`` declaration is rejected *before* parsing, so
  external entities (XXE) and entity expansion ("billion laughs") are impossible;
* the input size and the number of XML elements are capped;
* text is treated as plain data: control characters are removed and messages
  are clipped. ``system-out`` / ``system-err`` are dropped (they can be huge and
  may contain secrets printed by tests).
"""

from __future__ import annotations

import math
import re
import unicodedata
import xml.etree.ElementTree as ET
from typing import Any

MAX_MESSAGE = 4000
MAX_NAME = 500
MAX_FILE = 1000
DEFAULT_MAX_ELEMENTS = 500_000
DEFAULT_MAX_BYTES = 50 * 1024 * 1024

_DECLARATION_RE = re.compile(r"<!\s*(DOCTYPE|ENTITY)", re.IGNORECASE)


class JUnitError(ValueError):
    """The document is not an acceptable JUnit report (a permanent, client-side error)."""


def plain_text(value: Any, limit: int) -> str | None:
    """Plain text: control characters (other than newline/tab) removed, whitespace trimmed, clipped."""
    if value is None:
        return None
    text = str(value).replace("\r\n", "\n").replace("\r", "\n")
    text = "".join(ch for ch in text if ch in "\n\t" or unicodedata.category(ch) != "Cc").strip()
    if not text:
        return None
    if len(text) > limit:
        text = text[: limit - 1] + "…"
    return text


def one_line(value: Any, limit: int) -> str | None:
    text = plain_text(value, limit * 4)
    if text is None:
        return None
    text = " ".join(text.split())
    return text[: limit - 1] + "…" if len(text) > limit else text


def seconds_to_ms(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        seconds = float(str(value).strip().replace(",", ""))
    except ValueError:
        return None
    if not math.isfinite(seconds) or seconds < 0 or seconds > 10**7:
        return None
    return round(seconds * 1000)


def check_declarations(text: str) -> None:
    if _DECLARATION_RE.search(text):
        raise JUnitError("DOCTYPE and ENTITY declarations are not allowed in JUnit XML")


def _message(node: ET.Element) -> str | None:
    parts = [node.get("message"), node.get("type"), node.text]
    seen: list[str] = []
    for part in parts:
        cleaned = plain_text(part, MAX_MESSAGE)
        if cleaned and cleaned not in seen:
            seen.append(cleaned)
    return plain_text("\n".join(seen), MAX_MESSAGE) if seen else None


def _case(node: ET.Element) -> dict[str, Any]:
    status = "passed"
    message = None
    for child in node:
        tag = _local(child.tag)
        if tag == "failure":
            status, message = "failed", _message(child)
            break
        if tag == "error":
            status, message = "error", _message(child)
            break
        if tag == "skipped":
            status, message = "skipped", _message(child)
    result: dict[str, Any] = {
        "name": one_line(node.get("name"), MAX_NAME) or "(unnamed test)",
        "status": status,
    }
    classname = one_line(node.get("classname"), MAX_NAME)
    file = one_line(node.get("file"), MAX_FILE)
    duration = seconds_to_ms(node.get("time"))
    if classname:
        result["classname"] = classname
    if file:
        result["file"] = file
    if duration is not None:
        result["duration_ms"] = duration
    if message:
        result["message"] = message
    return result


def _local(tag: Any) -> str:
    tag = str(tag)
    return tag.rsplit("}", 1)[-1]


def _walk_suite(node: ET.Element, suites: list[dict[str, Any]], prefix: str | None) -> None:
    name = one_line(node.get("name"), MAX_NAME) or prefix or f"suite-{len(suites) + 1}"
    results = [_case(child) for child in node if _local(child.tag) == "testcase"]
    if results or not any(_local(child.tag) == "testsuite" for child in node):
        suite: dict[str, Any] = {"name": name, "results": results}
        duration = seconds_to_ms(node.get("time"))
        if duration is not None:
            suite["duration_ms"] = duration
        suites.append(suite)
    for child in node:
        if _local(child.tag) == "testsuite":
            _walk_suite(child, suites, name)


def parse_junit(
    text: str, *, max_bytes: int = DEFAULT_MAX_BYTES, max_elements: int = DEFAULT_MAX_ELEMENTS
) -> dict[str, Any]:
    """Parse a JUnit XML document into the normalized report structure. Raises ``JUnitError``."""
    if not isinstance(text, str) or not text.strip():
        raise JUnitError("junit_xml must be a non-empty string")
    if len(text.encode("utf-8")) > max_bytes:
        raise JUnitError(f"JUnit XML exceeds {max_bytes} bytes")
    check_declarations(text)
    parser = ET.XMLPullParser(events=("start",))
    root: ET.Element | None = None
    count = 0
    try:
        for offset in range(0, len(text), 65536):
            parser.feed(text[offset : offset + 65536])
            for _event, element in parser.read_events():
                if root is None:
                    root = element
                count += 1
                if count > max_elements:
                    raise JUnitError(f"JUnit XML has more than {max_elements} elements")
        parser.close()
        for _event, element in parser.read_events():
            if root is None:
                root = element
    except ET.ParseError as exc:
        raise JUnitError("JUnit XML is not well-formed") from exc
    if root is None:
        raise JUnitError("JUnit XML has no root element")

    tag = _local(root.tag)
    suites: list[dict[str, Any]] = []
    if tag == "testsuites":
        loose: dict[str, Any] | None = None
        for child in root:
            if _local(child.tag) == "testsuite":
                _walk_suite(child, suites, None)
            elif _local(child.tag) == "testcase":
                # Non-standard but seen in the wild: test cases directly under <testsuites>.
                if loose is None:
                    loose = {"name": one_line(root.get("name"), MAX_NAME) or "tests", "results": []}
                    suites.append(loose)
                loose["results"].append(_case(child))
    elif tag == "testsuite":
        _walk_suite(root, suites, None)
    else:
        raise JUnitError("JUnit XML root must be <testsuites> or <testsuite>")

    out: dict[str, Any] = {"suites": suites}
    duration = seconds_to_ms(root.get("time"))
    if duration is None and suites:
        durations = [s["duration_ms"] for s in suites if "duration_ms" in s]
        duration = sum(durations) if durations else None
    if duration is not None:
        out["duration_ms"] = duration
    stamp = root.get("timestamp")
    if stamp is None:
        first = next((c for c in root.iter() if _local(c.tag) == "testsuite" and c.get("timestamp")), None)
        stamp = first.get("timestamp") if first is not None else None
    if stamp:
        out["started_at"] = one_line(stamp, 64)
    return out


__all__ = ["JUnitError", "check_declarations", "parse_junit", "plain_text", "seconds_to_ms"]
