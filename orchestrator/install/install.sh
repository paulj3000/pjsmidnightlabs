#!/usr/bin/env bash
# Pjs Midnight Labs Orchestrator — user-level installer.
#
#   install.sh --api-url https://api.example.com [--mode monitoring|hybrid|managed]
#              [--from-path DIR | --git-url URL --git-ref REF] [--python PYTHON]
#              [--systemd] [--no-link] [--skip-install] [--dry-run]
#
# What it does (all under your own home directory; never sudo, never root):
#   * creates a virtual environment in $XDG_DATA_HOME/pml-orchestrator/venv (default ~/.local/share/...)
#   * installs the package from a local checkout (default: the orchestrator/ folder this script is in)
#     or from a pinned git ref (a full commit SHA or a vX.Y.Z tag; branch names are refused)
#   * writes $XDG_CONFIG_HOME/pml-orchestrator/config.toml (0600) from a template — ONLY if it does not exist.
#     Job execution is DISABLED in every template, including managed: you enable it yourself.
#   * links ~/.local/bin/pml-orchestrator to the venv (unless --no-link, or a different file is already there)
#   * with --systemd: installs the systemd *user* unit (not enabled, not started)
#
# Re-running is safe: the package is upgraded in place, an existing configuration is never overwritten.
# It never touches repositories, worktrees, tmux sessions or other agents.
set -euo pipefail
umask 077

APP="pml-orchestrator"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SOURCE_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
MIN_PY_MINOR=11
UNIT_MARKER="# Pjs Midnight Labs Orchestrator — systemd *user* unit."

API_URL=""
MODE="monitoring"
FROM_PATH=""
GIT_URL=""
GIT_REF=""
PYTHON_BIN="${PYTHON:-python3}"
WANT_SYSTEMD=0
WANT_LINK=1
SKIP_INSTALL=0
DRY_RUN=0

say() { printf '%s\n' "$*"; }
die() {
    printf 'install.sh: error: %s\n' "$*" >&2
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

usage() { sed -n '2,19p' "$0" | sed 's/^# \{0,1\}//'; }

while [ $# -gt 0 ]; do
    case "$1" in
        --api-url) API_URL="${2:-}"; shift 2 ;;
        --mode) MODE="${2:-}"; shift 2 ;;
        --from-path) FROM_PATH="${2:-}"; shift 2 ;;
        --git-url) GIT_URL="${2:-}"; shift 2 ;;
        --git-ref) GIT_REF="${2:-}"; shift 2 ;;
        --python) PYTHON_BIN="${2:-}"; shift 2 ;;
        --systemd) WANT_SYSTEMD=1; shift ;;
        --no-link) WANT_LINK=0; shift ;;
        --skip-install) SKIP_INSTALL=1; shift ;;
        --dry-run) DRY_RUN=1; shift ;;
        -h | --help) usage; exit 0 ;;
        *) die "unknown option: $1 (see --help)" ;;
    esac
done

# ------------------------------------------------------------------ checks

if [ "$(id -u)" -eq 0 ]; then
    die "refusing to install as root. Run this as the unprivileged user that will run the Orchestrator."
