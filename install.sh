#!/usr/bin/env bash
# ELI v2.0 — Linux / macOS installer
# Usage: bash install.sh [--cpu-only | --gpu] [--skip-torch] [--yes] [--install-cuda] [--latest]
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
CPU_ONLY=0
FORCE_GPU=0      # --gpu: the GPU build even where the CPU one is preferred (see _choose_build)
BUILD_FLAG=""    # cpu | gpu, from --cpu-only / --gpu (the last one given wins)
SKIP_TORCH=0
USE_LATEST=0     # default: install the frozen lock (reproducible). --latest = version ranges.
INSTALL_CUDA=0   # --install-cuda: best-effort install the CUDA toolkit (nvcc) for users
                 # who don't have it, then source-build llama-cpp with CUDA if needed.
ASSUME_YES=0     # --yes/-y: no prompts, use detected defaults (CI / piped installs)
FETCH_MODEL=""   # --model=KEY or --auto-model: download a model after install
NO_MODEL=0       # --no-model: never download a model
HAS_NVIDIA=0     # set by the system report below
HAS_AMD=0        # set by the system report below (AMD ROCm/HIP GPUs)
HAS_INTEL_IGPU=0 # Intel Iris Xe / UHD integrated graphics (Vulkan path)
HAS_INTEL_ARC=0  # Intel Arc discrete (Vulkan — not CPU-forced)
HAS_QUALCOMM_IGPU=0 # Qualcomm Adreno / Snapdragon (Vulkan path, shared memory)

for arg in "$@"; do
    case "$arg" in
        --cpu-only)    BUILD_FLAG=cpu ;;
        --gpu)         BUILD_FLAG=gpu ;;
        --skip-torch)  SKIP_TORCH=1 ;;
        --latest)      USE_LATEST=1 ;;
        --install-cuda|--cuda) INSTALL_CUDA=1 ;;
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

# Best-effort CUDA toolkit (nvcc) install — for non-technical users who have an NVIDIA
# GPU but no toolkit. Tries the no-sudo pip nvcc first, then the system package
# manager, then prints the exact manual step. Never fatal. (macOS has no CUDA → Metal.)
attempt_cuda_toolkit() {
    if command -v nvcc &>/dev/null; then
        echo "[OK] CUDA toolkit already present: $(nvcc --version 2>/dev/null | grep -i release || echo nvcc)"
        return 0
    fi
    if [ "$OS" = "Darwin" ]; then
        echo "[..] macOS uses Metal (no CUDA) — skipping CUDA toolkit."
        return 0
    fi
    echo "[..] Installing CUDA toolkit (nvcc)..."
    # 1) No-sudo: nvcc via pip, exposed through CUDACXX for the llama-cpp build.
    if _pip install --quiet nvidia-cuda-nvcc-cu12 2>/dev/null; then
        local _nvcc
        _nvcc="$("$PYTHON_VENV" -c "import os,glob,nvidia;b=os.path.dirname(nvidia.__file__);m=glob.glob(b+'/cuda_nvcc/bin/nvcc');print(m[0] if m else '')" 2>/dev/null)"
        if [ -n "$_nvcc" ] && [ -x "$_nvcc" ]; then
            export CUDACXX="$_nvcc"; export PATH="$(dirname "$_nvcc"):$PATH"
            echo "[OK] nvcc installed via pip: $_nvcc"
            return 0
        fi
    fi
    # 2) System package manager (needs sudo; only if available non-interactively).
    if command -v apt-get &>/dev/null; then
        if sudo -n true 2>/dev/null; then sudo apt-get install -y nvidia-cuda-toolkit && return 0; fi
        echo "     Run: sudo apt-get install -y nvidia-cuda-toolkit"
    elif command -v dnf &>/dev/null; then
        if sudo -n true 2>/dev/null; then sudo dnf install -y cuda-toolkit && return 0; fi
        echo "     Run: sudo dnf install -y cuda-toolkit"
    elif command -v pacman &>/dev/null; then
        if sudo -n true 2>/dev/null; then sudo pacman -S --noconfirm --needed cuda && return 0; fi
        echo "     Run: sudo pacman -S cuda"
    elif command -v zypper &>/dev/null; then
        if sudo -n true 2>/dev/null; then sudo zypper --non-interactive install cuda-toolkit && return 0; fi
        echo "     Run: sudo zypper install cuda-toolkit"
    else
        echo "     Download the CUDA toolkit: https://developer.nvidia.com/cuda-downloads"
    fi
    return 1
}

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
# Pipelines with grep/awk — under `set -o pipefail` a no-match grep aborts the
# whole install (seen on Intel iGPU laptops stuck at 5% / "Scanning hardware").
# MUST be defined before first use below.
# Inner command failures must NOT abort the installer (`set -e` would otherwise
# exit the function before pipefail is restored — Jess@blue: dual banner, no Plan).
_gpu_pipeline() {
    set +o pipefail
    "$@" || true
    set -o pipefail
    return 0
}
_safe_pipeline() {
    set +o pipefail
    "$@" || true
    set -o pipefail
    return 0
}
if [ "$OS" = "Darwin" ]; then
    _CPUS="$(sysctl -n hw.ncpu 2>/dev/null || echo '?')"
    _RAMGB="$(( $(sysctl -n hw.memsize 2>/dev/null || echo 0) / 1073741824 ))"
else
    _CPUS="$(_safe_pipeline bash -c 'nproc 2>/dev/null || echo ?')"
    _RAMGB="$(_safe_pipeline bash -c "free -g 2>/dev/null | awk '/^Mem:/{print \$2}' || true")"
fi
ok "CPU         ${B}${_CPUS}${R} cores      RAM ${B}${_RAMGB:-?} GB${R}"
_DF_FREE="$(_safe_pipeline bash -c "df -h \"$SCRIPT_DIR\" 2>/dev/null | awk 'NR==2{print \$4}' || true")"
ok "Disk free   ${B}${_DF_FREE:-?}${R}   ${D}(a model is ~2-5 GB)${R}"

