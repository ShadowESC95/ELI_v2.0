#!/usr/bin/env bash
# ELI v2.0 — Linux / macOS installer
# Usage: bash install.sh [--cpu-only] [--skip-torch] [--yes] [--latest]
#                        [--auto-model | --choose-model | --model=KEY | --no-model]
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV="$SCRIPT_DIR/.venv"
# The Python this install is built with. PYTHON=... decides when given; otherwise the installed
# Python the most of ELI's packages come ready-made for (scripts/eli_env.py pick).
if [ -z "${PYTHON:-}" ]; then
    _boot_py="$(command -v python3 2>/dev/null || command -v python 2>/dev/null || true)"
    if [ -n "$_boot_py" ] && [ -f "$SCRIPT_DIR/scripts/eli_env.py" ]; then
        PYTHON="$("$_boot_py" "$SCRIPT_DIR/scripts/eli_env.py" pick || true)"
    fi
    PYTHON="${PYTHON:-python3}"
fi
export ELI_PROJECT_ROOT="$SCRIPT_DIR"
export ELI_DATA_DIR="${ELI_DATA_DIR:-$SCRIPT_DIR/artifacts}"
export ELI_CONFIG_DIR="${ELI_CONFIG_DIR:-$SCRIPT_DIR/config}"
export ELI_MODELS_DIR="${ELI_MODELS_DIR:-$SCRIPT_DIR/models}"
export ELI_CACHE_DIR="${ELI_CACHE_DIR:-$SCRIPT_DIR/cache}"
export PYTHONPATH="$SCRIPT_DIR${PYTHONPATH:+:$PYTHONPATH}"
CPU_ONLY=0       # --cpu-only or ELI_INSTALL_CPU_ONLY=1; an install is otherwise for the graphics card here
case "${ELI_INSTALL_CPU_ONLY:-}" in 1|true|TRUE|True|yes|YES|on|ON) CPU_ONLY=1 ;; esac
SKIP_TORCH=0
USE_LATEST=0     # default: install the frozen lock (reproducible). --latest = version ranges.
ASSUME_YES=0     # --yes/-y: no prompts, use detected defaults (CI / piped installs)
FETCH_MODEL=""   # --model=KEY or --auto-model: download a model after install
NO_MODEL=0       # --no-model: never download a model

for arg in "$@"; do
    case "$arg" in
        --cpu-only)    CPU_ONLY=1 ;;
        --gpu|--install-cuda|--cuda) CPU_ONLY=0 ;;   # what an install does anyway: nothing has to be there first
        --skip-torch)  SKIP_TORCH=1 ;;
        --latest)      USE_LATEST=1 ;;
        --yes|-y)      ASSUME_YES=1 ;;
        --auto-model|--auto) FETCH_MODEL="--auto" ;;
        --choose-model|--choose) FETCH_MODEL="--choose" ;;
        --model=*)     FETCH_MODEL="${arg#*=}" ;;
        --no-model)    NO_MODEL=1 ;;
    esac
done
[ -t 0 ] || ASSUME_YES=1   # not a TTY (piped install) → never block on prompts
# Non-interactive: VRAM-sized default chat model unless --no-model.
if [ "$ASSUME_YES" -eq 1 ] && [ "$NO_MODEL" -eq 0 ] && [ -z "$FETCH_MODEL" ]; then
    FETCH_MODEL="--auto"
fi

# ── colours + log helpers (only when stdout is a terminal) ───────────────────
if [ -t 1 ]; then
    B=$'\033[1m'; D=$'\033[2m'; R=$'\033[0m'
    GRN=$'\033[32m'; YEL=$'\033[33m'; CYN=$'\033[36m'; REDC=$'\033[31m'; MAG=$'\033[35m'
else
    B=; D=; R=; GRN=; YEL=; CYN=; REDC=; MAG=
fi
ok(){   echo "${GRN}[OK]${R} $*"; }
info(){ echo "${CYN}[..]${R} $*"; }
warn(){ echo "${YEL}[WARN]${R} $*"; }
section(){ echo; echo "${B}${MAG}━━━ $* ━━━${R}"; }
# Machine-readable progress for the GUI installer (eli.setup.unified_installer).
eli_progress(){ echo "[ELI-PROGRESS] phase=$1 pct=$2 msg=${*:3}"; }

