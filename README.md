<div align="center">

<img src="packaging/desktop/eli-256.png" alt="ELI" width="128">

# ELI v2

**An AI assistant that lives on your own computer: it talks, sees, remembers and does things, and nothing leaves the machine unless you ask.**

[![Release](https://img.shields.io/github/v/release/ShadowESC95/ELI_v2.0?label=download&color=success)](https://github.com/ShadowESC95/ELI_v2.0/releases/latest)
![License](https://img.shields.io/badge/license-AGPL--3.0--only-blue)
![Platform](https://img.shields.io/badge/runs%20on-Linux%20·%20macOS%20·%20Windows-lightgrey)
![GPU](https://img.shields.io/badge/graphics-NVIDIA%20·%20AMD%20·%20Intel%20·%20Apple%20·%20none-76B900)
![Offline](https://img.shields.io/badge/network-off%20by%20default-informational)
![Models](https://img.shields.io/badge/models-any%20local%20GGUF-orange)
[![Support on Ko-fi](https://img.shields.io/badge/support-Ko--fi-FF5E5B?logo=ko-fi&logoColor=white)](https://ko-fi.com/shadowesc95)

[**Download**](#download) · [What it does](#what-it-does) · [Your hardware](#your-hardware) · [Models](#choose-your-model) · [Privacy and security](#privacy-and-security) · [Known limits](#tested-on-and-known-limits) · [Documentation](#documentation) · [geteli.tech](https://geteli.tech)

<img src=".github/screenshots/gui-onboarding.png" alt="ELI's desktop app: the first conversation, with a local 35B model" width="820">

</div>

You talk to ELI or type. It answers, opens and closes your programs, plays your music, reads your
screen and your documents, writes and repairs code, keeps your calendar, and builds a private picture
of who you are the more you use it. The model, the memory, the voice and the vision all run on your
own hardware: no account, no subscription, no telemetry.

- **Yours.** Everything ELI learns about you is in files on your disk. Delete them and it is gone.
- **Offline until you say otherwise.** The network switch is off, and ELI enforces it at the socket,
  so a component that tries to connect anyway fails.
- **Any model.** Point it at any local GGUF chat model. It reads what the file says about itself and
  fits it to the memory you have.
- **Honest about itself.** Asked what it did, what it remembers or what it runs on, it answers from
  its own records, not from what sounds likely.

> **v2 is live software, not a polished product drop.** ELI touches real hardware, and there are
> rough edges, most of all away from the Linux + NVIDIA machine I run it on daily. I'd rather get a
> bug report than a compliment: **[open an issue](https://github.com/ShadowESC95/ELI_v2.0/issues)**.
> v2 is the open-source line and is kept stable: it gets fixes. New features go into ELI v3, the paid
> edition, which is developed separately ([geteli.tech](https://geteli.tech)).

## Download

Take the file for your computer from the
**[latest release](https://github.com/ShadowESC95/ELI_v2.0/releases/latest)**. Every release is built
by GitHub and opened there on Windows, macOS and Linux before it can be published.

| Your computer | File | How to start it |
|---|---|---|
| **Windows** 10 / 11 | `ELI-Setup-<version>.exe` | Run it. It installs for your user and asks for administrator rights only when Microsoft's VC++ runtime is missing. No installer: `ELI_v2-<version>-windows-x64.zip`, then `ELI\ELI.exe` |
| **Mac with an Apple chip**, macOS 14 or newer | `ELI_v2-<version>-macos-arm64.dmg` | Drag it to Applications |
| **Mac with an Intel processor**, macOS 13.5 or newer | `ELI_v2-<version>-macos-intel.dmg` | Drag it to Applications. Image generation isn't in it: PyTorch no longer has an Intel Mac build |
| **Linux** | `ELI_v2-<version>-x86_64.AppImage` | `chmod +x` it and run it. It offers to add itself to your applications menu |

**Two warnings you may see.** The apps do not carry an Apple or Microsoft signature yet. A Mac says it cannot
verify ELI: click Done, then **System Settings → Privacy & Security → Open Anyway**. With **Smart App
Control** on, Windows refuses programs it does not know; Setup tells you so before it installs, and
ELI tells you if Windows blocks its engine ([more](docs/CODE_SIGNING.md)).

**Linux versions.** The AppImage needs **glibc 2.39 or newer** (`ldd --version`): Ubuntu 24.04+,
Debian 13+, Fedora 40+, Linux Mint 22+, Pop!_OS 24.04+, RHEL / AlmaLinux / Rocky 10+, openSUSE Leap
16+ and Tumbleweed, Arch. On an older system (Ubuntu 22.04, Debian 12, Mint 21, RHEL 9), install
[from source](#from-source) or with the `linux-portable` package. Alpine needs the `gcompat` package.

**The first start walks you through the rest:** a graphics engine for your card, a chat model sized to
your memory, and a short conversation to get to know you. Voices are already inside.

Your settings, memory and models are kept in one folder (`%LOCALAPPDATA%\ELI_v2`,
`~/Library/Application Support/ELI_v2` or `~/.local/share/ELI_v2`) and stay when you update. To start
clean, tick *Fresh install* in the Windows setup or run `ELI --fresh-start`. `SHA256SUMS.txt` on the
release holds the checksum of every file.

## What it does

**232 capabilities**, reached by saying what you want. A few of them:

| | Say or type |
|---|---|
| **Your computer** | "open Firefox" · "volume to 40" · "minimise Spotify" · "take a screenshot" |
| **Media** | "play some Miles Davis on Spotify" · "pause" · "next song" · "what's playing?" |
| **Screen and documents** | "what's on my screen?" · "summarise report.pdf" · "convert notes.md to pdf" |
| **Memory** | "remember that my sister lives in Cork" · "what do you know about me?" · "forget what I told you about Cork" |
| **Time and routine** | "remind me at 6pm to call the garage" · "every morning at 8 get the news" · "run the tests overnight" |
| **Writing and code** | "write a report on battery safety" · "write a python script that renames my photos by date" · "fix app.py" |
| **Pictures** | "draw me a lighthouse" · "look at holiday.jpg" |
| **The web, when you allow it** | "what's in the news?" · "search the web for flight rules on batteries" · "what's the weather in Cork?" |

Ask it *"what can you do?"* for the full list, or read
**[every action with its phrases](blueprints/capabilities_and_actions.md)**.

| Chat that runs the computer | The web dashboard |
|:---:|:---:|
| <img src=".github/screenshots/gui-chat-actions.png" alt="ELI's desktop chat playing Spotify and fetching the news" width="420"> | <img src=".github/screenshots/web-dashboard.png" alt="ELI's web dashboard with live readings and its fifteen agents" width="420"> |

## Features

**Conversation.** Five reasoning modes, from Quick (one pass) to Expert (draft, critique, final
answer). Every mode gathers evidence first, with fifteen specialist agents; the deeper ones gather
more and think in several passes. Auto-Mode in the desktop app picks one from what you wrote. When the
evidence for an answer is weak, ELI looks again before it replies.

**Memory.** Facts, conversations and documents are searched by meaning, by word and by how things are
connected, and a profile of you is kept up to date as you talk. What you said last month is there
without repeating it, and "forget that" removes it with whatever was built on it.

**Voice.** A wake word you can choose and train, dictation, and spoken replies in Piper voices (166 in
45 languages to download, a dozen in the box). ELI lowers your music while it listens and does not
answer itself. Installed from source, it can also copy a voice from a short recording, for
non-commercial use (Coqui XTTS-v2).

**Eyes and hands.** It reads the screen, finds the button you name, describes pictures with a local
vision model, and moves the mouse and types. With a webcam it can follow where you look and click
there.

**Documents.** It reads PDF, Word, OpenDocument and EPUB files and converts between formats. *Report
Builder* writes a document from the sources you give it and marks what no source supports. *File Chat*
answers questions about a file or a whole folder.

**Code.** It plans a task, writes it, runs it in a sandbox, tests it and repairs what fails. On your
own files it shows what it wants to change, and a change that breaks something is undone.

**Routines.** Alarms, timers, a calendar, and work set for later that survives a restart. It notices
what you do regularly and offers to do it for you; it never starts that by itself.

**Itself.** ELI logs its own failures, can repair its own code with your approval, and can train a
LoRA adapter on your conversations, on your card. It takes plugins and your own agents, and other
programs can use it over [MCP](docs/MCP_SERVER.md).

**Your phone.** ELI can serve a web app to your own Wi-Fi: chat, voice, smart-home devices over ELI's
own MQTT server, and shared document research. The AI still runs on your computer. Start it under
**Settings ▸ Web Server ▸ Start (phone / Wi-Fi)** and scan the code, or run `ELI --server --lan`.
[How it works and how it is protected](docs/SERVER_AND_WEB_APP.md).

## Your hardware

ELI takes one engine for the kind of computer it finds, and tests each graphics card once against the
processor's answers before it trusts it. A card that fails is left out, and ELI tells you why models
run on the processor.

| You have | Models run on |
|---|---|
| **NVIDIA** | the card, with CUDA; an older card or driver with Vulkan |
| **AMD, Intel, Qualcomm**, integrated graphics too | the card, with Vulkan |
| **Apple chip** (M1 and later) | its graphics cores, with Metal |
| **Intel Mac** | its graphics card with Vulkan when the card passes the test (from v2.5.58), else the processor |
| **Several cards** | all of them: the model is shared out by what each can hold |
| **No usable card** | the processor, with the fastest code it understands |

A model larger than your graphics memory still runs: ELI puts what fits on the card and the rest in
normal memory, which is slower. I run a 35B model (Qwen3.6-35B-A3B, Q4_K_M) on an 8 GB RTX 2060 SUPER
that way. It is nowhere near quick; I prefer its answers to a faster model's.

## Choose your model

ELI is **not tied to a model or a maker.** It loads any chat GGUF that llama.cpp v1.1.1 can read, and
uses the chat template stored in the file. Put the file into ELI's `models` folder and pick it in the
start-up window or in Settings. Vision models need their `mmproj` file beside them.
[Ollama](blueprints/ollama_startup_guide.md) works too, if you choose it.

The app and the installer offer these, and suggest one by your graphics memory:

| Name | Model | Download | Comfortable with | Licence |
|---|---|---|---|---|
| `qwen2.5-3b` | Qwen2.5-3B-Instruct | 1.8 GB | 4 GB card, or no card | Qwen Research (non-commercial) |
| `qwen2.5-7b` | Qwen2.5-7B-Instruct, *the default* | 4.4 GB | 8 GB card | Apache-2.0 |
| `qwen3-8b` | Qwen3-8B | 4.7 GB | 8 GB card | Apache-2.0 |
| `falcon3-10b` | Falcon3-10B-Instruct | 5.9 GB | 12 GB card | TII Falcon |
| `phi-4` | Phi-4, 14B | 8.4 GB | 12 GB card | MIT |
| `falcon-h1-34b` | Falcon-H1-34B-Instruct | 18.9 GB | 24 GB card | TII Falcon |
| `qwen3.6-35b-a3b` | Qwen3.6-35B-A3B | 20.6 GB | 24 GB card, or patience | Apache-2.0 |

Read **[the models' licences](models/MODEL_LICENSES.md)** before you use one commercially.

## Privacy and security

Nothing leaves your computer unless you ask for something online: the news, a search, the weather, a
download. ELI says when it goes online. A new install knows nothing about you.

ELI can run programs, read files and move your mouse, so treat it as you would a capable automation
tool, not as a chat window:

- **The network switch covers ELI's own process.** A program ELI starts for you, such as `curl` or your
  browser, connects by itself.
- **Commands are checked before they run.** Destructive ones and ways around the check are refused, in
  every part of the line. It is a list of what is refused, not of what is allowed.
- **For you, ELI reads any file your user account can read.** It writes only under your home folder,
  the project and folders you add, and does not overwrite a file unless you say so.
- **The web server asks for a token** from every other device. Members and viewers cannot have ELI run
  commands, touch files or use the screen. Keep it on your own network; do not open it to the internet.
- **Full Control switches these checks off.** It is off by default. Turn it on only if you mean that.

The whole picture, with what each protection does not cover: **[SECURITY.md](SECURITY.md)**. Found a
hole? Please report it privately, as described there.

## Tested on and known limits

*Updated 2026-12-31.*

**Run by people, from install to daily use:** Linux with NVIDIA cards (my own machine, every day), and
Windows on real computers, with a 4 GB card and without one.

**Opened and tested by GitHub on every release, but not yet confirmed by a person:** macOS, on both
kinds of Mac. **Built and tested in part:** AMD and Intel cards. If you run ELI on one of these, tell me how
it went, working or broken.

- **Controlling the desktop** is most complete on Linux. On Windows and macOS it uses the system's own
  tools and is the part most likely to be rough.
- **macOS asks for permission** the first time ELI takes a screenshot or moves the mouse (Screen
  Recording and Accessibility). Allow it and try again.
- **Speech recognition** uses the graphics card only on NVIDIA. Elsewhere it runs on the processor.
- **Big models load slowly** and can run out of memory. The start-up window shows what fits.
- **Android** (Termux) has the server and the terminal, not the desktop app.

[What works on which system, in full](docs/CROSS_PLATFORM.md).

## From source

**Linux and macOS**
```bash
git clone https://github.com/ShadowESC95/ELI_v2.0.git
cd ELI_v2.0
bash install.sh             # shows what it found and what it will do, then asks
./scripts/eli_launch.sh     # start ELI
```
`--yes` asks nothing, `--cpu-only` leaves the graphics card alone, `--model=qwen2.5-7b` or `--no-model`
settles the model. It needs Python 3.10 or newer; what else is missing it installs or names, with the
one command to run.

**Windows**
```powershell
.\install.bat
.\eli.bat
```

**In a terminal, without a window:** `python -m eli --headless` (`/status`, `/mode`, `/reset`, `/help`,
`/quit`). [All ways to install and start ELI](blueprints/commands_and_installers.md).

## How it is built

A message goes through a router that recognises commands, then through a twelve-stage pipeline
(`eli/kernel/pipeline_trace.py`): what is being asked, what evidence is needed, gathering it with the
agents and the memory, reasoning in the chosen mode, and checking the reply against what was found and
what was done. ELI is about 212,000 lines of Python with 590+ files of tests, all of which run on the
libraries of a release before it is published.

| Folder | Holds |
|---|---|
| `eli/kernel`, `eli/cognition` | the engine, reasoning modes, agents, grounding |
| `eli/execution` | the router, the actions, the command check |
| `eli/memory` | the databases, the vector index, the knowledge graph |
| `eli/perception` | hearing, speaking, screen, vision, gaze |
| `eli/planning`, `eli/runtime` | tasks and routines; what keeps ELI safe and honest while it runs |
| `eli/core` | settings, paths, hardware, the network switch |
| `eli/gui`, `api` | the desktop app; the server and web app |

## Documentation

| Start here | |
|---|---|
| [User manual](blueprints/ELI_USER_MANUAL.md) | everything ELI does, for people who use it |
| [Installation guide](<first time Installation/INSTALLATION_GUIDE.md>) | every way to install it, step by step |
| [Common errors and fixes](blueprints/common_errors_and_fixes.md) | when something doesn't work |
| [What ELI is](blueprints/what_eli_is.md) and [what it can do](blueprints/what_eli_can_do.md) | in plain words |

| In depth | |
|---|---|
| [Architecture](blueprints/architecture.md) | how the parts work together |
| [Models and hardware](blueprints/inference_and_hardware.md) | how a model is loaded and fitted |
| [Memory](blueprints/memory.md) | what is kept, where, and how it is found |
| [Server and web app](docs/SERVER_AND_WEB_APP.md) | your phone, users and roles |
| [Train your own model](docs/TRAINING_YOUR_OWN_MODEL.md) | from your conversations to a GGUF |
| [How releases are made](docs/RELEASE_PIPELINE.md) | builds, tests, engines |

All blueprints are in [`blueprints/`](blueprints/), each as text and as a PDF.

## Contributing

I'm a solo developer, and a second pair of eyes is worth more to me than praise.

- **A bug, an idea, or "I tried it and…"**: [open an issue](https://github.com/ShadowESC95/ELI_v2.0/issues).
- **Code**: pull requests are welcome; please read [CONTRIBUTING.md](CONTRIBUTING.md) first.
  Contributions are taken under the same AGPL-3.0 terms.
- **Support**: ELI is free to use. If it helps you, [Ko-fi](https://ko-fi.com/shadowesc95) pays for the
  hardware it is tested on, and is entirely optional.

## License

ELI v2.0 is **open source** under the **[GNU Affero General Public License, version 3 only](LICENSE)**
(AGPL-3.0-only), with the additional terms in **[NOTICE](NOTICE)** — © 2026 Jason Fitzgibbon Bridgeman
(GitHub: [ShadowESC95](https://github.com/ShadowESC95), <clearbuild.tech@proton.me>). You may use,
study, change and share it. Anyone who gives out a copy, changed or not, or lets people use a changed
copy over a network, must offer its complete source under the same licence. The NOTICE's terms
(the licence's section 7): keep the NOTICE and the author's attributions; a changed version is marked
as changed and is not presented as ELI or as the author's; the licence grants no rights to the names
"ELI" and "ELI v2" or the ELI logo, so a changed version takes a name and icon of its own. It is
provided "as is", without warranty.

Releases **v2.5.35 and earlier** were published under the **PolyForm Noncommercial License
1.0.0**, **v2.5.36 to v2.5.42** under the **Apache License 2.0** (those releases stay under it), and
**v2.5.43 onwards** under the AGPL-3.0-only. ELI v2 is separate from the author's other ELI products
(ELI v3 and later, ELI VR, ELI Creation Station, ELI Legal), which are proprietary and not covered by
this licence.

The AGPL covers ELI's own code. The third-party software, models and voices it uses
keep their own licences — some copyleft, some non-commercial — and those still apply when you
use or pass them on:

**Third-party components:** see **[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)**.
**Model/voice assets:** see **[models/MODEL_LICENSES.md](models/MODEL_LICENSES.md)** (also bundled
with GitHub Release model packs).

## Special Thanks

**Node815** – For tireless testing on Arch Linux and hybrid GPU setups. Their detailed logs and
persistence led directly to the cross-platform fixes in v2.1.19–v2.1.23, including:
- SQLite WAL fallback for NTFS/exFAT filesystems
- Qt xcb library bundling in the AppImage
- GPU detection for hybrid Intel+NVIDIA systems
- Ollama selector improvements

Thank you for making ELI better for everyone.

## Contact

[@ShadowESC95](https://github.com/ShadowESC95) · [issues](https://github.com/ShadowESC95/ELI_v2.0/issues) ·
<clearbuild.tech@proton.me> · security reports as [SECURITY.md](SECURITY.md) says