if command -v nvidia-smi &>/dev/null; then
    # Broken drivers often print the failure on stdout — never count that as a
    # GPU (was selecting CUDA on CPU laptops: "NVIDIA-SMI has failed… (0 MiB)").
    # Confirmed in the field: a DIFFERENT failure ("Failed to initialize NVML:
    # Driver/library version mismatch", e.g. after a driver update with no
    # reboot) prints a SECOND line — "NVML library version: 595.91" — that
    # matches none of the keyword filters below and survives as a fake GPU
    # name, wrongly selecting the CUDA build plan on a driver that cannot
    # build/run CUDA right now. The exit code is the reliable signal nvidia-smi
    # gives on both failures; check that FIRST, before trusting any output line.
    set +o pipefail
    _NGPU_RAW="$(nvidia-smi --query-gpu=name --format=csv,noheader 2>/dev/null)" && _SMI_RC=0 || _SMI_RC=$?
    set -o pipefail
    if [ "$_SMI_RC" -eq 0 ]; then
        _NGPU_NAMES="$(printf '%s\n' "$_NGPU_RAW" | grep -viE 'failed|couldn.t communicate|NVIDIA-SMI|driver not|no devices were found|^[[:space:]]*$' || true)"
        _NGPU="$(printf '%s\n' "$_NGPU_NAMES" | grep -c . || true)"
        _GPU0="$(printf '%s\n' "$_NGPU_NAMES" | head -1 || true)"
        _VRAMTOT="$(nvidia-smi --query-gpu=memory.total --format=csv,noheader,nounits 2>/dev/null | awk '{s+=$1} END{printf "%d", s}' || true)"
    else
        _NGPU_NAMES=""
        _NGPU=0
        _GPU0=""
        _VRAMTOT=""
    fi
    _NGPU="${_NGPU//$'\r'/}"
    _NGPU="${_NGPU//$'\n'/}"
    _NGPU="${_NGPU:-0}"
    if [ "${_NGPU}" -ge 1 ] 2>/dev/null; then
        if [ "$_NGPU" -gt 1 ]; then
            ok "GPU         ${B}${GRN}${_NGPU}× ${_GPU0}${R}  (${_VRAMTOT} MiB total VRAM)   ${D}— scales to multi-GPU${R}"
        else
            ok "GPU         ${B}${GRN}${_GPU0}${R}  (${_VRAMTOT} MiB)"
        fi
        HAS_NVIDIA=1
    else
        warn "GPU         nvidia-smi present but driver unusable — not selecting CUDA"
        warn "            This install runs CPU-only. If the card itself is fine (a"
        warn "            driver update just needs a reboot to take effect, say), you"
        warn "            do not need to re-run this installer for GPU acceleration --"
        warn "            reboot if needed, then use ELI's own 'Install CUDA GPU pack'"
        warn "            button (Startup Model Selection) to fetch a pre-built GPU"
        warn "            wheel instead of rebuilding llama-cpp-python from source."
    fi
fi
# AMD GPU (ROCm) — checked only when there's no NVIDIA + not macOS. rocminfo/rocm-smi or the
# /dev/kfd kernel node means a ROCm-capable AMD GPU is present.
if [ "$HAS_NVIDIA" -eq 0 ] && [ "$OS" != "Darwin" ]; then
    if command -v rocminfo &>/dev/null || command -v rocm-smi &>/dev/null || [ -e /dev/kfd ]; then
        _AGPU="$(_gpu_pipeline bash -c 'rocm-smi --showproductname 2>/dev/null | grep -m1 -iE "series|card|gpu" | sed "s/.*: *//" || true')"
        [ -z "$_AGPU" ] && _AGPU="$(_gpu_pipeline bash -c 'lspci 2>/dev/null | grep -iE "vga|display|3d" | grep -iE "amd|radeon|advanced micro" | head -1 | sed "s/.*: //" || true')"
        if [ -n "$_AGPU" ]; then
            ok "GPU         ${B}${GRN}AMD ROCm${R}  ${D}${_AGPU}${R}"
            HAS_AMD=1
        fi
    fi
fi
# Intel integrated graphics (Iris Xe / UHD) — no nvidia-smi or rocm-smi, but Vulkan
# offload is available via llama.cpp when drivers are present.
if [ "$HAS_NVIDIA" -eq 0 ] && [ "$HAS_AMD" -eq 0 ] && [ "$OS" != "Darwin" ]; then
    _INTEL_NAME=""
    for _drm in /sys/class/drm/card[0-9]/device/vendor; do
        [ -r "$_drm" ] || continue
        [ "$(cat "$_drm" 2>/dev/null | tr 'A-F' 'a-f')" = "0x8086" ] || continue
        # Expand $_drm in this shell — nested single-quoted bash -c cannot see it.
        _pci="$(readlink -f "$(dirname "$_drm")" 2>/dev/null | xargs basename 2>/dev/null || true)"
        if [ -n "$_pci" ] && command -v lspci &>/dev/null; then
            # pipefail + set -e: lspci exits 1 when the slot is unknown — must not abort install
            _INTEL_NAME="$(_gpu_pipeline bash -c "lspci -s '${_pci}' -nn 2>/dev/null | sed 's/^[^:]*: //' | head -1 || true")"
        fi
        [ -n "$_INTEL_NAME" ] && break
    done
    # DRM walk can miss on some kernels; lspci is the reliable Iris Xe fallback.
    if [ -z "$_INTEL_NAME" ] && command -v lspci &>/dev/null; then
        _INTEL_NAME="$(_gpu_pipeline bash -c 'lspci 2>/dev/null | grep -iE "vga|display|3d" | grep -iE "intel" | head -1 | sed "s/^[^:]*: //" || true')"
    fi
    if [ -n "$_INTEL_NAME" ]; then
        if echo "$_INTEL_NAME" | grep -qiE 'arc (a|pro|b)[0-9]'; then
            ok "GPU         ${B}${GRN}Intel Arc${R}  ${D}${_INTEL_NAME}${R}"
            ok "            ${D}discrete — Vulkan offload via llama.cpp${R}"
            HAS_INTEL_ARC=1
        else
            ok "GPU         ${B}${GRN}Intel integrated${R}  ${D}${_INTEL_NAME}${R}"
            ok "            ${D}shared system RAM — Vulkan offload optional; CPU recommended on Iris Xe${R}"
            HAS_INTEL_IGPU=1
        fi
    fi