attempt_build_prereqs() {
    # The install compiles PyAudio (and llama.cpp on some CPUs): needs a compiler, Python's
    # headers, PortAudio's, and on Debian/Ubuntu python3-venv. A stock desktop has none.
    # The window needs the system's graphics libraries, which a server or container lacks.
    # Add what is missing when that takes no password, else print the one command.
    if [ "$OS" = "Darwin" ]; then
        # PyAudio (voice input) has no ready-made build for macOS: pip compiles it against PortAudio.
        # Homebrew's portaudio came only with the runtime tools, after the dependencies, so without
        # one already there every Mac was installed with no voice input.
        if command -v brew &>/dev/null && ! brew list --versions portaudio >/dev/null 2>&1; then
            brew install portaudio >/dev/null 2>&1 && echo "[OK] PortAudio (brew), for voice input" \
                || warn "brew install portaudio failed; voice input needs it: brew install portaudio, then re-run"
        elif ! command -v brew &>/dev/null; then
            warn "No Homebrew: voice input needs PortAudio (https://brew.sh, then: brew install portaudio)"
        fi
        return 0
    fi
    local missing=() m pkgs="" cmd="" pyv
    "$PYTHON" -c "import venv, ensurepip" >/dev/null 2>&1 || missing+=(venv)
    "$PYTHON" -c "import os, sys, sysconfig; sys.exit(0 if os.path.exists(os.path.join(sysconfig.get_paths()['include'], 'Python.h')) else 1)" >/dev/null 2>&1 || missing+=(headers)
    command -v cc &>/dev/null || command -v gcc &>/dev/null || command -v clang &>/dev/null || missing+=(compiler)
    [ -f /usr/include/portaudio.h ] || [ -f /usr/local/include/portaudio.h ] || missing+=(portaudio)
    # what the window loads from the system
    "$PYTHON" -c "import ctypes.util, sys; sys.exit(0 if all(ctypes.util.find_library(n) for n in ('glib-2.0', 'gthread-2.0', 'GL', 'EGL', 'xkbcommon-x11', 'xcb-cursor')) else 1)" >/dev/null 2>&1 || missing+=(gui)
    [ "${#missing[@]}" -eq 0 ] && return 0
    pyv="$("$PYTHON" -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
    for m in ${missing[@]+"${missing[@]}"}; do
        if command -v apt-get &>/dev/null; then
            cmd="apt-get install -y"
            case "$m" in venv) pkgs+=" python${pyv}-venv" ;; headers) pkgs+=" python${pyv}-dev" ;;
                         compiler) pkgs+=" build-essential" ;; portaudio) pkgs+=" portaudio19-dev" ;;
                         gui) pkgs+=" libglib2.0-0 libgl1 libegl1 libxkbcommon-x11-0 libxcb-cursor0 libxcb-icccm4 libxcb-image0 libxcb-keysyms1 libxcb-render-util0 libxcb-shape0" ;; esac
        elif command -v dnf &>/dev/null; then
            cmd="dnf install -y"
            case "$m" in headers) pkgs+=" python3-devel" ;; compiler) pkgs+=" gcc-c++ make" ;; portaudio) pkgs+=" portaudio-devel" ;;
                         gui) pkgs+=" glib2 mesa-libGL mesa-libEGL libxkbcommon-x11 xcb-util-cursor xcb-util-wm xcb-util-image xcb-util-keysyms xcb-util-renderutil" ;; esac
        elif command -v pacman &>/dev/null; then
            cmd="pacman -S --noconfirm --needed"
            case "$m" in compiler) pkgs+=" base-devel" ;; portaudio) pkgs+=" portaudio" ;;
                         gui) pkgs+=" glib2 libglvnd mesa libxkbcommon-x11 xcb-util-cursor xcb-util-wm xcb-util-image xcb-util-keysyms xcb-util-renderutil" ;; esac
        elif command -v zypper &>/dev/null; then
            cmd="zypper --non-interactive install"
            case "$m" in headers) pkgs+=" python3-devel" ;; compiler) pkgs+=" gcc-c++ make" ;; portaudio) pkgs+=" portaudio-devel" ;;
                         gui) pkgs+=" libglib-2_0-0 libgobject-2_0-0 libgio-2_0-0 libgmodule-2_0-0 libgthread-2_0-0 Mesa-libGL1 Mesa-libEGL1 libxkbcommon-x11-0 libxcb-cursor0 libxcb-icccm4 libxcb-image0 libxcb-keysyms1 libxcb-render-util0" ;; esac
        elif command -v apk &>/dev/null; then
            cmd="apk add"
            case "$m" in headers) pkgs+=" python3-dev" ;; compiler) pkgs+=" build-base" ;; portaudio) pkgs+=" portaudio-dev" ;;
                         gui) pkgs+=" glib mesa-gl mesa-egl libxkbcommon-x11 xcb-util-cursor xcb-util-wm xcb-util-image xcb-util-keysyms xcb-util-renderutil" ;; esac
        fi
    done
    if [ -n "$pkgs" ]; then
        info "This system lacks what the install builds with:${pkgs}"
        local run="" as=""
        [ "${cmd%% *}" = "apt-get" ] && as="env DEBIAN_FRONTEND=noninteractive "
        if [ "$(id -u)" -eq 0 ]; then run="${as}${cmd}"; elif sudo -n true 2>/dev/null; then run="sudo ${as}${cmd}"; fi
        if [ -n "$run" ]; then
            if $run $pkgs >/dev/null 2>&1; then
                ok "Added:${pkgs}"
                return 0
            fi
            # no package lists yet on a fresh system: refresh once, then show the attempt
            [ "${cmd%% *}" = "apt-get" ] && ${run%% install*} update >/dev/null 2>&1 || true
            if $run $pkgs; then
                ok "Added:${pkgs}"
                return 0
            fi
            warn "Could not add them (see above)."
        else
            warn "Run:  sudo $cmd$pkgs"
            warn "Then run this installer again. Without them voice input, the window or (on some CPUs) the inference engine will be missing."
        fi
    fi
    # no venv support: nothing below can run
    case " ${missing[*]-} " in *" venv "*)
        "$PYTHON" -c "import venv, ensurepip" >/dev/null 2>&1 || {
            echo "[ERROR] Python ${pyv} on this system cannot create an environment: its venv part is packaged separately and is not installed. Install it and run this installer again."
            exit 1; } ;;
    esac
    return 0
}

