#!/usr/bin/env bash
# Creates the dedicated unprivileged user that runs the SIMULATED Orchestrator host (and the tests that execute
# agent jobs) in root-only sandboxes and containers. The Orchestrator never executes jobs as root and has no
# bypass, so demos, containers and CI use an ordinary account. Idempotent; needs root only to create the user.
#
#   sudo scripts/setup_sim_user.sh            # creates "pmlsim" (or $PML_SIM_USER)
#
# GitHub-hosted runners and normal developer machines are already unprivileged and do not need this.
set -euo pipefail
user="${PML_SIM_USER:-pmlsim}"
if [[ ! "$user" =~ ^[a-z_][a-z0-9_-]{0,31}$ ]]; then
  echo "invalid user name: $user" >&2
  exit 2
fi
if id -u "$user" >/dev/null 2>&1; then
  echo "user $user already exists (uid $(id -u "$user"))"
  exit 0
fi
if [ "$(id -u)" -ne 0 ]; then
  echo "creating a user needs root; you are already unprivileged, so you do not need $user" >&2
  exit 1
fi
useradd --system --create-home --home-dir "/home/$user" --shell /usr/sbin/nologin --user-group "$user"
echo "created unprivileged user $user (uid $(id -u "$user")); it owns nothing but its home directory"
