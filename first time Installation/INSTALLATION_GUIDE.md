# ELI v2 — Installation Guide (every OS / machine / user)

**Release:** https://github.com/ShadowESC95/ELI_v2.0/releases/latest

This guide answers: **which download, which first click, and what the wizard actually installs.**

ELI is **local-first**. Inference stays on your machine. Offline-by-default after setup; model / voice / embedder downloads are deliberate one-time steps. ELI v2 is open source under the GNU AGPL 3.0 with the terms in `NOTICE` (`LICENSE`, `NOTICE`) (v2.5.35 and earlier: PolyForm Noncommercial; v2.5.36 to v2.5.42: Apache-2.0).

---

## 0. One path

```
GitHub Releases → pick OS asset
        ↓
  Frozen?  → AppImage / ELI-Setup.exe / .dmg / zip→ELI.exe
  Source?  → ./ELI_Setup.sh  |  ELI_Setup.bat  |  ./scripts/eli_setup.sh
        ↓
  GUI wizard → install.sh | install.ps1  (once)
        ↓
  databases + nomic + Piper/Whisper + chat GGUF (+ desktop icons)
        ↓
  Launch
```

Legacy names (`INSTALL_ELI.sh`, `install_eli.sh`, `eli_one_click_setup.sh`) only **redirect** here. `ELI_Setup.sh`, `INSTALL_ELI.sh` and `RUN_ELI.sh` are in the portable package; `ELI_Setup.bat` is in the Windows source zips (`ELI_v2-*-windows-portable*.zip`).

---

## 1. Does the wizard install “everything” for full functionality?

**Core product — yes (hard-fail until present):**

| Stage | What you get |
|-------|----------------|
| Core env | `.venv`, PySide6 (GUI), torch, ELI's inference engine for your card, Python deps |
| Databases | Blank local SQLite stores |
| Memory | **nomic** embedder (`model_download --aux`) |
| Voice | **Piper** TTS weights + **Whisper** STT cache |
| Chat | Starter **GGUF** sized by hardware (`--auto-model`) — any compatible GGUF later |
| Shortcuts | App menu / Start Menu where the OS supports it |

**Hardware:** every installer reads the computer the same way (`scripts/eli_env.py`) and takes the engine made for it:

| Hardware | Engine |
|----------|---------|
| NVIDIA | CUDA; Vulkan where the driver is too old for it |
| AMD, Intel (Arc, Iris Xe, UHD), Qualcomm, integrated graphics | Vulkan |
| Apple chip | Metal |
| Intel Mac | Vulkan |
| No graphics card | The processor |

The card is used when it gives the same answers as the processor in a short test; otherwise models run on the processor and
the installer says so.

**Best-effort (not hard-fail — may need admin / package manager):**  
OS tools such as `mpv`, `ffmpeg`, `tesseract`, `yt-dlp` (pip), clipboard/screenshot helpers. Installer tries; if the OS blocks them, features that need them show the exact install command when used.

**Not claimed as “100% on every machine”:**

- A chat model larger than your RAM/VRAM will be slow or fail to load — pick a smaller GGUF.
- Optional extras (XTTS “natural” voice, large vision models) are opt-in.
- Phones/tablets are **clients** of the PC/laptop web server — not native tablet apps.
- Speech uses a Piper program when one is found and otherwise the Piper library ELI installs (`piper-tts`), so on Windows too the voice weights are all that is needed.
- The inference engine comes ready-made for your system and card. Where there is none for it, it is compiled on your machine, which takes a C++ compiler and some minutes; the installer says what is missing.

So: the wizard makes **chat + memory + voice + GUI** complete and hardware-aware. It does **not** magically install every optional OS package or every optional model on every board.

---

## 2. Pick your download