attempt_runtime_tools() {
    # Desktop-control + media-playback tools ELI uses at runtime. Best-effort: uses
    # the system package manager when sudo is available, else prints the command.
    # yt-dlp goes into ELI's bundled Python (pip) so "play X" works without a
    # separate user-managed virtualenv. Also installs clipboard backends.
    echo "[..] Installing runtime tools (media + desktop control + OCR + audio)..."
    _pip install --quiet yt-dlp 2>/dev/null && echo "[OK] yt-dlp (bundled Python)" \
        || echo "     pip install yt-dlp   (direct media playback)"
    # Per-manager package names differ. tesseract = OCR (screen reading); portaudio = mic
    # (voice input); ffmpeg = media + whisper; libnotify = notifications; xclip/wl-clipboard
    # = clipboard; mpv/playerctl = media; wmctrl/xdotool/scrot = desktop control + screenshot.
    # Package names differ per manager, and so do their contents:
    #   • Debian's tesseract-ocr pulls English data; Arch's tesseract and Fedora's
    #     ship NO language data, so OCR silently reads nothing without the -data/
    #     -langpack package.
    #   • grim + slurp are the Wayland screenshot path (os_controller uses them).
    #     Wayland is the default on Arch/Hyprland and modern GNOME, so without
    #     these, screenshots fail on a stock install.
    local APT="mpv playerctl wmctrl xdotool ydotool scrot grim slurp ffmpeg xclip wl-clipboard tesseract-ocr at-spi2-core libatspi2.0-0 portaudio19-dev libnotify-bin"
    local DNF="mpv playerctl wmctrl xdotool ydotool scrot grim slurp ffmpeg xclip wl-clipboard tesseract tesseract-langpack-eng at-spi2-core portaudio-devel libnotify"
    local PAC="mpv playerctl wmctrl xdotool ydotool scrot grim slurp ffmpeg xclip wl-clipboard tesseract tesseract-data-eng at-spi at-spi2-core portaudio libnotify"
    local ZYP="mpv playerctl wmctrl xdotool ydotool scrot grim slurp ffmpeg xclip wl-clipboard tesseract-ocr tesseract-ocr-traineddata-english at-spi2-core portaudio-devel libnotify-tools"
    local BREW="mpv playerctl ffmpeg tesseract portaudio"
    if [ "$OS" = "Darwin" ]; then
        if command -v brew &>/dev/null; then brew install $BREW 2>/dev/null || true; echo "[OK] runtime tools (brew)"
        else echo "     brew install $BREW   (media + OCR + audio)"; fi
        return 0
    fi
    if command -v apt-get &>/dev/null; then
        if sudo -n true 2>/dev/null; then sudo apt-get install -y $APT 2>/dev/null && echo "[OK] runtime tools (apt)"
        else echo "     Run: sudo apt-get install -y $APT"; fi
    elif command -v dnf &>/dev/null; then
        if sudo -n true 2>/dev/null; then sudo dnf install -y $DNF 2>/dev/null && echo "[OK] runtime tools (dnf)"
        else echo "     Run: sudo dnf install -y $DNF"; fi
    elif command -v pacman &>/dev/null; then
        # -S on an already-installed package is not an error, but --needed skips
        # the pointless reinstall on a rolling distro where most of this is present.
        if sudo -n true 2>/dev/null; then sudo pacman -S --noconfirm --needed $PAC 2>/dev/null && echo "[OK] runtime tools (pacman)"
        else echo "     Run: sudo pacman -S --needed $PAC"; fi
    elif command -v zypper &>/dev/null; then
        if sudo -n true 2>/dev/null; then sudo zypper --non-interactive install $ZYP 2>/dev/null && echo "[OK] runtime tools (zypper)"
        else echo "     Run: sudo zypper install $ZYP"; fi
    elif command -v apk &>/dev/null; then
        if sudo -n true 2>/dev/null; then sudo apk add $PAC 2>/dev/null && echo "[OK] runtime tools (apk)"
        else echo "     Run: sudo apk add $PAC"; fi
    elif command -v xbps-install &>/dev/null; then
        if sudo -n true 2>/dev/null; then sudo xbps-install -y $PAC 2>/dev/null && echo "[OK] runtime tools (xbps)"
        else echo "     Run: sudo xbps-install $PAC"; fi
    else
        echo "     Install (media + desktop control + OCR + audio): $APT"
    fi
    return 0
}

echo "${B}${CYN}╔══════════════════════════════════════════════╗${R}"
echo "${B}${CYN}║  ELI v2.0 · Installer                         ║${R}"
echo "${B}${CYN}║  ${R}${D}100% local · private · offline-by-default${R}${B}${CYN}    ║${R}"
echo "${B}${CYN}╚══════════════════════════════════════════════╝${R}"