fi
[ -n "${HOME:-}" ] && [ -d "$HOME" ] || die "HOME is not set to an existing directory"
case "$HOME" in
    /*) ;;
    *) die "HOME must be an absolute path" ;;
esac
case "$HOME" in
    *'"'* | *\\* | *'#'* | *'&'* | *$'\n'*) die "HOME contains characters that cannot be written safely into the configuration" ;;
esac

case "$MODE" in
    monitoring | hybrid | managed) ;;
    *) die "--mode must be monitoring, hybrid or managed" ;;
esac

if [ -z "$API_URL" ]; then
    die "--api-url is required (for example https://api.example.com)"
fi
case "$API_URL" in
    https://* | http://localhost* | http://127.0.0.1*) ;;
    *) die "--api-url must start with https:// (http is accepted for localhost only)" ;;
esac
case "$API_URL" in
    *[[:space:]]* | *'"'* | *\\* | *'@'* | *'?'* | *'#'* | *'&'*) die "--api-url contains characters that are not allowed" ;;
esac

if [ -n "$GIT_URL" ] || [ -n "$GIT_REF" ]; then
    [ -n "$FROM_PATH" ] && die "use either --from-path or --git-url/--git-ref, not both"
    [ -n "$GIT_URL" ] && [ -n "$GIT_REF" ] || die "--git-url and --git-ref must be given together"
    case "$GIT_URL" in
        https://*) ;;
        *) die "--git-url must be an https:// URL" ;;
    esac
    case "$GIT_URL" in
        *[[:space:]]* | *'@'* | *'#'*) die "--git-url contains characters that are not allowed" ;;
    esac
    if ! printf '%s' "$GIT_REF" | grep -Eq '^([0-9a-f]{40}|v[0-9]+\.[0-9]+\.[0-9]+([.-][0-9A-Za-z.]+)?)$'; then
        die "--git-ref must be a full 40-character commit SHA or a release tag such as v0.5.1 (branches are not pinned)"
    fi
else
    FROM_PATH="${FROM_PATH:-$SOURCE_DIR}"
    [ -f "$FROM_PATH/pyproject.toml" ] || die "no pyproject.toml in $FROM_PATH (point --from-path at the orchestrator/ folder)"
    FROM_PATH="$(cd "$FROM_PATH" && pwd)"
fi

TEMPLATE="$SCRIPT_DIR/templates/$MODE.toml"
[ -f "$TEMPLATE" ] || die "missing template $TEMPLATE"

abs_xdg() {
    # $1 = value of the XDG variable, $2 = fallback under $HOME
    case "${1:-}" in
        /*) printf '%s' "$1" ;;
        *) printf '%s' "$HOME/$2" ;;
    esac
}
DATA_DIR="$(abs_xdg "${XDG_DATA_HOME:-}" .local/share)/$APP"
STATE_DIR="$(abs_xdg "${XDG_STATE_HOME:-}" .local/state)/$APP"
CONFIG_DIR="$(abs_xdg "${XDG_CONFIG_HOME:-}" .config)/$APP"
CONFIG_FILE="$CONFIG_DIR/config.toml"
VENV="$DATA_DIR/venv"
BIN_LINK="$HOME/.local/bin/$APP"
UNIT_DIR="$(abs_xdg "${XDG_CONFIG_HOME:-}" .config)/systemd/user"
UNIT_FILE="$UNIT_DIR/$APP.service"

if [ "$SKIP_INSTALL" -eq 0 ]; then
    command -v "$PYTHON_BIN" >/dev/null 2>&1 || die "Python not found: $PYTHON_BIN (install python3 and python3-venv)"
    if ! "$PYTHON_BIN" -c "import sys; sys.exit(0 if sys.version_info >= (3, $MIN_PY_MINOR) else 1)"; then
        die "Python 3.$MIN_PY_MINOR or newer is required ($PYTHON_BIN is older)"
    fi
    "$PYTHON_BIN" -c "import venv, ensurepip" 2>/dev/null \
        || die "the Python venv module is missing (Debian/Ubuntu/Mint: sudo apt install python3-venv — run that yourself)"
fi

say "Pjs Midnight Labs Orchestrator installer"
say "  mode:        $MODE (job execution stays disabled until you enable it)"
say "  venv:        $VENV"
say "  config:      $CONFIG_FILE"
say "  state:       $STATE_DIR"
if [ -n "$GIT_URL" ]; then
    say "  source:      $GIT_URL @ $GIT_REF"
else
    say "  source:      $FROM_PATH"
fi
[ "$DRY_RUN" -eq 1 ] && say "  (dry run: nothing is changed)"

# ------------------------------------------------------------------ directories

run mkdir -p "$DATA_DIR" "$STATE_DIR" "$CONFIG_DIR"
run chmod 700 "$DATA_DIR" "$STATE_DIR" "$CONFIG_DIR"

# ------------------------------------------------------------------ package

if [ "$SKIP_INSTALL" -eq 1 ]; then
    say "skipping the virtual environment and package installation (--skip-install)"
else
    if [ ! -x "$VENV/bin/python" ]; then
        run "$PYTHON_BIN" -m venv "$VENV"
    fi
    if [ -n "$GIT_URL" ]; then
        SPEC="pjsmidnightlabs-orchestrator @ git+$GIT_URL@$GIT_REF#subdirectory=orchestrator"
    else
        SPEC="$FROM_PATH"
    fi
    run "$VENV/bin/python" -m pip install --quiet --disable-pip-version-check --upgrade --force-reinstall --no-deps "$SPEC"
    if [ "$DRY_RUN" -eq 0 ]; then
        "$VENV/bin/pml-orchestrator" --version
    fi
fi

# ------------------------------------------------------------------ configuration (never overwritten)

if [ -e "$CONFIG_FILE" ]; then
    say "configuration exists, left unchanged: $CONFIG_FILE"
else
    say "writing $CONFIG_FILE from the $MODE template (execution disabled)"
    if [ "$DRY_RUN" -eq 0 ]; then
        tmp="$(mktemp "$CONFIG_DIR/.config.toml.XXXXXX")"
        sed -e "s#@API_URL@#$API_URL#g" -e "s#@HOME@#$HOME#g" "$TEMPLATE" >"$tmp"
        chmod 600 "$tmp"
        # Refuse to install a template that would enable execution (defence in depth).
        if grep -Eq '^[[:space:]]*enabled[[:space:]]*=[[:space:]]*true' <(sed -n '/^\[execution\]/,/^\[/p' "$tmp"); then
            rm -f "$tmp"
            die "template $TEMPLATE enables execution; refusing"
        fi
        mv -n "$tmp" "$CONFIG_FILE"
        rm -f "$tmp"
    fi
fi

# ------------------------------------------------------------------ ~/.local/bin link

if [ "$WANT_LINK" -eq 1 ] && [ "$SKIP_INSTALL" -eq 0 ]; then
    if [ -L "$BIN_LINK" ] && [ "$(readlink "$BIN_LINK")" = "$VENV/bin/$APP" ]; then
        say "link exists: $BIN_LINK"
    elif [ -e "$BIN_LINK" ] || [ -L "$BIN_LINK" ]; then
        say "note: $BIN_LINK already exists and is not ours; left unchanged (use $VENV/bin/$APP)"
    else
        run mkdir -p "$HOME/.local/bin"
        run ln -s "$VENV/bin/$APP" "$BIN_LINK"
    fi
fi

# ------------------------------------------------------------------ systemd user unit (optional)

if [ "$WANT_SYSTEMD" -eq 1 ]; then
    UNIT_SRC="$SOURCE_DIR/systemd/$APP.service"
    [ -f "$UNIT_SRC" ] || die "missing unit template $UNIT_SRC"
    if [ -e "$UNIT_FILE" ] && ! grep -qF "$UNIT_MARKER" "$UNIT_FILE"; then
        say "note: $UNIT_FILE exists and was not written by this installer; left unchanged"
    else
        run mkdir -p "$UNIT_DIR"
        run cp "$UNIT_SRC" "$UNIT_FILE"
        run chmod 644 "$UNIT_FILE"
        if command -v systemctl >/dev/null 2>&1 && [ -d /run/systemd/system ]; then
            run systemctl --user daemon-reload || say "note: 'systemctl --user daemon-reload' failed; run it yourself"
        else
            say "note: systemd is not running here; the unit file was written but not loaded"
        fi
        say "systemd user unit installed (not enabled). After registering: systemctl --user enable --now $APP"
    fi
fi

# ------------------------------------------------------------------ next steps

say ""
say "Done. Next steps:"
say "  1. Review $CONFIG_FILE (execution.enabled = false)"
say "  2. $APP config validate"
say "  3. Create an enrollment token on the website (Infrastructure > Add host), then: $APP register --token-stdin"
say "  4. $APP doctor   (add --check-auth to run the providers' official auth status commands)"
say "  5. $APP start    (or: systemctl --user enable --now $APP)"
