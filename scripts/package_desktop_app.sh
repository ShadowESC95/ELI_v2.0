#!/usr/bin/env bash
# Build a portable desktop application package for ELI Pro.
# Default package excludes heavyweight model/voice assets; restore them from GitHub release after install.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# Optional: point at a clean release-asset tree (CI / local-assets-v2.1 restore) instead
# of copying an entire developer models/ folder that may include finetune checkpoints.
ASSET_ROOT="${ELI_ASSETS_SRC:-$ROOT}"
if [ -x "$ROOT/.venv/bin/python3" ]; then
  PYTHON="${PYTHON:-$ROOT/.venv/bin/python3}"
else
  PYTHON="${PYTHON:-python3}"
fi
VERSION="$(cd "$ROOT" && "$PYTHON" - <<'PY'
import sys
sys.path.insert(0, ".")
from eli.core.toml_util import load_toml
print(load_toml("pyproject.toml")["project"]["version"])
PY
)"
APP_NAME="ELI_v2"
OUT_DIR="$ROOT/dist/app_packages"
WORK_DIR="$ROOT/build/app-package"
WITH_ASSETS=0
SKIP_WHEEL=0
REPO="${GITHUB_REPOSITORY:-ShadowESC95/ELI_v2.0}"
TAG="${ELI_ASSET_RELEASE_TAG:-local-assets-v2.1}"

usage() {
  cat <<EOF_USAGE
Usage: scripts/package_desktop_app.sh [options]

Options:
  --with-assets           Include local models/ and tts_piper/ in the tarball. Huge; off by default.
  --skip-wheel            Do not rebuild the Python wheel before packaging.
  --out-dir PATH          Output directory. Default: $OUT_DIR
  --repo OWNER/REPO       GitHub asset repo recorded in install notes. Default: $REPO
  --tag TAG               GitHub asset release tag recorded in install notes. Default: $TAG
  -h, --help              Show help.

Output:
  dist/app_packages/ELI_v2-${VERSION}-linux-portable.tar.gz
EOF_USAGE
}

while [ "$#" -gt 0 ]; do
  case "$1" in
    --with-assets) WITH_ASSETS=1 ;;
    --skip-wheel) SKIP_WHEEL=1 ;;
    --out-dir)
      shift
      OUT_DIR="$(mkdir -p "$1" && cd "$1" && pwd)"
      ;;
    --repo)
      shift
      REPO="${1:?--repo requires OWNER/REPO}"
      ;;
    --tag)
      shift
      TAG="${1:?--tag requires a value}"
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Unknown option: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
  shift
done

command -v git >/dev/null 2>&1 || { echo "git is required" >&2; exit 1; }
command -v tar >/dev/null 2>&1 || { echo "tar is required" >&2; exit 1; }

mkdir -p "$OUT_DIR" "$WORK_DIR"
STAGING="$WORK_DIR/${APP_NAME}-${VERSION}-linux-portable"
rm -rf "$STAGING"
mkdir -p "$STAGING"

# NOTE: the wheel is built LATER, from the clean git-archive staging tree (not this dirty
# working tree), so the shipped binary always matches the shipped source — no stale or
# untracked modules leak into the wheel and reproducibility holds.

echo "[package] exporting committed source from HEAD"
if [ "$WITH_ASSETS" -eq 1 ]; then
  (cd "$ROOT" && git archive --format=tar HEAD) | tar -xf - -C "$STAGING"
else
  (cd "$ROOT" && git archive --format=tar HEAD -- ':!:models/**' ':!:tts_piper/**') | tar -xf - -C "$STAGING"
fi

mkdir -p "$STAGING/dist" "$STAGING/packaging/desktop" "$STAGING/models" "$STAGING/tts_piper" "$STAGING/blueprints"
# License docs live under models/ but models/** is excluded from the lean archive — copy explicitly
for _lic in MODEL_LICENSES.md README.txt; do
  [ -f "$ROOT/models/$_lic" ] && cp "$ROOT/models/$_lic" "$STAGING/models/"
