# Third-Party Notices — ELI v2.0

ELI v2.0 (© 2026 Jason Fitzgibbon Bridgeman, GitHub: ShadowESC95, clearbuild.tech@proton.me) is open source under the
**GNU Affero General Public License, version 3 only**, with the additional terms in `NOTICE`
(see `LICENSE` and `NOTICE`). Earlier releases keep the licence they came with: v2.5.36 to
v2.5.42 the Apache License 2.0, v2.5.35 and before the PolyForm Noncommercial License 1.0.0.
The licence covers ELI's own code only. This file lists the **third-party** components
used at runtime or shipped in release packages, with their licences, which stay as
they are. It accompanies portable tarballs, wheels, the frozen bundles (`ELI.spec`
packs it) and source checkouts. Licences below are those the packages declare at
the versions in `requirements.lock.txt`.

> **Copyleft notes**
>
> - **PySide6 / shiboken6 (Qt) — LGPL-3.0.** ELI loads them as separate shared
>   libraries (a Python extension module is always linked dynamically), which the
>   LGPL allows from AGPL-licensed code. Anyone redistributing ELI binaries must
>   still pass on the LGPL terms and the directions to their source (*Source code of
>   the LGPL components* below), and leave users able to replace those libraries.
> - **piper-tts 1.4 — GPL-3.0-or-later, with espeak-ng (GPL-3.0-or-later) compiled
>   into it.** It is ELI's text-to-speech engine, imported in-process, and the
>   frozen builds include it (`ELI.spec` collects the `piper` package). Those
>   components are under the GPL in every copy, and whoever redistributes a bundle
>   takes on GPL-3.0's obligations for them, including offering their source; each
>   release attaches that source (see *Source code of the GPL components* below).
>   Section 13 of both licences lets AGPL-3.0 code be combined with GPL-3.0 code: ELI's own
>   part stays under the AGPL, those components under the GPL.
> - **Through PyAutoGUI** (BSD-3-Clause), the builds also carry MouseInfo
>   (GPLv3+ per its package metadata), PyMsgBox (BSD licence text, GPLv3+ classifier
>   in its metadata) and, on Linux, python3-Xlib (GPLv2).

---

## Source code of the GPL components

The release builds (exe, dmg, AppImage, the portable packages) carry these packages under the
GPL, at the versions in `requirements.lock.txt`: **piper-tts** with **espeak-ng** compiled into
it, and PyAutoGUI's helpers **MouseInfo**, **PyMsgBox** and, on Linux, **python3-xlib**. Their
exact source, at the versions a release carries, is attached to that release on GitHub as
**`ELI_v2-<version>-gpl-sources.tar.gz`**, next to the binaries: each package's source
distribution from PyPI (checked against PyPI's digest) and the espeak-ng commit piper-tts's
build compiles in, listed with where each came from in the `SOURCES.md` inside.
`packaging/gpl_sources.py` makes it in the release workflow, from the packages the build
installed; it may also hold the source of build tools under the GPL (PyInstaller), whose
licences carry no such obligation for the programs they build. Upstream: piper-tts
<https://github.com/OHF-Voice/piper1-gpl>, espeak-ng <https://github.com/espeak-ng/espeak-ng>,
MouseInfo <https://github.com/asweigart/mouseinfo>, PyMsgBox
<https://github.com/asweigart/pymsgbox>, python3-xlib <https://pypi.org/project/python3-xlib/>.

---

## Source code of the LGPL components

The release builds also carry packages under the LGPL: **PySide6** with **PySide6_Essentials**,
**PySide6_Addons** and **shiboken6** (Qt for Python), the **Qt** libraries inside those wheels,
**zeroconf**, **chardet**, **python-xlib**, and any other LGPL package the build installs. Their
source is not attached. GPL-3.0 section 6(d), which LGPL-3.0 section 4 applies, lets it be offered
from another server when clear directions next to the object code say where: **`LGPL_SOURCES.md`**,
inside `ELI_v2-<version>-gpl-sources.tar.gz` next to the binaries on each release, names each of
those packages, the version the builds carry and the address of that version's source (its sdist on
PyPI with its sha256, or the source archive its project publishes, and Qt's source at the Qt version
the wheels carry). `packaging/gpl_sources.py` writes it in the release workflow from the packages the
build installed; an address PyPI does not list is used only once it answers, and a build with a
package whose source it cannot find is not released.

---

## Core Python dependencies (`pip install -e .`; `.[full]` adds the inference engine and image generation)

