from __future__ import annotations

import os
import stat

import pytest

from pml_orchestrator import cli
from pml_orchestrator.credentials import (
    CredentialError,
    HostCredential,
    credentials_path,
    load_credential,
    read_secret_file,
    save_credential,
)

CRED = "pmlh_abcd1234_" + "s" * 32


def test_credential_saved_0600_and_loaded(tmp_path):
    path = save_credential(tmp_path / "data", HostCredential("hst_1", CRED, "https://api.example.com"))
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE((tmp_path / "data").stat().st_mode) == 0o700
    cred = load_credential(tmp_path / "data")
    assert cred.credential == CRED
    assert CRED not in repr(cred) and CRED not in str(cred)


@pytest.mark.parametrize("mode", [0o640, 0o604, 0o644])
def test_open_permissions_are_refused(tmp_path, mode):
    save_credential(tmp_path, HostCredential("hst_1", CRED, "https://api.example.com"))
    os.chmod(credentials_path(tmp_path), mode)
    with pytest.raises(CredentialError, match="too open"):
        load_credential(tmp_path)


def test_symlinked_credential_refused(tmp_path):
    real = tmp_path / "real"
    save_credential(real, HostCredential("hst_1", CRED, "https://api.example.com"))
    (tmp_path / "link").mkdir()
    os.symlink(credentials_path(real), credentials_path(tmp_path / "link"))
    with pytest.raises(CredentialError):
        load_credential(tmp_path / "link")


def test_server_credential_format_checked(tmp_path):
    with pytest.raises(CredentialError):
        save_credential(tmp_path, HostCredential("hst_1", "pml_live_notahostkey", "https://api.example.com"))


def test_secret_file_must_be_private(tmp_path):
    f = tmp_path / "token"
    f.write_text("pmle_abc_" + "t" * 20 + "\n")
    os.chmod(f, 0o644)
    with pytest.raises(CredentialError):
        read_secret_file(f)
    os.chmod(f, 0o600)
    assert read_secret_file(f).startswith("pmle_")


def test_token_on_command_line_is_refused(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["register", "--token", "pmle_x_" + "y" * 20])
    assert exc.value.code == 2
    err = capsys.readouterr().err
    assert "refusing a token on the command line" in err
    assert "pmle_x_" not in err