# Detect Python
if ! command -v "$PYTHON" &>/dev/null; then
    echo "${REDC}[ERROR]${R} No Python 3 found. Install one from python.org."
    exit 1
fi
PY_VER=$("$PYTHON" -c "import sys; print(sys.version_info[:2])")
OS="$(uname -s)"

# ── System report — full info BEFORE we touch anything ───────────────────────
section "Your system"
eli_progress system 5 "Scanning hardware"
ok "Python      ${B}$("$PYTHON" --version 2>&1)${R}"
ok "Platform    ${B}${OS}${R} ($(uname -m 2>/dev/null || echo '?'))"
while IFS= read -r _line; do ok "$_line"; done \
    < <("$PYTHON" "$SCRIPT_DIR/scripts/eli_env.py" hardware 2>/dev/null || true)

# ── Plan — what is about to happen ───────────────────────────────────────────
section "Plan"
echo "  • engine          : ${B}$([ "$CPU_ONLY" -eq 1 ] && echo 'for the processor only' || echo 'for the processor and graphics card here')${R}"
echo "  • dependencies    : ${B}$([ "$USE_LATEST" -eq 1 ] && echo 'latest ranges' || echo 'frozen lock (reproducible)')${R}"
echo "  • a model         : ${B}$([ "$NO_MODEL" -eq 1 ] && echo 'skip (add one later)' || echo 'offered after install')${R}"
echo "  • data            : ${B}offline-by-default${R}, fresh local databases"

if [ "$ASSUME_YES" -eq 0 ]; then
    echo
    _ans=""; read -r -p "  Proceed? [${B}Y${R}/n]  " _ans || true
    case "${_ans:-Y}" in [Nn]*) echo "Aborted — nothing changed."; exit 0 ;; esac
    if [ "$NO_MODEL" -eq 0 ] && [ -z "$FETCH_MODEL" ]; then
        _m=""; read -r -p "  Choose model(s) to download now? [${B}Y${R}/n]  " _m || true
        # --choose opens a multi-select menu (pick any number, or 'auto'/'all'/'none').
        # Declining here skips only the (large) CHAT model — it must NOT set
        # NO_MODEL, or the tiny REQUIRED embedder (nomic, ~85 MB; memory/RAG can't
        # work without it) is skipped too. NO_MODEL stays reserved for the explicit
        # `--no-model` CLI flag (a deliberate fully-offline install).
        # Saying Y opens the full catalog picker (--choose); decline skips chat model only.
        case "${_m:-n}" in [Yy]*) FETCH_MODEL="--choose" ;; *) FETCH_MODEL="" ;; esac
    fi
fi

attempt_build_prereqs

# Create venv. A venv is machine- and path-specific (its bin/ scripts hard-code an
# absolute python path in their shebang), so one copied from another machine — or from
# the build host, or left over in the extract folder — will "exist" but its python/pip
# cannot execute ("required file not found"). Validate it actually runs; rebuild if not.
_venv_ok() {
    [ -x "$VENV/bin/python" ] \
        && "$VENV/bin/python" -c "import sys" >/dev/null 2>&1 \
        && "$VENV/bin/python" -m pip --version >/dev/null 2>&1 \
        && "$PYTHON" "$SCRIPT_DIR/scripts/eli_env.py" status "$SCRIPT_DIR" >/dev/null 2>&1
}
# An environment whose Python was replaced by a system upgrade can often be pointed back at
# an interpreter of its own version with nothing reinstalled. Try that before rebuilding.
if [ -d "$VENV" ] && ! _venv_ok; then
    "$PYTHON" "$SCRIPT_DIR/scripts/eli_env.py" repair "$SCRIPT_DIR" 2>/dev/null || true
fi
if [ -d "$VENV" ] && _venv_ok; then
    echo "[OK] Virtual environment already exists."
else
    if [ -d "$VENV" ]; then
        echo "[..] Existing .venv no longer matches this system (moved, copied, or the system Python changed) — rebuilding..."
        rm -rf "$VENV"
    else
        echo "[..] Creating virtual environment..."
    fi
    # Debian/Ubuntu ship Python without venv; the helper adds it or says the command.
    "$PYTHON" "$SCRIPT_DIR/scripts/eli_env.py" create "$SCRIPT_DIR"
fi
eli_progress venv 12 "Virtual environment ready"

PYTHON_VENV="$VENV/bin/python"
_pip() { "$PYTHON_VENV" -m pip "$@"; }

echo "[..] Upgrading pip..."
# Always invoke pip via the venv python — bin/pip shebangs break when a .venv is
# copied from another machine/path even though bin/python still runs.
_pip install --quiet --upgrade pip wheel
# torch wheels currently require setuptools<82; cap before PyTorch install.
_pip install --quiet 'setuptools>=68,<82'

# Optional bundled wheels (Windows portable always; Linux portable may include CPU torch fallback).
_WHEELHOUSE=""
for _wh in "$SCRIPT_DIR/wheelhouse" "$SCRIPT_DIR/dist/wheelhouse"; do
    if [ -d "$_wh" ] && compgen -G "$_wh/*.whl" > /dev/null 2>&1; then
        _WHEELHOUSE="$_wh"
        break
    fi