fi
# Qualcomm Adreno (Snapdragon X Elite / Linux ARM) — unified memory, Vulkan offload.
if [ "$HAS_NVIDIA" -eq 0 ] && [ "$HAS_AMD" -eq 0 ] && [ "$HAS_INTEL_IGPU" -eq 0 ] && [ "$HAS_INTEL_ARC" -eq 0 ] && [ "$OS" != "Darwin" ]; then
    _QCOM_NAME=""
    for _drm in /sys/class/drm/card[0-9]/device/vendor; do
        [ -r "$_drm" ] || continue
        [ "$(cat "$_drm" 2>/dev/null | tr 'A-F' 'a-f')" = "0x5143" ] || continue
        # Expand $_drm in this shell — nested single-quoted bash -c cannot see it.
        _pci="$(readlink -f "$(dirname "$_drm")" 2>/dev/null | xargs basename 2>/dev/null || true)"
        if [ -n "$_pci" ] && command -v lspci &>/dev/null; then
            _QCOM_NAME="$(_gpu_pipeline bash -c "lspci -s '${_pci}' -nn 2>/dev/null | sed 's/^[^:]*: //' | head -1 || true")"
        fi
        [ -n "$_QCOM_NAME" ] && break
    done
    if [ -z "$_QCOM_NAME" ] && command -v lspci &>/dev/null; then
        _QCOM_NAME="$(_gpu_pipeline bash -c 'lspci 2>/dev/null | grep -iE "qualcomm|adreno|snapdragon" | head -1 | sed "s/^[^:]*: //" || true')"
    fi
    if [ -n "$_QCOM_NAME" ]; then
        ok "GPU         ${B}${GRN}Qualcomm Adreno${R}  ${D}${_QCOM_NAME}${R}"
        ok "            ${D}Snapdragon unified memory — Vulkan offload optional; batch≤32 recommended${R}"
        HAS_QUALCOMM_IGPU=1
    fi
fi
if [ "$HAS_NVIDIA" -eq 0 ] && [ "$HAS_AMD" -eq 0 ] && [ "$HAS_INTEL_IGPU" -eq 0 ] && [ "$HAS_INTEL_ARC" -eq 0 ] && [ "$HAS_QUALCOMM_IGPU" -eq 0 ]; then
    if [ "$OS" = "Darwin" ]; then ok "GPU         ${B}Apple Metal${R} ${D}(unified memory)${R}"
    else warn "GPU         none detected — ELI will run on ${B}CPU${R} (much slower)"; fi
fi

# Which llama-cpp build to make. --cpu-only or --gpu decides (the last one on the line); without
# either, ELI_INSTALL_CPU_ONLY=1 or ELI_FORCE_GPU=1, the variables eli.setup.hardware_policy reads
# (the CPU one first, as there); otherwise the hardware found above. AMD / Intel / Qualcomm boxes get
# a Vulkan build attempt instead of being dropped to the CPU. Asked for, the GPU build is the one for
# the GPU found, even where the CPU build is preferred below (Intel iGPU, low RAM), and with no GPU
# found the CUDA one, as -Gpu does on Windows: an NVIDIA card whose driver cannot answer right now.
_choose_build() {
    case "$BUILD_FLAG" in
        cpu) CPU_ONLY=1 ;;
        gpu) FORCE_GPU=1 ;;
        *)
            case "${ELI_INSTALL_CPU_ONLY:-}" in 1|true|TRUE|True|yes|YES|on|ON) CPU_ONLY=1 ;; esac
            if [ "$CPU_ONLY" -eq 0 ]; then
                case "${ELI_FORCE_GPU:-}" in 1|true|TRUE|True|yes|YES|on|ON) FORCE_GPU=1 ;; esac
            fi ;;
    esac
    local found_gpu=0
    if [ "$HAS_NVIDIA" -eq 1 ] || [ "$HAS_AMD" -eq 1 ] || [ "$HAS_INTEL_IGPU" -eq 1 ] \
            || [ "$HAS_INTEL_ARC" -eq 1 ] || [ "$HAS_QUALCOMM_IGPU" -eq 1 ] || [ "$OS" = "Darwin" ]; then
        found_gpu=1
    fi
    if [ "$CPU_ONLY" -eq 0 ] && [ "$FORCE_GPU" -eq 0 ] && [ "$found_gpu" -eq 0 ]; then
        CPU_ONLY=1
    fi
    if   [ "$CPU_ONLY" -eq 1 ]; then BUILD_LABEL="CPU-only"
    elif [ "$OS" = "Darwin" ];  then BUILD_LABEL="GPU (Metal)"
    elif [ "$HAS_AMD" -eq 1 ];  then BUILD_LABEL="GPU (AMD ROCm)"
    elif [ "$HAS_INTEL_ARC" -eq 1 ]; then BUILD_LABEL="GPU (Intel Arc Vulkan)"
    elif [ "$HAS_INTEL_IGPU" -eq 1 ]; then BUILD_LABEL="GPU (Intel Vulkan)"
    elif [ "$HAS_QUALCOMM_IGPU" -eq 1 ]; then BUILD_LABEL="GPU (Qualcomm Vulkan)"
    else                             BUILD_LABEL="GPU (CUDA)"; fi
    if [ "$FORCE_GPU" -eq 1 ]; then
        if [ "$found_gpu" -eq 0 ]; then
            echo "[..] No GPU detected, and the GPU build was asked for: building for CUDA (NVIDIA)."
            echo "     Without a working CUDA toolkit it is built for the CPU, and the summary says so."
        fi
        return 0
    fi
    # Portable / non-interactive installs on Intel iGPU: Vulkan source builds often
    # OOM or fail on ≤8 GB RAM laptops. CPU wheels are reliable; AppImage GPU pack
    # remains the optional Vulkan path for frozen builds.
    if [ "$HAS_INTEL_IGPU" -eq 1 ] && [ "$CPU_ONLY" -eq 0 ]; then
        # Interactive ≤8 GB: same CPU preference (Vulkan OOM is common).
        if [ "$ASSUME_YES" -eq 1 ] || { [ "${_RAMGB:-99}" -le 8 ] 2>/dev/null; }; then
            echo "[..] Intel integrated GPU — install uses CPU llama-cpp for reliability."
            echo "     (--gpu builds it for Vulkan anyway; the AppImage's GPU pack is the other way to offload.)"
            CPU_ONLY=1
            BUILD_LABEL="CPU-only (Intel iGPU laptop)"
        fi
    fi
    if [ "$ASSUME_YES" -eq 1 ] && [ "${_RAMGB:-99}" -le 8 ] 2>/dev/null && [ "$CPU_ONLY" -eq 0 ] \
            && [ "$HAS_NVIDIA" -eq 0 ] && [ "$HAS_AMD" -eq 0 ] && [ "$HAS_INTEL_ARC" -eq 0 ]; then
        echo "[..] ${_RAMGB} GB RAM — non-interactive install uses CPU llama-cpp for reliability (--gpu builds for the GPU anyway)."
        CPU_ONLY=1
        BUILD_LABEL="CPU-only (low RAM)"
    fi
    return 0
}
_choose_build

