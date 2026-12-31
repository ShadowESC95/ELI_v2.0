# ELI v2 — Release Pipeline

Tag-triggered release automation built on PyInstaller. Pushing a version tag
builds frozen bundles (Windows/macOS/Linux) and source packages (wheel, sdist,
deb, Windows portables, wheelhouses) in parallel on GitHub Actions, runs the whole
test suite against the real libraries, and attaches everything to the GitHub
Release for that tag once all of it has passed.

```
git tag v2.5.57
git push origin v2.5.57
```

produces on the Release page:

| Asset | Contents |
|---|---|
| `ELI-Setup-<v>.exe` | Windows installer (Inno Setup, per-user, no admin) |
| `ELI_v2-<v>-windows-x64.zip` | Windows portable — unzip, run `ELI\ELI.exe` |
| `ELI_v2-<v>-macos-arm64.dmg` | macOS 14 or later on an Apple chip (M1 or later): drag ELI.app to Applications |
| `ELI_v2-<v>-macos-intel.dmg` | macOS 13.5 or later on an Intel processor: the same, without image generation (PyTorch has no Intel Mac build); models run on the processor |
| `ELI_v2-<v>-x86_64.AppImage` | Linux — `chmod +x` and run (needs glibc 2.39 or newer; needs libfuse2, or `--appimage-extract-and-run`) |
| `ELI_v2-<v>-linux-portable.tar.gz` | classic source tarball (`./ELI_Setup.sh`) with the Piper voices, the text embedder, the GPU packs and offline GUI wheels |
| `ELI_v2-<v>-gpl-sources.tar.gz` | the exact source of the GPL packages the builds carry (piper-tts with espeak-ng, PyAutoGUI's helpers), listed in its `SOURCES.md`, and `LGPL_SOURCES.md` beside it: each LGPL package the builds carry (Qt for Python and the Qt inside it, zeroconf, chardet, python-xlib, ...), its version and the address of that version's source (`packaging/gpl_sources.py`) |
| `eli_v2_0-<v>-py3-none-any.whl` | pip-installable wheel (`pip install eli_v2_0-*.whl[full]`) |
| `eli_v2_0-<v>.tar.gz` | Python sdist for source installs |
| `ELI_v2-<v>-amd64.deb` | Debian package (`eli-v2` launcher) |
| `ELI_v2-<v>-windows-portable.zip` | Windows lean portable (source + wheel + install scripts) |
| `ELI_v2-<v>-windows-portable-full.zip` | Windows full offline portable (source + wheel + wheelhouse) |
| `ELI_v2-<v>-windows-arm64-portable.zip` | Windows on ARM lean portable (experimental, cross-built on Linux) |
| `ELI_v2-<v>-wheelhouse.tar.gz` | Offline Windows dependency wheels (cp311/cp312) |
| `ELI_v2-<v>-wheelhouse-arm64.tar.gz` | The same for Windows on ARM (gaps expected) |
| `WHEELHOUSE.txt` | Manifest of wheels inside the x64 wheelhouse archive |
| `WHEELHOUSE-arm64.txt` | The same for the Windows on ARM wheelhouse (when it was built) |
| `RELEASE_NOTES.md` | Release summary stub |
| `SHA256SUMS.txt` | checksums for all of the above |

## The engines before the tag

`gpu-packs.yml` builds one engine per kind of computer from `packaging/llama_source.py` and publishes them to this
repository's `gpu-packs` release, each at the version in `packaging/llama_cpp_constraints.txt`:

| File | For |
|---|---|
| `vulkan-…linux_x86_64`, `…win_amd64` | AMD, Intel and Qualcomm cards, integrated graphics, and NVIDIA cards whose driver is too old for CUDA; the installers' ready-made engine |
| `vulkan-…linux_aarch64` | ARM Linux |
| `vulkan-…macosx_13_0_x86_64` | Intel Macs: Vulkan through MoltenVK, which is inside. llama.cpp's Metal code is written for Apple's chips |
| `metal-…macosx_14_0_arm64` | Macs with an Apple chip |
| `cuda-…linux_x86_64`, `…win_amd64` | NVIDIA cards. Vulkan is inside for another maker's card beside one, and is loaded only then |

Installed apps, the installers and the Mac builds take theirs from there. When the pin moves, run
`gh workflow run gpu-packs.yml --ref main` (a push to `main` that changes the pin or `llama_source.py` starts it too), wait
for it (the CUDA builds take longest), then tag: the version guard stops a tag whose files are not all published. Run on
another branch it builds and starts them all and publishes nothing. A published file is never replaced: installed apps
download it at any moment, and 2.5.31's tag rebuilt the Linux CUDA pack under apps that were updating (half a file, then a
404). A different build is a different version, and an app only takes a pack of its own.

