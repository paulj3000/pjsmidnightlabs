#!/usr/bin/env bash
# Pjs Midnight Labs Orchestrator — user-level uninstaller.
#
#   uninstall.sh [--purge] [--yes] [--dry-run]
#
# Removes what install.sh created: the virtual environment, the ~/.local/bin link (only if it points to that
# venv) and the systemd user unit (only if this installer wrote it; it is stopped and disabled first).
#
# KEPT unless --purge: the configuration, the host credential, local state and logs.
# With --purge they are deleted too — run 'pml-orchestrator unregister --yes' FIRST so the server revokes the
# host credential (this script does not contact the server).
#
# NEVER touched: repositories, worktrees and branches (including those created for jobs), tmux sessions,
# agent processes and their configuration (~/.claude, ~/.codex, ...), or anything outside the paths above.
set -euo pipefail

APP="pml-orchestrator"
UNIT_MARKER="# Pjs Midnight Labs Orchestrator — systemd *user* unit."
PURGE=0
YES=0
DRY_RUN=0

say() { printf '%s\n' "$*"; }
die() {
    printf 'uninstall.sh: error: %s\n' "$*" >&2
    exit 1
}
run() {
    if [ "$DRY_RUN" -eq 1 ]; then
        printf 'would run:'
        printf ' %q' "$@"
        printf '\n'
    else
        "$@"
    fi
}

while [ $# -gt 0 ]; do
    case "$1" in
        --purge) PURGE=1; shift ;;
        --yes) YES=1; shift ;;
        --dry-run) DRY_RUN=1; shift ;;
        -h | --help) sed -n '2,15p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) die "unknown option: $1 (see --help)" ;;
    esac
done

if [ "$(id -u)" -eq 0 ]; then
    die "refusing to run as root; run it as the user that installed the Orchestrator"
fi
[ -n "${HOME:-}" ] && [ -d "$HOME" ] || die "HOME is not set to an existing directory"

abs_xdg() {
    case "${1:-}" in
        /*) printf '%s' "$1" ;;
        *) printf '%s' "$HOME/$2" ;;
    esac
}
DATA_DIR="$(abs_xdg "${XDG_DATA_HOME:-}" .local/share)/$APP"
STATE_DIR="$(abs_xdg "${XDG_STATE_HOME:-}" .local/state)/$APP"
CONFIG_DIR="$(abs_xdg "${XDG_CONFIG_HOME:-}" .config)/$APP"
VENV="$DATA_DIR/venv"
BIN_LINK="$HOME/.local/bin/$APP"
UNIT_FILE="$(abs_xdg "${XDG_CONFIG_HOME:-}" .config)/systemd/user/$APP.service"

# Paths this script may delete must end with /pml-orchestrator (or be the venv inside it): a guard against a
# malformed XDG variable ever pointing a recursive delete somewhere else.
safe_dir() {
    case "$1" in
        */"$APP" | */"$APP"/venv) [ "$1" != "/$APP" ] ;;
        *) return 1 ;;
    esac
}

if [ "$PURGE" -eq 1 ] && [ "$YES" -ne 1 ] && [ "$DRY_RUN" -ne 1 ]; then
    die "--purge deletes the configuration, the host credential, state and logs; add --yes to confirm (run '$APP unregister --yes' first)"
fi

say "Uninstalling the Pjs Midnight Labs Orchestrator"
[ "$DRY_RUN" -eq 1 ] && say "(dry run: nothing is changed)"

# ------------------------------------------------------------------ systemd user unit

if [ -f "$UNIT_FILE" ]; then
    if grep -qF "$UNIT_MARKER" "$UNIT_FILE"; then
        if command -v systemctl >/dev/null 2>&1 && [ -d /run/systemd/system ]; then
            run systemctl --user disable --now "$APP.service" || say "note: could not stop/disable the unit (continuing)"
        fi
        run rm -f "$UNIT_FILE"
        if command -v systemctl >/dev/null 2>&1 && [ -d /run/systemd/system ]; then
            run systemctl --user daemon-reload || true
        fi
    else
        say "note: $UNIT_FILE was not written by install.sh; left unchanged"
    fi
fi

# ------------------------------------------------------------------ link and virtual environment

if [ -L "$BIN_LINK" ] && [ "$(readlink "$BIN_LINK")" = "$VENV/bin/$APP" ]; then
    run rm -f "$BIN_LINK"
fi
if [ -d "$VENV" ]; then
    safe_dir "$VENV" || die "refusing to delete unexpected path $VENV"
    run rm -rf -- "$VENV"
fi

# ------------------------------------------------------------------ configuration, credential, state, logs

if [ "$PURGE" -eq 1 ]; then
    for dir in "$CONFIG_DIR" "$STATE_DIR" "$DATA_DIR"; do
        if [ -d "$dir" ]; then
            safe_dir "$dir" || die "refusing to delete unexpected path $dir"
            run rm -rf -- "$dir"
        fi
    done
    say "purged configuration, credential, state and logs"
else
    say "kept: $CONFIG_DIR (configuration), $DATA_DIR (credential), $STATE_DIR (state and logs)"
    say "      remove them with --purge --yes (after '$APP unregister --yes')"
fi
say "Repositories, worktrees, branches, tmux sessions and other agents were not touched."
