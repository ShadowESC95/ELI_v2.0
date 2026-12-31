# ELI v2.0 — New User Installation Guide

ELI v2 is open source under the GNU AGPL 3.0. Downloads:
<https://github.com/ShadowESC95/ELI_v2.0/releases/latest>. Every way to install it, step by step:
**`first time Installation/INSTALLATION_GUIDE.md`**.

## What you get

**The apps** (`.exe`, Windows zip, `.dmg`, AppImage) hold everything but two things, which they offer
on the first start: the graphics engine for your card and a chat model that fits your memory.

**A source or portable install** opens one setup window. It prepares Python, installs ELI's engine for
the hardware it finds (NVIDIA, AMD, Intel, Apple or none), creates the databases, and fetches the
memory model (nomic), the voice and speech models, and a chat model. It does not finish until those
are there. Extras of the operating system (mpv, OCR, …) are installed when it can, and named when it
cannot.

## Pick a package

| Package | First click |
|---------|-------------|
| AppImage (Linux, glibc 2.39 or newer) | `chmod +x` → run |
| `ELI-Setup-*.exe` (Windows) | Run Setup |
| Frozen Windows zip (`ELI_v2-*-windows-x64.zip`) | `ELI\ELI.exe` |
| `.dmg` (macOS) | Applications |
| Portable Linux | `./ELI_Setup.sh` |
| Git clone | `./scripts/eli_setup.sh` |

## Windows note

The desktop shortcuts (a Setup option, on by default) are **ELI** and **Uninstall ELI**. Server is Start Menu only. Second GUI instance is blocked.

## Phone / tablet

Use Settings → Web Server on the host PC (**Start (phone / Wi-Fi)**), then scan the QR. The served page's **Home** tab = ELI's own MQTT devices (not Home Assistant).
