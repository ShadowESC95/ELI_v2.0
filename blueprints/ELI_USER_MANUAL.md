# ELI — The Complete User Manual

### Plain-English Edition · with flowcharts

*A friendly, no-jargon guide to everything ELI can do and how to make it do it.*

---

This manual assumes **zero** technical background. You talk to ELI in normal English — by
**typing** in the chat box or **speaking** — and it does things on your computer, answers
questions, remembers what matters to you, and learns your routines. Everything runs **on your own
machine**; nothing is sent to the cloud.

> **The one rule worth knowing:** ELI is **offline by default**. It only touches the internet
> when *you* switch on its **🌐 Net** button (under the chat box), or when you start a download
> yourself (a model, a voice, "upgrade yourself"). Your conversations, files, and memories never
> leave your computer.

How to read this manual:
- **Just want to use it?** Read §1–§5 and the cheat sheet (§19). That's enough to be productive.
- **Want the whole picture?** Read straight through — every feature is here, in plain terms.
- **🟢 / 🟡 / 🔴 tags** at the start of some sections mean *anyone / a little technical / advanced*.

---

## Table of contents
1. [What ELI is (in one minute)](#1-what-eli-is-in-one-minute)
2. [How ELI works when you ask it something](#2-how-eli-works-when-you-ask-it-something)
3. [Getting started](#3-getting-started)
4. [Your first hour with ELI](#4-your-first-hour-with-eli)
5. [Talking to ELI](#5-talking-to-eli)
6. [A tour of the window](#6-a-tour-of-the-window)
7. [What ELI can do — by everyday task](#7-what-eli-can-do--by-everyday-task)
8. [ELI remembers you (memory)](#8-eli-remembers-you-memory)
9. [ELI learns your routines (habits)](#9-eli-learns-your-routines-habits)
10. [ELI helps before you ask (proactive)](#10-eli-helps-before-you-ask-proactive)
11. [Voice, wake word, and dictation](#11-voice-wake-word-and-dictation)
12. [Seeing your screen and images (vision)](#12-seeing-your-screen-and-images-vision)
13. [The ELI server & using it from your phone](#13-the-eli-server--using-it-from-your-phone)
14. [Models: picking, switching, and training your own](#14-models-picking-switching-and-training-your-own)
15. [How hard ELI thinks (reasoning modes)](#15-how-hard-eli-thinks-reasoning-modes)
16. [Settings you'll actually touch](#16-settings-youll-actually-touch)
17. [Privacy & staying offline](#17-privacy--staying-offline)
18. [Troubleshooting](#18-troubleshooting)
19. [Quick phrasebook (cheat sheet)](#19-quick-phrasebook-cheat-sheet)
20. [Add-ons: plugins & the community marketplace](#20-add-ons-plugins--the-community-marketplace)
21. [Making ELI your own: custom agents](#21-making-eli-your-own-custom-agents)
22. [Glossary](#22-glossary)
23. [Appendix A — Under the hood: how ELI thinks (the full pipeline)](#23-appendix-a--under-the-hood-how-eli-thinks-the-full-pipeline)
24. [Appendix B — Under the hood: how ELI remembers (the full memory system)](#24-appendix-b--under-the-hood-how-eli-remembers-the-full-memory-system)
25. [Appendix C — Under the hood: how ELI stays safe and yours (security)](#25-appendix-c--under-the-hood-how-eli-stays-safe-and-yours-security)

---

## 1. What ELI is (in one minute)

ELI is a **personal AI assistant that lives on your computer**. Think of it as a capable helper
that can:

- **Talk with you** like a knowledgeable person — by text or voice.
- **Operate your computer** — open apps, play music, manage windows, type for you.
- **Look at things** — your screen, images, PDFs, spreadsheets — and explain them.
- **Write for you** — documents, notes, code, scripts.
- **Remember** what matters about you, and **learn** your daily routines.
- **Act on its own** when helpful — a morning briefing, a heads-up, a suggestion.

The big difference from cloud assistants: **it's yours**. It runs locally, stays private, has no
subscription, and you can even retrain its "voice" yourself (§14).

Here's the whole thing at a glance:

```mermaid
mindmap
  root((ELI))
    Talk
      Type or speak
      Wake word
    Do
      Open apps
      Play music
      Manage windows
      Type for you
    See
      Your screen
      Images and PDFs
      Spreadsheets
    Create
      Documents
      Notes
      Code and scripts
    Know you
      Memory of facts
      Living profile
      Learned habits
    Act on its own
      Morning briefing
      Suggestions
      Overnight tasks
    Private
      Runs locally
      Offline by default
      No accounts
```

---

## 2. How ELI works when you ask it something

🟢 *Anyone — this is the mental model that makes everything else click.*

When you say or type something, ELI follows the same honest loop every time:

```mermaid
flowchart TD
    A([You ask ELI something<br/>type or speak]) --> B{Is it a command<br/>or a conversation?}
    B -->|A command<br/>'open spotify'| C{Does it need<br/>the internet?}
    B -->|A conversation<br/>'how are you?'| H[ELI replies in its<br/>own voice]
    C -->|No| D[ELI does it<br/>on your computer]
    C -->|Yes, e.g. news/search| E{Is the Net<br/>switch on?}
    E -->|Yes| F[ELI fetches it,<br/>and the connection is logged]
    E -->|No| G[ELI stays offline<br/>and says so]
    D --> I{Did it actually<br/>work?}
    F --> I
    I -->|Yes| J([ELI confirms what it did])
    I -->|No / unsure| K([ELI tells you honestly —<br/>never pretends it worked])
    H --> J
```

**The promise in that diagram:** ELI is **built not to fake an action**. When it says it played a
song or fixed a file, that claim comes from the code that actually ran it — and when it couldn't,
it is designed to say so plainly instead of bluffing. This is enforced in software, not just good
manners. It is a strong guard rather than a mathematical guarantee: no filter over a language
model can promise perfection, so ELI is built to fail loudly rather than quietly invent.

---

## 3. Getting started

🟡 *A little technical, but only once.*

### Installing (one download per platform)
Get the latest from **GitHub Releases**. Every release is built in CI and **launch-tested on
Windows, macOS and Linux** before it can publish.

- **Windows:** run `ELI-Setup-<version>.exe` — installs per-user, no admin password. If it finds
  an older ELI it offers a **fresh install** (resets settings & memory; keeps downloaded models).
  GPU acceleration is not part of Setup: ELI offers it on its first start, for whichever card it
  finds (flowchart below). Shortcuts: **ELI v2.0** (Start Menu, and the desktop unless you untick
  it), **ELI Server (phone and web)** (Start Menu only — not on the desktop; that used to open two
  windows), and **Uninstall** (Start Menu and desktop). Only one ELI window runs at a time
  (v2.4.23+).
- **macOS:** take the `-macos-arm64.dmg` for a Mac with an Apple chip (macOS 14 or later) or the
  `-macos-intel.dmg` for an Intel one (macOS 13.5 or later); Apple menu → About This Mac says which. Open it, drag **ELI** into Applications. First launch is
  right-click → **Open** (the app is not signed with an Apple developer ID or notarised).
  Apple-GPU acceleration is built in — nothing to set up.
- **Linux:** `chmod +x ELI_v2-<version>-x86_64.AppImage` and run it. On first launch it offers
  **applications-menu entries** (ELI, ELI Server, and a working Uninstall).

```mermaid
flowchart TD
    A([Run the installer / AppImage]) --> B[First launch]
    B --> C{GPU detected?}
    C -->|NVIDIA| D[Offer: CUDA engine<br/>downloaded, verified, kept in step with ELI]
    C -->|AMD / Intel / Qualcomm| E[Offer: Vulkan engine<br/>downloaded, verified, kept in step with ELI]
    C -->|Apple| F[Metal built in]
    C -->|None / decline| G[CPU engine - always works]
    D --> H{Chat model installed?}
    E --> H
    F --> H
    G --> H
    H -->|No| I[Offer: starter model<br/>sized to your hardware]
    H -->|Yes| J
    I --> J[Quick interview]
    J --> K([Ready - say hello])
```

### What arrives on first launch
| Asset | When | Size |
|---|---|---|
| **Piper voices** (speech out) | already inside the installer | — |
| **Nomic embedder** (memory/recall) | fetched automatically | ~80 MiB |
| **Whisper** (speech in) | fetched on first voice use | ~460 MiB |
| **GPU engine** (optional) | if you accept the GPU offer; again by itself when an update moves llama.cpp on | depends on backend and OS, shown while it downloads |
| **Chat model** | if you accept the model offer | sized to your hardware; the offer shows the size (about 4.4 GB for the default 7B) |

Everything ELI knows and downloads lives in **one per-user folder** that **survives upgrades**
— like a save-game: `%LOCALAPPDATA%\ELI_v2` (Windows), `~/Library/Application Support/ELI_v2`
(macOS), `~/.local/share/ELI_v2` (Linux, or `$XDG_DATA_HOME/ELI_v2`). Inside it, `artifacts/`
holds your data (databases, notes, calendar), `config/` your settings, `models/` the
downloaded models and `runtime/` the GPU pack. A source checkout keeps `artifacts/`, `config/`
and `models/` inside the checkout instead. Databases start as a **true blank slate** — no personal
data ships in any installer.

### Starting over, or uninstalling
- **Clean slate:** tick *Fresh install* in the Windows setup, or start the installed app with
  `--fresh-start` on any platform (`ELI --fresh-start`). It asks before wiping, and keeps
  downloaded models and the GPU pack unless you add `--purge-models`.
- **Uninstall:** Windows → the **Uninstall** shortcut. Linux → the **Uninstall ELI v2.0** menu
  entry (removes the entries, offers to delete your data, then delete the AppImage file).
  macOS → drag the app to Trash; your data folder is listed above.
- **GPU later / undo:** `ELI --install-gpu-pack` (it picks the pack for your GPU; `--vulkan` forces the Vulkan one) ·
  `ELI --remove-gpu-pack`.
- **From source (developers):** `bash install.sh` from a clone works exactly as before.

### First launch — the quick interview
The very first time you open ELI, it doesn't know you yet, so it asks **four short questions**:
your name, what you mostly work on, how you like to be answered, and what you most want ELI
for. Pick an option or answer in your own words; say **"skip"** at any point to stop. If your
first message is a real question or task, ELI simply gets on with it. From there, ELI builds its
understanding of you naturally as you talk.

### Opening ELI
- **Desktop app (full experience):** the **ELI v2.0** shortcut / menu entry (installer builds),
  the AppImage itself (Linux), or `scripts/eli_launch.sh` from a source clone.
- **From your phone:** in the desktop app, **Settings → Web Server → 📱 Start (phone / Wi-Fi)**
  shows the link and a QR code. Without the desktop app, run `ELI --server --lan` (installed
  builds) or `scripts/eli_serve.sh --lan` (source). The **ELI Server** shortcut on its own serves
  this computer only — see §13.

---

## 4. Your first hour with ELI

🟢 A gentle on-ramp. Try these in order — each builds confidence.

1. **Say hello.** Type `how are you?` — get a feel for ELI's voice.
2. **Ask what it can do.** `what can you do?` lists its capabilities.
3. **Open something.** `open the file manager` or `open firefox`.
4. **Play music.** `play lo-fi on YouTube`, then `pause`, then `skip`.
5. **Look at your screen.** `what's on my screen?`
6. **Tell it a fact.** `remember that my dog's name is Rufus`. Later: `what's my dog's name?`
7. **Set a reminder.** `set a timer for 5 minutes`.
8. **Get a briefing.** `what's the news?` (this one goes online: turn the **🌐 Net** switch on
   first, or ELI tells you it's offline).
9. **Check on ELI itself.** `what are you running on?` shows its model, context size and how much
   of it runs on the graphics card.
10. **Go hands-free.** Turn on **🎤 Mic**, say the wake word **"computer"**, then a request.

By the end you've touched conversation, control, vision, memory, reminders, the web, voice, and
introspection — the whole surface.

---

## 5. Talking to ELI

There are two ways, freely mixed:

- **Type** in the chat box and press Enter.
- **Speak** — turn on **🎤 Mic** under the chat box, then say the **wake word** (default
  **"computer"**; "eli" works too) and your request. With the **Wake** button beside it off, ELI
  takes anything you say (two words or more) as a request. Change the wake word to anything (§11).

You don't need special phrasing. Talk normally:

> "open spotify and play some lo-fi"
> "what's on my screen?"
> "remember that my sister's name is Anna"
> "set an alarm for 7am"

**Chaining:** ask for several things at once —
> "close steam and set an alarm for 7am"
> "open spotify then play Juicy by Notorious B.I.G."

**If ELI isn't sure** what you meant, it asks — it won't guess wildly or pretend. And if a request
needs the internet while the Net switch is off, it says so instead of guessing.

**Long messages are fine.** Paste a whole document if you like: the limit is what the loaded model
can read at once, less room for its reply. Past that, ELI keeps the beginning and the end and marks
the middle as left out. A short label inside a longer message ("Note: …", "Context: …") is read as
material for your question, not as a command; "note: buy milk" on its own still writes a note.

**If you're having a hard time:** ELI is tuned to notice genuine first-person distress ("I want to
die"); it listens for statements about yourself, so a film or game playing near the microphone
doesn't set it off. When it does notice, it steps out of task-mode and gently checks in — pointing
you toward real human support rather than ploughing on with commands or reciting a canned line.
It's a steer, not a script.

---

## 6. A tour of the window

🟢 The desktop app is organised into **tabs**. You'll mostly live in **Chat**; here's the rest in
plain terms:

| Tab | What it's for |
|---|---|
| **Chat** | Talk to ELI, by voice or text. Home base. The row under the chat box holds the reasoning-mode picker, the **🌐 Net** switch, the microphone, wake-word and voice controls. |
| **Proactive** | ELI's "act on its own" side, in six sub-tabs: Suggestions, Summaries, Insights, **Habits** (routines ELI has learned; turn on/off, edit times, add your own), **Self-Improve** (what ELI proposes to change in *itself* — approval-gated) and **Memory** (browse/add/remove what ELI remembers about you). |
| **Images** | Generate images — procedural (fast, always there) or diffusion (photoreal, once its weights are downloaded). |
| **Quick Actions** | A drag-and-drop board of one-tap buttons for the things you do most. |
| **Screen** | Capture your screen, run OCR, ask ELI about what's on it, or run a deep audit. |
| **Files** | Browse your local files and convert documents to another format. |
| **Labs** | Power-user workshop, in 11 sub-tabs: Notebook, Memory & Conversations, Jupyter, Calculator, Physics, File Chat, **Workspaces**, Sim / IDE (the built-in code editor), Orchestration, Test & Review, **Training** (§14). |
| **Coding** | Write, examine, and fix code via the verified coding agent. |
| **Tasks** | Scheduled & overnight jobs and their status. |
| **Report Builder** | Generate longer documents/reports with sources (evidence → outline → draft → revise). |
| **Experimental** | A read-only view of the `experimental/` folder: it lists the prototype kits and opens their folders and READMEs, but never runs them. |
| **Eli's World** | ELI's own world-model view. |
| **Audit** | A tamper-evident, metadata-only record of every request's real outcome, with a **Verify Chain** button. |
| **Settings** | Ten pages: Model (incl. the model-switch dropdown), Runtime (hardware use, ELI's voice), Generation, Identity, Audio (microphone, wake word), Application, Agents, Gaze, Web Server (§13), and Advanced (agents, cognition limits, plugins and the **Marketplace** — §20). |

You rarely need the tabs directly — almost everything is reachable by **asking** in Chat:
"show habits", "what do you remember about me", "show background jobs", "make an image of …",
and ELI opens or reports the right thing.

---

## 7. What ELI can do — by everyday task

🟢 Real things you can say. ELI understands many phrasings — these are examples.

### 🎵 Music & media
- "play lo-fi on YouTube" · "play Juicy by Notorious B.I.G. on Spotify"
- "pause" · "skip" · "next song" · "previous track" · "shuffle" · "repeat this song"
- "what's playing?" · "stop the music" · "skip the ad" (YouTube, when skippable)

### 🪟 Apps & windows
- "open spotify" · "launch firefox" · "open the file manager" · "open github.com"
- "close chrome" · "focus the browser" · "next workspace" / "workspace left"
- "tile windows" · "maximise the window" · "show desktop" · "next window"

### 🔊 Volume, typing, mouse
- "volume up" · "mute" · "set volume to 30"
- "type hello world" · "press enter" · "click here" (clicks at the mouse pointer) ·
  "move the mouse up". "left click" and "right click" are eye-control clicks (see 👁️ below).

### 📄 Files & notes
- "create a file notes.txt" (an existing file is never replaced unless you say so: "create a
  file notes.txt and overwrite it") · "make a folder called projects" · "read notes.txt"
- "list the files in ~/Documents" · "what's in my clipboard?" · "summarise report.docx" ·
  "convert report.md to pdf"
- "find the file called notes.txt" or "where is report.pdf" reads that file if it is where ELI looks
  for a name (the folder ELI runs in, or the path you give), and says where it looked if not: ELI
  does not search the whole disk, and never sends a file's name to a web search.
- **Notes.** "write a note saying buy milk" (or just "note: buy milk") adds a line to today's
  page in ELI's notes (the `notes` folder in its data folder). "new note buy milk" saves a
  separate note there. "list my notes" and "search notes for budget" cover both, and the pages
  older versions kept in the `notebook` folder; a search shows the line that matched.

### ✍️ Writing, documents & code
- "write a report on renewable energy" · "generate a document about X"
- "write a bash script to monitor the GPU" · "implement a function that … and test it" (or
  "use the coding agent to …") → the verified coding agent (below)
- "fix the bugs in foo.py" · "examine eli/memory/memory.py for errors" → ELI scans, **offers**
  fixes, and applies them only if you say "yes, fix it". · "show the diff"
- The **Report Builder** tab turns "generate a document on X" into a real report: it gathers
  evidence, plans an outline, drafts each section, then **reviews and revises** it — with
  document-type quality profiles. It's generation-first, not a one-shot dump.

### 📊 Screen, images, PDFs, spreadsheets
- "what's on my screen?" · "find the submit button on screen" · "find the word compose" ·
  "click compose" (finds the text and clicks it) · "take a screenshot"
- "look at cat.jpg" (describes it) · "ocr image.jpg" (reads the text in it) · "copy the text from
  screenshot.png" (reads it and puts it on the clipboard, and says what was copied)
- "summarise report.pdf" · "analyse data.csv" · "watch my screen" / "stop watching"

### 🌐 Information
- "what time is it?" · "what's the date?" · "weather in Paris"
- "what's the weather in Dublin tomorrow?" → that day's forecast. With no place ELI asks "Where?"
  once and remembers it for the session.
- "what's the news?" / "catch me up on the news" → a **synthesised** briefing, not a raw dump
- "search the web for X" · "gpu status" · "system stats"
- Weather, news and web search go online, so they need the **🌐 Net** switch on; with it off,
  ELI says it can't fetch them rather than guessing.

### ✅ Saying yes, picking, answering
Whatever ELI offers or asks, your next message is read against it. This is the same for every
topic, not only reminders.
- **"yes" does it.** "Want me to walk you through how that works?" → "yes please" and ELI does
  exactly that. So do "go ahead", "sounds good", "do it".
- **Pick from a list.** When ELI lists steps and asks whether to go ahead, "do 2", "1 and 3",
  "the second one" or "the abstract one" runs just those; "yes" runs them all. Steps ELI can
  act on are carried out; steps it does by writing are written.
- **Answer in a word.** After "Which one, A or B?" a bare "B" is the answer. After "Is it formal
  or casual?" so is "formal".
- **"no thanks" drops it.**
- A few things ELI will not do on a "yes" to its own offer (clearing a persona lock, deleting
  memories, running a shell command). It tells you the words to say instead.
- An offer lapses after 30 minutes, or as soon as ELI says something else.

### ⏰ Reminders, timers, calendar, scheduling
- "set an alarm for 7am" · "set a timer for 10 minutes" · "remind me at 4pm to go over my slides" ·
  "remind me in 20 minutes to stretch"
- **Calendar.** ELI keeps its own calendar on your machine: no account, nothing leaves the
  computer. "add dentist appointment on friday at 2:30pm to my calendar" · "what's on today?" ·
  "what have I got on this week?". A timed event gets a reminder 30 minutes before and one at the
  start: a desktop notification with a sound, and a line in the chat. Reminders survive a restart;
  one that came due while ELI was closed is shown as missed when ELI next starts (up to 18 hours
  later).
- **Changing it.** "i meant 8pm" or "move the dentist to next monday" moves the event and its
  reminders. "cancel the dentist appointment" removes it; "clear my reminders" removes them all.
  When more than one entry matches, ELI lists them and asks which.
- **Mention it and ELI offers.** Say "I have a presentation at 7.30pm" in passing and ELI asks
  whether to put it in the calendar; "yes" adds it.
- **When ELI has to ask, answer in a word.** "add dentist appointment to my calendar" gets
  "When is it?"; "friday at 3pm" finishes the job. "cancel the dentist" with two entries gets a
  numbered choice; "the second one" or "the check-up" picks.
- ELI knows what is coming up: for anything in the next day and a half, "how long until the
  presentation?" is answered from the calendar and the clock, not from the web.
- The calendar is also written to `calendar.ics` in ELI's data folder, which any calendar app can
  import. Repeating events are not supported.
- "start a pomodoro" (25 minutes; ELI tells you when it ends, as it does a reminder) · "start a 50
  minute pomodoro" · "start a pomodoro break" (5 minutes) · "stop the pomodoro" · "pomodoro status"
- "research the best solar inverters overnight" · "build me a script at 2am" → **background jobs**
- "show background jobs" · "check job 5"

### 🔧 Asking ELI about itself (honest introspection)
- "what are you running on?" (model, context, GPU) · "how does your memory work?"
- "what do you know about me?" · "what updates have you made recently?" · "status" (the live
  runtime report: model, context, GPU layers, batch)

### 👁️ Eye control (gaze)
- **Calibrate once.** "calibrate gaze" tells you how: a two-minute script in a source checkout
  (`experimental/eli_ar_avatar_kit/scripts/eli_gaze_calibrate_plus.py`) that shows dot targets
  to follow; the command ELI gives you passes `--out` with the file ELI reads (its own default
  is a file ELI does not read). Then "enable gaze" (or **🎯 Gaze** under the chat box, or
  **Settings → Gaze → Start**).
- With it on, ELI clicks **where you're looking** when you say "click that" / "left click" /
  "right click" / "double click", and "open that" (or just "open") double-clicks there — hands-free
  pointing. "hit enter" is the Enter key, with gaze on or off.
- **Fully hands-free *and* voice-free — dwell-click.** Say **"enable gaze clicking"** and ELI
  clicks wherever you **rest your gaze for about a second** — no mouse, no voice needed. This is
  built for people who can't use their hands *or* speak reliably. The hold time, wander radius
  and confidence floor are the `gaze_dwell_seconds` (default 1.0), `gaze_dwell_radius` (60 px)
  and `gaze_dwell_min_confidence` settings in `settings.json` in ELI's `config` folder; there is
  no on-screen control for them yet. Dwell-click itself has one: the **Dwell-click** box on
  **Settings → Gaze**. "disable gaze clicking" (or "turn off dwell click") switches it off and
  keeps the tracker running; "disable gaze" stops the tracker and switches dwell-click off too.
- "gaze status" · "disable gaze clicking" · "disable gaze"

### 🎨 Making images
- "make an image of a red bike by the sea" · "draw an image of …" · "paint a picture of …" ·
  "draw me a lighthouse" · "make a logo for …" — typed or spoken in the desktop app, the web app,
  the API or MCP, ELI makes the image with the saved image settings and says where it saved it
  (the desktop app opens it when **Auto-preview the first generated image** is ticked). With
  nothing to show ("draw a picture") ELI asks what it should be of.
- Two engines: a fast **procedural** one (always available) and **diffusion** (SSD-1B) for
  photoreal results — ELI briefly frees the model's VRAM to run it. Diffusion needs its weights
  downloaded once (`python -m eli.tools.image_engine.fetch_model segmind/SSD-1B <folder>`; ELI
  tells you the exact command if they're missing). **Settings → Identity** holds the image
  defaults (style, palette, size, backend, model, quality); results save locally, under
  `image_engine/outputs` in ELI's data folder.

### 🧩 Coding & building things
- "implement a function that … and test it" (or "use the coding agent to …") → ELI plans it,
  writes it, then **verifies and repairs** it.
- "generate a project that does X" (a full multi-file scaffold) · "write a bash script to …" ·
  "implement a function that …" (written, not tested; add "and test it" to have it verified)
- "examine eli/memory/memory.py for errors" → a tiered scan; it **offers** fixes and applies them
  only if you say "yes". · "show the diff" · "generate tests for your code" (it writes *and*
  sandbox-verifies them). The **Coding** tab and the built-in code editor (**Labs ▸ Sim / IDE**)
  are home for this.

### 🔧 ELI improving itself
- "improve yourself" → a self-improvement patch cycle — proposed, and **gated by your approval**.
- "generate patch" · "improve yourself and propose verified fixes" → the coding agent drafts verified
  fixes for recent failures as a **background job**
  (it can take many model calls); "check job N" for the result. Say "in the foreground" to wait for it.
- "show your self-improvement log" · "patch yourself" · "upgrade yourself" (git pull → deps →
  rebuild indexes) · "run a self test". The **Self-Improve** sub-tab (under **Proactive**) shows
  what it's proposing.

### 🔌 Plugins & your own agents
- "list plugins" · "enable the X plugin" · "install the X plugin" · "plugin status"
- You can **build your own agent** in **Settings → Agents → Launch Agent Creator Wizard**: a
  short form (what it's for, when it runs, how you'd know it worked) that ELI validates and
  registers live — see §21.

### 🌙 Overnight & scheduled work
- "research the best solar inverters overnight" · "build me a script at 2am" · "every night,
  regenerate the test report" → durable **background jobs** that survive restarts.
- "show background jobs" · "check job 5". The **Tasks** tab lists them.

### 🎭 Shaping ELI's voice (persona)
ELI's personality is **emergent** — it forms from your profile, your history, and the way you talk
to it, not from a hand-written script. Most of the time you leave it alone and it just *becomes*
itself with you. When you want to steer it, you can, without erasing that:
- **Set how it talks to you** *(new, 2.1.23)* — say *"speak to me more bluntly"*, *"be
  funnier"*, *"respond as Rick"* or *"respond as a terse senior engineer"* and it **sticks**. You
  can also set it in **Settings → Identity → Tone / how ELI speaks**. This explicit preference
  takes priority over the tone ELI infers; to drop it, empty that field and save, or say *"speak
  to me normally"* or *"set your style to none"* ("reset your tone" only drops a tone set with "be
  comedic" and the like, below, and ELI says when one of those is still on). Leaving it blank keeps
  ELI's natural emergent voice in charge.
- "refresh your persona" reloads it from your latest profile (after ELI's learned something new
  about you).
- **The persona lock is about the model, not the manner**, and it is for Ollama users: "lock
  persona" records the Ollama model ELI is set to (and that model's exact build), so a swapped
  model is caught instead of silently changing ELI; "persona lock status" checks it and "clear
  persona lock" removes it. It does not change how ELI talks.
- ELI also keeps a small set of **core values** (memory policy, verbosity, safety) that are part
  of its persona and evolve alongside it.

The rule of thumb: **the emergent voice is the default and the truth of who ELI is with you; a
style you set is a hat it wears on request.** ELI won't drift into a scripted character on its
own, and a style never overwrites the underlying personality — it sits on top until you clear it.

### 🎚️ Tone & emotion — reading the room
ELI now **reads the emotional situation from two independent signals** — the *sound* of your voice
(energy, mood) and the *content* of what you say — and shades **how** it delivers: its wording, its
voice (pace, warmth, pauses), and its avatar expression all move together. If you're clearly
frustrated it gets calmer and more direct; if you're playing, it plays back; if you're upset, it
softens. **This never changes who ELI is** — its core personality stays exactly the same; it just
picks the tone that's most useful for the moment.

You can also set the register yourself: *"be comedic"*, *"talk street"*, *"sound more
professional"*, *"use a deadpan tone"* — and *"go back to normal"* (or *"be yourself"*) to hand it
back to ELI's own read of the room. There's a growing palette of tones (comedic, professional,
curious, deadpan, tender, street-smart, gremlin, and more), and you can add your own in
`voices/tones.json` inside ELI's `config` folder (create the file; yours are merged over the
built-in ones). Turn the whole thing off with `ELI_TONE_ADAPT=0`.

---

## 8. ELI remembers you (memory)

🟢 ELI builds a private, evolving understanding of **who you are** and reads it every time you
talk, so you never repeat yourself.

```mermaid
flowchart TD
    A([You're talking to ELI]) --> B{What kind of thing<br/>did you say?}
    B -->|'Remember that ...'| C[Saved as a durable fact<br/>kept until you remove it]
    B -->|Just chatting<br/>interests, focus, tone| D[Quietly updates ELI's<br/>living profile of you]
    C --> E[(Local memory<br/>on your computer)]
    D --> E
    E --> F([Read every turn so ELI<br/>stays in context])
    G[/Old, abandoned topics<br/>fade over time/] --> E
```

**Tell it something to keep:** "remember that my sister's name is Anna" · "my name is Alex" ·
or say the fact and add "please remember that" ("My locker code is 4482. Please remember it.").
**Ask what it knows:** "what do you remember about my car?" · "what do you know about me?" ·
"where is my personal memory stored and what is in it" (a sourced, detailed answer).
**Make it forget:** "forget that my locker code is 4482" — ELI lists the stored memories that
match and asks first. Say "yes" and they are deleted together with everything derived from them:
facts that rested only on them, session summaries and profile items that held them, the
conversation lines where you said it, and their entries in the search index (taken out of the
index files straight away). A fact that another memory still supports keeps that support.

**It remembers the thread, not just facts:** when a conversation ends, ELI quietly summarises it
and carries a digest of your recent sessions forward — so it recalls what you've been *working
through* over days, not just isolated one-off facts.

Everything is stored **locally** in small private databases. Review and prune it in the **Memory**
sub-tab (under **Proactive**). A brand-new install is a **blank slate** — ELI knows nothing about
you until you talk.

---

## 9. ELI learns your routines (habits)

🟢 If you do the same thing at roughly the same time on **several different days**, ELI notices
and **offers** to automate it. It never activates anything without your "yes".

```mermaid
flowchart TD
    A[You open your email app<br/>around 9am, several days] --> B{Same action, same time,<br/>on 3+ different days?}
    B -->|No| X[ELI stays quiet<br/>no nonsense suggestions]
    B -->|Yes| C[ELI offers:<br/>'Add this as a habit? yes/no']
    C --> D{Your answer}
    D -->|No| E[Dropped, won't ask again]
    D -->|Yes| F{Has today's time<br/>already passed?}
    F -->|Yes| G[Runs it now once,<br/>then daily from tomorrow]
    F -->|No| H[Runs at the time, daily]
    G --> I([Active habit — edit under Proactive ▸ Habits])
    H --> I
```

Manage everything in the **Habits** sub-tab under **Proactive** (add, edit times, turn off), or
say "show habits".
The key safeguards: it only proposes routines you've **genuinely repeated across days**, and it
**always asks first**.

---

## 10. ELI helps before you ask (proactive)

🟢 With **proactive mode** on (it starts with the desktop app), ELI can do helpful things on its
own — a **morning briefing**, a gentle suggestion, or a goal it thinks would help. It's
conservative and easy to control:

- "start proactive mode" / "stop proactive mode" · "proactive status"
- "morning report" / "give me the morning report" (what happened over the last day, plus news
  matched to your interests when the Net switch is on). Your calendar is "what's on today?" (§7).
- "do you have any proposals for me?"

Schedule real unattended work too:
> "research X overnight" · "generate tests for your code tonight"

These appear in the **Tasks** tab and survive restarts.

### The autonomy tick — what "on its own" actually means
While proactive mode runs, ELI runs a quiet **autonomy tick** inside it — roughly every half
hour, and never while it's answering you (turn it off with `ELI_AUTONOMY_TICK=0`). One tick does
three things, all **read-only or proposal-only**:

1. **Code monitor** — it notes which of its own source files have changed since the last check.
2. **Self-model refresh** — it updates its understanding of itself (what it's running, what it can
   do) so its introspection stays honest.
3. **Goal autogenesis** — it may propose a goal, or a scheduled task, it reckons would help you.

The guardrail that matters: every autogenerated goal is **proposal-only**. It shows up as a
suggestion you accept or dismiss — nothing destructive ever runs unattended, and anything risky
still goes through the **approval gate** (Appendix C). Autonomy makes ELI *thoughtful* on its own,
not *loose*.

---

## 11. Voice, wake word, and dictation

🟢 ELI is fully usable hands-free.

```mermaid
flowchart LR
    A([Say the wake word<br/>'computer']) --> B[ELI starts listening]
    B --> C[You speak your request]
    C --> D[ELI transcribes it<br/>on your computer]
    D --> E[ELI does the task]
    E --> F([Optionally speaks the answer back])
```

- **Wake word:** say **"computer"** then your request. Change it: "change the wake word to athena".
  ELI trains its listener on the new word automatically — works even over background music.
- **Personalise to your voice:** "enroll my wake word" (records you saying it and adapts).
- **Dictation:** "start dictation" / "stop dictating" — speak and ELI types into the active field.
- **Transcribe a recording:** "transcribe audio.wav" or "make a transcript of meeting.mp3" (a
  sentence that merely mentions a transcript is not taken as a request for one)
- **ELI speaking back:** "say good morning"
- **A human-like voice:** at the **startup model picker** (before ELI loads its model) pick
  **Voice engine → "Natural neural (XTTS-v2)"** for an expressive, human-sounding voice — or say
  *"use the natural voice"* any time. It needs the neural voice extra, which a source install
  adds once with `pip install -e ".[natural]"` in the ELI folder (it downloads ~1.8 GB on first
  use), and a reasonable GPU. The packaged builds don't include it, and ELI falls back to Piper if
  it can't load. On a lighter machine leave it on **Piper**, which is fast and now noticeably
  more natural (it pauses on full stops and lifts on questions).
- **Change ELI's voice:** the voice dropdown under the chat box, **Settings ▸ Runtime ▸ "VOICE / TTS"**, or
  just ask — *"use the alan voice"*, *"switch your voice to amy"*, *"use a natural male voice"*.
- **Get more voices and accents:** ask ELI directly — *"what voices do you have"*, *"download a
  British voice"*, *"get me a Scottish accent"* — or use **Settings ▸ Runtime ▸ "VOICE / TTS" > "Get more
  voices / accents..."**. Either way, ELI can download any voice in the upstream Piper library:
  well over a hundred voices in dozens of languages, including several dozen English ones (US,
  British, Scottish, Northern and Southern English). The list is read from upstream, so the exact
  count changes. Each download is verified, installed, and selectable immediately. A few voices
  are marked *personal use only*: their licences don't allow ELI to bundle them, but you can still
  download them yourself.
- **Character voices:** choose `char:calm`, `char:robotic`, `char:energetic`, `char:synthetic`, or `char:refined`
  (shown as "Style: …") from the same dropdown — each is a real voice plus a live effect chain.
  You can make your own ("design a voice called Nova, deep and slow"), and downloading a
  character's "ideal base" voice (flagged in the voice library) sharpens it.
- **Make your own voice:** **Settings ▸ Runtime ▸ "VOICE / TTS"** — either **drop in a clip** (a short, clean
  ~6–20s .wav/.mp3/.mp4 of the voice you want) or click **"Record a voice now"** to capture 12
  seconds from your mic on the spot. You can also say *"create a voice called Nova: ~/clip.mp4"*
  (name, a colon, then the file). It sounds like your sample once the neural voice extra is
  installed (`pip install -e ".[natural]"` in a source install); until then it's saved and ELI
  uses a normal voice.
- **ELI's face reacts:** the little animated face shows how ELI feels, **moves its mouth while it
  speaks**, and shows a focused look while it's thinking.
- **Teach ELI your voice & tone:** "train my voice" — it learns your pitch/energy and even emotion
  cues, then adapts how it speaks to you.
- **If voice misbehaves:** "run voice diagnostics".

---

## 12. Seeing your screen and images (vision)

🟢 ELI can actually **look**:

- **Your screen:** "what's on my screen?" · "what does the error on my screen say?" · "find the
  submit button on screen"
- **Image files:** "look at cat.jpg" · "ocr image.jpg" (reads the text in it)
- **Documents:** "summarise report.pdf" · "analyse data.csv" · "analyse the pdfs in
  ~/Documents/papers" (a whole folder)
- **Continuous watching:** "watch my screen" (and "stop watching")

Understanding pictures needs a local vision model, which ELI doesn't download on its own.
`python -m eli.core.model_download --aux-all` fetches the suggested one with its projector (about
5.7 GB), or put any vision GGUF and its projector in the models folder and ELI finds them.
With a webcam set up, ELI even supports **eye-tracking control**: "calibrate gaze", "enable gaze
control", then click where your eyes rest (§7).

---

## 13. The ELI server & using it from your phone

🟡 *Slightly technical, but only at setup.*

ELI includes a built-in **server** and **web app**. Start the server on your computer and chat with ELI from your
**phone or tablet's browser** over your home Wi-Fi — while all the actual thinking stays on your
computer.

```mermaid
flowchart TD
    A([Start the ELI Server<br/>on your computer]) --> B{Who should reach it?}
    B -->|Just this computer<br/>default| C[Private to localhost]
    B -->|My phone/tablet<br/>on home Wi-Fi| D[Start in LAN mode]
    D --> E[It prints a link<br/>with a security token in it]
    E --> F[Open that link or scan the QR<br/>in your phone's browser]
    F --> G[The token signs you in<br/>and the page remembers it]
    G --> H([Chat with ELI from your phone<br/>thinking stays on the PC])
    C --> H
```

- Start it from the desktop app — **Settings → Web Server** (a **▶ Start (this computer)** button
  and a **📱 Start (phone / Wi-Fi)** button that shows the exact link to open and a QR code). Or,
  from a terminal: `ELI --server --lan` with an installed build, `scripts/eli_serve.sh --lan`
  (Mac/Linux) or `scripts/eli_serve.ps1 -Lan` (Windows) from a source install. Without `--lan` /
  `-Lan` — and that includes the **ELI Server** shortcut on its own — the server answers this
  computer only. Full details: `docs/SERVER_AND_WEB_APP.md`.
- The web app is **installable** — your phone's "Add to Home Screen" makes it open like an app, and the
  shell works offline. Light/dark themes; you can recolour the chat.

### Starting the server, and what it prints
Start the server and it does two friendly things so you never have to hunt for the address: it
**prints a clickable link** (Ctrl/Cmd-click it right in the terminal), and it **auto-opens your
local browser** to the dashboard. (Set `ELI_API_NO_BROWSER=1` if you'd rather it didn't.)

- **This computer only (default):** the dashboard opens at `http://127.0.0.1:8081/`. No token —
  you're on the machine, so you're trusted automatically (as long as the browser calls the server
  by an IP address, `localhost` or this machine's own name; see Appendix C.4).
- **Phone / Wi-Fi (LAN mode):** it prints your computer's LAN address (e.g.
  `http://192.168.1.20:8081/`) with its **access token** baked into the link, plus a **QR code**
  in the web app's Connect tab and on the desktop's Web Server page. Scan it or open the link and
  you're in.

### The token, and the rotate button
The phone's token is **stable** — it's saved (permissions `0600`, as `api_token` in ELI's config
folder) and survives server restarts, so a paired phone stays paired; no re-scanning every
reboot. Lost the phone, or just want a clean slate? Hit **🔄 Rotate token** on the desktop's
Settings → Web Server page: it mints a fresh token and instantly cuts off anything still using
the old one.

### How the link keeps your token safe
The token rides in the link's **fragment** — the part after the `#` (`…:8081/#token=…`). Browsers
**never send the fragment to the server**, so your token can't land in the server's access log (or
any proxy log in between). When the page loads it reads the token from the fragment, stores it
locally, then **wipes it from the address bar** so it isn't left in your history either. Older
links that used `?token=` still work — the page accepts both — but everything ELI prints or
displays now uses the safe fragment form, on the desktop panel and both launcher scripts alike.

### Voice from the phone needs HTTPS
Browsers block the microphone on a plain `http://` LAN address, so the phone **mic** needs a
secure page. Start with `--https` (the desktop's 📱 Start (phone / Wi-Fi) button does this for
you) and ELI runs a *second* server alongside on port **8443** with a self-signed certificate —
accept the one-time "not private" warning and the mic works. Plain HTTP stays the primary path
(it's what QR scanners open reliably); HTTPS runs *in addition*, purely for voice.

### Switching the model from the dashboard
**Settings → Model** lists every model installed on your computer, with sizes. Pick one and ELI
**hot-swaps** it live — no restart. Only real, installed files show up, so you can't point it at
something that won't load, and only an **admin** can switch it.

### Two servers, one machine
Worth knowing: "the server" is really **two** local services. The **web/API server** (port 8081)
serves the dashboard, the phone app, and a small API. The **device server** is a separate MQTT
service that talks to your smart-home gear (see the Home tab, below). Both run locally; both are
yours. Everything about who's allowed in — tokens, roles, the loopback trust — is laid out in
**Appendix C (Security)**.

### Under the hood (for scripts & power users)
The web/API server is a **FastAPI** app served by **uvicorn** (`api/server.py`). You rarely touch
it directly — the desktop app and the launcher scripts wire everything up — but if you script it,
a handful of environment variables control it:
- `ELI_API_HOST` — `127.0.0.1` (default, this-computer-only) or `0.0.0.0` (LAN mode).
- `ELI_API_PORT` — the HTTP port (default `8081`, or the port saved on the Web Server page); the
  HTTPS voice server uses `8443` (`ELI_API_HTTPS_PORT`). ELI v3 uses the same default: `/api`
  says which ELI answered (`"product": "eli_v2"`), and when another program (ELI v3 among them)
  holds the port, the desktop's Start buttons serve ELI v2 on the next free one instead of
  reporting "already running".
- `ELI_API_TOKEN` — set your own token; if unset, ELI uses the saved stable one
  (`config/api_token`, permissions `0600`) so a paired phone survives restarts.
- `ELI_API_ALLOW_TOKENLESS` — honoured only on loopback; LAN mode always requires the token.
- `ELI_API_ALLOWED_HOSTS` — extra host names (a reverse proxy's, say) that count as this machine
  for the tokenless same-machine welcome; any other name has to bring the token.
- `ELI_LOOPBACK_ADMIN=0` — make same-machine connections present a token too (a shared computer).
- `ELI_API_NO_BROWSER=1` — start without auto-opening the local browser.

The launchers wrap all of this: `scripts/eli_serve.sh` (Mac/Linux) and `scripts/eli_serve.ps1`
(Windows) serve this computer only by default; add `--lan` / `-Lan` (and `--https` / `-Https` for
the phone mic) and the server prints the phone link (with the safe `#token=` fragment) and the
**exact** firewall command for your OS — the quickest way in from a terminal. The API itself is a
small REST surface (chat, status/telemetry, model list/switch, voice, memory, research, audit);
full endpoint detail lives in `docs/SERVER_AND_WEB_APP.md`.

### If a phone can't connect
Nine times out of ten it's the firewall. When it starts in LAN mode ELI prints the **exact**
command to open the port for your OS — run that, and make sure the phone is on the **same
Wi-Fi**. It's all scoped to your local network; nothing is exposed to the internet.

### What's in the web app
It has a sidebar with several sections:
- **Overview** — a live dashboard (clock, GPU/CPU/RAM gauges, status, recent activity).
- **Chat** — streamed replies with markdown/code, saved sessions, stop/regenerate, and voice in/out.
- **Commands** — a searchable list of everything ELI can do.
- **Home** — ELI's own **home-AI** (see below).
- **System** — live, measured GPU/CPU/RAM/model telemetry.
- **Research** — shared document corpora you can build and query **together**, with citations.
- **Audit** — a tamper-evident log of every action.
- **Admin** — (admin only) per-user activity, the risk-gate policy, and user management.
- **Settings** — the safe-to-change settings, including the model switch.
- **Connect** — the link and QR code for pairing a phone.

### Roles (optional)
By default the person on the computer is the operator (full admin). If others share it, you can create
accounts with roles — **viewer** (read-only dashboards), **member** (chat and use the app), **admin** (also
the Admin console) — in the Admin tab. Each gets a token, shown once, to sign in with; the audit trail
then attributes actions to the right person. A member or viewer can't have ELI do the owner's things —
run shell commands or code, read or write files, see the screen or clipboard, drive the keyboard and
mouse, or change ELI's own settings, plugins and MCP servers — whichever way they ask (chat, streaming,
commands or research).

### The Home tab — ELI as your home assistant
ELI controls smart devices **directly over MQTT** (ESPHome / Tasmota / Zigbee2MQTT) — no Home Assistant,
no cloud:
- **Find devices** on your network with one click (mDNS), or add one by its topics.
- **Control** lights/switches, group them into **rooms**, and run room-wide on/off — from the Home tab.
  Asking in chat works too: "turn on the desk lamp", "turn the lights off in the kitchen" (the
  kitchen's lights, not its other devices), "dim the hall light to 30%", "smart home movie mode".
  ELI finds the device, room or scene by the name you gave it, and asks which one when a name fits
  more than one. A name from your Home tab works on its own too: "turn off the aquarium" for a
  device called Aquarium, and "movie mode", "activate movie mode" or "start movie mode" for a scene
  called Movie mode ("play …" stays music).
- **Scenes** — save a set of device states as "Movie mode" and activate it from the Home tab, or
  by its name in chat.
- **Automations** — *when* something happens (a time, **sunrise/sunset**, or a device turning on/off),
  *do* something (control a device or run a scene), optionally *only if* a condition holds.
- ELI **learns** how you use your home and **suggests** automations you can accept with one tap.

---

## 14. Models: picking, switching, and training your own

🟡 The **model** is the "brain" ELI thinks with — a file on your computer. Bigger = smarter but
needs more graphics memory (VRAM). ELI picks a suitable one at install; change it anytime.

### Which model should I get?

```mermaid
flowchart TD
    A([How much graphics memory<br/>VRAM do you have?]) --> B{Amount?}
    B -->|None / CPU only| C[qwen2.5-3b<br/>small and fast]
    B -->|~8 GB| D[qwen2.5-7b default<br/>or qwen3-8b]
    B -->|~12 GB| E[falcon3-10b<br/>or phi-4]
    B -->|24 GB+| F[qwen3.6-35b-a3b<br/>or falcon-h1-34b]
    C --> G([ELI auto-sizes it to your<br/>hardware — you tune nothing])
    D --> G
    E --> G
    F --> G
```

### Downloading
- **Pick from a menu (choose any number of models):** `python -m eli.core.model_download --choose`
  — this is what `install.sh` offers; you tick the ones you want (or `all` / `auto` / `none`).
- Let ELI choose one best-fit for your hardware: `python -m eli.core.model_download --auto`
- See the menu without downloading: `python -m eli.core.model_download --list`
- Grab a specific one: `python -m eli.core.model_download qwen2.5-7b`

You're not limited to one — download several and switch between them anytime (§"Switching models").

| Command name | Model | Roughly needs |
|---|---|---|
| `qwen2.5-3b` | small & fast | 4 GB graphics / or CPU |
| `qwen2.5-7b` *(default)* | great all-rounder | 8 GB graphics |
| `qwen3-8b` | newer, big context, good reasoning | 8 GB graphics |
| `falcon3-10b` | a step up | 12 GB graphics |
| `phi-4` | strong reasoning for its size | 12 GB graphics |
| `qwen3.6-35b-a3b` | very capable (mixture-of-experts) | 24 GB / or slow on CPU |
| `falcon-h1-34b` | largest option | 24 GB / or slow on CPU |

You can also just **drop any `.gguf` file** into the `models` folder (in ELI's per-user folder,
or `models/` in a source checkout; `ELI_MODELS_DIR` points it elsewhere) and ELI finds it.

### Switching models
In **Settings → Model**, or from the **Model** menu (**Load Model…**, **Startup Model Picker…**),
pick the file. ELI sizes it to your hardware automatically — you don't tune anything (**Auto
Detect** on the toolbar re-runs that sizing).

### Using Ollama instead (Windows, macOS, Linux)
🟡 If you already run **Ollama**, ELI can use your Ollama models instead of a GGUF file —
handy when you've curated models there, or want ELI to share one Ollama install.

1. Install and start Ollama (`https://ollama.com/download`). On Windows and macOS it starts
   itself; on Linux use `sudo systemctl start ollama` (the service Ollama's installer sets up)
   or `ollama serve`.
2. Pull at least one model, e.g. `ollama pull llama3.2`.
3. In ELI: **Settings → Model → Backend = Ollama**, then **Refresh Ollama Models** and pick one.
   It's also in the startup model picker and the toolbar dropdown.

ELI uses Ollama only when you choose it this way. With a GGUF model chosen it never starts the
Ollama server and never falls back to it, even if Ollama happens to be running.

**Host and port.** Leave *Host* blank/default for a normal local install. Set it if Ollama runs
elsewhere — a different port (`localhost:9999`), another machine (`192.168.1.20`), or a container.
You can type it any way that makes sense (`localhost:11434`, `127.0.0.1:11434`, a bare IP) — ELI
fills in the missing pieces. **Ollama on another machine is supported**: ELI treats a host you
configured as a deliberate local service, so its offline-by-default guard won't block it and the
Net toggle can stay off.

**If ELI can't see your models:** confirm Ollama is running (`ollama list` in a terminal). If it's
on another machine, start it there with `OLLAMA_HOST=0.0.0.0:11434` so it accepts connections
beyond that machine, and allow port `11434` through its firewall.

### 🔴 Training your own ELI-flavoured model (advanced, optional)
You can fine-tune a model so it speaks in **ELI's voice** out of the box.

➡️ **See `blueprints/finetuning_guide.md`** — a full step-by-step from choosing a base model,
through extracting a voice dataset and training, to producing a ready-to-load `.gguf`. Crucially,
ELI's **personality stays live** (never frozen into the model); training only shapes the *manner*
of speech.

---

### Training ELI on your own conversations

🟡 ELI can fine-tune a model on **the way you actually talk to it** — all on your
computer, nothing uploaded. **Labs ▸ 🎓 Training**, four steps.

**1. Can this machine do it?** ELI checks your graphics card, how much memory is
free, and whether the training software is installed — then tells you plainly. If
your card is too small it says how much it needed and what would fix it, rather than
starting something that runs for days.

Works with NVIDIA and AMD cards. Apple and Intel graphics are detected but cannot run
training; ELI says so instead of pretending.

**2. What are you training?** You need a **Hugging Face model folder**, which is a
different thing from the `.gguf` file ELI chats with. ELI lists every one it can find
on your computer. Pick one, give it a name, done.

**3. Which conversations should it learn from?** This is the important step. ELI
gathers your past exchanges and sorts them for you:

- exchanges that were clearly broken are **removed automatically**;
- exchanges that look odd are **flagged for you to read**;
- the rest are shown as clean.

You approve the clean batch in one click and then read the flagged ones. **Nothing
trains on anything you have not approved.** Typically that means reading a few hundred
rather than every single exchange.

You can also edit an exchange — fix ELI's answer to what it *should* have said — and
train on the corrected version.

**4. Train.** Pick Light (minutes), Standard, or Deep (hours). "Check readiness" runs
every check without training. "Start training" runs it, showing progress and loss, and
you can cancel.

> **After training finishes**, the result is a small "adapter" file, not a new brain.
> To actually chat with it, the adapter has to be merged into the base model and
> converted to `.gguf`. ELI tells you this when the run ends — it will not pretend the
> model has changed when it hasn't. See the fine-tuning guide for that step.

---

## 15. How hard ELI thinks (reasoning modes)

🟢 ELI has five effort levels. Faster modes answer quickly; deeper modes think longer and use more
of ELI's internal helpers for hard problems.

| Mode | Feel | Use it for |
|---|---|---|
| **quick** | snappy (default) | greetings, simple commands, quick facts |
| **normal** | balanced | everyday questions and tasks |
| **advanced** | more thorough | tricky, multi-step asks |
| **research** | digs deep | gathering and synthesising a lot |
| **expert** | maximum effort | the hardest problems |

Pick one in the mode list under the chat box. Ask "what reasoning mode are you in?" or "explain
all your reasoning modes". For most people the default is right: with **🤖 Auto-Mode** on (it is
by default), words like "step by step", "prove" or "explore branches" pick a deeper method for
that message, and ELI also deepens on its own when the evidence for an answer comes back thin.

**🧠 Think** is separate from the mode: a model whose own template has a thinking step (reasoning
models such as Qwen4, MiniCPM5 or the qwen35 family) thinks before it answers only while this button is
on, in every mode. It starts off; on is slower and often better on hard questions, and choosing a mode
never changes it. Models without a thinking step answer the same either way.

---

## 16. Settings you'll actually touch

🟡 Most people never need these. The few that matter:

- **Model** — which brain ELI uses (§14).
- **Voice** — **Settings → Audio** has the microphone, wake word and voice profile; ELI's own
  voice is under **Settings → Runtime ▸ VOICE / TTS**. Speaking every reply aloud is the
  **Auto-Speak** button (🔇/🔊) under the chat box.
- **Hardware / startup** — ELI auto-tunes; advanced users can nudge, in the startup model picker,
  how much graphics memory to keep free, the context window, the RAM budget and the fit profile
  (Settings → Runtime has context size, GPU layers and batch too). Leave alone unless you know why:
  a batch you type there is never made larger (only smaller when the graphics memory cannot hold it),
  and a GPU-layer count you type is the most ELI loads for that model; what ELI put in those boxes
  itself it may change as it plans each load.
- **Network** — there is no settings page for it: ELI is offline by default, and the **🌐 Net**
  button under the chat box is the one switch. (Settings → Application has the filter for adult
  content in web results.)

Two graphics cards? ELI can use both and shares the model across them by itself; the startup
model picker lists each card, so you can untick one or set the split. A single card just works.

---

## 17. Privacy & staying offline

🟢

- **Nothing leaves your computer** unless you turn the **🌐 Net** switch on (web search, news,
  weather) or start a download yourself (a model, a voice). Turning it on or off is recorded, and
  while it's on each place ELI connects to is written to the audit trail.
- **Your data is yours** — conversations, memories, files, profile live in local databases. Delete
  anytime ("forget that …", §8).
- **No accounts, no telemetry, no subscription.**
- A fresh install is a **blank slate** — ELI starts knowing nothing about you.

---

## 18. Troubleshooting

🟡 Most issues map to one of these. When in doubt, **ask ELI** — "run a full runtime audit" or
"status" — it reports honestly.

### "ELI is replying very slowly"

```mermaid
flowchart TD
    A([Replies feel slow]) --> B[Ask: 'what are you running on?']
    B --> C{Running on GPU<br/>or CPU?}
    C -->|CPU| D[Add the GPU pack - see section 3,<br/>or pick a smaller model]
    C -->|GPU but big model| E[Switch to a smaller model<br/>see section 14]
    C -->|GPU, right-sized| F[That's normal speed for<br/>your hardware]
    D --> G([Faster])
    E --> G
```

### Everything else

| Problem | Try this |
|---|---|
| **Replies look like gibberish** | A model whose context is too small. Pick a recommended one (§14); ELI sizes context automatically. |
| **"I couldn't find a model"** | `python -m eli.core.model_download --auto` |
| **Memory/recall seems empty** | Normal on a fresh install. Ensure the embedder downloaded: `python -m eli.core.model_download --aux` |
| **Voice/wake word not responding** | "run voice diagnostics"; check the microphone in Settings → Audio, and that **🎤 Mic** is on. |
| **Won't go online for news/search** | By design (offline-first). Turn on the **🌐 Net** switch under the chat box and ask again. |
| **A habit didn't run** | Open **Proactive ▸ Habits** — confirm it's enabled and the time is right; or "show habits". |
| **Something seems broken** | "run a full runtime audit" or "status". |

---

## 19. Quick phrasebook (cheat sheet)

**Everyday**
- "open spotify and play lo-fi" · "pause" · "skip"
- "what's on my screen?" · "summarise report.pdf"
- "set an alarm for 7am" · "set a timer for 10 minutes"
- "what's the news?" · "weather in Dublin" · "what time is it?"

**Memory & you**
- "remember that …" · "what do you know about me?" · "my name is Alex" · "forget that …"

**Habits & proactive**
- "show habits" · "yes" / "no" (to an offer) · "morning report" · "start proactive mode"

**Writing & code**
- "write a report on X" · "write a script to …" · "fix the bugs in foo.py"

**Voice**
- wake word "computer" + request · "change the wake word to athena" · "start dictation" ·
  "say good morning" · "train my voice"

**Check on ELI**
- "what are you running on?" · "status" · "what updates have you made recently?"

**Models (in a terminal)**
- `python -m eli.core.model_download --list` · `python -m eli.core.model_download --auto`

---

## 20. Add-ons: plugins & the community marketplace

🟡 **Settings ▸ Advanced ▸ Open Marketplace** (or **Manage Plugins**, then the **🛒 Marketplace**
tab of the window that opens). Plugins add abilities to ELI. Some ship with it; others are written by **other people in
the community**.

### The honest bit, first

ELI comes with two sources of plugins, both switched on: the plugins that ship with ELI,
and **ELI Marketplace**, where every listing was reviewed and signed before it appeared —
ELI refuses a listing there that isn't signed. Anyone can also host a community
marketplace, and you can add one in the **Sources** tab (where you can also switch any
source off); **nobody reviews what goes into those**. Either way ELI will never tell you a
plugin is safe — it isn't in a position to know.

What it does instead, before a single file lands on your computer:

- **Checks the file is the file.** The listing publishes a fingerprint; ELI checks the
  download against it. If it doesn't match, it refuses — that means the file was
  changed somewhere between the publisher and you.
- **Checks who wrote it**, if they signed it and you have chosen to trust their key.
  On a community source, unsigned isn't blocked — it's clearly labelled *unverified*; on
  ELI Marketplace an unsigned listing is refused.
- **Reads the code.** If it uses an ability it never declared, ELI refuses.
- **Scans it for malware** — nine checks always run, looking for things like remote
  access backdoors, password stealing, hidden start-up entries, disguised code, and
  crypto miners; if you have ClamAV or YARA installed, those run too, for eleven in total.
- **Shows you everything it found**, then asks.

If a scanner couldn't run, ELI says the check was **partial**. It won't call something
clean that it didn't fully check.

### Permissions — like your phone

A newly installed plugin arrives **switched off with no permissions at all**. The plugins that
ship with ELI are listed under **Installed** switched off as well: none of a plugin's code runs
until you enable it.

When you enable it and it first wants to do something — reach the internet, read your
files, use your microphone — ELI asks. The message names the plugin, says what it can
do to you, and how risky that is. Four answers:

| Answer | What happens |
|---|---|
| **Allow once** | Allowed now. You'll be asked again next time. |
| **Always allow** | Allowed from now on, no more asking. |
| **Not now** | Refused this time. You'll be asked again. |
| **Never allow** | Refused permanently. It can never ask again. |

Every answer is recorded, and you can take any of them back in **Marketplace ▸
Permissions**.

If a plugin asks while nobody's there — an overnight scheduled job, or the phone
server — the answer is automatically **no**. A plugin can't get permission by waiting
until you're asleep.

### Paid plugins

Some publishers charge. You buy from **them**, not from ELI, and paste the licence key
in. ELI has no payment system, takes no cut, and **cannot confirm a purchase happened
or that a refund is possible**. Treat it exactly like buying software from a stranger's
website — because that's what it is.

### MCP servers — one thing to know

MCP servers are add-ons that run as **their own separate program** alongside ELI. That
means ELI's "stay offline" switch **cannot stop them** reaching the internet, and ELI
can't see what they send. This isn't a flaw in ELI — it's how MCP works. Only add MCP
servers you'd trust with that.

ELI does make sure they actually work: it checks the required software is installed,
then genuinely starts the server and talks to it before saving anything. If it can't
answer, it isn't added.

---

## 21. Making ELI your own: custom agents

🔴 An **agent** is a small specialist that runs alongside ELI's main reply — one that
watches for a certain kind of request and contributes something extra.

You can write your own in **Settings → Agents → Launch Agent Creator Wizard**, and list, edit,
enable or disable every agent under **Settings → Advanced → Manage Agents**. A custom agent needs
four things, and ELI won't accept it without them:

| | |
|---|---|
| **Objective** | One sentence: what is this agent responsible for? |
| **Instruction** | What it should actually do — the prompt it runs on. |
| **Triggers** | When it should wake up (a keyword, a pattern, or a type of request). |
| **How you'd know it worked** | Checks ELI can run on the answer — must mention X, must not say Y, must be at least N characters, must be valid JSON. |

That last one is the part people skip, and it's the reason it's required. Without it,
an agent either seems fine or doesn't, and you can never tell which. With it, ELI
**tests** the agent and an agent that fails its own test contributes nothing rather
than quietly adding noise to your answers.

Agents are created switched off. You can edit one and reload without restarting ELI.

> If you write an agent as actual Python code rather than a specification, ELI treats
> it as untrusted until you approve it — and it scans the code first, recording what it
> found and when you approved it. Editing the file afterwards cancels the approval
> automatically.

---

## 22. Glossary

| Term | Plain meaning |
|---|---|
| **Model / GGUF** | The "brain" file ELI thinks with. `.gguf` is just its file format. |
| **VRAM** | Memory on your graphics card. More VRAM → you can run a bigger, smarter model. |
| **Embedder** | A tiny helper model that powers ELI's memory/recall. Installed automatically. |
| **Context** | How much of the conversation ELI can "hold in mind" at once. ELI sets this for you. |
| **Vision model** | The model that lets ELI understand screens and images. |
| **Wake word** | The phrase that makes ELI start listening (default "computer"). |
| **Proactive mode** | ELI doing helpful things on its own (briefings, suggestions). |
| **Habit** | A routine ELI learned and you approved, run on a schedule. |
| **Fine-tuning** | Optional advanced step to teach a model ELI's voice (§14). |
| **Offline-by-default** | ELI never uses the internet unless you turn its Net switch on or start a download yourself. |

---

## 23. Appendix A — Under the hood: how ELI thinks (the full pipeline)

🔴 *For the curious / technical. You never need this to use ELI — but here is the complete,
verified path from your words to ELI's reply.*

Every request runs through one funnel — `CognitiveEngine.process()` — which takes one of three
paths depending on what you asked. The diagram is the **real** pipeline (verified against the
running code): a deterministic fast-path for plain commands, the 12-stage **gradient
orchestrator** for every conversation (the reasoning mode sets how deep it goes), and the Agent
Bus on its own as the fallback if orchestration fails.

```mermaid
flowchart TD
    U([Your input — text or voice]) --> R[Router<br/>regex priority pipeline<br/>+ LLM-intent fallback]
    R --> P[CognitiveEngine.process<br/>action · args · confidence · mode]
    P --> FP{Plain deterministic command?<br/>open app · media · volume · status · job}
    FP -->|Yes · PHASE45 fast-path| FX[execute_action] --> VERB([Reply returned verbatim<br/>no LLM, instant])
    FP -->|No| MODE{Reasoning mode}

    MODE -->|Quick · Normal · Advanced · Research · Expert| ORCH[Gradient Orchestrator<br/>depth scales with mode]

    subgraph DEEP[Orchestrator pipeline — S01–S12]
      direction TB
      O1[S05 · Planner — mode-aware budgets] --> O6[S06 · Shared retrieval + specialist bus]
      O6 --> O7[S07 · Context assembly + heuristic rerank]
      O7 --> O8[S08 · LLM generation via broker]
      O8 --> O9[S09 · Private reasoning algo for mode]
      O9 --> O12[S12 · Learning / state commit]
    end
    ORCH --> O1
    O12 --> GOV

    ORCH -.->|fallback if orchestrator fails| BUS[Agent Bus dispatch]
    BUS --> AG[15 specialist agents over a DAG]
    AG --> GOV

    GEN[LLM generation<br/>broker.infer / stream] --> GOV[Output governor<br/>+ No-Fake-Actions guard]
    GOV --> OUT([Reply to you])
    VERB --> OUT
```

**The retrieval stages (5–7) are where memory plugs in** — that's Appendix B. The two guarantees
baked into the end of every path: the **Output governor** cleans the reply, and the
**No-Fake-Actions guard** ensures ELI never claims it did something it didn't.

### A.1 — The router (before any path is chosen)
Your words first hit the **router**. It runs a **regex-first priority pipeline**: an ordered set
of fast, exact checks (web realtime lookups, media controls, file/PDF, memory, OS control, …),
each carefully shaped so it only fires on a real command — e.g. media controls need a whole word
in command shape, so "metabolise" never triggers a media "tab". If nothing matches, an **LLM
intent classifier** is the fallback. The router emits `{action, args, confidence}` and hands off
to `CognitiveEngine.process()`. The router remembers the last file or folder you named, so "the
pdfs in that folder" finds it; the engine remembers the last real action, so "do it again" runs it
again; and a short reply to an offer ("the second one", "do 2") is read against that offer (§7).

### A.2 — The paths, and when each is taken (v2.3.37+)
- **Fast-path (PHASE45) — no AI involved.** Plain, deterministic actions (open an app, pause
  music, set volume, report status, check a job) are executed directly and the result is returned
  **verbatim**. There's no model call, so these are instant and can't be "hallucinated".
- **CHAT path — gradient orchestrator for every mode.** Quick, Normal, Advanced, Research, and
  Expert **all** run `AgentOrchestrator` at a depth chosen for that mode: Quick uses a **fast
  planner** and a **lean specialist fan-out**; Expert uses full retrieval budgets and the broadest
  agent profile. Quick no longer bypasses the orchestrator for a bare bus dispatch.
- **Fallback — Agent Bus.** If orchestration fails, the engine falls back to a direct
  `AgentBus.dispatch()` — the same 15-agent parallel fan-out documented below.

### A.3 — The specialist bus (composed inside orchestration)
The bus runs **`dispatch_specialists()`** after shared retrieval on CHAT turns (memory agent
skipped when evidence was already prefetched). It selects a mode-aware subset of agents, runs
them concurrently over a dependency DAG, and aggregates into context. Key agents:

| Agent | Contributes |
|---|---|
| **Memory** | recalls facts/turns from SQLite + full-text + vector search |
| **Knowledge-Graph** | entities and how they relate (who/what/where) |
| **System** | runs executor actions (web search, audits, status) |
| **File-Code** | searches the actual codebase for grounded answers about ELI itself |
| **Introspection** | live runtime/self state |
| **Capability** | what ELI can do (the capability manifest) |
| **Habit / Proactive / Reflection / Self-Improve** | routines, signals, insights, fixes |
| **Plugin / Voice / Frontier / Orchestrator** | plugin dispatch, speech state, deeper reasoning hooks, planning |
| **Critic** | runs after the retrievers and checks whether what they found agrees or contradicts (no model call) |

After the bus returns, a **grounding-escalation hook** checks: *is this a factual question that
came back weakly supported?* If so, ELI escalates — a web tier (if you allow online), a local
tier, or an **honest hedge** ("I'm not certain, but…") rather than a confident guess. Offline,
which is the default, ELI answers what does not change (what a river is, who wrote a play) from
what its model knows, and says so plainly when a question is about something that changes (news,
prices, results) and cannot be checked without the network. Then the
result is finalised: a self-contained action returns directly, a grounded control action gets a
short grounded synthesis, and a conversation goes to generation with the full persona + memory
context.

### A.4 — The 12 stages, one by one (canonical S01–S12)
Each stage is logged (at debug level) as `[PIPELINE] S06 AGENT_BUS …` by
`eli/kernel/pipeline_trace.py`; `ELI_PIPELINE_TRACE=1` adds the engine's own per-request trace.

1. **S01 PERCEIVE_INGEST** — normalise voice/text input.
2. **S02 INPUT_GUARDS** — safety and policy gates.
3. **S03 ROUTER** — intent → action.
4. **S04 GROUNDING_GATE** — pre-generation grounding check.
5. **S05 PLANNER** — mode-aware retrieval budgets (fast / balanced / deep).
6. **S06 AGENT_BUS** — `retrieve_for_turn()` (shared, 8 s turn cache) then
   `dispatch_specialists()` fan-out.
7. **S07 CONTEXT_ASSEMBLY** — merge channels + **heuristic rerank** (lexical × recency ×
   importance; not a neural cross-encoder today).
8. **S08 INFERENCE_BROKER** — model generation (stream or one-shot).
9. **S09 REASONING_SYNTHESIS** — private mode algorithm (CoT / self-consistency / ToT / …).
10. **S10 OUTPUT_GOVERNOR** — post-generation policy and sanitisation.
11. **S11 RESPONSE_DELIVERY** — user-visible reply.
12. **S12 LEARNING_STATE_UPDATE** — `learning_coordinator.finalize_turn()`: store the
    assistant turn, publish meta, and run `_learn_from_result()`.

### A.5 — The two end-of-path guarantees
Every path, no matter which, ends at:
- **Output governor** — normalises and cleans the reply (strips artefacts, enforces formatting).
- **No-Fake-Actions guard** — if ELI's reply *claims* it did something (played a song, fixed a
  file), the system verifies it actually happened; if not, the claim is replaced with the honest
  truth. This is enforced in code, not left to the model's goodwill.

---

## 24. Appendix B — Under the hood: how ELI remembers (the full memory system)

🔴 *For the curious / technical. ELI's memory is a genuine hybrid — relational + full-text +
vector + graph — all local. This is the complete input → storage → recall path (verified against
the code).*

```mermaid
flowchart TD
    subgraph IN[INPUT — everything ELI may write]
      direction LR
      I1[Conversation turns]
      I2["'Remember X' durable facts"]
      I3[Observations + user patterns]
      I4[Habits + habit events]
      I5[Failures · corrections · improvements]
      I6[Knowledge-graph entities + relations]
      I7[User Model brief]
    end
    IN --> MEM[Memory class<br/>memory.py routes every write]

    MEM --> D1[(user.sqlite3<br/>memories · turns · habits<br/>patterns · user_model · KG)]
    MEM --> D2[(agent.sqlite3<br/>dispatch + metrics)]
    MEM --> D3[(system_index.sqlite3<br/>apps · files · dirs)]
    MEM --> D4[(coding_memory.sqlite3<br/>bug fixes)]
    MEM -->|embeds new text| V[[FAISS vector index<br/>nomic embedder<br/>serialized — segfault-safe]]
    MEM -->|indexes text| F[[FTS5 full-text<br/>memories + turns + KG]]
    MEM -->|entities/relations| KG[[Knowledge graph<br/>subject - predicate - object]]

    Q([Recall request<br/>from pipeline stages 5-7]) --> RC[recall_memory<br/>hybrid retriever]
    V --> RC
    F --> RC
    RC --> S1[1 · FAISS vector search]
    RC --> S2[2 · FTS5 keyword search<br/>LIKE scan if it finds nothing]
    S1 --> S3[3 · Noise filter, in both searches<br/>drop ELI's own insights / reflections /<br/>session summaries / rows over 1500 chars]
    S2 --> S3
    S3 --> S4[4 · Rank fusion<br/>found by both channels ranks first]
    S4 --> S5[5 · Ordering<br/>importance · decay weight · recency]
    S5 --> CTX([Grounded context handed to the prompt])
    KG -.->|context_for_prompt| CTX
    I7 -.->|read fresh every turn| CTX

    subgraph MECH[UPKEEP MECHANISMS]
      direction LR
      M1[Weight decay<br/>fades by AGE, half-life stretched by importance]
      M2[Embedder lock<br/>one-at-a-time embedding]
      M3[recall_log<br/>records what was recalled]
    end
    M1 -.-> D1
```

**Why it's trustworthy:** the **noise filter** stops ELI's own past replies and reflections from
resurfacing as if they were *your* facts; the **embedder lock** keeps the vector engine from
crashing under concurrent use; and **weight decay** is the gentle "forgetting" that lets stale
topics fade while active ones stay fresh — a memory fades with its age, and every time one is
recalled its half-life stretches, so what you keep coming back to keeps its place. Nothing is
ever deleted by fading, and **consolidation** folds duplicate entries into one rather than
letting the same thought accumulate. Nothing here leaves your computer.

### B.1 — What ELI writes (the inputs)
Everything that flows into memory passes through one **Memory** module, which decides where each
item belongs:
- **Conversation turns** — what you said and what ELI replied, with timestamps.
- **Durable facts** — anything you explicitly ask it to "remember".
- **Observations & user patterns** — quiet signals about your interests, focus, and tone that
  build the living profile.
- **Habits & habit events** — your repeated actions and the routines learned from them.
- **Failures, corrections, improvements** — ELI's own mistakes and fixes, kept for self-learning
  (these are deliberately **excluded** from normal recall — see the noise filter).
- **Knowledge-graph entities & relations** — named things and how they connect.
- **User Model brief** — a compact, pre-rendered summary of who you are, refreshed over time.

### B.2 — Where it's stored (eight local databases + three indexes)
Everything is plain local files on your machine — no server, no cloud:
- **`user.sqlite3`** — the main store: memories, conversation turns, habits, patterns, the User
  Model, and the knowledge graph.
- **`agent.sqlite3`** — ELI's own memory: its lessons, its mistakes and fixes, and its agents' activity
  and performance metrics.
- **`system_index.sqlite3`** — an index of your apps, executables, files, and folders (so "open
  the file manager" is instant).
- **`coding_memory.sqlite3`** — remembered code bug-fixes.
- **`agenda.sqlite3`** — ELI's own calendar and reminders.
- **`documents.sqlite3`** — the text of every document ELI has read, so it can quote and search them.
- **`capability_state.sqlite3`** and **`orchestrator_audit.sqlite3`** — what each action can do right
  now, and the tamper-evident record of what ran.

A new install starts with every table of every one of them already built and empty; nothing of yours is
written until you use ELI.

On top of the relational data sit three search indexes:
- **FAISS vector index** — every stored text is turned into an "embedding" (a list of numbers
  capturing meaning) by a small local **nomic embedder**, so ELI can find things by *meaning*, not
  just exact words. Embedding is done **one-at-a-time** behind a lock (the embedder isn't
  thread-safe; serialising it prevents crashes).
- **FTS5 full-text index** — fast exact/keyword search over memories, conversation turns, and the
  knowledge graph.
- **Knowledge graph** — a subject → predicate → object web (e.g. *you → own → a Tesla*) that ELI
  can walk to answer relational questions.

### B.3 — How recall works (step by step)
When the cognition pipeline (stages 5–7) needs memory, it calls **`recall_memory`**, a genuine
hybrid retriever:
1. **Vector search (FAISS).** The semantic index finds things that *mean* the same even if worded
   differently. Every hit is checked against the database, so a memory that was deleted or
   forgotten never comes back from the index.
2. **Keyword search (FTS5) alongside it.** Both run every time and their rankings are combined,
   so a memory found by meaning and by the exact word comes first. The keyword search reads what
   was said, never the labels ELI files it under. A plain LIKE scan covers the case where it finds
   nothing.
3. **Noise filter.** Results are scrubbed of ELI's *own* output — assistant insights, reflections,
   session summaries, the "orchestrator" source, and any over-long blobs (>1500 chars). This is
   the safeguard that stops ELI's past musings from masquerading as *your* facts.
4. **Ordering.** What survives is ranked by a blend of its importance, its decay weight and how
   recent it is, with a lift for preferences, identity and projects, so the most significant
   memories surface first.

When you ask what ELI remembers, every memory it shows has its date in front of it. Asking how
its memory is doing ("how's your memory holding up?") gets a short health check instead: how
much is stored and whether every store is readable.

Alongside this, the **knowledge graph** contributes a lightweight relational context, and your
**User Model brief** is read **fresh every single turn** — that's why ELI stays in context about
who you are without you repeating yourself.

### B.4 — Upkeep (the mechanisms that keep memory healthy)
- **Weight decay** — old, low-importance memories are gently faded (multiplied down over time), so
  abandoned topics naturally recede while active ones stay prominent. This is ELI's "forgetting".
- **Embedder serialization** — the single lock around the embedder that keeps the vector engine
  stable under concurrent access.
- **Recall log** — a record of what was retrieved, used for tuning and for honestly explaining
  *where* a piece of knowledge came from ("how do you know that?").

### B.5 — Privacy, restated
Every database and index in this appendix is a local file under your user profile. There is no
sync, no upload, no account. Delete the files (or use the **Memory** sub-tab, or ask ELI to
"forget that …", §8) and that knowledge is gone; a forgotten memory is also taken out of the
vector index files at once, not just hidden. A fresh install starts with the full structure but
**zero** personal rows — a true blank slate.

---

## 25. Appendix C — Under the hood: how ELI stays safe and yours (security)

🔴 *For the curious / technical. ELI is meant to be safe by construction, not by good
intentions — every guard below is enforced in code, not left to a setting you might forget to
flip. All of this is verified against the running codebase.*

### C.1 — Offline by default (the socket failsafe)
ELI doesn't just *prefer* to stay offline — it's physically stopped from reaching the internet
unless you've switched networking on (the **🌐 Net** button, or the dashboard's Internet switch),
or a download you started opens a short window of its own. At startup, `netguard` installs a
**process-wide socket guard**: it patches the low-level `connect()` call so that *any* outbound
connection to a non-loopback address raises an `OfflineError` while ELI is offline. Loopback and
local sockets (the phone web server, the local model) always work. So even if some stray bit of
code *tried* to phone home, the operating-system call itself is blocked — belt and braces. Hosts
that exist only to collect telemetry are refused by name even with networking on. When you do
turn networking on, that flip is written to the audit ledger, and so is each place ELI connects
to while it's on; "internet on" is never silent.

Ask for something online while offline and you don't get a crash or an invented answer — you get
an honest refusal along the lines of *"I can't search the web right now — network access is off.
Turn on the Net toggle … and ask again."*

### C.2 — The shell gate
ELI can run shell commands and open apps, so that path is gated hard. From chat, ELI runs a
command only when you asked for it in your own words ("run the command: ls -la") — never because
the model guessed it, and never on a "yes" to an offer of its own. Before it runs, the **shell gate**
(`eli/execution/shell_gate.py`) reads *every* command in the line, not just the first word: the
parts joined by `;`, `&&`, `||`, `|`, `&` or new lines, what runs inside `$( )`, `<( )` and
backticks, and what wrapper commands start (`sudo`, `env`, including `env -S`, `nice`, `timeout`,
`xargs`, `busybox` and others). The line is refused if any part matches a destructive pattern
(`rm -rf /`, formatting a disk, `dd` onto a device, a fork bomb, `curl … | sh`, shutting the
machine down, editing sudoers, and their Windows and macOS equivalents) or runs a program on the
deny list (shells, script interpreters, `nc`, `dd`, `rm`, `shred`, firewall tools, …), including
`find -delete` and `find -exec rm`. The gate lives in a protected file that ELI's self-improvement
can't edit, and if it can't be loaded the command doesn't run. **Full Control** (below) is the
only thing that lifts it. Two other things can run a command, each only after your "yes": a
habit you approved (§9; `habit_shell_enabled: false` in settings stops habits running commands)
and an install ELI offered to fix a missing app. Those run as they are and are not read by the
shell gate.

### C.3 — The approval gate (nothing risky happens behind your back)
Anything ELI proposes on its own — an autonomous action, a self-improvement patch, a scheduled
job — goes through the **approval engine** before it can execute. Each proposal carries an
*action class*, and the engine decides: auto-approve the harmless ones, or hold the riskier ones
until **you** confirm. Who is even allowed to propose what is also gated — a background daemon
can't quietly emit a dangerous action. There's a **Full Control** mode that lifts the
confirmation barrier if you want ELI to just act, but that's your explicit choice, and it's off
by default.

### C.4 — The phone: who's allowed in
The web server (§13) is locked down. On the same machine (loopback) you're trusted
automatically — but only when the browser calls the server by an IP address, `localhost`, this
machine's own name or a name listed in `ELI_API_ALLOWED_HOSTS`. A web page that points its own
domain at 127.0.0.1 (DNS rebinding) gets no free pass: it must show a token like any other
device. From the network, every request must carry a **bearer token**. The single-operator token
is kept in a file only you can read (`config/api_token`, `0600`); per-user tokens are never
stored in plain text, only as SHA-256 hashes. The token travels in the link's URL **fragment**
(after the `#`), which browsers never transmit to the server, so it can't appear in the access
log; the page reads it locally and immediately clears it from the address bar. Define one or more
users and **RBAC** switches on: each token maps to a role (admin / member / viewer). Admin-only
actions — changing settings, switching the model, the internet switch, user management — reject
anyone who isn't admin, a viewer can only read, and a member or viewer can't have ELI carry out
the owner's actions (shell commands, code, reading or writing files, the screen, clipboard,
keyboard and mouse, ELI's own settings, plugins, MCP) through chat, streaming, completions,
commands or research: that is checked where ELI executes every action. With no users defined it's
single-operator mode: just you. The **rotate** button issues a fresh token and kills the old one,
so a paired phone can be cut off in one tap.

### C.5 — The audit ledger
Security-relevant events — settings changes, the network being turned on or off, research
collaborations — are written to a **tamper-evident audit ledger**: a local, append-only trail so
there's always an honest record of what changed and when. Each row is chained to the one before
with a keyed hash, so an edited, deleted or reordered row breaks the chain; the desktop app's
**Audit** tab shows one row per request and has a **Verify Chain** button.

### C.6 — Privacy, restated
Every guard, token, ledger, and database above is a local file under your own user profile. No
account, no sync, no telemetry. ELI's default posture is *closed* — offline, gated, and yours.
You open doors deliberately, one at a time.

---

*That's the whole assistant — inside and out. You don't need any of the last three appendices to
use ELI; just talk to it in plain English, and ask "what can you do?" whenever you're curious.
Everything here happens on your computer, for you, privately.*