# ── Plan — what is about to happen ───────────────────────────────────────────
section "Plan"
echo "  • llama-cpp build : ${B}${BUILD_LABEL}${R}"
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

_pip_quiet() {
    _pip install --quiet ${_PIP_LINKS[@]+"${_PIP_LINKS[@]}"} "$@" && return 0
    return 1
}

_install_pytorch_cpu() {
    _pip_quiet torch --index-url https://download.pytorch.org/whl/cpu \
        || _pip_quiet torch
}

_torch_runs_on() {
    "$PYTHON_VENV" -c "import sys, torch; x = torch.ones(1, device='$([ "$1" = xpu ] && echo xpu || echo cuda)'); sys.exit(0 if (x + 1).item() == 2 else 1)" >/dev/null 2>&1
}

# The newest PyTorch build for this Python and driver, from PyTorch's own list (eli_env.py torch-index).
# Newer builds drop older cards, so one that won't run on this GPU gives way to the oldest on offer.
# None of this decides how the inference engine is built.
_install_pytorch_gpu() {
    local _kind="$1" _list _first _last _idx
    _list="$("$PYTHON_VENV" "$SCRIPT_DIR/scripts/eli_env.py" torch-index "$_kind" || true)"
    _first="$(printf '%s\n' "$_list" | head -1)"
    _last="$(printf '%s\n' "$_list" | tail -1)"
    for _idx in "$_first" "$_last"; do
        [ -n "$_idx" ] || continue
        echo "[..] Installing PyTorch ($_kind build ${_idx##*/})..."
        if _pip_quiet torch --index-url "$_idx" && _torch_runs_on "$_kind"; then
            echo "[OK] PyTorch ${_idx##*/} runs on the GPU."
            return 0
        fi
        [ "$_idx" = "$_last" ] && break
        warn "PyTorch ${_idx##*/} did not install or does not run on this GPU; trying ${_last##*/}."
        _pip uninstall -y torch >/dev/null 2>&1 || true
    done
    warn "No PyTorch $_kind build installed and ran here; what uses PyTorch (wake word, local speech"
    warn "recognition, natural voices, images) runs on the CPU. The language model is not affected."
    return 1
}

# Install PyTorch
if [ "$SKIP_TORCH" -eq 0 ]; then
    eli_progress torch 20 "Installing PyTorch"
    echo ""
    if [ "$CPU_ONLY" -eq 1 ]; then
        echo "[..] Installing PyTorch (CPU)..."
        _install_pytorch_cpu || { warn "CPU PyTorch failed — continuing without torch."; SKIP_TORCH=1; }
    elif [ "$OS" = "Darwin" ]; then
        echo "[..] Installing PyTorch (macOS / MPS)..."
        _pip_quiet torch torchvision torchaudio || _pip_quiet torch
    else
        _TORCH_KIND=""
        if [ "$HAS_NVIDIA" -eq 1 ]; then _TORCH_KIND=cuda
        elif [ "$HAS_AMD" -eq 1 ]; then _TORCH_KIND=rocm
        elif [ "$HAS_INTEL_ARC" -eq 1 ]; then _TORCH_KIND=xpu
        elif [ "$FORCE_GPU" -eq 1 ] && [ "$HAS_INTEL_IGPU" -eq 0 ] && [ "$HAS_QUALCOMM_IGPU" -eq 0 ]; then
            _TORCH_KIND=cuda    # --gpu with no GPU found takes the CUDA path, as the engine does
        fi
        if [ -z "$_TORCH_KIND" ] || ! _install_pytorch_gpu "$_TORCH_KIND"; then
            "$PYTHON_VENV" -c "import torch" 2>/dev/null || _install_pytorch_cpu \
                || { warn "PyTorch install failed — continuing without torch."; SKIP_TORCH=1; }
        fi
    fi
fi

# With no ready-made llama-cpp-python for this Python (PyPI has none for any), pip builds it from
# source, which needs cmake and a C++ toolchain. A bare Arch/Fedora has neither, and the failure
# took the whole installer down with it. Detect it and provide the tools.
_llama_wheel_available() {
    _pip install --only-binary=:all: --dry-run llama-cpp-python >/dev/null 2>&1
}

# Prebuilt CUDA wheels ship a libggml-cpu.so tuned for newer CPUs (AVX-VNNI and
# friends). Importing llama_cpp succeeds, but llama_backend_init() SIGILLs on
# older chips (e.g. Intel 8th-gen). Measure init, not import — same policy as GPU.
_cpu_trusts_prebuilt_llama_wheel() {
    local _m
    _m="$(uname -m 2>/dev/null || echo unknown)"
    case "$_m" in
        x86_64|amd64) ;;
        *) return 1 ;;
    esac
    if [ -r /proc/cpuinfo ]; then
        grep -qE '(^|[[:space:]])(avx_vnni|avx512vnni|avx512_vnni)([[:space:]]|$)' /proc/cpuinfo
        return $?
    fi
    # Unknown CPU feature set — allow wheel attempt; smoke test is the backstop.
    return 0
}

_llama_runtime_smoke() {
    "$PYTHON_VENV" -c "
from llama_cpp import llama_cpp as _lc
_lc.llama_backend_init()
print('llama-runtime-smoke-ok')
" >/dev/null 2>&1
}

# Whether every processor /proc/cpuinfo lists has this flag (no when it cannot be read).
_cpu_has_flag() {
    [ -r /proc/cpuinfo ] || return 1
    awk -v f="$1" '/^flags[ \t]*:/ { n++; for (i = 3; i <= NF; i++) if ($i == f) { m++; break } }
                   END { exit !(n > 0 && m == n) }' /proc/cpuinfo 2>/dev/null
}

# The instruction sets ggml compiles in by default once native tuning is off, as GGML_<option>:<the
# flag /proc/cpuinfo names it by>. In llama.cpp's ggml/CMakeLists.txt, GGML_NATIVE=OFF in a build that
# is not cross-compiled turns INS_ENB on, and with it each of these options: the CPU backend is then
# compiled with -msse4.2 -mavx -mavx2 -mbmi2 -mfma -mf16c whatever -march says, and dies with an
# illegal instruction on a CPU without one. eli/core/llama_cpu_compat.py has the same list.
_GGML_X86_DEFAULT_ISA="SSE42:sse4_2 AVX:avx AVX2:avx2 BMI2:bmi2 FMA:fma F16C:f16c"

