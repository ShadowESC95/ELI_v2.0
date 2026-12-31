# Claims audit — what ELI v2 actually does

Written because a set of marketing claims about ELI was checked line-by-line against
the tree and a third of them described something other than what is here. This file is
the corrected version: every row is either verified against the code it names or struck.

Last read whole against the code on 31 December 2026 (v2.5.58). The suite then: **591 test files**
(`tests/**/test_*.py`) defining **5,764 test functions** before parametrisation — counted from the
source; the collected and passing totals are only known by running the suite.
Re-run the checks with `.venv/bin/python -m pytest tests/claims/ -q`.

> Rule of thumb this file exists to enforce: **a capability ELI has, described by a
> mechanism ELI does not use, is still a false claim.** Four of the errors below were
> of exactly that kind — the feature was real, the explanation was invented.

---

## Verified — safe to claim

| Claim | Where it lives |
|---|---|
| DAG orchestrator with retries, exponential backoff and per-task fallback | `eli/core/dag.py` (`Task.retries`, `retry_backoff`, `fallback`; each attempt waits `retry_backoff * (2 ** attempt)`) |
| Layered memory: SQLite + FAISS vector index + knowledge graph | `eli/memory/vector_store.py` (FAISS), `eli/memory/knowledge_graph.py` (its tables live in `user.sqlite3`, `eli/core/paths.py` `knowledge_graph_db_path()`); the SQLite stores are seeded from the templates in `config/templates/db/`, one for each of the eight databases |
| Forgetting reaches what was derived from it | Forgotten memories are compacted out of the vector index files (`eli/memory/vector_store.py` `compact_tombstones()`, also run in the daily upkeep); claims resting only on them are deleted; the keyword fallback skips them |
| Tamper-evident audit ledger — HMAC-SHA256 keyed hash chain | `eli/runtime/evidence_ledger.py` (key: `$ELI_AUDIT_HMAC_KEY`, else `config/.audit_hmac_key` written 0600), `verify_chain()` |
| Offline by default; network access fails **closed** | `eli/core/netguard.py` (`_net_allowed()`: denies when the policy cannot be read), `should_block_network()`, `install_socket_guard()` |
| Shell command gate (`RUN_CMD` / `SHELL_EXEC`): a **denylist** of destructive patterns and dangerous executables — not an allowlist — judging every command in the line | `eli/execution/shell_gate.py` `_BLOCKED_PATTERNS`, `_DENIED_EXECUTABLES`, `_WRAPPERS` (sudo, env, nice, timeout, xargs, busybox …), `_commands_in()` (`;` `&&` `\|\|` `\|` `&`, newlines, `$( )`, `<( )`, backticks), `_what_runs()` (incl. `env -S`), `_refused_part()` (incl. `find -delete` / `-exec rm`), `check_command()`; called from `eli/execution/executor_enhanced.py`. Not gated by it: habit-rule commands (`eli/planning/proactive_daemon.py` `execute_habit`, shell, off with `ELI_NO_HABIT_SHELL=1`) |
| `rm -rf /` and similar destructive patterns are blocked | `eli/execution/shell_gate.py` |
| API members/viewers cannot have ELI run the owner's actions | `eli/runtime/authority_gate.py` `owner_only()` / `check()`; checked at the executor entry (`eli/execution/executor_enhanced.py`) and on `/v1/execute` (`api/server.py`); the API sets the caller's role for each turn (`api/server.py` `_turn_for()`) |
| Tokenless / loopback admin only for a request that names this machine (DNS-rebinding defence) | `api/server.py` `_named_as_this_machine()` (IP address, `localhost`, the machine's own names, `ELI_API_ALLOWED_HOSTS`), applied in `_resolve_principal()` |
| Turnkey installers: Windows `.exe`, macOS `.dmg`, Linux AppImage | `.github/workflows/release.yml` orchestrates; the `.dmg` is ad-hoc `codesign` + `hdiutil create -format UDZO` in `packaging/macos/build-dmg.sh` |
| Guided first run: scans for GGUF models, suggests one that fits your VRAM, downloads in-app | `eli/core/hardware_profile.py` `detect_hardware()`, `discover_models()`, `recommend()`; wired at `eli/gui/panels/startup.py`; in-app download `startup.py` → `eli/core/model_download.py` `download_model()` |
| Scheduled jobs in natural language ("at 9am", "overnight"), surviving restarts | `eli/runtime/scheduled_tasks.py` `parse_when()` (am/pm); `restore_scheduled_tasks()` re-arms them at start, and a recurring job when it ends |
| Drop-in plugin architecture with auto-discovery | `eli/plugins/base/base.py` — subclass `Plugin`, implement actions, `execute()`; `load_plugins()` discovers the package |
| Self-healing rollback after a bad self-applied patch | `eli/runtime/self_improvement.py` `revert_patch()`, `_rollback_all()` (atomic across files) |
| Cross-platform mic auto-resolve (the system's chosen input first, then USB/Bluetooth/headset before built-in; live probe; Linux `PULSE_SOURCE` pin) | `eli/perception/mic_resolver.py`, `audio_stt.py`; `python -m eli.tools.mic_diag` |
| 232 capabilities | `capability_manifest.json` (`total`), enforced by `tests/claims/test_capability_manifest.py`, which rebuilds the list from the code (`CapabilitySync`) and compares |
| 591 test files, 5,764 test functions | Counted from the source (`tests/**/test_*.py`; module-level `test_*` functions and `Test*` class methods). Parametrised cases make the collected count larger. |
| Reads txt, md, PDF, docx, **odt, epub** | `eli/plugins/document_reader/plugin.py`. |

---

## Corrected — real capability, wrong mechanism

These were the dangerous ones: each names an implementation ELI does not contain.

| ❌ Claimed | ✅ Actual |
|---|---|
| CLIP visual anchors locate UI elements | **pytesseract OCR** — `_word_boxes_from_pytesseract` and `_score_text` (`eli/perception/screen_locator.py`). The only `clip_model_path` in the tree is llama.cpp's keyword for the vision model's **mmproj** projector (`eli/perception/vision.py`) and has nothing to do with UI targeting. |
| Rollback via `git reset --hard` | `.eli_bak` backup copy-restore (`eli/runtime/self_improvement.py`). No code runs `git reset --hard`, and self-patch rollback never touches git. (The separate `SELF_UPGRADE` action on a source checkout runs `git pull --ff-only`, `eli/kernel/self_upgrade.py`.) |
| Inherit `BaseTool`, implement `execute()`, drop into `tools/` | Inherit `Plugin` from `eli.plugins.base`, drop into `eli/plugins/`. `execute()` and auto-discovery are real; the class and directory names were not. |
| Dependencies pinned with `poetry.lock` / `uv.lock` | `requirements.lock.txt`: `install.sh` installs from it by default on Linux (`requirements-macos.txt` on macOS, the ranges with `--latest`) and falls back to the ranges where a pin cannot be met on that Python; release builds take their constraints from it (`packaging/lock_constraints.py`). Neither Poetry nor uv manages dependencies (`scripts/eli_env.py` only looks for Pythons that uv or pyenv installed). |
| The 12-stage pipeline is parallelised across the DAG | The pipeline is **sequential**; `eli/kernel/` never imports `eli.core.dag`. The DAG is real and drives the **agent bus** (`eli/cognition/agent_bus.py`) plus the coding, self-improvement, test-generation/review, command-dependency and evidence-planning paths. Claim the agent fleet, not the pipeline. |
| Quick mode skips the orchestrator / agent bus | **All CHAT modes** including Quick run the gradient orchestrator + 15-agent bus at scaled depth; Quick fans out a lean set (system, orchestrator and critic, plus file_code for code questions — `eli/cognition/reasoning_modes.py` `mode_chat_agent_profile()`). Quick uses a **single-pass reasoning algorithm**, not a pipeline bypass. |
| "12-stage retrieval pipeline" | The **12 stages are cognition** (S01–S12 in `pipeline_trace.py`). Retrieval (HyDE, vector, FTS, KG, re-rank) is work **inside** those stages — usually S06–S07 — not a separate 12-step retrieval pipeline. |
| "Each reasoning mode is genuinely multi-pass" (including Quick) | **Normal–Expert** are multi-pass (CoT, self-consistency, ToT, constitutional). **Quick** is single-pass reasoning at light orchestrator depth, with optional **background deepening** after the fact. |

---

## Struck — not in this codebase

| Claim | Finding |
|---|---|
| Progressive web app on port **8502** | The server listens on **8081** by default (`eli/runtime/server_util.py`; `--port` > `ELI_API_PORT` > the saved `api_port` setting > 8081, bound at `api/server.py`; the GUI moves to the next free port when another program holds it). `8502` appears in no code — only as a token id in `models/phi-3-mini-base/tokenizer.json` and in the claims test that checks for it. |
| `pynvml` GPU telemetry | Zero occurrences in the code and the dependency files; not a dependency. NVIDIA VRAM is read by running **`nvidia-smi`** (`eli/core/hardware_profile.py` `nvidia_smi_path()`, used by `detect_hardware()`); AMD, Intel and Qualcomm GPUs on Linux are found through the kernel's DRM sysfs (`/sys/class/drm`). |
| "Safe Mode" | Not a mode of the app, only a start flag: `scripts/eli_startup.sh --safe-mode` (`RUN_ELI.sh --safe-mode`) sets `ELI_SAFE_MODE=1`, and ELI then starts nothing that runs on its own: no proactive daemon, habit scheduler, self-improvement, reflection or habit loop, memory upkeep, ambient vision, gaze engine, embedder warm-up or user-info updater, no plugin code, and no job or reminder restored from an earlier session (every starter asks `eli.core.config.background_start_allowed()`). What the user starts in the session still runs. Nothing else changes, and there is no setting for it. |
| Immutable `Context` objects passed between stages via Pydantic | No `pydantic` import in `eli/kernel/` or `eli/core/`. Stages pass plain dicts; per-turn values live in `contextvars` (`eli/kernel/request_context.py`); there is no immutability guarantee. |
| The full suite runs on Windows, macOS and Linux on every PR merge | A chosen part of it does; the whole suite runs on Linux before a release — see below. |

---

## CI: what the gate actually is

`cross-platform-smoke.yml` runs on every pull request and every push to `main` that changes code
(changes to only `*.md`, `*.pdf`, `blueprints/` or `docs/` are skipped), across
`ubuntu-latest / macos-latest / windows-latest` × Python 3.10, 3.12 and 3.13 — nine jobs on a pull request, seven on a push to
`main` (macOS runs 3.12 only there). The ceiling
is 3.13, not the newest CPython, because `faiss-cpu` has to have a wheel for it on every system. Tests
are run as `python -m pytest`: the bare `pytest` script does not put the repository on `sys.path`, and
the top-level `api` package would be missing.

**Claim it accurately:** this is a curated cross-platform gate — imports, the headless
FastAPI server, all 16 dashboard read-endpoints, the API suite (`tests/test_api_server.py`),
first-run DB build, the blank-template check, the cross-platform audit, a named list of
self-contained unit files, the claims files that need no model, and the router eval cases. It is **not** the full suite, because most of that suite needs a GGUF model, a
display, or generated artifacts that do not exist on a runner. The whole suite does run
in CI before every release: the release workflow's "test suite (real libraries)" job runs
it on Linux against the libraries the release is built from, and nothing is published
unless it passes. The honest sentence is:

> Every code change is gated on Linux, macOS and Windows across Python 3.10, 3.12 and
> 3.13; the whole suite runs on Linux before every release publishes, and locally.

---

## Maintaining this file

`tests/claims/` is the enforcement layer — it examines the project against its own
claims rather than trusting prose. `tests/claims/test_readme_counts.py` fails the build
if the README's capability count drifts from the manifest, or if a document format is
advertised that the reader cannot actually open. `tests/claims/test_public_marketing_claims.py`
locks mechanism claims (15 agents, 12-stage cognition pipeline, shell denylist, port 8081,
Quick-not-bypass prose, etc.) to the code that implements them. Add a test there before
adding a claim here.