done
_PIP_LINKS=()
if [ -n "$_WHEELHOUSE" ]; then
    echo "[OK] Bundled wheelhouse: $_WHEELHOUSE"
    _PIP_LINKS=(--find-links "$_WHEELHOUSE" --prefer-binary)
fi

# PyTorch, for the wake word, speech, natural voices and pictures. The language model does not use it.
if [ "$SKIP_TORCH" -eq 0 ]; then
    eli_progress torch 20 "Installing PyTorch"
    "$PYTHON_VENV" "$SCRIPT_DIR/scripts/eli_env.py" torch "$SCRIPT_DIR" $([ "$CPU_ONLY" -eq 1 ] && echo cpu) \
        ${_PIP_LINKS[@]+"${_PIP_LINKS[@]}"} || warn "Continuing without PyTorch."
fi

# The inference engine (scripts/eli_env.py llama): ELI's own build for this system, or its source compiled here.
eli_progress llama 30 "Installing the inference engine"
LLAMA_OK=1
"$PYTHON" "$SCRIPT_DIR/scripts/eli_env.py" llama "$SCRIPT_DIR" --quiet $([ "$CPU_ONLY" -eq 1 ] && echo --cpu-only) || LLAMA_OK=0

# Install ELI v2.0 wheel (or editable from source checkout)
# NOT --quiet: this step resolves the full dependency tree (torch, PySide6, faiss, …)
# and can take several minutes. Suppressing output made it look frozen, so users killed
# it here — before the requirements install below (which brings in PySide6) ever ran,
# leaving a GUI-less venv ("please install PySide6"). Show progress instead.
eli_progress llama 50 "Inference engine ready"
eli_progress eli 55 "Installing ELI core package"
echo "[..] Installing ELI v2.0 (editable) — resolving dependencies, this can take a few minutes..."
WHEEL=""
# Pick the HIGHEST version wheel (sort -V), not the first — a plain glob returns the
# oldest first, which would install a stale version if several wheels are present.
# || true: a clone has no wheel, and ls failing under pipefail ended the install silently.
WHEEL="$(ls "$SCRIPT_DIR"/dist/eli_v2_0-*.whl 2>/dev/null | sort -V | tail -1 || true)"
# Install ELI EDITABLE from the source tree, so the tree is the SINGLE runtime authority
# (site-packages links to it — nothing shadows a duplicate wheel copy; the launchers'
# PYTHONPATH becomes redundant belt-and-suspenders). Fall back to the bundled wheel only
# if an editable install can't be created on this machine. The `|| true` keeps `set -e`
# from aborting the install if neither path succeeds — the pinned requirements install
# below is the real dependency gate and still runs.
# The requirements file. Default = the FROZEN LOCK (exact known-good versions captured from a
# working venv) for reproducible installs; --latest uses ranges.
if [ "$OS" = "Darwin" ]; then
    REQ="$SCRIPT_DIR/requirements-macos.txt"
elif [ "$USE_LATEST" -eq 0 ] && [ -f "$SCRIPT_DIR/requirements.lock.txt" ]; then
    REQ="$SCRIPT_DIR/requirements.lock.txt"
else
    REQ="$SCRIPT_DIR/requirements.txt"
fi
# The lock bounds this install too. Without it pip took the newest of everything here and the
# lock replaced it below: the newest Qt's add-on packages stayed behind, built for a Qt no
# longer installed. A Mac's own file names ranges, and the lock bounds them too: an Intel Mac was given
# packages with no ready-made build for one (cryptography, zeroconf) and needed compilers for them.
# Where the lock cannot be met on this Python, as before.
_LOCKED=()
[ "$USE_LATEST" -eq 0 ] && [ -f "$SCRIPT_DIR/requirements.lock.txt" ] && _LOCKED=(-c "$SCRIPT_DIR/requirements.lock.txt")
# [full] includes the llm extra, which asks for exactly ELI's llama-cpp-python: with that build not
# installed above, pip looks for it on PyPI, finds no such version and installs nothing of the set.
# Then the rest of [full] is installed (eli_env.py extras), as install.ps1 does.
_ELI_TARGET=".[full]"
if [ "$LLAMA_OK" -eq 0 ]; then
    _rest="$("$PYTHON" "$SCRIPT_DIR/scripts/eli_env.py" extras "$SCRIPT_DIR" --without llm 2>/dev/null || true)"
    _ELI_TARGET=".${_rest:+[$_rest]}"
fi
if ! ( cd "$SCRIPT_DIR" && _pip install -e "$_ELI_TARGET" ${_LOCKED[@]+"${_LOCKED[@]}"} ) \
   && ! ( cd "$SCRIPT_DIR" && _pip install -e "$_ELI_TARGET" ); then
    # pip installs a set all or nothing. Install ELI itself; its dependencies follow below.
    echo "[!] ELI and its full dependency set did not install together; installing ELI itself, then the dependencies."
    ( cd "$SCRIPT_DIR" && _pip install -e . --no-deps ) \
        || { [ -n "$WHEEL" ] && _pip install --no-deps "${WHEEL}"; } || true
fi