# -DGGML_<option>=OFF for each of those this CPU lacks.
_ggml_x86_isa_off() {
    local _pair _off=""
    for _pair in $_GGML_X86_DEFAULT_ISA; do
        _cpu_has_flag "${_pair#*:}" || _off="$_off -DGGML_${_pair%%:*}=OFF"
    done
    echo "${_off# }"
}

_llama_safe_cpu_cmake_flags() {
    # Baseline ISA flags so the built runtime is portable across the machines of
    # this ARCHITECTURE, rather than tuned to the one that compiled it.
    #
    # -march=x86-64* is an x86 spelling. Emitting it unconditionally meant every
    # non-x86 host fell through to the else branch and handed an aarch64 compiler
    # a flag it rejects, so the build failed outright — Raspberry Pi, ARM Chromebooks,
    # ARM servers and Asahi/Linux-on-Apple-Silicon could not install at all. Each
    # architecture gets its own baseline, and anything unrecognised gets GGML_NATIVE
    # off with no -march at all, which always compiles.
    local _arch _kernel _off
    _arch="$(uname -m 2>/dev/null || echo unknown)"
    _kernel="$(uname -s 2>/dev/null || echo unknown)"

    # Apple clang rejects -march= for arm64 and needs no baseline anyway: every
    # Apple Silicon part is the same ISA, and the Intel Macs still supported are
    # all AVX2. Portable build, no ISA flag.
    if [ "$_kernel" = "Darwin" ]; then
        echo "-DGGML_NATIVE=OFF"
        return 0
    fi

    case "$_arch" in
        x86_64|amd64)
            # x86-64-v3 = AVX2/FMA — covers most 2013+ desktops; avoids VNNI-only wheels. Then each
            # instruction set ggml would still compile in that this CPU lacks, switched off.
            _off="$(_ggml_x86_isa_off)"
            if _cpu_has_flag avx2; then
                echo "-DGGML_NATIVE=OFF -DCMAKE_C_FLAGS=-march=x86-64-v3 -DCMAKE_CXX_FLAGS=-march=x86-64-v3${_off:+ $_off}"
            elif _cpu_has_flag sse4_2; then
                echo "-DGGML_NATIVE=OFF -DCMAKE_C_FLAGS=-march=x86-64-v2 -DCMAKE_CXX_FLAGS=-march=x86-64-v2${_off:+ $_off}"
            else
                echo "-DGGML_NATIVE=OFF -DCMAKE_C_FLAGS=-march=x86-64 -DCMAKE_CXX_FLAGS=-march=x86-64${_off:+ $_off}"
            fi
            ;;
        aarch64|arm64)
            # ARMv8-A is the floor for every 64-bit ARM part ELI can run on; dotprod
            # and fp16 are probed by ggml at runtime, so no -mcpu tuning is needed.
            echo "-DGGML_NATIVE=OFF -DCMAKE_C_FLAGS=-march=armv8-a -DCMAKE_CXX_FLAGS=-march=armv8-a"
            ;;
        armv7l|armv7|armhf)
            echo "-DGGML_NATIVE=OFF -DCMAKE_C_FLAGS=-march=armv7-a -DCMAKE_CXX_FLAGS=-march=armv7-a"
            ;;
        ppc64le|riscv64|s390x|*)
            # Unknown or niche: portable build, no ISA flag the compiler might reject.
            echo "-DGGML_NATIVE=OFF"
            ;;
    esac
}

_llama_rebuild_for_this_cpu() {
    local _min="${LLAMA_MIN:-0.3.35}"
    warn "llama-cpp runtime failed on this CPU (Illegal instruction in ggml_cpu_init)."
    warn "Rebuilding llama-cpp-python from source with CPU-safe flags…"
    ensure_build_toolchain
    local _safe
    _safe="$(_llama_safe_cpu_cmake_flags)"
    if [ "$OS" = "Darwin" ]; then
        CMAKE_ARGS="-DGGML_METAL=on $_safe" \
            _pip install --force-reinstall --no-cache-dir "llama-cpp-python>=$_min" --quiet || return 1
    elif [ "$CPU_ONLY" -eq 1 ]; then
        CMAKE_ARGS="$_safe" \
            _pip install --force-reinstall --no-cache-dir "llama-cpp-python>=$_min" --quiet || return 1
    elif [ "$HAS_AMD" -eq 1 ]; then
        if CMAKE_ARGS="-DGGML_HIP=on $_safe" \
            _pip install --force-reinstall --no-cache-dir "llama-cpp-python>=$_min" --quiet 2>/dev/null; then
            :
        elif CMAKE_ARGS="-DGGML_VULKAN=on $_safe" \
            _pip install --force-reinstall --no-cache-dir "llama-cpp-python>=$_min" --quiet 2>/dev/null; then
            :
        else
            CMAKE_ARGS="$_safe" \
                _pip install --force-reinstall --no-cache-dir "llama-cpp-python>=$_min" --quiet || return 1
        fi
    else
        local _NVCC _ARCHS
        _NVCC="$(command -v nvcc || true)"
        if [ -z "$_NVCC" ]; then
            for _c in /usr/local/cuda/bin/nvcc /usr/local/cuda-*/bin/nvcc; do
                [ -x "$_c" ] && { _NVCC="$_c"; break; }
            done
        fi
        if [ -n "$_NVCC" ]; then
            export PATH="$(dirname "$_NVCC"):$PATH"
            export CUDACXX="$_NVCC"
            _ARCHS="$(nvidia-smi --query-gpu=compute_cap --format=csv,noheader 2>/dev/null \
                      | tr -d '.' | sort -u | paste -sd';' -)"
            # "native" asks nvcc to probe the GPU itself at build time -- which
            # depends on the SAME driver stack nvidia-smi just failed to talk
            # to, so it is not a safe fallback when the query above came back
            # empty because the driver is broken (confirmed in the field: this
            # is exactly how a slow, doomed from-source build failure started).
            # Fall back to the same known-good architecture list the CI-built
            # GPU pack uses instead of trusting "native" here.
            [ -z "$_ARCHS" ] && _ARCHS="61;75;86;89"
            CMAKE_ARGS="-DGGML_CUDA=on -DCMAKE_CUDA_ARCHITECTURES=$_ARCHS $_safe" \
                _pip install --force-reinstall --no-cache-dir "llama-cpp-python>=$_min" --quiet || return 1
        else
            CMAKE_ARGS="$_safe" \
                _pip install --force-reinstall --no-cache-dir "llama-cpp-python>=$_min" --quiet || return 1
        fi
    fi
    _llama_runtime_smoke
}

