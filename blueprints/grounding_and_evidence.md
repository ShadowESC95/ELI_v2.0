# ELI Grounding & Evidence Layer

> Quick mode returns verbatim for deterministic
> introspection; all CHAT modes pass through the gradient orchestrator first.

The anti-confabulation system — a deterministic evidence scaffold wrapped around
the probabilistic model. This is ELI's most distinctive subsystem and the part
closest to genuinely frontier. Spans `eli/runtime/` and `eli/cognition/`.

## The core idea

For "grounded" actions (status, runtime, memory, identity, control), ELI does
**not** trust the LLM to state facts. It (1) gathers deterministic evidence from
the live system, (2) can answer directly from that evidence without the LLM at
all, and (3) when the LLM does generate, validates the output against the
evidence and rejects/repairs contradictions. The LLM becomes a phraser, not a
source.

How far that goes depends on the action and the reasoning mode:

- a small **`_verbatim_always_actions`** set (the news and daily reports, `RESOLVE_RUNTIME_PATHS`, the
  code examiner's report and fix outcomes, habit confirmations, and the `SELF_ANALYZE` /
  `SELF_IMPROVE` / `SELF_UPGRADE` family) returns word for word in **every** mode;
- **`_deterministic_direct_payload_actions`** (the engine's `_DIRECT_RESULT_ACTIONS`: status and
  diagnostic reports such as `EXPLAIN_MEMORY_RUNTIME` and `RUNTIME_STATUS`, and command actions such
  as DATE/TIME, VOLUME, WRITE_NOTE, window, media and file operations) return word for word in
  **Quick** and are put into words by the model in the other modes (`engine._bypass_persona`,
  `_is_grounded_control_nonquick`). A diagnostic of ELI's own behaviour
  (`control_contracts.EXPLAINED_IN_WORDS`) is told in words in every mode unless the person asks for
  the raw output;
- everything else is the model's to phrase.

So the model is in the loop for most conversational turns; it is a phraser and not a source where
the deterministic path applies.

## Components

### `runtime/deterministic_grounding_gate.py` (3.3k lines)
The deterministic renderer. `render_action(action, args, user_input, mode_label)`
produces a grounded answer for control/status actions directly from runtime data
(settings, runtime snapshot, DB counts, GPU line) — bypassing the model.
`install(CognitiveEngine)` wires it into the engine. `_eli_v14_runtime_data()`
assembles the live config block (model_path, n_ctx, gpu_layers, …).

> **Structure.** `render_action` is one explicit ordered pipeline: each layer is a function
> that takes the layer below it as an argument, composed by `_stack(...)` into
> `_RENDER_PIPELINE`. An action no layer handles returns a JSON surface
> `missing_deterministic_renderer` rather than a made-up answer. The layer order is pinned
> by a characterisation test that compares the rendered output of every audited action.
>
> **`_eli_last_response_confidence_v2()`** answers "how confident are you in your last answer" from
> the turn's own trace (`eli.runtime.last_trace.load_last_trace()`), and says so when there is none.

### `runtime/control_contracts.py` (1,311 lines)
The deterministic control path:
- `is_control_action` / `route_control_text` — recognise control/status intents.
- `build_control_evidence(engine, action, args, …)` — gather the evidence packet
  (runtime paths, DB state, bus result, trace).
- **`output_violates_evidence(text, evidence_text)`** — the gate that returns
  True when LLM output contradicts/omits the evidence; the engine uses this to
  reject a hallucinated answer. Seven concrete runtime terms (gpu layers,
  batch size, context size, cpu threads, model path, user/agent database) are matched under every
  spelling they appear in (`_CONCRETE_TERM_ALIASES`): evidence writes `n_gpu_layers`, prose "GPU
  layers".
- `compact_evidence_answer` / `finalise_control_result` — assemble the final
  grounded response.