# Install remaining runtime requirements.
eli_progress eli 62 "Installing locked dependencies"
echo "[..] Installing dependencies from $(basename "$REQ")$([ "$REQ" = "$SCRIPT_DIR/requirements.lock.txt" ] && echo ' (frozen, reproducible)')..."
# ${_PIP_LINKS[@]} points pip at the bundled wheelhouse (--find-links) when the release
# shipped one, so a full-wheelhouse build installs with zero network; otherwise it's empty.
#
# The lock pins versions captured on ONE python/distro. Where a pin has no build, or one
# package fails to compile, pip installs none of the set (GUI toolkit included). The lock is
# a nicety, not a requirement: fall back to the RANGES, as a set, then one at a time.
if ! _pip install ${_PIP_LINKS[@]+"${_PIP_LINKS[@]}"} ${_LOCKED[@]+"${_LOCKED[@]}"} -r "$REQ" --quiet --ignore-installed; then
    RANGES="$SCRIPT_DIR/requirements-full.txt"
    { [ "$OS" != "Darwin" ] && [ -f "$RANGES" ]; } || RANGES="$REQ"
    warn "The dependency set did not install as a whole on $("$PYTHON_VENV" -V 2>&1)."
    [ "$RANGES" = "$REQ" ] || warn "Retrying with version ranges ($(basename "$RANGES"))."
    if [ "$RANGES" = "$REQ" ] || ! _pip install ${_PIP_LINKS[@]+"${_PIP_LINKS[@]}"} -r "$RANGES" --quiet; then
        warn "Installing the requirements one at a time; this takes a few minutes longer."
        "$PYTHON" "$SCRIPT_DIR/scripts/eli_env.py" install-each "$SCRIPT_DIR" "$RANGES" ${_PIP_LINKS[@]+"${_PIP_LINKS[@]}"} \
            || warn "Some packages could not be installed (named above). ELI runs without them; what uses them is unavailable."
    fi
fi

# Make launchers executable
chmod +x "$SCRIPT_DIR/eli.sh" 2>/dev/null || true

# ── Seed a clean local config from the template (never overwrite) ─────────────
# A fresh clone has no config/settings.json (it is gitignored and per-user).
# Seed one from the clean template so first launch is offline-by-default with
# the setup wizard enabled. Existing config is left untouched.
SETTINGS="$SCRIPT_DIR/config/settings.json"
TEMPLATE="$SCRIPT_DIR/config/templates/settings.template.json"
if [ ! -f "$SETTINGS" ] && [ -f "$TEMPLATE" ]; then
    mkdir -p "$SCRIPT_DIR/config"
    cp "$TEMPLATE" "$SETTINGS"
    echo "[OK] Seeded clean config: config/settings.json (offline, wizard enabled)"
elif [ -f "$SETTINGS" ]; then
    echo "[OK] Existing config/settings.json kept."
fi

# Models dir exists so first-boot can drop/download a model into it.
mkdir -p "$SCRIPT_DIR/models"

# Local copy of the desktop icon under blueprints/ (PDF-only in git; icon lives in packaging/)
_ICON_SRC="$SCRIPT_DIR/packaging/desktop/Eli_Icon.png"
_ICON_DST="$SCRIPT_DIR/blueprints/Eli_Icon.png"
if [ -f "$_ICON_SRC" ]; then
    mkdir -p "$SCRIPT_DIR/blueprints"
    cp "$_ICON_SRC" "$_ICON_DST" 2>/dev/null || true
fi

# ── Runtime tools (media playback + desktop control) ─────────────────────────
attempt_runtime_tools || true