done
if [ -f "$ROOT/packaging/desktop/Eli_Icon.png" ]; then
  if [ -x "$ROOT/.venv/bin/python" ] 2>/dev/null || [ -x "$PYTHON" ]; then
    _GEN_PY="${PYTHON:-python3}"
    [ -x "$ROOT/.venv/bin/python" ] && _GEN_PY="$ROOT/.venv/bin/python"
    "$_GEN_PY" "$ROOT/scripts/generate_branding_icons.py" 2>/dev/null || true
  fi
  cp "$ROOT/packaging/desktop/Eli_Icon.png" "$STAGING/packaging/desktop/"
  cp "$ROOT/packaging/desktop/Eli_Icon.png" "$STAGING/blueprints/"
  for _ic in Eli_Icon.ico eli-48.png eli-128.png eli-256.png; do
    [ -f "$ROOT/packaging/desktop/$_ic" ] && cp "$ROOT/packaging/desktop/$_ic" "$STAGING/packaging/desktop/"
  done
fi
# Build the wheel FROM the staging tree (the exact git-archive source we ship), so the
# shipped binary == shipped source. Only this version's wheel ends up in dist/.
if [ "$SKIP_WHEEL" -eq 0 ]; then
  echo "[package] building wheel from clean staging tree ($PYTHON)"
  # this Python's own build backend when it has one (works offline). Python 3.12 stopped
  # shipping setuptools, so otherwise the build fetches it into an isolated environment.
  ( cd "$STAGING" && { "$PYTHON" -m build --wheel --no-isolation || "$PYTHON" -m build --wheel; } ) \
    || { echo "[package] wheel build failed" >&2; exit 1; }
  # keep only this version's wheel in the staged dist/
  find "$STAGING/dist" -maxdepth 1 -name 'eli_v2_0-*.whl' ! -name "eli_v2_0-${VERSION}-*.whl" -delete 2>/dev/null || true
  # Remove setuptools build cruft `python -m build` leaves in the tree: an .egg-info on
  # PYTHONPATH makes pip think ELI is already installed (unmet-deps warnings + skipped
  # editable install), and build/lib/ is a duplicate source tree. Neither ships.
  rm -rf "$STAGING/build/lib" "$STAGING/build/bdist."* "$STAGING"/*.egg-info 2>/dev/null || true
fi

# Regenerate capability_manifest.json in the package from the staged code (git tracks one, which
# can be older than the code) — this is the installer's offline fallback copy.
( cd "$STAGING" && PYTHONPATH="$STAGING" "$PYTHON" -c \
  "from eli.tools.registry.capability_updater import update_capability_manifest; update_capability_manifest()" ) \
  >/dev/null 2>&1 || echo "[package] (manifest pre-gen skipped — installer will regenerate)"

# Offline wheelhouse — portable packages must install the GUI offline on first run.
# ELI_PORTABLE_WHEELHOUSE=1 (default for release builds): PySide6 + bootstrap deps.
# ELI_FULL_WHEELHOUSE=1: entire pinned lock (large; may exceed GitHub 2 GiB cap).
# ELI_BUNDLE_TORCH=1: optional CPU torch wheel (opt-in — size budget).
echo "[package] wheelhouse (portable=${ELI_PORTABLE_WHEELHOUSE:-1}, torch=${ELI_BUNDLE_TORCH:-0}, full=${ELI_FULL_WHEELHOUSE:-0})"
mkdir -p "$STAGING/wheelhouse"
if [ "${ELI_PORTABLE_WHEELHOUSE:-1}" = "1" ]; then
  echo "[package]   bundling portable GUI bootstrap wheels (offline-first install)…"
  if [ -f "$ROOT/requirements-portable-bootstrap.txt" ]; then
    "$PYTHON" -m pip download -r "$ROOT/requirements-portable-bootstrap.txt" \
      -d "$STAGING/wheelhouse" --prefer-binary -q 2>/dev/null || true
  fi
  for _plat in manylinux2014_x86_64 manylinux2014_aarch64; do
    for _pv in $("$PYTHON" "$ROOT/scripts/eli_env.py" versions | tr -d .); do      # what pyproject declares
      "$PYTHON" -m pip download -d "$STAGING/wheelhouse" \
        --platform "$_plat" --python-version "$_pv" --implementation cp \
        --abi "cp${_pv}" --only-binary=:all: --prefer-binary \
        'PySide6>=6.6.0' 'shiboken6>=6.6.0' -q 2>/dev/null || true
    done
  done
fi
if [ "${ELI_BUNDLE_TORCH:-0}" = "1" ]; then
  "$PYTHON" -m pip download torch -d "$STAGING/wheelhouse" \
      --platform manylinux2014_x86_64 --python-version 312 --implementation cp \
      --abi cp312 --only-binary=:all: --no-deps -q 2>/dev/null || true
fi
if [ "${ELI_FULL_WHEELHOUSE:-0}" = "1" ] && [ -f "$ROOT/requirements.lock.txt" ]; then
  echo "[package]   downloading full pinned wheel set (this is large, needs network)…"
  "$PYTHON" -m pip download -r "$ROOT/requirements.lock.txt" -d "$STAGING/wheelhouse" \
      --prefer-binary -q 2>/dev/null || echo "[package]   (some wheels unavailable — install will fetch those)"
fi
if [ -n "$(ls -A "$STAGING/wheelhouse" 2>/dev/null)" ]; then
  _wh_count="$(ls -1 "$STAGING/wheelhouse"/*.whl 2>/dev/null | wc -l || true)"
  echo "[package] wheelhouse: ${_wh_count} wheel(s)"
  if [ "${ELI_PORTABLE_WHEELHOUSE:-1}" = "1" ] && [ "${_wh_count:-0}" -lt 1 ]; then
    echo "[package] ERROR: portable wheelhouse is empty — offline GUI install will fail." >&2
    exit 1
  fi
else
  if [ "${ELI_PORTABLE_WHEELHOUSE:-1}" = "1" ]; then
    echo "[package] ERROR: portable wheelhouse missing — offline GUI install will fail." >&2
    exit 1
  fi
  rmdir "$STAGING/wheelhouse" 2>/dev/null || true
fi
cp "$ROOT/requirements-portable-bootstrap.txt" "$STAGING/" 2>/dev/null || true

# GPU acceleration packs — offline install for AppImage-style frozen builds and as a
# fallback when install.sh cannot compile CUDA (e.g. rolling distros). Vulkan ~90MB;
# CUDA wheel is larger but included when present in the build tree or gpu-packs release.
echo "[package] bundling GPU acceleration packs (offline-first)…"
mkdir -p "$STAGING/gpu-packs"
if [ -d "$ROOT/gpu-packs" ] && compgen -G "$ROOT/gpu-packs/*.whl" >/dev/null 2>&1; then
  cp "$ROOT/gpu-packs/"*.whl "$STAGING/gpu-packs/" 2>/dev/null || true
elif command -v gh >/dev/null 2>&1; then
  _gpu_repo="${GITHUB_REPOSITORY:-ShadowESC95/ELI_v2.0}"
  gh release download gpu-packs --repo "$_gpu_repo" --clobber \
    --pattern "vulkan-*linux_x86_64*.whl" --dir "$STAGING/gpu-packs" 2>/dev/null || true
  gh release download gpu-packs --repo "$_gpu_repo" --clobber \
    --pattern "cuda-*linux_x86_64*.whl" --dir "$STAGING/gpu-packs" 2>/dev/null || true
fi
if compgen -G "$STAGING/gpu-packs/*.whl" >/dev/null 2>&1; then
  # Keep only the newest wheel per backend. `gh release download --pattern`
  # grabs every matching asset, and a stale prior version left sitting on the
  # gpu-packs release alongside the current one (e.g. mid-rebuild) silently
  # doubles this bundle's dead weight with a wheel that never gets picked at
  # install time anyway (the picker already prefers the highest version).
  for _backend in vulkan cuda; do
    _newest="$(for _f in "$STAGING/gpu-packs/${_backend}-"*.whl; do
      [ -e "$_f" ] || continue
      _ver="$(basename "$_f" | grep -oE '[0-9]+\.[0-9]+\.[0-9]+' | head -1)"
      [ -n "$_ver" ] && printf '%s\t%s\n' "$_ver" "$_f"
    done | sort -V | tail -1 | cut -f2)"
    [ -n "$_newest" ] || continue
    for _f in "$STAGING/gpu-packs/${_backend}-"*.whl; do
      [ -e "$_f" ] && [ "$_f" != "$_newest" ] && rm -f "$_f"
    done
  done
  echo "[package] gpu-packs: $(ls -1 "$STAGING/gpu-packs"/*.whl | wc -l) wheel(s)"
else
  echo "[package] (no gpu-packs bundled — frozen/AppImage builds will download at first launch)"
  rmdir "$STAGING/gpu-packs" 2>/dev/null || true
fi

# Starter model — bundle a usable GGUF so a fresh install answers out of the box. By default the
# catalog's smallest chat model under an open licence that models/ holds (model_download.py
# starter_model): the package goes to every user, so a non-commercial model is never the default.
# ELI_STARTER_MODEL=<filename in models/> picks one by hand. Users can still download any other
# model from the full catalog during setup — this is just the one the package ships with.
STARTER_MODEL="${ELI_STARTER_MODEL:-$(cd "$ROOT" && PYTHONPATH="$ROOT" "$PYTHON" -m eli.core.model_download --starter "$ASSET_ROOT/models" 2>/dev/null || true)}"
if [ -n "$STARTER_MODEL" ] && [ -f "$ASSET_ROOT/models/$STARTER_MODEL" ]; then
  echo "[package] bundling starter model: $STARTER_MODEL ($(du -h "$ASSET_ROOT/models/$STARTER_MODEL" | cut -f1))"
  mkdir -p "$STAGING/models"; cp "$ASSET_ROOT/models/$STARTER_MODEL" "$STAGING/models/"
  # A "full" package (starter model present) also bundles the small aux weights the installer
  # would otherwise fetch from HF — which can 403 on unauthenticated bulk downloads (observed).
  # Embedder (memory/RAG) + default Piper voice → a full install is genuinely offline-capable.
  _EMB="$ASSET_ROOT/models/embeddings/nomic-embed-text-v1.5.Q4_K_M.gguf"
  if [ -f "$_EMB" ]; then
    mkdir -p "$STAGING/models/embeddings"; cp "$_EMB" "$STAGING/models/embeddings/"
    echo "[package] bundling embedder (memory/RAG): $(du -h "$_EMB" | cut -f1)"
  fi
  for _vd in "$ASSET_ROOT/tts_piper/piper" "$ASSET_ROOT/models/tts/piper"; do
    if [ -f "$_vd/en_US-amy-medium.onnx" ]; then
      mkdir -p "$STAGING/tts_piper/piper"
      cp "$_vd/en_US-amy-medium.onnx" "$_vd/en_US-amy-medium.onnx.json" "$STAGING/tts_piper/piper/" 2>/dev/null || true
      echo "[package] bundling default Piper voice (amy-medium)"
      break
    fi
  done
else
  echo "[package] no starter model (${STARTER_MODEL:-none under an open licence} in $ASSET_ROOT/models) — skipping (installer will download one)"
fi

if [ "$WITH_ASSETS" -eq 1 ]; then
  echo "[package] including model/voice assets from $ASSET_ROOT (this can be very large)"
  [ -d "$ASSET_ROOT/models" ] && cp -a "$ASSET_ROOT/models/." "$STAGING/models/"
  [ -d "$ASSET_ROOT/tts_piper" ] && cp -a "$ASSET_ROOT/tts_piper/." "$STAGING/tts_piper/"
fi

cat > "$STAGING/RUN_ELI.sh" <<'RUN_EOF'
#!/usr/bin/env bash
set -euo pipefail
APP_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec "$APP_ROOT/scripts/eli_startup.sh" "$@"
RUN_EOF
chmod +x "$STAGING/RUN_ELI.sh"

cat > "$STAGING/INSTALL_ELI.sh" <<'INSTALL_EOF'
#!/usr/bin/env bash
set -euo pipefail
APP_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec "$APP_ROOT/scripts/eli_setup.sh" "$@"
INSTALL_EOF
chmod +x "$STAGING/INSTALL_ELI.sh"

cat > "$STAGING/ELI_Setup.sh" <<'SETUP_EOF'
#!/usr/bin/env bash
# Double-click friendly name — same as scripts/eli_setup.sh (grandparent setup).
set -euo pipefail
APP_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec "$APP_ROOT/scripts/eli_setup.sh" "$@"
SETUP_EOF
chmod +x "$STAGING/ELI_Setup.sh"

# Every shell helper must be executable out of the tarball (Permission denied
# on diagnose scripts was a real fresh-install failure on some portable extracts).
while IFS= read -r -d '' _sh; do
  chmod +x "$_sh"
done < <(find "$STAGING" -type f \( -name '*.sh' -o -name 'eli_diagnose.sh' \) -print0)

cat > "$STAGING/packaging/desktop/ELI_v2.desktop.template" <<'DESKTOP_EOF'
[Desktop Entry]
Name=ELI v2.0
GenericName=Local AI Assistant
Comment=Local AI cognitive runtime and assistant
Exec=eli-v2-run gui
Icon=eli-v2
Type=Application
Categories=Utility;
Keywords=ai;assistant;llm;local;eli;eli_v2_0;
StartupNotify=true
Terminal=false
StartupWMClass=ELI
DESKTOP_EOF

cat > "$STAGING/packaging/desktop/install_desktop_launcher.sh" <<'DESKTOP_INSTALL_EOF'
#!/usr/bin/env bash
# Prefer the redistribution-safe installer (stable eli-v2-run + install_root pointer).
set -euo pipefail
APP_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
exec bash "$APP_ROOT/scripts/install_desktop_apps.sh"
DESKTOP_INSTALL_EOF
chmod +x "$STAGING/packaging/desktop/install_desktop_launcher.sh"

cat > "$STAGING/README_INSTALL.txt" <<README_EOF
ELI v2.0 — portable download-and-run package

Hardware (honest):
  Best tested: Linux x86_64 + NVIDIA GPU.
  Windows/macOS/AMD builds exist; expect rough edges — feedback welcome.

Quick start (easiest):
  chmod +x ELI_Setup.sh && ./ELI_Setup.sh          # guided one-click setup (recommended)
  # If you see "Please install PySide6": bash install.sh --yes --auto-model
  # Full beginner guide: first time Installation/INSTALLATION_GUIDE.md
  # picks chat models from full catalog + installs voice/embedder

Why is this tarball larger than the AppImage?
  This package bundles offline gpu-packs/ (CUDA + Vulkan llama-cpp wheels).
  The AppImage downloads GPU packs on first launch to stay under GitHub's 2 GiB limit.

Chat models (7 in catalog):
  qwen2.5-3b, qwen2.5-7b, qwen3-8b, falcon3-10b, phi-4, qwen3.6-35b-a3b, falcon-h1-34b
  Always installed: nomic embedder (~85 MB) + voice (whisper + piper)
  Re-pick later: .venv/bin/python -m eli.core.model_download --choose

Full new-user guide (all OS, every command):
  blueprints/new_user_install_guide.pdf

Phone / tablet (LAN + microphone):
  ./scripts/eli_serve.sh --lan --https

Linux AppImage (double-click after chmod +x):
  See GitHub Releases — ELI_v2-*-x86_64.AppImage

Windows Setup.exe:
  See GitHub Releases — ELI-Setup-*.exe (or ELI_Setup.bat inside the zip)

Classic portable:
  1. ./INSTALL_ELI.sh
  2. ./RUN_ELI.sh --with-github-assets    # optional model/voice pack
  3. ./RUN_ELI.sh                         # launch ELI

Daily use:
  ./RUN_ELI.sh
  eli-v2    (or eli2: the commands setup installs in ~/.local/bin)

Model/voice pack (separate download — tag: local-assets-v2.1):
  gh auth login
  ./RUN_ELI.sh --with-github-assets
  # or: .venv/bin/python scripts/restore_github_asset_files.py --repo $REPO --tag $TAG
  # Ryan (NC-SA) and Lessac (uncleared) voices are skipped — see models/MODEL_LICENSES.md

Desktop launcher:
  ./packaging/desktop/install_desktop_launcher.sh

Data folders (auto-created on first run):
  artifacts/db/  artifacts/runtime/  config/

Terminal command:
  Setup installs ~/.local/bin/eli-v2 and ~/.local/bin/eli2 (later: bash scripts/fix_eli_shell_env.sh).
  If your shell cached an older one: hash -r

Licence:
  ELI v2 is open source under the GNU AGPL 3.0 with the terms in NOTICE: a
  copy you share comes with its source, keeps the NOTICE, and a changed copy
  is marked as changed and named as your own.
  Full terms:  ./LICENSE      (or run: eli --license)
  Third-party: ./THIRD_PARTY_NOTICES.md, ./models/MODEL_LICENSES.md

ELI v3 is in private development (not linked from this package).
README_EOF

PACKAGE="$OUT_DIR/${APP_NAME}-${VERSION}-linux-portable.tar.gz"
rm -f "$PACKAGE" "$PACKAGE.sha256"
echo "[package] creating $PACKAGE"
(
  cd "$WORK_DIR"
  tar -czf "$PACKAGE" "$(basename "$STAGING")"
)
(cd "$OUT_DIR" && sha256sum "$(basename "$PACKAGE")" > "$(basename "$PACKAGE").sha256")

echo "[package] complete"
echo "  $PACKAGE"
echo "  $PACKAGE.sha256"
