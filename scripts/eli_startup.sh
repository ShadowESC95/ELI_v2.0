#!/usr/bin/env bash
# ELI Pro startup entrypoint.
# Installs when needed, optionally restores GitHub model/voice assets, then launches ELI.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# shellcheck disable=SC1091
source "$ROOT/scripts/eli_isolate_env.sh"
eli_isolate_env "$ROOT"
VENV="$ROOT/.venv"
PY="$VENV/bin/python"
REPO="${GITHUB_REPOSITORY:-ShadowESC95/ELI_v2.0}"
TAG="${ELI_ASSET_RELEASE_TAG:-local-assets-v2.1}"
RUN_SETUP="auto"
RESTORE_ASSETS=0
TRACE=0
SAFE_MODE=0
LOG_TO_FILE=1
APP_ARGS=()

usage() {
  cat <<EOF_USAGE
Usage: scripts/eli_startup.sh [options] [-- ELI_ARGS...]

Options:
  --setup                 Force setup before launch.
  --no-setup              Do not run setup automatically.
  --with-github-assets    Restore model/voice assets from GitHub Release before launch.
  --repo OWNER/REPO       Asset repo. Default: $REPO
  --tag TAG               Asset release tag. Default: $TAG
  --trace                 Enable ELI_PIPELINE_TRACE=1.
  --safe-mode             Start with nothing running on its own (ELI_SAFE_MODE=1): no daemon,
                          loop or scheduler, no plugin code, no jobs or reminders from
                          earlier sessions. What you start in the session still runs; MCP
                          servers start only when a tool is used.
  --no-log                Do not tee startup output to artifacts/startup/logs.
  -h, --help              Show help.

Examples:
  scripts/eli_startup.sh
  scripts/eli_startup.sh --setup --with-github-assets
  scripts/eli_startup.sh --trace -- --setup
EOF_USAGE
}

while [ "$#" -gt 0 ]; do
  case "$1" in
    --setup) RUN_SETUP="force" ;;
    --no-setup) RUN_SETUP="never" ;;
    --with-github-assets) RESTORE_ASSETS=1 ;;
    --repo)
      shift
      REPO="${1:?--repo requires OWNER/REPO}"
      ;;
    --tag)
      shift
      TAG="${1:?--tag requires a value}"
      ;;
    --trace) TRACE=1 ;;
    --safe-mode) SAFE_MODE=1 ;;
    --no-log) LOG_TO_FILE=0 ;;
    -h|--help)
      usage
      exit 0
      ;;
    --)
      shift
      APP_ARGS+=("$@")
      break
      ;;
    *)
      APP_ARGS+=("$1")
      ;;
  esac
  shift
done

if [ "$TRACE" -eq 1 ]; then
  export ELI_PIPELINE_TRACE=1
fi
if [ "$SAFE_MODE" -eq 1 ]; then
  # Read by eli.core.config.safe_mode(): every background starter asks background_start_allowed().
  export ELI_SAFE_MODE=1
fi
# Paths already pinned by eli_isolate_env — reaffirm after option parsing.
eli_isolate_env "$ROOT"
# GNOME/KDE often set QT_STYLE_OVERRIDE=adwaita — PySide6 only ships Fusion/Windows.
unset QT_STYLE_OVERRIDE 2>/dev/null || true
cd "$ROOT"

need_setup=0
if [ "$RUN_SETUP" = "force" ]; then
  need_setup=1
elif [ "$RUN_SETUP" = "auto" ] && [ ! -x "$PY" ]; then
  need_setup=1
fi

if [ "$need_setup" -eq 1 ]; then
  echo "[startup] running unified setup (eli_setup → GUI wizard when available)"
  bash "$ROOT/scripts/eli_setup.sh"
fi

if [ ! -x "$PY" ]; then
  echo "[startup] missing virtualenv python: $PY" >&2
  echo "[startup] run: bash scripts/eli_setup.sh   (or ./ELI_Setup.sh)" >&2
  exit 1
fi
eli_env_ready "$ROOT" || exit 1

# An engine that does not start on this computer is installed again: ELI's own build, or its source compiled here.
if ! "$PY" -m eli.core.llama_cpu_compat smoke >/dev/null 2>&1 && ! "$PY" "$ROOT/scripts/eli_env.py" llama "$ROOT"; then
  echo "[startup] no inference engine runs here (see above): ELI starts without a local model" >&2
fi

# After any setup this run did: on a fresh extract setup is what makes the Python the restore runs on.
if [ "$RESTORE_ASSETS" -eq 1 ]; then
  echo "[startup] restoring GitHub model/voice assets from $REPO@$TAG"
  "$PY" "$ROOT/scripts/restore_github_asset_files.py" --repo "$REPO" --tag "$TAG"
fi

if [ "$LOG_TO_FILE" -eq 1 ]; then
  LOG_DIR="$ROOT/artifacts/startup/logs"
  mkdir -p "$LOG_DIR"
  LOG_FILE="$LOG_DIR/eli_startup_$(date +%Y%m%d_%H%M%S).log"
  echo "[startup] log: $LOG_FILE"
  set +e
  "$PY" -m eli ${APP_ARGS[@]+"${APP_ARGS[@]}"} 2>&1 | tee -a "$LOG_FILE"
  status=${PIPESTATUS[0]}
  set -e
  # Ensure the shell prompt returns immediately after GUI exit (no stray wait).
  printf '\n'
  exit "$status"
fi

exec "$PY" -m eli ${APP_ARGS[@]+"${APP_ARGS[@]}"}
