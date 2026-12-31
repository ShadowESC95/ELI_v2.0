# What ELI v2 redistributes, and under which terms

What a release carries, the licence of each part, and what has to hold before one is published. This
table describes the licences; it is not legal advice.

---

## Licences

ELI v2's own code is **AGPL-3.0-only** with the additional terms in `NOTICE`. (Earlier releases keep
the licence they came with: v2.5.36 to v2.5.42 Apache-2.0, v2.5.35 and before PolyForm Noncommercial.)
The AGPL lets anyone use, change and redistribute that code, commercially too, as long as the source of
what they convey (or let people use over a network) goes with it under the same licence, with the
`NOTICE`, the author's attributions, and changed versions marked and named as their own. It does not
relicense anything else in a download. Each part keeps its own terms:

| Part | Where it ships | Licence | What a redistributor has to do |
|------|----------------|---------|--------------------------------|
| ELI's own code | every artifact | AGPL-3.0-only (+ `NOTICE` terms) | Offer the source under the same licence; keep `LICENSE` and `NOTICE`; mark changed versions and rename them |
| PySide6 / shiboken6 (Qt) | finished apps | LGPL-3.0 | Loaded as separate shared libraries, which the LGPL allows from AGPL code; keep them replaceable and pass on the LGPL terms and the directions to their source: `LGPL_SOURCES.md` in each release's `ELI_v2-<version>-gpl-sources.tar.gz` |
| piper-tts 1.4 with espeak-ng | finished apps | GPL-3.0-or-later | ELI imports it in-process. Each release attaches the exact source of every GPL package the builds carry (`packaging/gpl_sources.py`); pass it on with any bundle you redistribute. AGPL-3.0 and GPL-3.0 code may be combined (section 13 of both); each part stays under its own licence |
| MouseInfo, PyMsgBox, python3-Xlib (via PyAutoGUI) | finished apps | GPLv3+ / GPLv3+ classifier with BSD text / GPLv2, per their metadata | As for piper-tts |
| zeroconf, chardet, python-xlib | finished apps | LGPL-2.1-or-later | Pass on the LGPL terms; `LGPL_SOURCES.md` gives each version's source |
| Intel oneMKL, Intel OpenMP runtime (inside ctranslate2) | finished apps for x86-64; the OpenMP runtime on Windows and Intel Macs | Intel Simplified Software License; Intel's End User License Agreement for Developer Tools | Keep the terms in `packaging/notices/`, which every build carries |
| openWakeWord's feature extractor (`melspectrogram.onnx`, `embedding_model.onnx`) | finished apps | Code Apache-2.0; see the open point below | The package's own wake-word models (CC BY-NC-SA 4.0) are left out |
| Piper voices (twelve, from `local-assets-v2.1`) | finished apps, portable packages, model pack | Per voice: `models/MODEL_LICENSES.md` | `ru_RU-ruslan-medium` is CC BY-NC-SA 4.0 (non-commercial); `zh_CN-huayan-x_low` states no licence; others are CC0, public domain, CC BY 4.0, CC BY-SA 4.0 or "see URL" |
| nomic-embed-text-v1.5 | finished apps, portable tarball, model pack | Apache-2.0 | Keep its licence |
| Starter chat models | model pack only | Apache-2.0 / MIT | `models/MODEL_LICENSES.md` |
| Models of the installer's list (downloaded by the user) | not redistributed | Per model; Qwen2.5-3B is non-commercial | Nothing for ELI's distributor; the user accepts the upstream terms |
| GPU packs (downloaded on first start) | the `gpu-packs` release | ELI's own builds of llama-cpp-python with llama.cpp: MIT, with MoltenVK (Apache-2.0) in the Intel Mac one; NVIDIA's CUDA runtime libraries under NVIDIA's terms | Each pack carries the licences of what is in it |

The full component list is in `THIRD_PARTY_NOTICES.md`.

---

## What must never ship

These exist on a machine ELI has run on. All are ignored by git, and packages are built from tracked files only:

| Path | What it holds |
|------|---------------|
| `config/settings.json` | the user's profile and machine |
| `config/voices/clones.json` | paths to the user's own recordings |
| `artifacts/` | memory, conversations, databases, logs |
| `config/api_token`, `config/.audit_hmac_key` | secrets |
| `training/datasets`, `training/runs` | data made from the user's conversations |

---

## What the tests hold

| Rule | Checked by |
|------|-----------|
| No personal path in any tracked text file | `tests/test_shipped_assets_are_blank_and_current.py` |
| The shipped databases and settings are blank and current | the same test |
| Nothing works on Linux alone without saying so | `tools/audit_cross_platform.py`, run by `cross-platform-smoke.yml` |
| Licence and notices reach every download | `tests/claims/test_license_reachable.py` |
| Errors are not swallowed more than before | `tests/claims/test_no_silent_swallow.py` |
| Every package ELI imports is installed on every route | `tests/claims/test_runtime_dependencies.py` |

---

## Open points

| Point | Where | What to do |
|------|------|----------------|
| openWakeWord's speech-embedding model | `ELI.spec` | It is openWakeWord's re-implementation of Google's Apache-2.0 model, while its licence note puts "all of the included pre-trained models" under CC BY-NC-SA 4.0 without saying whether this one is meant: confirm with upstream, or build it from Google's module |
| Voices with an unclear or non-commercial licence | `packaging/VOICE_LICENSE_REVIEW.md` | Confirm or replace them |
| Install hints that name only `apt` | `eli/integrations/mpris/playerctl_backend.py` | playerctl is Linux only, but not every Linux has apt |
| Fonts in the image engine | `eli/tools/image_engine/image_engine/visual_core.py` | Looks for DejaVu and Liberation, else Pillow's own small font; no Windows or macOS font is named |
| Firewall hint without an address | `api/server.py` (`_lan_subnet`) | Falls back to `192.168.0.0/16` when the computer's own address is not found |

A fork publishes its own releases: `ELI_RELEASE_REPO` points ELI's update check at another repository.

---

## Before a release

- [ ] Every check green on `main`
- [ ] A dry run of `release.yml` builds and opens every app, and its whole-suite test job passes
- [ ] `python3 tools/audit_cross_platform.py` exits 0
- [ ] `pyproject.toml` version = tag = `self_upgrade.py`'s `_DEFAULT_RELEASE_TAG`
- [ ] The documents read against the code, and `tools/refresh_doc_metrics.py` run
