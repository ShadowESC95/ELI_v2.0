# ELI — What It Can Actually Do

> **Updated 2026-11-22 (v2.5.39).** All CHAT modes run the gradient orchestrator; 15 specialist
> agents; 232 capabilities (215 routable or executor-backed). Regenerate the action list with
> `python -m eli.tools.registry.capability_updater`.

*A capability showcase for the layman and the tech-savvy alike. Each capability listed
here is present in the code. This is the "what you get" document; `project_overview.md`
holds the limits.*

---

## What ELI is considered to be

Not a chatbot. ELI is a **private, local, model-agnostic cognitive runtime** — a
complete AI assistant *and* operator that runs entirely on your own machine. It
talks, remembers, sees, listens, acts on your computer, writes and fixes code,
builds documents, creates images, looks after itself, and learns you over time —
and **nothing leaves your device unless you explicitly allow it.**

Here's the part most "AI assistants" can't say: it's *yours*. A fully local,
embodied desktop AI you actually own — **232 capabilities** (215 routable or executor-backed
by voice or text), a 15-agent reasoning bus, persistent memory, and full
voice/vision/gaze control, in about 211,123 lines of Python in `eli/`. One machine, your
data, no landlord. (The capability count is read live from the manifest each boot, so it
grows as ELI does. Auto-generated action reference: `capabilities_and_actions.md`.)

And as of **2026-06-28** it has a **second face**: a self-hosted **web app + dashboard**
you can open from any browser on your network — chat, a live system dashboard, **ELI's own
smart-home** (no Home Assistant), multi-user accounts with roles, a tamper-evident audit
trail, shared research libraries, talk-to-ELI **browser voice**, and a single, monitored
switch for internet access. Same local brain, now reachable from your phone.

---

## The 60-second pitch (plain language)

You talk to ELI — by typing or by voice — and it *does things*. It opens your
apps, plays your music, reads your screen, answers your questions, remembers your
projects, writes your reports from your own files, fixes your code, and even
installs missing software for you. It learns your patterns and offers to automate
them. It thinks harder when a question calls for it. And it does all of
this **offline by default** — there's a single switch for going online, and you
hold it. No account, no subscription, no telemetry, no cloud reading over your
shoulder. And it's **open source** (GNU AGPL 3.0): read it, change it, build on it, and share what you build with its source.

---

## The web app — ELI as your own server *(new, 2026-06-28)*

Beyond the desktop app, ELI now runs a **local-first web server with a built-in dashboard**
(`api/server.py`) you launch one-click from Settings (or standalone). Open it from any
device on your network:

- **Chat from anywhere** — full markdown + code, sessions and history, stop / regenerate,
  streaming replies; the same local model and pipeline as the desktop. Speaks the standard
  `/v1/chat/completions` shape, so existing local-AI tools can point at ELI with no changes
  (nothing leaves the box).
- **Live dashboard** — real measured GPU/CPU/RAM vitals, the loaded model, uptime, audit
  integrity, your devices, recent activity — and the **Internet switch**.
- **ELI's own smart-home** — ELI runs its **own MQTT device server** (Home Assistant
  removed). Rooms, scenes, and real automations: triggers on time / sunrise-sunset /
  device-state, with conditions and multiple actions, plus a location picker for sun
  events. It finds devices on your network, learns your usage, and offers to automate it.
  (Devices are controlled from the Home tab; asking in chat doesn't reach a named device in
  this release.)
- **Accounts & roles** — admin / member / read-only **viewer**, with an admin console
  showing audit integrity, per-user activity, and the safety policy. Only the owner can have
  ELI run commands or code, touch files, the screen, clipboard, keyboard or mouse, or change
  ELI itself; a member or viewer is refused those whatever they ask.
- **A trustworthy record** — every action is written to a **tamper-evident, hash-chained
  audit trail** (metadata only) that anyone can verify wasn't edited.
- **Shared research libraries** — collaborate on document corpora with attribution and
  notes; ask grounded, cited questions across them.
- **Talk to ELI in the browser** — local speech-to-text in, local text-to-speech out.
- **One monitored door to the internet** — ELI is offline-by-default and blocked at the
  network level; the owner can turn internet on from the dashboard (admin-only), and every
  flip is logged. Available, monitored, and yours to control — never a silent always-on.

