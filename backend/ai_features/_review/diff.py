"""Unified-diff parsing and line maps: the ground truth for every source reference of an AI review.

A snapshot file is stored as text (a unified-diff ``patch`` and/or the full ``content`` at the reviewed SHA) and
parsed again on demand, so what the model saw, what is validated and what the UI shows come from the same bytes.

* ``parse_unified_diff`` splits a multi-file ``git diff``/``diff -u`` text into files (path, previous path, status,
  binary flag, hunk text).
* ``parse_hunks`` turns one file's hunk text (also GitHub's per-file ``patch`` field) into hunks with new-side line
  numbers.
* ``FileLines`` answers "is line N of the new file visible in this snapshot?" and returns numbered excerpts.

Nothing here interprets the content: a diff is data.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
GIT_HEADER_RE = re.compile(r"^diff --git (\S+) (\S+)$")
MAX_RANGE = 500
MAX_LINE_CHARS = 2000
# Characters a reviewed path never needs and that change meaning elsewhere: URL query/fragment/escape characters
# (a path is placed in GitHub API URLs) and Markdown/HTML code-span delimiters (a path is quoted in reports and
# copied comments). Paths containing them are refused (the file is skipped and the snapshot marked incomplete).
UNSAFE_PATH_CHARS = frozenset("?#%`<>")


class DiffError(ValueError):
    pass


def clean_path(raw: str | None) -> str | None:
    """Repository-relative path, or None when it is not a safe relative path (absolute, traversal, backslashes,
    control characters or one of ``UNSAFE_PATH_CHARS``)."""
    if raw is None:
        return None
    path = raw.strip().strip('"')
    if path == "/dev/null":
        return None
    if path.startswith(("a/", "b/")):
        path = path[2:]
    if (
        not path
        or len(path) > 500
        or path.startswith("/")
        or "\\" in path
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in path)
        or any(ch in UNSAFE_PATH_CHARS for ch in path)
        or any(part in ("", ".", "..") for part in path.split("/"))
    ):
        return None
    return path


@dataclass
class Hunk:
    old_start: int
    old_len: int
    new_start: int
    new_len: int
    lines: list[tuple[int | None, str, str]] = field(default_factory=list)  # (new line no, kind, text)

    @property
    def new_end(self) -> int:
        return self.new_start + max(self.new_len, 1) - 1


@dataclass
class DiffFile:
    path: str
    previous_path: str | None
    status: str  # added | modified | removed | renamed
    binary: bool = False
    patch: str = ""


def parse_hunks(patch: str) -> list[Hunk]:
    """Hunks of one file. Lines before the first ``@@`` header are ignored; malformed headers raise ``DiffError``."""
    hunks: list[Hunk] = []
    current: Hunk | None = None
    new_no = 0
    for raw in (patch or "").splitlines():
        if raw.startswith("@@"):
            m = HUNK_RE.match(raw)
            if not m:
                raise DiffError("malformed hunk header")
            old_start, old_len = int(m.group(1)), int(m.group(2) or 1)
            new_start, new_len = int(m.group(3)), int(m.group(4) if m.group(4) is not None else 1)
            current = Hunk(old_start, old_len, new_start, new_len)
            hunks.append(current)
            new_no = new_start
            continue
        if current is None:
            continue
        kind, text = (raw[:1] or " "), raw[1:][:MAX_LINE_CHARS]
        if kind == "+":
            current.lines.append((new_no, "+", text))
            new_no += 1
        elif kind == "-":
            current.lines.append((None, "-", text))
        elif kind == "\\":
            continue  # "\ No newline at end of file"
        else:
            current.lines.append((new_no, " ", text))
            new_no += 1
    return hunks


def parse_unified_diff(text: str) -> list[DiffFile]:
    """Files of a multi-file unified diff (``git diff`` with or without ``diff --git`` headers). Hunk line counts
    are tracked so that a removed line starting with ``--`` is never mistaken for a file header."""
    files: list[DiffFile] = []
    current: DiffFile | None = None
    body: list[str] = []
    old_left = new_left = 0

    def flush() -> None:
        nonlocal current, body
        if current is not None:
            current.patch = "\n".join(body)
            files.append(current)
        current, body = None, []

    lines = (text or "").splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        # Inside a hunk every line starts with " ", "+", "-" or "\\" (an empty line is an empty context line);
        # anything else ends the hunk even when its header announced more lines.
        in_hunk = (old_left > 0 or new_left > 0) and (line[:1] in (" ", "+", "-", "\\") or line == "")
        if in_hunk and current is not None:
            kind = line[:1] or " "
            if kind == "\\":
                body.append(line)
            elif kind == "+":
                new_left -= 1
                body.append(line)
            elif kind == "-":
                old_left -= 1
                body.append(line)
            else:
                old_left, new_left = old_left - 1, new_left - 1
                body.append(line)
            i += 1
            continue
        git = GIT_HEADER_RE.match(line)
        if git:
            flush()
            a, b = clean_path(git.group(1)), clean_path(git.group(2))
            if b is None:
                raise DiffError("unsafe or missing file path in diff header")
            current = DiffFile(b, a if a and a != b else None, "renamed" if a and a != b else "modified")
            i += 1
            continue
        if line.startswith("--- ") and i + 1 < len(lines) and lines[i + 1].startswith("+++ "):
            src = line[4:].split("\t")[0].strip()
            dst = lines[i + 1][4:].split("\t")[0].strip()
            a, b = clean_path(src), clean_path(dst)
            if current is not None and body:
                flush()
            if current is None:
                path = b or a
                if path is None:
                    raise DiffError("unsafe or missing file path in diff")
                current = DiffFile(path, None, "modified")
            if src == "/dev/null":
                current.status = "added"
            elif dst == "/dev/null":
                current.status = "removed"
                current.path = a or current.path
            elif a and b and a != b:
                current.status, current.previous_path = "renamed", a
            i += 2
            continue
        if current is not None:
            if line.startswith("@@"):
                m = HUNK_RE.match(line)
                if not m:
                    raise DiffError("malformed hunk header")
                old_left = int(m.group(2) or 1)
                new_left = int(m.group(4) if m.group(4) is not None else 1)
                body.append(line)
            elif line.startswith("new file mode"):
                current.status = "added"
            elif line.startswith("deleted file mode"):
                current.status = "removed"
            elif line.startswith("rename from "):
                current.previous_path, current.status = clean_path(line[len("rename from ") :]), "renamed"
            elif line.startswith("Binary files ") or line == "GIT binary patch":
                current.binary = True
        i += 1
    flush()
    return files


class FileLines:
    """Visible new-side lines of one snapshot file (from its hunks and/or full content)."""

    def __init__(self, *, patch: str | None = None, content: str | None = None, status: str = "modified") -> None:
        self.status = status
        self.lines: dict[int, str] = {}
        self.changed: set[int] = set()
        self.ranges: list[tuple[int, int]] = []
        if content is not None:
            for idx, text in enumerate(content.splitlines(), start=1):
                self.lines[idx] = text[:MAX_LINE_CHARS]
            if self.lines:
                self.ranges.append((1, max(self.lines)))
        for hunk in parse_hunks(patch or ""):
            if status != "removed" and hunk.new_len > 0:
                self.ranges.append((hunk.new_start, hunk.new_end))
            for no, kind, text in hunk.lines:
                if no is None or status == "removed":
                    continue
                self.lines.setdefault(no, text)
                if kind == "+":
                    self.changed.add(no)

    @property
    def line_count(self) -> int:
        return len(self.lines)

    def visible(self, start: int, end: int) -> bool:
        """True when every line of [start, end] is visible in the snapshot (a range may not span unseen lines)."""
        if start < 1 or end < start or end - start + 1 > MAX_RANGE:
            return False
        return all(n in self.lines for n in range(start, end + 1))

    def excerpt(self, start: int, end: int, limit: int = 40) -> list[dict[str, object]]:
        return [
            {"line": n, "text": self.lines[n], "changed": n in self.changed}
            for n in range(start, min(end, start + limit - 1) + 1)
            if n in self.lines
        ]

    def numbered(self, max_chars: int) -> tuple[str, bool]:
        """``"12+| code"`` lines for the model (``+`` marks added lines), bounded; returns (text, truncated)."""
        out: list[str] = []
        used = 0
        for n in sorted(self.lines):
            row = f"{n}{'+' if n in self.changed else ' '}| {self.lines[n]}"
            if used + len(row) + 1 > max_chars:
                return "\n".join(out), True
            out.append(row)
            used += len(row) + 1
        return "\n".join(out), False