### Synthesis is validated against its evidence
`cognition/output_governor.validate_against_evidence` also rejects any figure or model designation
(`H100`, `512 GB`, `32K`) that the evidence does not contain, allowing for unit conversion; the
non-Quick compact synthesis path uses it and falls back to the deterministic evidence text.
`contracts/grounded_control.py` owns which actions never fall back to a clarifying question.

### `runtime/evidence_ledger.py` (759 lines)
A persistent SQLite ledger of evidence events: `record_event`, `recent_events`,
`actions_between` (what ELI executed in a period, per user, for the period log),
`repeated_event_signals` (detect recurring issues over N days), `status_evidence`,
`artifact_snapshot`. Gives ELI a durable, queryable record of what actually
happened.

### `runtime/evidence_arbitration.py` (212 lines)
`EvidenceItem` + `arbitrate_evidence(limit)` + `build_evidence_context_text` —
scores and merges competing evidence into a single context block. Pairs with the
agent-bus confidence aggregation (`_score_tool_result`), which scores a tool
result with no recorded `"ok"` field as unverified (same low score as a
confirmed failure) rather than defaulting a missing outcome to success.

### Retrieval provenance
Memory hits reach the prompt through the shared turn retrieval in `memory/retrieval.py`. Each
recalled line carries its event date and status (`memory_provenance.format_grounding_memory_line`)
and the orchestrator adds a retrieval diagnostics block (`memory_diag.block`: what was searched,
how many items, which time window) so ELI can say truthfully what its search did. The block states
facts only; a search that found nothing adds that this is no evidence about anything outside the
scope it searched.

