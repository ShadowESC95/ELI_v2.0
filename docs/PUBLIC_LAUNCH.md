# ELI v2 — public launch copy-paste

> **Current release: v2.5.56 (December 2026).** ELI v2 is open source under the GNU AGPL
> 3.0 with the terms in NOTICE (v2.5.35 and earlier: PolyForm Noncommercial; v2.5.36 to v2.5.42: Apache-2.0). Forgetting something now removes
> it from the vector index files and deletes the claims that rested only on it; long messages are
> fitted to the loaded model's context instead of cut at 8,192 characters; the shell gate judges
> every command in a line; the LAN server refuses tokenless access to names that are not this
> machine's, and multi-user members cannot have ELI run the owner's actions.

## Links (share these)

- **Repo:** https://github.com/ShadowESC95/ELI_v2.0
- **Release v2.5.56:** https://github.com/ShadowESC95/ELI_v2.0/releases/tag/v2.5.56
- **License:** AGPL-3.0-only with the NOTICE's terms (open source; models and voices keep their own licences — see `models/MODEL_LICENSES.md`)

## Easiest install — Linux

```bash
# AppImage (recommended)
wget https://github.com/ShadowESC95/ELI_v2.0/releases/download/v2.5.56/ELI_v2-2.5.56-x86_64.AppImage
chmod +x ELI_v2-2.5.56-x86_64.AppImage
./ELI_v2-2.5.56-x86_64.AppImage
```

```bash
# Portable tarball (source + voices)
wget https://github.com/ShadowESC95/ELI_v2.0/releases/download/v2.5.56/ELI_v2-2.5.56-linux-portable.tar.gz
tar -xzf ELI_v2-2.5.56-linux-portable.tar.gz && cd ELI_v2-2.5.56-linux-portable
chmod +x ELI_Setup.sh && ./ELI_Setup.sh
```

**Requires:** Linux x86_64. The AppImage needs glibc 2.39 or newer (Ubuntu 24.04+, Debian 13+,
Fedora 40+); on older systems use the portable tarball, which builds against the system's own
libraries. NVIDIA GPU recommended; AMD/Intel (Vulkan) and CPU-only supported.

**Phone / tablet (LAN):** after install, run `./scripts/eli_serve.sh --lan --https` (AppImage:
`./ELI_v2-2.5.56-x86_64.AppImage --server --lan --https`) — HTTPS unlocks the microphone on mobile
browsers.

## Easiest install — Windows

1. Download `ELI-Setup-2.5.56.exe` or `ELI_v2-2.5.56-windows-x64.zip` from the release page
2. Install or extract → run **ELI**
3. Set your headset **Chat** mic as the default recording device if voice input is silent

## Easiest install — macOS

1. Download `ELI_v2-2.5.56-macos-arm64.dmg` for a Mac with an Apple chip, or the `-macos-intel.dmg` for an Intel one
   (Apple menu → About This Mac says "Chip" or "Processor")
2. Drag to Applications and open it; macOS says it cannot verify ELI (not notarized): click Done, then
   System Settings → Privacy & Security → Open Anyway
3. Grant mic access when prompted; AirPods work when set as system input

## Hacker News / Reddit one-liner

> **ELI v2.5.56.** Open-source (AGPL-3.0), local-first AI assistant (~209k lines of Python, 232 capabilities, GGUF, PySide6 GUI, offline-by-default). https://github.com/ShadowESC95/ELI_v2.0/releases/tag/v2.5.56

## What to say it is

ELI is a **local cognitive assistant**: chat, voice, memory, tools, and a desktop GUI — powered by GGUF models on your GPU/CPU. Not a ChatGPT wrapper; the full stack runs on your hardware.

## Honest limits (say these upfront)

- Best human-run-tested: **Linux + NVIDIA** (cross-platform mic auto-resolve, v2.3.44+)