ensure_build_toolchain() {
    # pip's cmake/ninja wheels need no sudo and cover the build system; only the
    # C++ compiler has to come from the OS.
    _pip install --quiet cmake ninja scikit-build-core 2>/dev/null || true
    if command -v c++ &>/dev/null || command -v g++ &>/dev/null || command -v clang++ &>/dev/null; then
        return 0
    fi
    echo "[..] Installing a C++ toolchain for the llama-cpp source build..."
    if [ "$OS" = "Darwin" ]; then
        xcode-select -p &>/dev/null || xcode-select --install 2>/dev/null || true
    elif command -v pacman &>/dev/null; then
        if sudo -n true 2>/dev/null; then sudo pacman -S --noconfirm --needed base-devel cmake git
        else warn "Run: sudo pacman -S --needed base-devel cmake git"; fi
    elif command -v apt-get &>/dev/null; then
        if sudo -n true 2>/dev/null; then sudo apt-get install -y build-essential cmake git
        else warn "Run: sudo apt-get install -y build-essential cmake git"; fi
    elif command -v dnf &>/dev/null; then
        if sudo -n true 2>/dev/null; then sudo dnf install -y gcc-c++ make cmake git
        else warn "Run: sudo dnf install -y gcc-c++ make cmake git"; fi
    elif command -v zypper &>/dev/null; then
        if sudo -n true 2>/dev/null; then sudo zypper --non-interactive install gcc-c++ make cmake git
        else warn "Run: sudo zypper install gcc-c++ make cmake git"; fi
    elif command -v apk &>/dev/null; then
        if sudo -n true 2>/dev/null; then sudo apk add build-base cmake git
        else warn "Run: sudo apk add build-base cmake git"; fi
    fi
}

# Install llama-cpp-python
eli_progress llama 30 "Building inference engine (llama-cpp-python)"
echo "[..] Installing llama-cpp-python..."
if ! _llama_wheel_available; then
    warn "No prebuilt llama-cpp-python wheel for $("$PYTHON_VENV" -V 2>&1) on PyPI — it may be built here, which takes several minutes."
    ensure_build_toolchain
fi
if [ "$OS" = "Darwin" ]; then
    echo "     (with Metal GPU acceleration)"
    CMAKE_ARGS="-DGGML_METAL=on" _pip install llama-cpp-python --prefer-binary --quiet || true
elif [ "$CPU_ONLY" -eq 1 ]; then
    if _cpu_trusts_prebuilt_llama_wheel; then
        _pip install llama-cpp-python --prefer-binary --quiet || true
    else
        warn "CPU lacks AVX-VNNI — skipping prebuilt llama-cpp wheel (SIGILL risk); building from source."
        ensure_build_toolchain
        CMAKE_ARGS="$(_llama_safe_cpu_cmake_flags)" \
            _pip install "llama-cpp-python>=0.3.35" --no-cache-dir --quiet || true
    fi
elif [ "$HAS_AMD" -eq 1 ]; then
    echo "     (AMD — ROCm/hipBLAS, then Vulkan, then CPU)"
    if CMAKE_ARGS="-DGGML_HIP=on" _pip install llama-cpp-python --no-cache-dir --quiet 2>/dev/null; then
        :
    elif CMAKE_ARGS="-DGGML_VULKAN=on" _pip install llama-cpp-python --no-cache-dir --quiet 2>/dev/null; then
        echo "[OK] llama-cpp built with Vulkan (AMD GPU via Mesa/Vulkan)."
    else
        echo "[WARN] AMD GPU builds failed (ROCm toolkit or Vulkan dev libs missing)."
        echo "       Installing CPU build. For AMDGPU later:"
        echo "         ROCm:  CMAKE_ARGS=\"-DGGML_HIP=on\" \"$PYTHON_VENV\" -m pip install --force-reinstall --no-cache-dir llama-cpp-python"
        echo "         Vulkan: CMAKE_ARGS=\"-DGGML_VULKAN=on\" \"$PYTHON_VENV\" -m pip install --force-reinstall --no-cache-dir llama-cpp-python"
        _pip install llama-cpp-python --prefer-binary --quiet
    fi
elif [ "$HAS_INTEL_ARC" -eq 1 ] || [ "$HAS_INTEL_IGPU" -eq 1 ]; then
    if [ "$HAS_INTEL_ARC" -eq 1 ]; then
        echo "     (Intel Arc — Vulkan offload, then CPU)"
    else
        echo "     (Intel iGPU — Vulkan offload, then CPU)"
    fi
    if CMAKE_ARGS="-DGGML_VULKAN=on" _pip install llama-cpp-python --no-cache-dir --quiet 2>/dev/null; then
        if [ "$HAS_INTEL_ARC" -eq 1 ]; then
            echo "[OK] llama-cpp built with Vulkan (Intel Arc via Mesa/Vulkan)."
        else
            echo "[OK] llama-cpp built with Vulkan (Intel integrated GPU via Mesa/Vulkan)."
            echo "       Tip: if output looks garbled on Iris Xe, set GGML_VK_DISABLE_F16=1 before launch."
        fi
    else
        echo "[WARN] Intel Vulkan build failed (install libvulkan-dev / mesa-vulkan-drivers)."
        echo "       Installing CPU build — reliable fallback."
        echo "         Retry: CMAKE_ARGS=\"-DGGML_VULKAN=on\" \"$PYTHON_VENV\" -m pip install --force-reinstall --no-cache-dir llama-cpp-python"
        if ! _pip install llama-cpp-python --prefer-binary --quiet; then
            warn "CPU wheel unavailable — building llama-cpp from source (several minutes)…"
            ensure_build_toolchain
            CMAKE_ARGS="$(_llama_safe_cpu_cmake_flags)" \
                _pip install "llama-cpp-python>=0.3.35" --no-cache-dir --quiet || true
        fi
    fi