---

## What makes ELI genuinely advanced (for the tech-savvy)

These are real, verified mechanisms — the parts that put ELI ahead of typical
local assistants:

- **A 15-agent reasoning bus on a dependency DAG** (composed inside the gradient
  orchestrator after shared retrieval) with *calibrated, weight-free*
  confidence fusion — each agent's contribution is weighted by evidence quality ×
  payload density × a calibration value *learned from its own track record*.
- **A unified 12-stage pipeline (S01–S12)** — all CHAT modes run the orchestrator
  at scaled depth (Quick = light/fast; Expert = full/deep): shared
  `retrieve_for_turn()` → specialist fan-out → heuristic rerank → synthesis.
- **5 genuinely multi-pass reasoning modes** — chain-of-thought, self-consistency
  (N samples + consensus), tree-of-thoughts (branch/prune), constitutional
  (draft→critique→revise), and quick — and it **picks a deeper one by itself** when a
  question calls for it (from how you ask, and, for requests that name no mode, from how
  hard the question is and how deep the conversation has gone), without you asking.
- **Deterministic self-honesty** — when you ask ELI about itself, it answers from
  *live measurement of its own runtime*, not from the model's imagination.
- **A self-verifying coding agent** — plan → DAG decompose → UCB tree-search →
  run → test → repair, with a long-term (bug→fix) memory.
- **It improves itself** — safely patches its own source (verify + auto-revert)
  and can **fine-tune its own model on your conversations**, locally.
- **It heals its environment** — detects a missing app and installs it for you on
  confirmation (apt/dnf/pacman/snap/flatpak on Linux, brew on macOS, winget/choco on Windows).
- **Model-agnostic** — no model is hardcoded; swap in any local GGUF and ELI gets
  smarter for free, plus auto-tunes context/GPU-layers/batch to your hardware.

---

## A day with ELI

- **Morning:** a brief — what happened, what it noticed, a consolidated news
  digest matched to your interests, and anything needing your attention.
- **Working:** *"open firefox and open spotify"* → done. *"what's on my screen?"* →
  it looks and tells you. *"click that"* → with gaze tracking on, it clicks where your eyes
  are resting. *"analyse the pdfs in ~/papers"* → done, locally.
- **Deep work:** drop your sources into the **Report Builder** and ask for a technical
  report → it writes a structured document grounded in them. *"write me a script that does X"* →
  it plans, writes, runs, tests and repairs it. *"there's a bug in this file"* →
  it scans, shows you what it found, and fixes it after you confirm.
- **Hands-free:** speak to it across the room — it ducks your music to hear you,
  waits for the full command, and never mistakes its own voice for yours.
- **Quietly:** it remembers your name, projects and preferences, adapts its tone
  to you, and offers to automate routines it notices — only ever with your yes.

---

## The full capability map

### 🗣️ Talk & think
Natural conversation with persistent memory of you. **Five reasoning modes —
Quick · Normal · Advanced · Research · Expert** — with deeper modes genuinely multi-pass
(self-consistency samples, tree-of-thoughts branches, draft→critique). **Quick still runs the
gradient orchestrator and 15-agent bus at light depth** — it is not a bypass. Quick is the
default, and **Auto-Mode** picks a deeper method from how you ask ("step by step", "prove",
"compare several options", "critique then revise"). When evidence is weak, ELI **autonomously
deepens**: it re-gathers harder and escalates the mode one tier at a time to raise its confidence
*before* answering — and for a Quick reply it can keep working in the **background** and surface a
better, more-grounded answer afterwards in the Proactive panel. Plus an emergent, consistent persona;
multi-part questions answered as multiple answers; tone that adapts over time.

### 🖥️ Run your computer
Open / close / focus / minimise / maximise apps and windows; tile windows;
switch workspaces (next / previous, or by number on Linux); next/previous window; open the system, audio
and power settings, the file manager and the communications hub; open your IDE
(optionally at a file); open URLs and the browser. App-launch is backed by a live index of **your
machine's executables** (thousands — indexed from your own system, so the exact
count varies per machine) — and if an app isn't installed, ELI **offers to
install it for you** (a real install through your system's package manager — `apt`, `snap`,
`flatpak`, `brew` or `winget` — on your confirmation).