An engine built with nothing said has one CPU library per processor level (x86-64 and ARM Linux), and ggml loads the best
this processor runs; on an Apple chip it is built for the M1, which every later one runs. `packaging/llama_source.py` sets
this, installs the libraries into `llama_cpp/lib` and has the bindings load them.

## A card is asked before it is used

`eli/core/card_check.py` runs a small model on each graphics card and on the processor, in a process of its own, and compares
the answers. A card that gives others, or ends the test, is left out and the rest are used; the verdict is kept in
`artifacts/card_check.json` until the engine or a driver changes. `python -m eli.core.card_check` says what it found.

## What every bundle holds

All frozen bundles include the Piper voices of the project's `local-assets-v2.1`
release (the voices cleared for redistribution, pulled at build time by
`packaging/ci_fetch_assets.sh`), the text embedder (nomic-embed-text, for memory
recall), and a second `ELI-Server` executable (console) for the phone/web server.
GGUF chat/vision/image model weights remain first-run downloads into the per-user
`ELI_v2` root.

## GPU acceleration in frozen builds

The Windows and Linux bundles run models on the processor until they have the **GPU pack** for the card found, which the
app offers on its first start. The Mac apps carry their graphics library themselves and need none.

```
ELI --install-gpu-pack        # AppImage: ./ELI_v2-*.AppImage --install-gpu-pack
```

(`ELI-Server.exe --install-gpu-pack` shows console progress on Windows.) It downloads the pack for this computer from the
`gpu-packs` release into `<ELI root>/runtime/gpu`, starts it, has the card answer beside the processor, and keeps it only when
it does; otherwise it tries the next one for that card and in the end says why models stay on the processor. The pack is
used from the next launch. `--vulkan` and `--cuda` ask for one kind.
`ELI --remove-gpu-pack` takes it out again.

## Moving parts

| File | Role |
|---|---|
| `ELI.spec` | PyInstaller spec — one-dir build, all platforms. Data files come from `git ls-files` only (personal files/models can never leak), plus the Piper voices and the text embedder CI fetches before the build (`ELI_REQUIRE_VOICES=1` / `ELI_REQUIRE_EMBEDDER=1` fail a build without them). Version read from `pyproject.toml`. |
| `packaging/pyinstaller/eli_entry.py` | Frozen entry script → `eli.gui.app:main`. Also dispatches `ELI-Server`/`--server` → `api.server:main`, `--selftest` (real import-stack boot check CI runs on every built bundle), `--license` (the licence, AGPL-3.0 with its NOTICE), `--mcp-server` / `--mcp-config` (ELI as an MCP server, through `eli/__main__.py`), `--install-gpu-pack` / `--remove-gpu-pack`, `--fresh-start`, and on Linux `--integrate` / `--uninstall`. |
| `packaging/pyinstaller/rthook_eli_frozen_paths.py` | Runtime hook: pins `ELI_PROJECT_ROOT`/data/config/models to the per-user root — `%LOCALAPPDATA%\ELI_v2`, `~/Library/Application Support/ELI_v2`, `~/.local/share/ELI_v2` — the same place previous ELI releases used, so models/settings carry over on upgrade. `ELI_PROJECT_ROOT` env overrides. |
| `packaging/pyinstaller/gen_version_info.py` + `packaging/windows/version.rc.in` | Generates `build/version.rc` (Windows version resource) from `pyproject.toml`. |
| `packaging/windows/installer.iss` | Inno Setup installer for the frozen bundle (the older `ELI_Setup.iss` still serves the source-portable flow). |
| `packaging/macos/build-dmg.sh` | Ad-hoc signs `dist/ELI.app`, builds the `.dmg`. |
| `packaging/linux/build-appimage-pyinstaller.sh` | Wraps `dist/ELI` into an AppImage (`appimagetool` from PATH, else the current download, else the AppImageKit 13 release). Writes the glibc floor into it and the launcher that checks it. |
| `packaging/linux/glibc_floor.py` | Reads the oldest glibc a built bundle starts on out of its binaries. |
| `packaging/linux/trim_bundle.py` | Takes Qt's GTK theme and GLib network plug-ins, and every library only they need, out of the Linux bundle (see the end of this page). |
| `packaging/llama_source.py` + `packaging/llama_cpp_constraints.txt` | The llama-cpp-python every bundle and GPU pack is built from, and its version. |
| `.github/workflows/gpu-packs.yml` | The engine for each kind of computer, published to the `gpu-packs` release ("The engines before the tag"). |
| `packaging/lock_constraints.py` | Turns `requirements.lock.txt` into the constraints every build job installs under (`PIP_CONSTRAINT`). |
| `packaging/ci_linux_deps.sh` / `packaging/ci_fetch_assets.sh` | The Linux build's system libraries and Python stack (CPU torch first); the voices and the embedder every build bundles. |
| `requirements-build.txt` | Pinned build tooling (PyInstaller etc.) for reproducible builds. |
| `.github/workflows/release.yml` | The pipeline: version guard → Windows, macOS and Linux builds, the source packages and the whole test suite (real libraries) in parallel → Release upload once every job has passed. |