elif [ "$HAS_QUALCOMM_IGPU" -eq 1 ]; then
    echo "     (Qualcomm Adreno — Vulkan offload, then CPU)"
    if CMAKE_ARGS="-DGGML_VULKAN=on" _pip install llama-cpp-python --no-cache-dir --quiet 2>/dev/null; then
        echo "[OK] llama-cpp built with Vulkan (Qualcomm Adreno / Snapdragon unified memory)."
        echo "       Tip: keep batch_size ≤ 32 on Adreno — higher values can crash the Vulkan driver."
    else
        echo "[WARN] Adreno Vulkan build failed (install libvulkan-dev and Adreno ICD drivers)."
        echo "       Installing CPU build — reliable fallback on Snapdragon laptops."
        echo "         Retry: CMAKE_ARGS=\"-DGGML_VULKAN=on\" \"$PYTHON_VENV\" -m pip install --force-reinstall --no-cache-dir llama-cpp-python"
        _pip install llama-cpp-python --prefer-binary --quiet
    fi
else
    # NVIDIA. The prebuilt CUDA wheel index is fast but STALE: it stops at
    # 0.3.19 for cp312, and anything below 0.3.30 cannot read hybrid
    # attention+SSM GGUFs (qwen35, nemotron-h) -- they fail with a missing
    # ssm_conv1d tensor that surfaces as a spurious "sampler" error. Taking the
    # wheel unconditionally is what left NVIDIA users on a runtime too old for
    # modern models, so: take a wheel only if it is new enough, else build with
    # CUDA from source.
    echo "     (NVIDIA — CUDA)"
    LLAMA_MIN="0.3.35"
    _LLAMA_WHEEL_OK=0
    if _cpu_trusts_prebuilt_llama_wheel; then
        if _pip install "llama-cpp-python>=$LLAMA_MIN" --only-binary=:all: \
                --extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cu121 --quiet 2>/dev/null; then
            echo "[OK] llama-cpp-python CUDA wheel installed."
            _LLAMA_WHEEL_OK=1
        fi
    else
        warn "CPU lacks AVX-VNNI — skipping prebuilt CUDA llama-cpp wheel (libggml-cpu SIGILL risk)."
    fi
    if [ "$_LLAMA_WHEEL_OK" -eq 0 ]; then
        warn "Building llama-cpp-python from source with CUDA + CPU-safe flags for this machine."
        warn "This takes several minutes but yields a runtime that can read current GGUFs."
        ensure_build_toolchain
        # Locate nvcc: the CUDA toolkit is frequently installed but not on PATH.
        _NVCC="$(command -v nvcc || true)"
        if [ -z "$_NVCC" ]; then
            for _c in /usr/local/cuda/bin/nvcc /usr/local/cuda-*/bin/nvcc; do
                [ -x "$_c" ] && { _NVCC="$_c"; break; }
            done
        fi
        _safe="$(_llama_safe_cpu_cmake_flags)"
        if [ -n "$_NVCC" ]; then
            export PATH="$(dirname "$_NVCC"):$PATH"
            export CUDACXX="$_NVCC"
            # Build only for the GPUs actually present; "all" multiplies build time.
            _ARCHS="$(nvidia-smi --query-gpu=compute_cap --format=csv,noheader 2>/dev/null \
                      | tr -d '.' | sort -u | paste -sd';' -)"
            # "native" asks nvcc to probe the GPU itself at build time -- which
            # depends on the SAME driver stack nvidia-smi just failed to talk
            # to, so it is not a safe fallback when the query above came back
            # empty because the driver is broken (confirmed in the field: this
            # is exactly how a slow, doomed from-source build failure started).
            # Fall back to the same known-good architecture list the CI-built
            # GPU pack uses instead of trusting "native" here.
            [ -z "$_ARCHS" ] && _ARCHS="61;75;86;89"
            if CMAKE_ARGS="-DGGML_CUDA=on -DCMAKE_CUDA_ARCHITECTURES=$_ARCHS $_safe" \
                    _pip install "llama-cpp-python>=$LLAMA_MIN" --no-cache-dir --quiet; then
                echo "[OK] llama-cpp-python built with CUDA (arch $_ARCHS)."
            else
                warn "CUDA source build failed — installing CPU-safe source build so ELI still runs."
                CMAKE_ARGS="$_safe" \
                    _pip install "llama-cpp-python>=$LLAMA_MIN" --no-cache-dir --quiet || true
            fi
        else
            warn "CUDA toolkit (nvcc) not found — installing CPU-safe source build."
            warn "  Install the CUDA toolkit and re-run to get GPU acceleration."
            CMAKE_ARGS="$_safe" \
                _pip install "llama-cpp-python>=$LLAMA_MIN" --no-cache-dir --quiet || true
        fi
    fi
fi

# llama-cpp IS the inference engine — without it ELI has no local model at all, so
# say precisely what went wrong instead of dying on a raw pip traceback.
if ! "$PYTHON_VENV" -c "import llama_cpp" 2>/dev/null; then
    warn "llama-cpp-python is NOT installed — ELI cannot run a local model yet."
    if ! _llama_wheel_available; then
        warn "Cause: no prebuilt wheel for $("$PYTHON_VENV" -V 2>&1), and the source build failed."
        warn "Fix (build here): install a toolchain, then re-run —"
        if command -v pacman &>/dev/null; then warn "    sudo pacman -S --needed base-devel cmake git"
        elif command -v dnf &>/dev/null; then warn "    sudo dnf install -y gcc-c++ make cmake git"
        elif command -v zypper &>/dev/null; then warn "    sudo zypper install gcc-c++ make cmake git"
        else warn "    sudo apt-get install -y build-essential cmake git"; fi
    else
        warn "A wheel exists for this python — re-run: \"$PYTHON_VENV\" -m pip install llama-cpp-python"
    fi
    VERIFY_LLAMA=0
else
    ok "llama-cpp-python ready ($("$PYTHON_VENV" -c 'import llama_cpp;print(llama_cpp.__version__)' 2>/dev/null))."
    VERIFY_LLAMA=1
    if ! _llama_runtime_smoke; then
        if _llama_rebuild_for_this_cpu; then
            ok "llama-cpp-python rebuilt for this CPU ($("$PYTHON_VENV" -c 'import llama_cpp;print(llama_cpp.__version__)' 2>/dev/null))."
        else
            warn "llama-cpp-python imports but crashes at runtime — ELI cannot load models."
            warn "Install a C++ toolchain and re-run install.sh, or run: bash install.sh"
            VERIFY_LLAMA=0
        fi
    fi
fi