### 🎯 Gaze control (webcam)
Eye-tracking via MediaPipe with calibration and smoothing — *"open/click that"*
moves the cursor to where you're looking and clicks. A genuine hands-free and
accessibility capability.

### 🎙️ Voice (hands-free)
Always-listening with a wake word; it **ducks your media volume** to hear you,
**waits for incomplete commands** to finish, **ignores its own spoken output**,
and learns a **per-user voice profile**. Dictation, transcription, and a spoken
voice (Piper TTS) that never voices garbled fragments.

### 🔊 Voices — accents, characters & your own *(new, 2.1.23)*
ELI ships with a set of voices and can fetch more from the upstream Piper library (well over a
hundred voices in dozens of languages, including US, British, Scottish, Northern and Southern
English). The list is read from upstream, so the exact number changes.
Do it by voice or text — *"what voices do you have"*, *"download a British voice"*,
*"use the alan voice"* — or open **Settings ▸ Runtime ▸ "VOICE / TTS" > "Get more voices /
accents..."**; either way it downloads (checksum-verified) and becomes selectable
straight away. A handful of voices carry licences that don't let ELI redistribute them (one
is non-commercial), so ELI doesn't bundle them — the list says so plainly and still lets you
fetch them for personal use.
**Character voices** — calm, robotic, energetic, synthetic, and refined — are **generic style presets** built as a redistributable Piper base voice plus a real-time ffmpeg effect chain (no extra model). They are **not** impersonations of movie or TV characters (HAL, JARVIS, Rick, TARS, etc.) — those cannot be bundled in a public release. Pick a style from the voice selector (`Style: Robotic assistant`, …), or **create your own** (`char:<name>`) by choosing a base voice and tuning pitch / speed / effects. For a close match to a specific timbre you already have rights to use, **voice cloning** (`clone:<name>`) reproduces from **your** short audio sample via Coqui XTTS-v2 — an opt-in extra for a source install (`pip install -e ".[natural]"` in the ELI folder, ~1.8 GB model downloaded on first use; the packaged builds don't include it); without it, a cloned voice falls back to a normal Piper voice rather than going silent. Persona tone (*"be funnier"*, *"respond as a terse engineer"*) changes **wording**, not the speaker timbre.

### 👁️ See & understand
Local vision-language models describe any image or your live screen (the vision model is a
separate download); OCR pulls text out of pictures; *"find the submit button on screen"*
locates UI elements on screen; optional ambient glances keep rolling awareness — all local,
no APIs.

### 🎨 Create images
A from-scratch **procedural renderer** with seven scene types (landscape, space,
cityscape, poster, emblem, abstract, product), composition planning, palettes,
atmosphere and post-processing — no model needed. Plus optional SSD-1B diffusion
with VRAM hot-swap, and matplotlib plotting from your data.

### 🎵 Media
Play a song or playlist on the platform you name (Spotify plays its top result for the song
over MPRIS, no window focus needed, so Wayland works too; YouTube Mix-radio in mpv);
play / pause / stop / next / previous / repeat / shuffle via MPRIS — success only when the
song asked for is the one playing, and an explicitly-named platform never drifts to another.

### 🌐 Web & news (toggle-gated)
Flip the Net switch on and ELI fetches web answers, weather, and **synthesised
news** (a rolling 3-hourly digest matched to your interests — not raw headlines).
After a briefing, **“go deeper into …”** re-runs a **topic-scoped `NEWS_FETCH`**
from live feeds — it does not guess from model weights. If you call out a guessed
story, ELI recovers the topic from recent chat and fetches again.
Switch it off and it's sealed at the network socket.

### 📁 Files & documents
Create / read / list files and folders; summarise any file; analyse CSVs, PDFs
(single or whole folders), and images. **Convert any document** to PDF, PDF via
LuaLaTeX, .docx, .doc, .odt, .rtf, HTML, Markdown, .tex, EPUB or .txt — from the
Files tab (pick a file → format → Convert) or by asking ("convert report.md to
pdf"); backed by pandoc + a LibreOffice fallback. Two standout tools:

- **📊 Report Builder** *(now its own main tab)* — drop in your sources (PDFs,
  data, code, notebooks, projects) and ELI writes a full document (report, paper,
  proposal, audit, simulation write-up) **grounded in your evidence**, with
  per-genre standards and strict discipline: every claim is tied to a source or
  marked `[source needed]` — no fabricated citations or numbers.
- **💬 File Chat** — open a file or folder and have a conversation *about it* —
  ask questions, get explanations, all from the actual contents.

Even a quick *"generate a document about X"* in chat now runs a **multi-stage
grounded pipeline** — it first gathers evidence with the right agents (code, web,
memory, runtime), plans an outline, drafts section-by-section against that
evidence, then does a review→revise pass — instead of one shallow pass. If the
evidence comes back thin, low confidence triggers a deeper re-gather across more
agent tiers before it commits to writing.

### 💻 Code
A frontier-grade coding agent: describe a task and it plans it, decomposes it into
a dependency graph, writes it, runs it in a sandbox, tests it, and repairs its own
bugs — remembering fixes for next time. Plus examine-and-fix on your existing
files (tiered scan → offer → verified, auto-reverting patch), project generation,
diffs, and a built-in Sim-IDE.

### 🧠 Remember you
A four-store memory (vector + full-text + knowledge graph + working memory) that
keeps a **living, versioned profile** of you — and is *dynamic*: active projects
stay fresh, abandoned ones fade, so its picture of you reflects *now*. It forgets
cleanly too: *"forget that …"* shows what matches, and on your yes deletes it with
everything derived from it — facts resting only on it, summaries that held it, its
entries in the search index.

### 🔧 Look after itself
Logs its own failures and runs a self-repair cycle (generate → verify → apply →
auto-revert); runs maintenance (update, rebuild indexes, refresh capabilities);
audits its own runtime honestly with live health probes; and can **train a LoRA
adapter on your own conversations**, locally.

### 🗓️ Schedule & chain commands
Ask for **any command at a time** — *"open Spotify at 8pm"*, *"get the news at 7am"*,
*"close Steam in 2 hours"*, *"get a morning report ready for 7:15 tomorrow"* — and ELI
defers it to its **durable background workers** (survives restarts; *"every morning"*
makes it recurring) instead of doing it now. Alarms, timers, and questions still behave
normally. You can also **chain several commands in one breath** — *"close Steam and set
an alarm for 7am"*, *"open Spotify then play Vincent's Tale"* — and ELI runs each in
order, recognises when one step genuinely depends on an earlier one (so a failure
blocks only what needed it, not unrelated steps), and durably tracks progress — if
it's interrupted mid-chain, repeating the same request skips whatever already
succeeded instead of doing it all again. Works by voice or text.

### 🔖 Pick up where you left off
*"Continue the ORBIT project"* recovers a saved task's real constraints, decisions,
finished steps and open questions — and tells you honestly how stale it is ("last
touched 6 days ago"), never silently pretending no time passed. If nothing matches,
it says so plainly instead of guessing.

### 🎯 Be proactive & self-aware
A background daemon notices your patterns, **offers** to automate routines (never
silently), builds your morning report, and surfaces things worth your attention —
through a governed, approval-gated mission layer. On a 30-minute beat it also runs
a **self-awareness/autonomy tick**: it watches its own code for changes, refreshes
its self-model, and advances goals into proposals for your approval (observe-only /
memory-write — nothing destructive runs unattended). Ask it about itself — *"awareness
status"*, *"eli identity audit"*, *"cognition status"*, *"run a full runtime audit"* — and
ELI answers from the real audits and live measurements rather than guessing.

---

## The workspace — your 14 main tabs

| Tab | What it's for |
|---|---|
| 💬 **Chat** | The main conversation + voice, with reasoning-mode and Net toggles. |
| 🎯 **Proactive** | 6 sub-tabs: Suggestions, Summaries, Insights, Habits, Self-Improve, Memory. |
| 🖼️ **Images** | Generate images (procedural or diffusion). |
| ⚡ **Quick Actions** | A drag-and-drop board of one-click actions. |
| 🖥️ **Screen** | Screen control, capture, and analysis. |
| 📂 **Files** | Browse, act on, and **convert** files (any format). |
| 🔬 **Labs** | Scientific + developer workspace — 11 sub-tabs: Notebook, Memory & Conversations, Jupyter, Calculator, Physics, File Chat, Workspaces, Sim/IDE, **Orchestration**, **Test & Review**, **Training**. |
| 🧩 **Coding** | Write, run, and have ELI fix/explain code. (All background jobs are listed in the Tasks tab.) |
| 🗓️ **Tasks** | The single home for all background work — coding jobs + scheduled/overnight tasks (add, edit, cancel). |
| 📄 **Report Builder** | Evidence-grounded, multi-stage document generation (promoted from Labs). |
| 🧪 **Experimental** | A read-only workbench over the `experimental/` folder — inventories prototype kits and opens their folders/READMEs. It never runs them. |
| 🌍 **Eli's World** | The live embodied self-model — ELI's avatar moving through cognitive "rooms" as it reasons. |
| 🔒 **Audit** | The tamper-evident, metadata-only record of every request's real outcome, with a Verify Chain button. |
| ⚙️ **Settings** | 10 pages: Model, Runtime, Generation, Identity, Audio, Application, Agents, Gaze, Web Server, Advanced (which opens the agents, cognition, plugins, Marketplace and self-upgrade tools). |

*(Orchestration, Test & Review and Training are Labs sub-tabs, not top-level tabs.)*

---

## Make it yours — customisability

ELI is built to be shaped by *you*:

- **Swap the brain.** Model-agnostic — drop in any local GGUF model; ELI detects
  how to talk to it and auto-tunes to your hardware. No vendor lock-in; it
  improves as local models do.
- **Tune the mind.** A dedicated **🧠 Cognition** settings panel (Settings ▸ Advanced ▸
  Tune Cognition) exposes every knowledge-gathering limit (memories, KG facts, rerank
  depth, the synthesis budget), the **per-mode time budgets** (how hard each of
  Quick→Expert works), and the **background-deepening** toggle — each a number that
  takes effect on the next message, deeper or leaner to taste.
- **Extend it.** A real plugin system (weather, web, calendar, notes, pomodoro,
  document-reader, web-automation, system-stats, media, TTS) with
  install/enable/disable — and you can **create your own custom agents** through a
  guided dialog (validated and trust-gated before they run, then live-registered).
- **Teach it routines.** ELI proposes habits it notices; you approve, edit, or
  add your own — scheduled and run automatically.
- **Control the boundary.** One Net toggle decides whether it can touch the
  internet at all, enforced at the network socket itself (a download you start
  yourself, such as a model or a voice, opens its own short window).

---

## The thing that makes all of it matter: it's yours

Every capability above runs **on your machine, with your data, under your
control.** No account, no subscription, no telemetry, no cloud. Offline by
default and enforced at the socket; private by construction; honest about itself
by design. ELI trades the raw horsepower of a giant cloud model for something a
cloud assistant structurally cannot offer — **a complete, capable, embodied AI
that is wholly, permanently yours, and that gets better every time local models
do.**

---

## Who it's for

Anyone who lives on their computer and wants a genuinely capable assistant they
fully own and control — especially people working on sensitive or personal
material they'd never paste into someone else's website. It's most at home with a
technical user on Linux today, but the capability surface — voice, vision, gaze,
control, memory, coding, documents, images, proactivity, self-improvement — is
broad enough to be a daily companion, not a demo.

---

*Honest companion reading (the limits + engineering verdict, deliberately kept
separate from this capability showcase): `project_overview.md`. Exhaustive
technical map: `capability_catalogue.md`.*


## Cross-OS media and local screen intelligence

- **YouTube visible playback:** plain “play X on YouTube” → local mpv window (not headless audio-only); `youtube.com` still opens the browser when asked.
- **Native streaming apps:** Spotify/Netflix/etc. launch native apps, not browser tabs, unless you explicitly ask for the website.
- **Bundled-python deps:** `yt-dlp` ships via pip into ELI's interpreter — users never manage a venv manually; AppImage/PyInstaller bundles Python outright.
- **Grounded install offers:** missing mpv, tesseract, ydotool, etc. → ELI tries first, then offers apt/brew/winget/pip install via remediation (cross-OS).
- **Local UI grounding:** optional Phi-Ground/OS-Atlas/UGround/UI-TARS via GGUF in `models/` — no HTTP URLs, no cloud, unless you turn on both the Net switch and `allow_remote_grounding`.
- **Deep screen audit:** “tell me exactly what’s on my screen” (or the Screen tab’s 🔬 Deep audit), research-linked and prior-session memory fusion on `SCREEN_READ_ANALYZE`.
- **Screen tab settings:** one-click depth, ambient watch, precision click, computer-use agent — all local.

## Conversation grounding

- **Thread-aware web queries:** underspecified follow-ups (“reviews for season 3”) expand with the active show/topic before search.
- **Proactive web on corrections:** grounding demands and explicit search requests route to `WEB_SEARCH` with a distilled query, not CHAT confabulation.
- **Single intent path:** orchestrator reuses the engine’s resolved intent — no second parse that disagrees with Phase-13 vetoes or proactive routing.
- **Consolidated escalation gates:** shared factual exclusion logic across `classify_factual` and `classify_web_candidate`.

---

## Live-session honesty

- **News topic deepen:** “go deeper into X” after a briefing → topic-scoped `NEWS_FETCH`, not CHAT guesswork.
- **News complaint redo:** calling out a guessed story recovers the topic and re-fetches.
- **Mounted-model authority:** every turn’s system prompt states the loaded GGUF; model-identity disputes route to `RUNTIME_STATUS`.
- **Phatic fast path:** greetings/check-ins skip agent bus and heavy persona handoff (seconds, not minutes).

---

## Train it, extend it, and see what it checked

### Train your own model (Labs ▸ 🎓 Training)

ELI can fine-tune a model on **your own conversations with it**, entirely on your
machine. A four-step wizard: it checks whether your hardware can do it and says so
plainly, you point it at any Hugging Face base model you have downloaded, you review
which of your exchanges are worth learning from, and it trains — with live progress
and a cancel button.

The review step is the point. **Nothing trains on anything you have not personally
approved.** ELI removes the obviously broken exchanges for you and flags the
questionable ones, so you are reading the ones that need judgement rather than all of
them.

If your hardware cannot train, the preflight says so and says why, instead of silently
falling back to a run that takes days.

### Community plugins (Settings ▸ Advanced ▸ Open Marketplace)

ELI ships the client for a marketplace the **community** owns — anyone can host a
registry and anyone can publish to it. ELI takes no cut, holds no keys, and vets
nothing, so it never tells you a plugin is safe. What it does instead, before a
single file reaches your disk:

- confirms the download matches the checksum in the listing;
- checks the signature, if the publisher signed it and you trust their key;
- reads the code and refuses anything using a capability it did not declare;
- runs **nine malware checks** — reverse shells, credential theft, rootkit
  persistence, obfuscated payloads, crypto miners, typosquatted dependencies, known-bad
  files and more — plus ClamAV and YARA if you have them, **eleven** in all;
- shows you the result and lets you decide.

Anything that installs arrives **switched off, with no permissions**.

### Permissions you actually control

Like a phone. When a plugin first wants to reach the internet, read your files, or
use your microphone, ELI asks — naming the plugin, saying what it can do to you, and
why that is risky. You answer **Allow once**, **Always allow**, **Not now**, or
**Never allow**. "Never" means never: it cannot ask again.

Every decision is logged, and you can revoke any of them at any time.

If nobody is there to ask — a scheduled overnight task, the API server — the answer
is automatically **no**. A plugin cannot get a permission by waiting until you are
asleep.

### Custom agents that can be judged

Creating an agent now means writing a small specification: what it is **for**, the
instruction it runs on, **when** it should fire, and **how you would know it
worked**. That last part is checks ELI can actually run, so an agent that fails its
own test contributes nothing instead of quietly producing noise. Agents can be
created, edited and reloaded without restarting ELI.

### One honest limitation, stated plainly

MCP servers run as their own programs, outside ELI. ELI's offline switch cannot stop
them reaching the internet and ELI cannot see what they send. That is a property of
how MCP works, not a bug, and every screen that installs one says so.