| You are… | Download | First action |
|----------|----------|--------------|
| Windows, simplest | `ELI-Setup-<version>.exe` | Run Setup |
| Windows, unzip | `ELI_v2-*-windows-x64.zip` | `ELI\ELI.exe` |
| Windows, from source | `ELI_v2-*-windows-portable.zip` (or `-portable-full.zip`, offline) | `ELI_Setup.bat` or `install.bat` |
| Linux, simplest (glibc 2.39 or newer) | `ELI_v2-*-x86_64.AppImage` | `chmod +x` → run |
| Linux, editable / older system | `*-linux-portable.tar.gz` | `./ELI_Setup.sh` |
| Debian / Ubuntu package | `ELI_v2-*-amd64.deb` | `eli-v2` (first start installs into `~/.local/share/ELI_v2`) |
| macOS Apple Silicon | `*-macos-arm64.dmg` | Drag to Applications |
| macOS Intel | `*-macos-intel.dmg` | Drag to Applications |
| Clone / developer | git checkout | `./scripts/eli_setup.sh` |
| Android Termux | tree / clone | `bash scripts/install_android.sh` |

---

## 3. Step-by-step

### Linux AppImage
```bash
chmod +x ELI_v2-*-x86_64.AppImage
./ELI_v2-*-x86_64.AppImage
```

### Linux portable
```bash
tar -xzf ELI_v2-*-linux-portable.tar.gz
cd ELI_v2-*-linux-portable
chmod +x ELI_Setup.sh && ./ELI_Setup.sh
./RUN_ELI.sh
```

### Windows Setup
Run **`ELI-Setup-<version>.exe`**. Desktop shortcuts are **ELI** and **Uninstall ELI** (Server in Start Menu). A second GUI instance is refused (singleton). Data: `%LOCALAPPDATA%\ELI_v2\` (an uninstall leaves it; Setup's "Fresh install" option resets it, keeping downloaded models).

### macOS
Open the `.dmg` for your Mac (Apple chip or Intel), drag to Applications, launch.

### Leave the graphics card alone
```bash
ELI_INSTALL_CPU_ONLY=1 ./ELI_Setup.sh
```
The card found is used otherwise. `ELI_Setup.sh` itself takes no options.

---

## 4. After setup

| Goal | Action |
|------|--------|
| Desktop | `./RUN_ELI.sh` / `eli-v2` / AppImage / `ELI.exe` |
| Phone on Wi‑Fi | Settings → Web Server (token URL + QR). The served page's **Home** tab = MQTT devices, not Home Assistant |
| Missing asset | Wizard Retry, or `python -m eli.core.model_download --aux` / `python -m eli.runtime.voice_assets` |
| Status | `python -m eli.setup --status` (source / portable installs) |
| Licence | `./eli.sh --license` / `./ELI_v2-*.AppImage --license` / `ELI-Server.exe --license` |

---

## 5. Troubleshooting

Update first: most of what earlier versions got wrong is listed with its fix in
[`blueprints/common_errors_and_fixes.md`](../blueprints/common_errors_and_fixes.md).

| Symptom | Fix |
|---------|-----|
| Two windows on Windows | Only one ELI window runs at a time; close the extra one |
| The embedder or a voice is missing | The wizard's **Retry**, or `python -m eli.core.model_download --aux` / `python -m eli.runtime.voice_assets` |
| ELI runs on the processor although there is a card | `ELI --install-gpu-pack` (packaged apps); from source `.venv/bin/python -m eli.core.card_check` says what the card did, then `.venv/bin/python scripts/eli_env.py llama .` |
| `eli-v2` starts an old copy | Open a **new** terminal; `./ELI_v2-*-x86_64.AppImage --integrate` (menu and `~/.local/bin/eli-v2`), or from the folder you want `bash scripts/fix_eli_shell_env.sh --yes` |
| A menu icon points at a deleted AppImage or folder | `./ELI_v2-*-x86_64.AppImage --integrate`, or from the new folder `bash scripts/fix_eli_desktop_icons.sh --install` |
| The log shows only `127.0.0.1`, the phone cannot connect | The server is for this computer only: use **Start (phone / Wi‑Fi)** or `--lan` |
| A big model does not load, or stops at once | The start-up window shows what fits; pick a smaller model or free the card's memory |

Maintainer map: **[ELI_SCRIPT_REFERENCE.md](ELI_SCRIPT_REFERENCE.md)**.