## The Linux build image decides who can run the download

Every Linux job in `release.yml` and `gpu-packs.yml` runs on **`ubuntu-24.04`**, by name. A Linux
program only starts where the system library (glibc) is at least as new as the one it was built
against, so the AppImage built there needs **glibc 2.39** or newer. `ubuntu-latest` is not a
version: GitHub repoints it to a newer Ubuntu from time to time, and the same workflow would then
produce an AppImage that no longer starts on the systems it runs on today, with nothing in the
repository to show for it.

- `LINUX_GLIBC_FLOOR` in `release.yml` declares the floor. The Linux job runs
  `packaging/linux/glibc_floor.py dist/ELI --max $LINUX_GLIBC_FLOOR`, which reads what every
  binary in the bundle asks for and fails the build if any asks for more.
- The AppImage ships the measured number (`usr/share/eli/min-glibc`). Its launcher compares it
  with the system and, on one too old, says so in a sentence (and a dialog when there is no
  terminal) instead of the loader's `version 'GLIBC_2.38' not found`.
- The GPU packs are loaded into the app and use the C++ runtime it ships, so they are built on
  the same image. A pack built on a newer one would fail to load in every app already installed.
- The release notes and the README state the floor.

To move the floor on purpose, change together: the image in both workflows,
`LINUX_GLIBC_FLOOR`, and the Linux row of the README. `tests/test_linux_build_baseline.py` fails
when they disagree or when a build job goes back to a `-latest` image. The test matrix in
`cross-platform-smoke.yml` stays on `ubuntu-latest` on purpose: that one should follow the newest
system.

## What is (deliberately) not bundled

* **GGUF chat / vision models and diffusion weights** — up to 100 GB; the app
  downloads what the user picks on first run. (The one exception is the small text
  embedder, which every bundle carries.)
* **Piper voices not cleared for redistribution** — ryan, lessac and cori (see
  `packaging/runtime_asset_manifest.json` and `models/MODEL_LICENSES.md`) are not in
  the `local-assets-v2.1` release, so no bundle carries them; a user can still
  download them for personal use.
* **PyQt** — GPL; the frozen bundle is PySide6-only (excluded in `ELI.spec`).
* **Nothing ELI needs to run its features is left out.** Voice input and output, the
  window, the server, documents, vision, web search, wake words, the scientific stack, the
  device drivers and yt-dlp are `pyproject.toml`'s dependencies, so every build installs them
  and fails if one cannot be installed. The extras are what is built for, or chosen by, the
  machine's GPU: `llm` (the inference engine) is in `REQUIRED_EXTRAS`, `image` in
  `OPTIONAL_EXTRAS`. `tests/claims/test_runtime_dependencies.py` fails when ELI imports a
  package that is not declared this way.
* **Optional extras without wheels for a platform** — each `OPTIONAL_EXTRAS`
  group in `release.yml` installs independently; a group with no wheels for
  that OS is skipped with a workflow warning and ELI degrades cleanly
  (same behaviour as a source install without that extra).

## Local builds

