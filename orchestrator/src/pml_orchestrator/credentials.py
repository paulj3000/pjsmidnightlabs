"""Host credential storage: ``$XDG_DATA_HOME/pml-orchestrator/credentials.json`` (mode 0600).

The credential is never logged, printed, put on a command line, or forwarded to agent processes. Loading
refuses a file that group/others can read or that another user owns.
"""

from __future__ import annotations

import json
import os
import re
import stat
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from pml_orchestrator.redact import mask

FILENAME = "credentials.json"
HOST_CREDENTIAL_RE = re.compile(r"^pmlh_[A-Za-z0-9]+_[A-Za-z0-9_-]{16,}$")
ENROLLMENT_TOKEN_RE = re.compile(r"^pmle_[A-Za-z0-9]+_[A-Za-z0-9_-]{16,}$")


class CredentialError(Exception):
    pass


@dataclass(frozen=True)
class HostCredential:
    host_id: str
    credential: str
    api_url: str
    registered_at: str = ""

    def __repr__(self) -> str:  # never expose the secret through repr/logging
        return f"HostCredential(host_id={self.host_id!r}, credential={mask(self.credential)!r})"

    __str__ = __repr__


def credentials_path(data_dir: str | os.PathLike[str]) -> Path:
    return Path(data_dir) / FILENAME


def _ensure_private_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    st = path.stat()
    if st.st_mode & 0o077:
        os.chmod(path, 0o700)


def check_permissions(path: Path) -> None:
    st = path.lstat()
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
        raise CredentialError("credential file must be a regular file (not a symlink)")
    if st.st_mode & 0o077:
        raise CredentialError(
            f"credential file permissions are too open ({stat.S_IMODE(st.st_mode):o}); run: chmod 600 {path}"
        )
    if hasattr(os, "geteuid") and st.st_uid != os.geteuid():
        raise CredentialError("credential file is owned by another user")


def save_credential(data_dir: str | os.PathLike[str], cred: HostCredential) -> Path:
    if not HOST_CREDENTIAL_RE.match(cred.credential):
        raise CredentialError("the server returned a credential in an unexpected format")
    directory = Path(data_dir)
    _ensure_private_dir(directory)
    target = directory / FILENAME
    tmp = directory / f".{FILENAME}.{os.getpid()}.tmp"
    payload = {
        "host_id": cred.host_id,
        "credential": cred.credential,
        "api_url": cred.api_url,
        "registered_at": cred.registered_at or datetime.now(UTC).isoformat(timespec="seconds"),
    }
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, target)
    finally:
        if tmp.exists():
            tmp.unlink()
    return target


def load_credential(data_dir: str | os.PathLike[str]) -> HostCredential:
    path = credentials_path(data_dir)
    if not path.exists():
        raise CredentialError("this host is not registered (run 'pml-orchestrator register')")
    check_permissions(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        cred = HostCredential(
            host_id=str(data["host_id"]),
            credential=str(data["credential"]),
            api_url=str(data.get("api_url", "")),
            registered_at=str(data.get("registered_at", "")),
        )
    except (ValueError, KeyError, TypeError):
        raise CredentialError("credential file is corrupt") from None
    if not HOST_CREDENTIAL_RE.match(cred.credential):
        raise CredentialError("credential file does not contain a host credential")
    return cred


def delete_credential(data_dir: str | os.PathLike[str]) -> bool:
    path = credentials_path(data_dir)
    if path.exists():
        path.unlink()
        return True
    return False


def read_secret_file(path: str | os.PathLike[str]) -> str:
    """Read a token/API key from a 0600 file owned by this user (first non-empty line)."""
    p = Path(path)
    check_permissions(p)
    for line in p.read_text(encoding="utf-8").splitlines():
        if line.strip():
            return line.strip()
    raise CredentialError("the file is empty")