| Component | License | Notes |
|---|---|---|
| **PySide6** / **shiboken6** (Qt GUI) | LGPL-3.0 (also offered under GPL-2.0/3.0) | Canonical Qt binding for packaged ELI; see the note above |
| **llama-cpp-python** | MIT | GGUF inference; built with llama.cpp (MIT) v1.1.1 by `packaging/llama_source.py` as 0.3.38.4, whose wheel carries llama.cpp's `LICENSE`, `AUTHORS` and the licences of what it compiles in. On an Intel Mac it holds **MoltenVK** (Apache-2.0) |
| **faiss-cpu** | MIT (with BSD-3-Clause parts) | Vector memory index |
| **faster-whisper** / **ctranslate2** | MIT | Local speech-to-text |
| **Intel oneMKL**, **Intel OpenMP runtime** | Intel Simplified Software License; Intel End User License Agreement for Developer Tools (a redistributable) | Inside ctranslate2: oneMKL in its x86-64 builds, the OpenMP runtime on Windows and Intel Macs. Terms: `packaging/notices/` |
| **piper-tts** | GPL-3.0-or-later (espeak-ng inside) | Local text-to-speech; see the note above |
| **onnxruntime** | MIT | Runs the Piper voices and the wake-word features |
| **FastAPI** / **Starlette** / **uvicorn** | MIT / BSD-3-Clause / BSD-3-Clause | Web server |
| **paho-mqtt** | EPL-2.0 or BSD-3-Clause (EDL-1.0) | MQTT device server |
| **zeroconf** | LGPL-2.1-or-later | mDNS discovery |
| **PyAutoGUI** | BSD-3-Clause | Keyboard and mouse; brings in the GPL helpers named above |
| **chardet**, **python-xlib** | LGPL-2.1-or-later | Pulled in by other dependencies |
| **certifi**, **tqdm**, **pyttsx3**, **pathspec** | MPL-2.0 (tqdm: MPL-2.0 and MIT) | File-level copyleft |
| **numpy**, **Pillow**, **requests**, **pydantic**, **psutil**, etc. | BSD/MIT/Apache-2.0/HPND | See installed package metadata |

Full pinned versions: `requirements-full.txt`, `requirements.lock.txt`.

---

## Feature packages and optional extras

Each of these is one of ELI's dependencies, which every install brings, except where an extra is
named: the extras are what is built for, or chosen by, the machine's GPU.

| Component | License | Used for |
|---|---|---|
| **diffusers**, **accelerate**, **safetensors** (`.[image]`) | Apache-2.0 | Local image generation |
| **opencv-python**, **mediapipe** | Apache-2.0 | Vision / gaze |
| **pytesseract** | Apache-2.0 | On-screen OCR (Tesseract itself is a system package) |
| **playwright** | Apache-2.0 | Browser automation plugin |
| **bleak** | MIT | Bluetooth discovery |
| **openwakeword** | Apache-2.0 code; the **pre-trained models in its package are CC BY-NC-SA 4.0** (non-commercial), per its own licence note | Wake word. ELI uses only its feature extractor (melspectrogram and speech-embedding models) and trains its own detector head (`eli/perception/wakeword.py`); the frozen builds carry those two model files and none of the package's pre-trained wake-word models. `embedding_model.onnx` is openWakeWord's re-implementation of Google's speech_embedding model, which Google publishes under Apache-2.0; openWakeWord's note does not say whether its CC BY-NC-SA terms cover that re-implementation |
| **yt-dlp** | Unlicense | YouTube playback |
| **scipy**, **plotly** | BSD-3-Clause / MIT | Simulations and interactive 3D/4D figures |
| **pychromecast**, **androidtv**, **pyatv** | MIT | Device drivers (Chromecast, Fire TV / Android TV, Apple TV / AirPlay) |
| **adb-shell** | Apache-2.0 | Fire TV / Android TV pairing |
| **yara-python** | Apache-2.0 | The plugin scanner's YARA engine (the user's own rules) |
| **coqui-tts** (XTTS-v2; source installs only, `.[natural]`) | MPL-2.0 code; the XTTS-v2 model weights it downloads are under the Coqui Public Model License (non-commercial) | Optional neural voice and voice cloning |
| **torch**, **transformers**, **peft**, **trl**, **datasets** (`.[training]`) | BSD-3-Clause / Apache-2.0 | Opt-in LoRA fine-tuning |

---

## Native / system dependencies (not bundled)

Installed by `install.sh` or the OS package manager as needed, and run as separate
programs (not linked into ELI):

- **The graphics driver** (NVIDIA, AMD, Intel, Apple; vendor terms), with its CUDA, Vulkan or
  Metal support. The GPU packs ELI downloads on first start are its own builds of
  llama-cpp-python (MIT); a CUDA pack runs on NVIDIA's driver and CUDA runtime, which are
  under NVIDIA's terms.
- **Piper CLI** (optional) — GPL-3.0 if installed separately
- **espeak-ng**, **ffmpeg**, **pandoc**, **LibreOffice**, **Tesseract**, **mpv** — system
  packages (various OSS licenses)

---

## Do not ship in official builds

| Component | License | Reason |
|---|---|---|
| **PyQt6 / PyQt5** | GPL-3.0 (or a commercial licence) | The shipped GUI stack stays on LGPL PySide6; `ELI.spec` excludes PyQt5, PyQt6 and PySide2 |
| **QScintilla** (with PyQt) | GPL-3.0 (or a commercial licence) | Optional editor for PyQt source installs only |

Experimental trees under `experimental/` may reference PyQt6 — they are **not**
part of the supported release.

---

## Model and voice weights

Third-party **model and voice binaries** are **not** ELI code, and ELI's
licence does not cover them. Licenses are documented separately in
**`models/MODEL_LICENSES.md`**. GGUF and Piper assets ship via GitHub Release tags
(e.g. `local-assets-v2.1`), not in this git repo. The release bundles carry the
twelve Piper voices from that pack and the nomic text embedder (Apache-2.0); one of
those voices, `ru_RU-ruslan-medium`, is trained on a CC BY-NC-SA 4.0
(non-commercial) dataset.

---

## Obtaining license texts

- PyPI packages: `pip show <package>` → **License** field; or the package’s
  `LICENSE` / `METADATA` in `.venv/lib/.../site-packages/`.
- PySide6 LGPL: https://www.qt.io/licensing/
- This file is included in release tarballs produced by `scripts/package_desktop_app.sh`
  and in the frozen bundles.

Questions: [open an issue](https://github.com/ShadowESC95/ELI_v2.0/issues).