```
python3.12 -m venv .venv-build && source .venv-build/bin/activate   # the release builds on 3.12 (release.yml PYTHON_VERSION)
pip install -r requirements-build.txt
llama_src="$(python packaging/llama_source.py)"                  # the llama-cpp-python the release bundles
pip install "$llama_src"
pip install ".[llm]"      # ELI's dependencies and release.yml's REQUIRED_EXTRAS; + optional extras you want bundled
python -m eli.core.init_data && python tools/bootstrap_claims_artifacts.py
GITHUB_REPOSITORY=ShadowESC95/ELI_v2.0 bash packaging/ci_fetch_assets.sh   # voices + embedder (needs a logged-in gh)
pyinstaller --noconfirm --clean ELI.spec

# then, per platform:
iscc packaging\windows\installer.iss /DMyAppVersion=<version>   # Windows installer
bash packaging/macos/build-dmg.sh                               # macOS dmg
bash packaging/linux/build-appimage-pyinstaller.sh              # Linux AppImage
```

## Cutting a release

1. Bump `[project].version` in `pyproject.toml` and `_DEFAULT_RELEASE_TAG` in
   `eli/kernel/self_upgrade.py` (`tests/test_pyproject_packaging.py` fails when the
   two disagree; it pins no version of its own).
2. Commit, push, tag `v<version>`, push the tag. The `guard` job fails fast
   if the tag and `pyproject.toml` disagree.
3. Watch: `gh run watch` / Actions tab. The Release is created automatically
   with generated notes + artifacts.

`workflow_dispatch` runs the same builds without publishing a Release
(artifacts land on the workflow run) — use it to dry-run pipeline changes.

## Manual steps that remain (signing)

Unsigned builds work but trip OS trust prompts:

* **Windows**: SmartScreen shows "unknown publisher", and **Smart App Control** (or an organisation's
  Application Control policy) refuses unsigned files outright: a tester's PC refused
  `llama_cpp\lib\llama.dll` with `WinError 4551`, so no model could load. Smart App Control checks every
  file a process loads, so signing has to cover **every unsigned PE in the bundle** (`ELI.exe`, each
  `.dll` and `.pyd` under `dist\ELI\`, the GPU packs' libraries), then the produced `ELI-Setup-*.exe`,
  with an **RSA** certificate from a provider Windows trusts (it does not count ECC signatures or
  self-signed certificates): Azure Artifact Signing (individual developers in the US or Canada,
  organisations in the regions Microsoft lists) or an OV code-signing certificate from a CA, whose key
  is kept on a hardware token or a cloud HSM. **v2 is set up for SignPath's open-source programme**
  (certificate by SignPath Foundation): `release.yml` signs the bundle's program files before the
  portable zip and the installer are made, then the installer, and `gpu-packs.yml` the Windows packs'
  libraries, once the project is accepted and `SIGNPATH_API_TOKEN` is set; until then every signing step
  is skipped. The policy and the owner's steps are in `docs/CODE_SIGNING.md`.
* **macOS**: the .app is ad-hoc signed only; Gatekeeper stops it the first time, and from macOS 15 a
  right-click → Open no longer lets it through: System Settings → Privacy & Security → Open Anyway (the
  dmg carries "Read me first - opening ELI.txt" saying so). Proper distribution needs an Apple
  Developer ID Application certificate + `codesign --options runtime`, then
  `xcrun notarytool submit … --wait` and `xcrun stapler staple` on the dmg.
* **Linux**: no signing required; verify via `SHA256SUMS.txt`.

## The installers are run, not only the packages

`installer-smoke.yml` runs `install.sh --cpu-only --yes --no-model` on Ubuntu 22.04, Ubuntu 24.04
and macOS, and `install.ps1 -CpuOnly -Yes -NoModel` on Windows, on a clean runner, whenever an
installer, a requirement file, `pyproject.toml` or the environment script changes, and once a week (a new Python or
a new wheel upstream can break an installer with no commit here). It then checks the environment
holds ELI and what it cannot run without (`scripts/eli_env.py verify --strict`: also no package
left behind that was built for another version of one installed), starts the window toolkit and
starts the server. Not covered there: a GPU build, a model load, and the packaged apps, which
`release.yml` builds and starts.

On Linux the release removes GTK and GLib's I/O library from the bundle before it is started
and packed (`packaging/linux/trim_bundle.py`), and fails if either plug-in that brings them in
is still there.