# Verify GPU offload actually compiled into llama-cpp (catch a silent CPU-only wheel —
# this is exactly the trap where ELI runs 30-50x slower without anyone noticing).
if [ "$CPU_ONLY" -eq 0 ] && [ "$OS" != "Darwin" ]; then
    _GPU_KIND="$([ "$HAS_AMD" -eq 1 ] && echo ROCm || echo CUDA)"
    if "$PYTHON_VENV" -c "import llama_cpp,sys; sys.exit(0 if llama_cpp.llama_supports_gpu_offload() else 1)" 2>/dev/null; then
        echo "[OK] llama-cpp-python has ${_GPU_KIND} GPU offload."
    elif [ "$HAS_AMD" -eq 1 ]; then
        echo "[WARN] llama-cpp is CPU-only — ROCm/Vulkan GPU builds did not compile."
        echo "       ELI runs on CPU for now. For AMD GPU offload:"
        echo "         ROCm:  CMAKE_ARGS=\"-DGGML_HIP=on\" \"$PYTHON_VENV\" -m pip install --force-reinstall --no-cache-dir llama-cpp-python"
        echo "         Vulkan: CMAKE_ARGS=\"-DGGML_VULKAN=on\" \"$PYTHON_VENV\" -m pip install --force-reinstall --no-cache-dir llama-cpp-python"
    elif [ "$INSTALL_CUDA" -eq 1 ]; then
        echo "[WARN] prebuilt llama-cpp is CPU-only — installing CUDA toolkit and rebuilding from source..."
        attempt_cuda_toolkit || true
        CUDACXX="${CUDACXX:-$(command -v nvcc || echo /usr/local/cuda/bin/nvcc)}" \
            CMAKE_ARGS="-DGGML_CUDA=on" _pip install --force-reinstall --no-cache-dir llama-cpp-python --quiet || \
            echo "[WARN] CUDA source build failed — staying on CPU build."
        if "$PYTHON_VENV" -c "import llama_cpp,sys; sys.exit(0 if llama_cpp.llama_supports_gpu_offload() else 1)" 2>/dev/null; then
            echo "[OK] llama-cpp-python rebuilt with CUDA GPU offload."
        else
            echo "[WARN] still CPU-only — check the CUDA toolkit/driver. ELI will run (slowly) on CPU."
        fi
    else
        echo "[WARN] llama-cpp-python installed as CPU-ONLY (no CUDA offload) — ELI will be slow."
        echo "       Re-run with --install-cuda to auto-install the CUDA toolkit + rebuild, or manually:"
        echo "         CUDACXX=\"\$(command -v nvcc || echo /usr/local/cuda/bin/nvcc)\" \\"
        echo "         CMAKE_ARGS=\"-DGGML_CUDA=on\" \"$PYTHON_VENV\" -m pip install --force-reinstall --no-cache-dir llama-cpp-python"
    fi
    # The summary names the build that is installed, not the one that was planned.
    if ! "$PYTHON_VENV" -c "import llama_cpp,sys; sys.exit(0 if llama_cpp.llama_supports_gpu_offload() else 1)" 2>/dev/null; then
        BUILD_LABEL="CPU-only (the GPU build did not compile)"
    fi
fi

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
if ! ( cd "$SCRIPT_DIR" && _pip install -e ".[full]" ${_LOCKED[@]+"${_LOCKED[@]}"} ) \
   && ! ( cd "$SCRIPT_DIR" && _pip install -e ".[full]" ); then
    # pip installs a set all or nothing. Install ELI itself; its dependencies follow below.
    echo "[!] ELI and its full dependency set did not install together; installing ELI itself, then the dependencies."
    ( cd "$SCRIPT_DIR" && _pip install -e . --no-deps ) \
        || { [ -n "$WHEEL" ] && _pip install --no-deps "${WHEEL}"; } || true
fi

# Install remaining runtime requirements.
eli_progress eli 62 "Installing locked dependencies"
echo "[..] Installing dependencies from $(basename "$REQ")$([ "$REQ" = "$SCRIPT_DIR/requirements.lock.txt" ] && echo ' (frozen, reproducible)')..."
# The set below is installed over what is there (--ignore-installed). requirements.txt (--latest)
# and requirements-macos.txt list the inference engine, and over the build made above for this
# machine's GPU pip would put a plain one from PyPI, built again without the GPU flags. While that
# build imports, the set is installed from a copy of the file without it, beside the file so that
# any -r or -c line in it reads the same.
_ENGINE_LINE='^[[:space:]]*llama[-_.]cpp[-_.]python([^-_.[:alnum:]]|$)'
_requirements_but_the_installed_engine() {    # prints the requirements file to install from
    local req="$1" copy
    if ! grep -qiE "$_ENGINE_LINE" "$req" || ! ( cd / && "$PYTHON_VENV" -c "import llama_cpp" ) 2>/dev/null; then
        printf '%s\n' "$req"
        return 0
    fi
    copy="$(dirname "$req")/.eli-install-requirements.$$.txt"
    grep -viE "$_ENGINE_LINE" "$req" > "$copy" || true
    printf '%s\n' "$copy"
}
REQ_INSTALL="$(_requirements_but_the_installed_engine "$REQ")"
[ "$REQ_INSTALL" = "$REQ" ] || echo "[OK] Keeping the inference engine built above (llama-cpp-python is left out of $(basename "$REQ"))."
# ${_PIP_LINKS[@]} points pip at the bundled wheelhouse (--find-links) when the release
# shipped one, so a full-wheelhouse build installs with zero network; otherwise it's empty.
#
# The lock pins versions captured on ONE python/distro. Where a pin has no build, or one
# package fails to compile, pip installs none of the set (GUI toolkit included). The lock is
# a nicety, not a requirement: fall back to the RANGES, as a set, then one at a time.
if ! _pip install ${_PIP_LINKS[@]+"${_PIP_LINKS[@]}"} ${_LOCKED[@]+"${_LOCKED[@]}"} -r "$REQ_INSTALL" --quiet --ignore-installed; then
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
[ "$REQ_INSTALL" = "$REQ" ] || rm -f "$REQ_INSTALL"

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
if ( cd / && "$PYTHON_VENV" -c "import llama_cpp" ) 2>/dev/null; then
    ok "Build       ${B}llama-cpp ${BUILD_LABEL}${R}"
else
    warn "Build       ${B}llama-cpp NOT installed${R} — no local model until it is (see above)"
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