# ── Seed blank DB templates when artifacts/db is empty (schema-only, no personal data) ─
TEMPLATE_DB_DIR="$SCRIPT_DIR/config/templates/db"
ARTIFACT_DB_DIR="$SCRIPT_DIR/artifacts/db"
if [ -d "$TEMPLATE_DB_DIR" ]; then
    mkdir -p "$ARTIFACT_DB_DIR"
    if [ -z "$(find "$ARTIFACT_DB_DIR" -maxdepth 1 -name '*.sqlite3' -print -quit 2>/dev/null)" ]; then
        cp "$TEMPLATE_DB_DIR"/*.sqlite3 "$ARTIFACT_DB_DIR"/ 2>/dev/null || true
        if [ -n "$(find "$ARTIFACT_DB_DIR" -maxdepth 1 -name '*.sqlite3' -print -quit 2>/dev/null)" ]; then
            echo "[OK] Seeded blank database templates from config/templates/db/"
        fi
    fi
fi

# ── Initialise data directories + FULL database architecture (idempotent) ────
# Build EVERY store + table up front (user/agent/system_index/coding_memory) so a
# fresh install runs at full efficiency with nothing for the user to fix — yet it
# stays a true blank slate: schema only, ZERO personal memories/profile/history.
echo "[..] Initialising data directories and full database architecture..."
if "$PYTHON_VENV" -m eli.core.init_data; then
    echo "[OK] Full database architecture ready (blank slate — no personal data)."
else
    echo "[WARN] Some stores deferred to first launch (they self-build on first use)."
fi

# Capability manifest + command reference (idempotent — refreshes if code changed)
echo "[..] Ensuring capability manifest and command reference..."
if "$PYTHON_VENV" -c "from eli.tools.registry.capability_updater import update_capability_manifest; r=update_capability_manifest(); assert r.get('ok'), r; print(f\"[OK] {r.get('total',0)} capabilities indexed\")"; then
    :
    else
        if [ -f "$SCRIPT_DIR/capability_manifest.json" ]; then
            echo "[OK] Using shipped capability_manifest.json (regeneration skipped)."
        else
            echo "[WARN] Capability manifest missing — run: .venv/bin/python -m eli.tools.registry.capability_updater"
        fi
    fi

# ── Verify the install actually imports and the entry point resolves ─────────
echo "[..] Verifying installation..."
VERIFY_OK=1
# Checked from outside this folder: in here `import eli` works with nothing installed,
# and the GUI module imports on its stand-ins without the toolkit.
_REAL_QT='from eli.gui.qt_compat import real_qt_available; import sys; sys.exit(0 if real_qt_available() else 1)'
_from_elsewhere() { ( cd / && "$PYTHON_VENV" "$@" ); }
if ! _VERIFY_SAYS="$("$PYTHON" "$SCRIPT_DIR/scripts/eli_env.py" verify "$SCRIPT_DIR" 2>&1)"; then
    echo "[ERROR] $_VERIFY_SAYS"
    VERIFY_OK=0
elif [ "$(printf '%s\n' "$_VERIFY_SAYS" | wc -l)" -gt 1 ]; then
    warn "$(printf '%s\n' "$_VERIFY_SAYS" | tail -n +2)"
fi
if ! _from_elsewhere -c "$_REAL_QT" 2>/dev/null; then
    echo "[WARN] The desktop app's toolkit (PySide6) is not usable yet — installing it…"
    _GUI_BOOT="$SCRIPT_DIR/requirements-portable-bootstrap.txt"
    if [ -f "$_GUI_BOOT" ]; then
        _pip install ${_PIP_LINKS[@]+"${_PIP_LINKS[@]}"} -r "$_GUI_BOOT" \
            || _pip install ${_PIP_LINKS[@]+"${_PIP_LINKS[@]}"} 'PySide6>=6.6.0' || true
    else
        _pip install ${_PIP_LINKS[@]+"${_PIP_LINKS[@]}"} 'PySide6>=6.6.0' || true
    fi
    if ! _from_elsewhere -c "$_REAL_QT" 2>/dev/null; then
        # Qt names one missing system library per attempt. Ask for all of them at once and
        # add them when that takes no password.
        _WINDOW_NEEDS="$(_from_elsewhere -c 'from eli.utils.platform_compat import install_command, missing_qt_libraries
print(install_command(missing_qt_libraries())[0] or "")' 2>/dev/null | tail -1)"
        if [ -n "$_WINDOW_NEEDS" ]; then
            if [ "$(id -u)" -eq 0 ]; then eval "env DEBIAN_FRONTEND=noninteractive ${_WINDOW_NEEDS#sudo }" >/dev/null 2>&1 || true
            elif sudo -n true 2>/dev/null; then eval "$_WINDOW_NEEDS" >/dev/null 2>&1 || true; fi
        fi
    fi
    if ! _from_elsewhere -c "$_REAL_QT" 2>/dev/null; then
        echo "[WARN] The desktop app cannot start on this system yet. $(_from_elsewhere -c 'import sys
try:
    import PySide6.QtWidgets
except Exception as error:
    from eli.utils.platform_compat import window_cannot_start
    print(window_cannot_start(error))' 2>&1 | tail -1)"
        echo "[WARN] The server and terminal modes do not need it."
    else
        echo "[OK] GUI bindings (PySide6) installed."
    fi
fi
if [ -x "$VENV/bin/eli" ]; then
    echo "[OK] 'eli' command installed at $VENV/bin/eli"
else
    echo "[WARN] 'eli' console script not found on the venv PATH."
fi

# ── Optional model download — the single online step (offline by default otherwise) ──
MODEL_STATUS="none yet"
if ls "$SCRIPT_DIR"/models/*.gguf >/dev/null 2>&1; then
    MODEL_STATUS="already present"
elif [ "$NO_MODEL" -eq 0 ] && [ -n "$FETCH_MODEL" ]; then
    section "Model download"
    eli_progress model 85 "Downloading starter chat model"
    info "Fetching a model (${FETCH_MODEL}) — the one online step, sized to your VRAM..."
    if "$PYTHON_VENV" -m eli.core.model_download $FETCH_MODEL; then
        MODEL_STATUS="downloaded"
    else
        warn "Model download failed — fetch later with: python -m eli.core.model_download --auto"
        MODEL_STATUS="download failed (fetch later)"
    fi
fi

# Required support model: the text embedder (memory/RAG/knowledge-graph). Tiny
# (~85 MB) and not optional, so fetch it whenever we're allowed online — even if a
# chat model was already present or skipped. (download_aux is idempotent.)
if [ "$NO_MODEL" -eq 0 ]; then
    eli_progress assets 88 "Fetching memory embedder"
    info "Ensuring the text embedder (required for memory/RAG) is present..."
    if "$PYTHON_VENV" -m eli.core.model_download --aux; then
        EMB_PATH="$SCRIPT_DIR/models/embeddings/nomic-embed-text-v1.5.Q4_K_M.gguf"
        if [ -f "$EMB_PATH" ]; then
            EMB_MB=$(du -m "$EMB_PATH" 2>/dev/null | awk '{print $1}')
            ok "Embedder ready at models/embeddings/ (${EMB_MB:-~80} MiB)."
        else
            ok "Embedder ready."
        fi
    else
        warn "Embedder fetch deferred — get it later with: python -m eli.core.model_download --aux"
        warn "The GUI wizard will retry the embedder stage until nomic is present."
    fi
fi

# Voice weights (browser voice + TTS): the faster-whisper STT model and a Piper
# voice. Required for web-server mic (phone/PC browser) — always fetch, not gated
# on chat-model download. Core install stays non-fatal here; the GUI wizard
# hard-fails the voice stage until Piper + whisper are present.
VOICE_STATUS="skipped"
eli_progress assets 90 "Fetching voice models"
info "Ensuring voice models (local STT + TTS, for browser/desktop voice) are present..."
if "$PYTHON_VENV" -m eli.runtime.voice_assets; then
    ok "Voice models ready."
    VOICE_STATUS="ready"
else
    warn "Voice models deferred — fetch later with: .venv/bin/python -m eli.runtime.voice_assets"
    VOICE_STATUS="deferred (fetch later)"
fi

echo
if [ "$VERIFY_OK" -eq 1 ]; then
    echo "${B}${GRN}╔══════════════════════════════════════════════╗${R}"
    echo "${B}${GRN}║  ELI v2.0 — installation complete             ║${R}"
    echo "${B}${GRN}╚══════════════════════════════════════════════╝${R}"
else
    echo "${B}${YEL}╔══════════════════════════════════════════════╗${R}"
    echo "${B}${YEL}║  ELI v2.0 — finished WITH ERRORS (see above)  ║${R}"
    echo "${B}${YEL}╚══════════════════════════════════════════════╝${R}"
fi

eli_progress finish 100 "Installation complete"
section "Summary"
if [ "$LLAMA_OK" -eq 1 ]; then
    ok "Engine      ready"
else
    warn "Engine      ${B}not installed${R}: ELI cannot run a local model until it is (see above)"
fi
ok "Model       ${B}${MODEL_STATUS}${R}   ${D}(${SCRIPT_DIR}/models/)${R}"
ok "Voice       ${B}${VOICE_STATUS}${R}   ${D}(local STT + TTS weights)${R}"
ok "Data        ${B}fresh local databases${R}, offline-by-default"

section "Shell command"
if [ "$ASSUME_YES" -eq 1 ]; then
    bash "$SCRIPT_DIR/scripts/fix_eli_shell_env.sh" --yes 2>/dev/null || warn "Shell fix deferred — run: bash scripts/fix_eli_shell_env.sh"
elif [ -t 0 ]; then
    printf "  Install 'eli' command and fix stale shell alias? [Y/n]  "
    read -r _shell_fix </dev/tty || _shell_fix=y
    case "${_shell_fix:-y}" in
        [Yy]*) bash "$SCRIPT_DIR/scripts/fix_eli_shell_env.sh" --yes 2>/dev/null || warn "Shell fix failed" ;;
        *) info "Skipped — run later: bash scripts/fix_eli_shell_env.sh" ;;
    esac
else
    info "Run after install: bash scripts/fix_eli_shell_env.sh"
fi

section "Launch"
if [ "$OS" = "Linux" ] && [ -x "$PYTHON_VENV" ]; then
    info "Installing app-menu icons (ELI v2.0 + ELI Server)…"
    if bash "$SCRIPT_DIR/scripts/install_desktop_apps.sh"; then
        ok "Desktop launchers installed with ELI icon."
    else
        warn "Desktop icons deferred — run: ./scripts/install_desktop_apps.sh"
    fi
fi
echo "  ${B}./scripts/eli_setup.sh${R}               ${D}# first-time one-click setup (grandparent-ready)${R}"
echo "  ${B}./scripts/eli_launch.sh${R}              ${D}# desktop app (GUI)${R}"
echo "  ${B}./scripts/eli_launch.sh serve --lan --https${R}  ${D}# web app for phone / tablet (mic)${R}"
echo "  ${B}./eli.sh${R}                             ${D}# also launches the desktop app${R}"
echo "  ${B}./scripts/install_desktop_apps.sh${R}    ${D}# ELI Setup + ELI v2.0 + ELI Server icons${R}"
echo
if [ "$MODEL_STATUS" = "none yet" ] || [ "$MODEL_STATUS" = "download failed (fetch later)" ]; then
    echo "  ${D}No model yet — the first-run wizard offers a download, or run:${R}"
    echo "    ${B}.venv/bin/python -m eli.core.model_download --list${R}   ${D}# options${R}"
    echo "    ${B}.venv/bin/python -m eli.core.model_download --auto${R}   ${D}# by detected VRAM${R}"
    echo
fi
echo "${D}Tip: launch via the scripts / 'eli' command — not the GUI .py with system python.${R}"
echo "${D}ELI stays offline by default; model downloads are a deliberate one-time action.${R}"
echo

# finished with errors: say so to the caller
[ "$VERIFY_OK" -eq 1 ] || exit 1
