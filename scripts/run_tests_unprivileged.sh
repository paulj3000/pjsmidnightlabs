#!/usr/bin/env bash
# Runs pytest as the unprivileged simulation user (see setup_sim_user.sh) when invoked as root, so the tests that
# execute agent jobs run instead of being skipped. As an ordinary user it simply runs pytest.
#
#   scripts/run_tests_unprivileged.sh orchestrator/tests backend/tests/test_orchestrator_e2e.py
#
# The repository must be readable by that user (it is never written: no bytecode, no pytest cache).
set -euo pipefail
cd "$(dirname "$0")/.."
python="${PYTHON:-python3}"
args=(-m pytest -q -p no:cacheprovider "$@")
export PYTHONDONTWRITEBYTECODE=1 PML_TESTS_REQUIRE_NON_ROOT=1
if [ "$(id -u)" -ne 0 ]; then
  exec "$python" "${args[@]}"
fi
user="${PML_SIM_USER:-pmlsim}"
if ! id -u "$user" >/dev/null 2>&1; then
  echo "user $user does not exist; run scripts/setup_sim_user.sh first" >&2
  exit 1
fi
home="$(getent passwd "$user" | cut -d: -f6)"
exec setpriv --reuid="$user" --regid="$user" --init-groups --reset-env -- \
  env HOME="$home" PATH="$PATH" LANG="${LANG:-C.UTF-8}" PYTHONDONTWRITEBYTECODE=1 PML_TESTS_REQUIRE_NON_ROOT=1 \
  TMPDIR=/tmp "$(command -v "$python")" "${args[@]}"