### `cognition/output_governor.py` (1,547 lines)
Post-generation governor: `govern_output(text, is_grounded)`,
`normalize_assistant_text`, `validate_against_evidence`, plus a family of
drift-repair functions — `strip_generic_ai_identity_drift` (kills "As an AI
language model…"), `repair_local_persona_drift`, `repair_self_user_confusion`
(fixes the model conflating itself with the user), `clean_response_style`. The
last line of defence before text reaches the user. A speaker label it strips from
the start of a line ("ELI:", "User — ") ends in a colon or in a dash with a space
after it: "USER-M000" and "AI-generated" are words. The reply cleaner before it
(`gguf_inference._clean_eli_output`) likewise rewrites role labels only at the start
of a line ("OpenAI:" is not one) and drops only a closing "(Note: …)", never one in the
middle of instructions.

### `cognition/grounded_status.py` (648 lines)
`direct_grounded_answer(user_text)` — fully deterministic answers for identity /
memory-inventory / status questions, assembled from the DBs
(`format_user_identity`, `format_memory_inventory`, table distributions). No LLM.

### `runtime/grounded_remediation.py` (1.7k lines)
The failure→repair loop. When an action fails (app won't open, path missing,
browser/IDE absent), it: `diagnose_app/path/browser/ide_generic/media_tool` → `build_repair_plan`
→ `offer_for_result` ("want me to install X?") → `handle_confirmation` (consumes
yes/no) → `execute_pending_plan`. Stateful pending-repair tracking +
`explain_last_failure`. This is what makes failures conversational and
recoverable instead of dead ends. An install is offered only when a package source on the
machine has the thing (`build_install_candidates` asks each one). When none has it the reply
says so and, for a short name, asks whether to open its website instead ("open nasa"). On
Windows the app lookup runs `where` without a shell, and the `where`, winget and Chocolatey
lookups only take a plain program or package name (`_PACKAGE_NAME`): the name comes from what
the user said, and through cmd "open x & del /s ..." would run the rest as a second command.

## Evidence-completeness gating (`contracts/grounded_control.py`)

A grounded action whose evidence is incomplete (a binary file decoded as text, an empty result) must not
go straight to the user. `evidence_complete_for_action(action, local_vars)` is asked at all three places
that could return early: the engine's word-for-word return, its decision not to ask a clarifying
question, and the orchestrator's direct return of an executor result. On `False` the turn goes on to the
next tier.

- `GROUNDED_CONTROL_ACTIONS` (51 actions) is the union of `control_contracts.CONTROL_ACTIONS` (38),
  `FILE_EVIDENCE_ACTIONS` (10 actions: `SUMMARIZE_FILE`, `READ_FILE`, `ANALYZE_PDF[_FOLDER]`,
  `ANALYZE_IMAGE`, `OCR_IMAGE`, `TRANSCRIBE`, `CONVERT_DOCUMENT`, `FILE_AUDIT`,
  `SCREEN_READ_ANALYZE`) and a few memory and self-report status actions (`MEMORY_COUNT`,
  `RECENT_MEMORY_PROCESSING`, `SELF_REPORT_RECENT_UPDATES` and others already in the control set).
  The file family is why this exists: a `.docx` read as raw binary is not text to analyse.
- `_looks_like_file_evidence_complete` runs a printable-ratio + non-empty + no-error-marker check
  on file-family evidence. A
  minimum-length floor (20 chars) also treats a bare dict-key-name leak (`_collect_text` including
  Mapping keys, not just values) as still-incomplete rather than a false "complete."
- `evidence_gap_reason(action, local_vars)` returns `"complete"`, `"missing"` or `"corrupted"` — a
  typed reason, not just a bool, for callers that want to say *why* evidence fell short.
- Kill switch: `ELI_EVIDENCE_GATE_DISABLE=1` bypasses the check at all three call sites.
- The generic fallback (non-file, non-runtime-status actions) stays weak — satisfied by dict keys
  existing at all, not real content.

`tests/test_grounded_control.py` covers it, the binary file included.

## How it fits the pipeline

1. Router classifies action. Control/grounded actions enter the deterministic
   path.
2. `build_control_evidence` gathers facts.
3. PHASE45 deterministic bypass: for many status actions `render_action` /
   `direct_grounded_answer` answer **without** the LLM.
4. If the LLM generates, `output_violates_evidence` + `validate_against_evidence`
   gate it; `govern_output` cleans drift.
5. `grounded_remediation` handles action failures with an offer/confirm loop.
6. `evidence_ledger` records the event for future `repeated_event_signals`.

## Honest assessment

- **Strong (genuinely):** very few local-LLM projects build a deterministic
  evidence layer at all, let alone one this thorough — direct-answer bypass,
  output-vs-evidence rejection, drift repair, a persistent ledger, and a
  conversational remediation loop.
- **Weak:**
  1. The gate file is 3.3k lines with many version-named helpers (`_eli_v9_*`, `_eli_v14_*`);
     the layers are ordered explicitly, but the helpers wait to be folded into fewer, named modules.
  2. **Overlapping surfaces** — `grounded_status`, `control_contracts`,
     `deterministic_grounding_gate`, and the `runtime/*_response` / `*_surface`
     modules all render grounded answers with partial overlap. The boundaries
     between "who renders the final grounded string" are blurry.
  3. Confidence/grounding is heuristic (additive score + threshold +
     `output_violates_evidence`), not a formal proof — fine, but it's a gate, not
     a guarantee.

---

## ELI's account of its own behaviour (`cognition/self_claims.py`, 1040 lines)

Routing, retrieval and escalation run before the model is called and never reach it, so asked
"why did you search the web?" a model can only invent: settings and tables that do not exist, a
log it says it has just switched on that was always on.

- **The turn record.** Each turn notes what the pipeline did (`request_context.note_turn_fact`):
  the rule that routed it, a downgrade to chat, what retrieval found, whether it escalated to
  the web and why, every action that ran (for a message of several commands, the words of each
  step, the action it became and the rule that matched it), how often the model ran, on how many prompt
  characters and for how many seconds, how long retrieval took, and for the longest model call how many
  prompt tokens were read and in how long, how many were written and in how long, and any wait for the
  model, as llama.cpp counted them (`gguf_inference._CallTiming`, `self_claims.timing_words`).
  `describe_turn` writes that into the turn's signed audit row (`orchestrator_audit_ledger`), so the row
  answers "why did you do that" and "why did that take so long" later.
- **Asked about itself, ELI is handed the record.** For a question or complaint about its own
  behaviour (`asks_about_own_behaviour`), its speed or its load (`asks_about_own_runtime`: "your
  latency", "that reply took two minutes", "41 layers on gpu"), the recent audit rows, each paired with what the user
  asked, go beside the recent exchange just before the message, where the overflow trim cannot
  cut them (in the middle of the system prompt they were cut). The same holds for an insult aimed
  at ELI, a correction ("I did not ask about X", "I asked why ..."), and a bare reaction with no
  subject of its own ("What the fuck is going on!?", "seriously??", `reacts_to_last_reply`); none
  of these goes to the intent model. Direct questions about the last turn ("why did that take so
  long", "what did you just do", "why did you search the web"), and a remark that it was slow
  ("that took over a minute??"), are answered from those rows (`ROUTING_FAULT_EXPLAIN`): the model
  words the answer from the rows alone and is held to them, in every mode, and the rows themselves
  (or a diagnostic packet) are shown only when the person asks for the trace or the raw output
  (`control_contracts.EXPLAINED_IN_WORDS`, `asks_for_raw`); asked about time, the last turn comes
  first with where the model runs. A request said outright in the same message ("what is wrong with
  you?? search for the new film!") is carried out and is not turned into a diagnostic
  (`asked_outright`). The correction shortcut never replaces such an answer, or any other action that answers
  or acts directly. None of these turns is ever escalated to a web search.
- **A question about something already said is about the conversation.** "When was that, in
  that conversation?", "your long response above", "the response from you"
  (`correction_patterns.refers_to_earlier_reply`) are never web-searched; the history block
  then gives every earlier reply of ELI's whole, and a correction
  that asks one (`that is not true, what day is that from?`) leaves the correction shortcut,
  which only sees the last exchange, for the full pipeline.
- **The recent exchange keeps what a follow-up is about.** It is built newest first within its
  share of the context window (`session_continuity.exchange_budget_chars`): ELI's last reply is
  whole, a fetched result (a news briefing, a search) stays whole for three replies and is
  labelled "result of NEWS_FETCH, not recalled", and older turns are clipped. When a prompt is
  still too long, the oldest lines go, never the message or the newest turns
  (`fit_exchange_prompt`). The message itself is
  cut only when it is longer than the loaded model's context window less the reply's room
  (`engine._eli_max_input_chars`; `ELI_MAX_INPUT_LEN` overrides), and then it keeps its start
  and its end with the middle marked as left out (`_eli_fit_input`).
- **A correction is answered, not re-run.** When a correction or complaint about the last reply
  routes to the very action that produced it, it goes to chat with the record and that reply
  whole ("I did not ask about RAM").
- **The claim check** (`gate_stream` on streamed replies, `drop_invented_self_claims` in
  `govern_output`). A sentence is dropped when it reports a change nothing made ("logging is
  now active", when no action ran); promises a standing change a reply cannot make ("no web
  search from now on"); names a setting, table, module or file ELI does not have (checked
  against the real actions, settings, tunables, tables, modules and the filesystem); proposes
  a fix ELI has no action for; or, on a fault question, explains a cause the record does not
  carry (most of the sentence's content has to be written in the audit rows or the period
  log); or names a maker other than the copyright holder the shipped NOTICE names
  (`license_info.made_by`, also given to the model as WHO MADE YOU).
  A sentence whose specifics (a file, a figure) are all in the live facts (the loaded model
  file, the load as the loader reported it) states what is true and is kept: "I am running on <the loaded model>" is not a claim to have done something. A
  sentence that rests on a dropped one ("That is why...", "Want me to run that now?")
  goes with it, and a heading left with nothing under it is removed. ELI's own earlier
  replies are never counted as evidence. Code blocks are never touched. On every turn, not only
  when ELI is asked about itself, a sentence is also dropped when it says ELI wrote or put a file at
  a path, or that a file is at a path, and nothing is there (`_put_nowhere`; telling the person where
  to put something is not checked); when it says its answer comes from a search and no lookup ran
  this turn (`_FROM_A_LOOKUP`); and when it places a weekday against now and the clock says
  otherwise ("a fresh Monday looming in six hours" late on a Monday: `query_planner.wrong_day_now`),
  except in writing the person asked for (a story, an example).
- **A reply that fails is said again.** When too little is left, or it said it did what was asked and had
  not, the model gets one more go from what actually happened (`gate_stream(rewrite=)`,
  `engine._say_in_own_words`), and the new text has to pass the same check. Only what it adds is
  served (`not_said_yet`). The record's own line is for
  when no model is loaded or the second reply fails too. Hedges go through the same wording. It is
  a wording of known facts, so it is written without reasoning first, whatever the Think button says.
- **What a message brings** (`cognition/supplied_in_message.py`). A question that holds its own facts
  skips the web and the intent model; text quoted or called material is never read for orders; sums and
  date offsets are worked out and handed to the model (`live_reads.live_facts`), which is not a calculator.
  A sentence that opens with a short label and a colon ("Note: …", "Context: …", "Information
  supplied: …") inside a longer message is material for the question, not an instruction
  (`command_splitter.labels_material`): a label followed by an instruction ("Task: open steam") still tells,
  and "note: buy milk" on its own still writes the note. A message that supplies its own facts also
  opens no window on the user's history for a month or date it names (`query_planner.parse_window`).
- **What backs a claim** (`_Check._backed`). An action that ran backs a sentence only if it changes
  something, shares a word with the sentence, or the sentence is about reading. A memory lookup does
  not back "I am starting the job". Also dropped: saying it cannot read what it can (`_DENIES_A_READ`),
  saying it is changing its own code when nothing did (`_CHANGING_ITSELF`).
- **Turns that went wrong without an error** (`self_improvement.note_turn_anomalies`). A rejected reply,
  an action turned into chat, a dropped claim and an unkept promise go on the failure record, so
  self-analysis sees them; every one of those turns reads "ok" in the ledger.
- **A reply cannot say it did something when nothing ran.** On a turn in which no action was
  carried out, a sentence is dropped when it reports an act on the machine: "I've opened ...",
  "Spotify is opening now", "Scanning `/path` ...", "(Waiting for system execution
  output...)", "Project `X` initialized." The verbs are the ones a command starts with, less
  the work a reply does in its own words ("I've summarised it below" is the reply doing what
  it says). A lone "Done." is judged by what follows it: before another such report, or with
  nothing after it, it goes; before something the reply wrote, it stays. When the user had asked
  ELI to do something, the reply then ends "Nothing was carried out in this turn."; under a reply
  to a greeting or a question the sentence just goes. When the user's own commands did run in the turn
  (a message of commands and talk), their results are in front of the model and it may refer
  to them. A fix said to have been made "so it won't happen again" is dropped on any turn.
- **Saying what ELI just did is a question about it.** "then you just stopped spotify", "you
  just maximised your GUI, not the browser", "what just happened?" are held to the record
  like "why did you ...": the last is answered from the ledger with no model call.
- **A day in a reply has to be a day with records.** For a question about a period, a sentence
  that puts something on a day with nothing recorded is dropped. "this morning", "earlier
  today", "yesterday" and "last night" are days too, and the message being answered does not
  count as a record of its own day.
- **The self-model says so too.** The live self-model line states that logging is always on
  (every action in the evidence ledger, every turn in the audit chain) and is not something a
  reply can change.
- **An insult is not a stance.** A complaint, insult or correction aimed at ELI is never
  recorded as a position ELI holds.
- **ELI's diagnoses are not the user's facts.** A session summary's "current work" is stored as
  the user's project only if the user's own words carry it; text they quote back from ELI
  does not count, and work that is about ELI itself is not stored.
- **Words written on an earlier day keep their day.** Session summaries, recalled memories and
  earlier sessions' lines reach the prompt dated, and their own "last night", "yesterday",
  "today" and "right now" become that day's dates (`evidence_format.as_of`, `dated`).
- **What the hardware is doing is measured, not said.** In a turn with no evidence, a sentence
  that puts a state (idle, unused, gathering dust, busy, a percentage, hot) on a part ELI can
  measure (GPU, card, VRAM, CPU, RAM, the cards' own model numbers) is dropped
  (`output_governor._hardware_state_claim`).
- **A promise that did not run says so.** When follow-through decides ELI's own "I am going to
  check…" is not to be run, the reply ends with a line saying nothing ran for it.

## Behaviours that keep answers grounded
- **Admin and persona actions are explicit only.** The LLM intent resolver cannot choose
  `SET_USER_NAME`, persona locks, tone and voice changes, memory deletion, plugin or MCP
  changes, self-patching, shell or training actions (`llm_intent._EXPLICIT_ONLY_ACTIONS`),
  and neither can a model picking the orchestrator's next ReAct tool or an alternative to a
  failed action (`llm_intent.model_may_choose`); only a router rule matching the user's words
  can.
- **A name is set only by a declaration.** One extractor
  (`identity_validation.extract_explicit_identity_facts`) is shared by the router, the
  knowledge graph, working memory and the executor; hypotheticals and negations ("if my name
  is listed as unknown...", "my name is not listed") set nothing.
- **Self-patch only patches what it can ground.** `generate_code_patch` extracts the target
  file from the error traceback; when a failure has no in-project file (e.g. an HTTP/connection
  error, "No commands to run"), it returns `no_groundable_file` and
  routes the failure to goal-autogenesis / self-heal instead; when a file IS grounded it is
  **pinned** in the prompt so the model can't drift to a different path.
- **Banter guard:** the `llm_intent` resolver occasionally maps playful input to a generative
  action; the engine downgrades GENERATE_SCRIPT/PROJECT/DOCUMENT/CODE_SOLVE to CHAT when the
  text carries no create-intent keyword (real "write me a script" is preserved).
- **Compact grounded synthesis carries a VOICE primer** (pulled live from the canonical persona)
  so factual/introspection answers sound like ELI without losing the EXACT-FACTS contract that
  pins every number/path/table/DB to the evidence.
- **Rules only where they apply.** The grounding and conversation rules live in
  `kernel/prompt_rules.py`; `select_rules` puts each guard in the prompt only on a turn it can
  apply to (self-mechanism rules when the user asks about ELI, the dates rule when dated
  evidence is present).
  `all_rules()` is the full text, used if selection fails.
- **The clock and the calendar are facts in the prompt.** `evidence_format.time_facts` works
  out every clock time the user's message names against now ("7.30pm = 19:30 today, 10 h 24 min
  from now"), and `agenda.prompt_line` lists what is on the calendar for the next 36 hours. A
  question about either is never escalated to a web search
  (`grounding_escalation`: `asks_date_arithmetic` or `agenda.about_agenda`).
- **A compound time question is not answered with the clock alone.** "what time is it and how
  long until the presentation?" goes to the model with those facts instead of to `TIME`.
- **The profile holds what the user said about themselves.** `profile_extractor.
  purge_software_talk` runs at start and removes profile rows that are ELI's own
  troubleshooting stored as facts about the user ("currently frustrated with ELI's memory
  retrieval"), then rebuilds the user model from what is left.
- **A report about ELI answers a question about ELI.** "help me with my essay" is a request
  for help, not for the capability list (`HELP` needs a bare "help" or a question about
  commands). "what is a knowledge graph" and "how does memory work in the brain" are questions
  about the world, not about ELI's memory (`EXPLAIN_MEMORY_RUNTIME` needs ELI as the subject or
  an unmistakable reference to its own stores). "how do i improve my memory" is about the
  user's own. A duration ("in 20 minutes") is not a complaint about speed.
- **A word on its own is not the user's name.** A lone capitalised word ("Dublin", "Tuesday")
  sets it only when ELI's last message asked what to call them.
- **A day says what a request is about, not when to do it.** "plan a study session for
  tonight" and "check the weather for tomorrow" are answered now. A background job needs a
  clock time, a delay, "overnight", a named report, or a word that asks for it later
  (`_EXPLICIT_WHEN_RX`, `_DEFER_RX`); with one, "build me a script at 2am" and "run the test
  suite tonight" are queued instead of run on the spot.
- **Asked about tomorrow, the weather answer is tomorrow's.** `GET_WEATHER` returns the
  forecast for the day named, not the current conditions; with no place it asks "Where?" once
  and remembers the answer for the session.

## Deterministic reports are shown as they are; the code examiner

- **Word for word.** `_get_chat_response` returns the EXAMINE_CODE tiered report and the FILE_AUDIT file
  count as they are when they appear in the evidence, and reports a FIX_FILE that wrote the file as done,
  so a model never adds findings or files of its own to them.
- **The examiner (`code_examiner.py`).** Tier 2 leaves out pyflakes' star-import noise. Tier 3 reviews the
  whole file in windows whose lines carry their real numbers, and refuses a finding that cites a line
  outside the window it was shown.
- **Routing:** "are there any issues with the files?" and "check the code for bugs" go to EXAMINE_CODE;
  "fix the bugs in foo.py" to FIX_FILE.


## News topic deepen (grounded, not guessed)

After a `NEWS_FETCH` briefing, a follow-up like **“go deeper into the transformer
story”** must not route to open `CHAT` and let the model invent details. The engine
(`_try_news_topic_deepen_reroute` in `engine.py`) detects `extract_deepen_topic()`
within a short window of the last news command and **re-routes to `NEWS_FETCH` with
that topic** — same live fetch path as the original briefing.

The router's general follow-up nudges (`eli.followup.*`, "go deeper", "tell me more") do not
count as explicit commands here, so they never outrank this rule.

If the user complains that ELI guessed (`is_news_fetch_complaint`), the kernel
recovers the deepen topic from recent conversation (`recover_recent_deepen_topic`)
and runs `NEWS_FETCH` again instead of falling through to web-escalation hedge.

---

## Challenging a grounded answer must re-check it, not confabulate a new one

After a grounded action, a detail or challenge follow-up ("you sure about that?", "and you think the maths
checks out??", "that's not what I asked", "you're making this up") is bound to the *same* action for a
fresh evidence pull instead of open `CHAT`, where the model would answer from what it remembers saying
and could retract a right answer (`_eli_phase19_rebind_grounded_followup` in `engine.py`). It covers the 50
actions of `_ELI_PHASE19_GROUNDED_FOLLOWUP_ACTIONS`: the status and diagnostic ones and every action that
read a file (`FILE_EVIDENCE_ACTIONS`), whose `path`, `file`, `folder` or `url` is recovered from
`_publish_last_response_meta`, so the same file is read again. The wordings are
`_ELI_PHASE19_CHALLENGE_FOLLOWUP_RX` and `..._DETAIL_...RX`; `tests/test_phase19_grounded_followup_truth_lock.py`
holds both.

## History reaches the budgeter whole

`cog.mem_recent_turns` (default 30, maximum 160, scaled up for a larger model; at most 8 turns in Quick's
prompt) and `cognition/context_budget.py` decide how much history and memory enter the prompt, and a recall
question keeps a floor of a third of the window for memory context.

## Retrieved evidence can't be cut away by an oversized-prompt truncation

`_build_enhanced_system` writes the SITUATION BRIEF and CONVERSATION HISTORY between the persona and the
closing rules. When the whole prompt is longer than the model's context window,
`_truncate_system_prompt_preserving_evidence` (`engine.py`) finds that part first and keeps it whole; the
persona and the rules around it shrink, and the evidence itself is trimmed only as a last resort. Every
place that shortens a prompt in `_get_chat_response` uses it (the overflow guard, the room a mode of
several passes keeps for each pass's message, and the path without the broker), which is where the four
multi-pass modes generate their text; Quick's streaming path (`_trim_enhanced_system_for_stream`) trims
history in place. `tests/test_evidence_survives_prompt_truncation.py` holds it.
