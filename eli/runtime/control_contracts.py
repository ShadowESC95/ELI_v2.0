from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any, Dict

log = logging.getLogger(__name__)

CONTROL_ACTIONS = {
    "SELF_REPORT",
    "RUNTIME_STATUS",
    "GPU_STATUS",
    "REASONING_MODE_STATUS",
    "USER_IDENTITY_SUMMARY",
    "EXPLAIN_LAST_RESPONSE",
    "EXPLAIN_MEMORY_RUNTIME",
    "EXPLAIN_COGNITION_RUNTIME",
    # EXPLAIN_ALL_REASONING_MODES: the executor reads reasoning_modes.py and returns the full
    # multi-paragraph descriptions. It has to bypass the quick-mode 512-token GGUF cap, so it goes
    # through the control evidence path (direct_evidence_actions in finalise_control_result returns
    # the executor text unchanged).
    "EXPLAIN_ALL_REASONING_MODES",
    "RUNTIME_AUDIT",
    "IMPORT_AUDIT",
    "GUI_RUNTIME_AUDIT",
    "DIAGNOSE_WRAPPERS",
    "RESOLVE_RUNTIME_PATHS",
    "MEMORY_STATUS",
    "COGNITION_STATUS",
    "MEMORY_RECALL",
    "PERSONAL_MEMORY_SUMMARY",
    "PERSONAL_MEMORY_DEEP_EXPLAIN",
    "ROUTING_FAULT_EXPLAIN",
    "NAME_SOURCE_AUDIT",
    "SELF_ANALYZE",
    "SELF_IMPROVE",
    "SELF_IMPROVEMENT_LOG",
    "SELF_UPDATE",
    "SELF_PATCH",
    "SELF_REPAIR_PLAYBOOK",
    "SELF_UPGRADE",
    "SELF_TEST",
    "EXAMINE_CODE",
    "META_DIAGNOSTIC",
    "IMAGE_STATUS",
    "FRONTIER_STATUS",
    "ELI_IDENTITY_AUDIT",
    # Gaze engine control — start/stop/status/calibrate are executor-direct,
    # no GGUF synthesis needed.
    "GAZE_ENABLE",
    "GAZE_DISABLE",
    "GAZE_STATUS",
    "GAZE_CALIBRATE",
}


from eli.core.confidence import confidence_label as _confidence_label_full

_BAD_PATH_RX = (
    re.compile(r"/home/[^/\s'\"`]+/[^\s'\"`]+"),
    re.compile(r"/data/user/eli[^\s'\"`]*"),
    re.compile(r"/etc/gguf-runtime[^\s'\"`]*"),
    re.compile(r"/usr/local/lib/gguf-runtime[^\s'\"`]*"),
    re.compile(r"\bmy_model\.gguf\b", re.I),
)

_BAD_PHRASES = (
    "based on the grounding evidence provided, i have undergone a self-update",
    "my memory isn't bound to files",
    "my memory isn't stored in files or tables",
    "i don't have access to the actual codebase",
    "confidentiality reasons",
    "no need for you to worry",
    # False self-denial: ELI disowning its own grounded memory when pushed back on. It reported
    # real stored profile fields, the user said "wrong", and it retracted the lot ("likely a
    # hallucination / I have no access to your data"). Both halves are false, the facts came from
    # user.sqlite3. Denying a real capability is as damaging as inventing one.
    "i don't have access to your personal files",
    "i do not have access to your personal files",
    "i have no hidden access",
    "i only see the text in this window",
    "it was likely a hallucination",
    "a hallucination (a guess based on patterns)",
    "i don't have any memory of you",
    "i have no memory of previous conversations",
    "i can't remember anything between sessions",
    "i don't store personal information about users",
    "i do not store personal information about users",
    "there's no way for me to know who you are",
    "there is no way for me to know who you are",
)

def normalise_action(action: Any) -> str:
    return str(action or "CHAT").strip().upper() or "CHAT"

def is_control_action(action: Any) -> bool:
    return normalise_action(action) in CONTROL_ACTIONS


# Asking for more of what ELI just said: "be more in depth", "go deeper", "tell me more".
_DEEPER_RE = re.compile(r"\b(?:be (?:more )?(?:in depth|detailed|specific)|(?:go |be )?(?:more )?(?:in depth|deeper))\b")
_FOR_MORE_RE = re.compile(
    r"\b(?:be (?:more )?(?:in depth|detailed|specific)|(?:go |be )?(?:more )?(?:in depth|deeper)"
    r"|more detail|tell me more|what else|go on|elaborate|expand)\b")

# What a nudge for more is made of besides asking for it: who is asked and how, how much more, and what
# was just said. A word outside these names a subject of the request's own.
_NUDGE_WORDS = frozenset((
    # who is asked, and how
    "please", "pls", "plz", "eli", "hey", "ok", "okay", "alright", "right", "well", "so", "now", "then", "just",
    "and", "but", "also", "mate", "man", "dude", "bro", "buddy", "bud", "pal", "come", "cmon", "yeah", "yes",
    "sure", "thanks", "thank", "cheers", "again", "though", "can", "could", "would", "will", "you", "u", "i",
    "we", "me", "us", "want", "need", "like", "d", "ll", "let", "lets", "s", "not", "no", "don", "t",
    # the verbs it is said with
    "be", "go", "get", "give", "tell", "say", "explain", "elaborate", "expand", "continue", "keep", "going",
    "do", "try", "make", "talk", "dig", "delve", "describe", "write", "add",
    # how much more
    "more", "much", "bit", "little", "lot", "lots", "way", "even", "far", "further", "deeper", "detail",
    "details", "detailed", "depth", "specific", "better", "longer", "properly", "thoroughly", "fully",
    "really", "very", "too", "quite", "some", "any", "all", "everything", "anything", "else", "time",
    # what was just said
    "it", "its", "that", "this", "those", "these", "them", "they", "one", "ones", "answer", "answers", "reply",
    "response", "explanation", "point", "points", "part", "parts", "last", "above", "earlier", "previous",
    "said", "wrote", "mean", "meant", "what", "your", "yours", "yourself", "my", "the", "a", "an", "of", "on",
    "about", "into", "in", "to", "for", "with", "over", "through", "at", "there", "here", "thing", "things",
    "topic", "subject", "question",
))


def _names_nothing_else(low: str, asks_for_more: "re.Pattern") -> bool:
    """Whether a request for more names nothing besides what was just said. "analyse my screen in depth"
    asks for the screen analysed in depth; read as a nudge to say more, it went to chat and the screen
    was never looked at."""
    return all(w in _NUDGE_WORDS for w in re.findall(r"[a-z]+", asks_for_more.sub(" ", low)))


def is_persona_self_knowledge_query(user_input: Any) -> bool:
    """Conversational self-description — CHAT + verified self-facts, not the runtime one-liner."""
    low = re.sub(r"\s+", " ", str(user_input or "").strip().lower())
    if not low:
        return False
    if re.search(
        r"\b(model|running on|provider|context|gpu|llm|specs?|technical|runtime|"
        r"layers|threads|batch|offload)\b",
        low,
    ):
        return False
    # "be more in depth" / "go deeper" only count here as short nudges continuing a self-description
    # ELI just gave — a full new sentence that happens to say "in depth" ("give me an in depth
    # response about how you're doing") is a fresh question, not a nudge, and has no "yourself" in it.
    if len(low.split()) <= 8 and _DEEPER_RE.search(low) and _names_nothing_else(low, _DEEPER_RE):
        return True
    return bool(
        re.search(
            r"\b(?:what (?:else )?(?:do you )?know (?:about|of) yourself|"
            r"what else (?:can you )?tell me about yourself|"
            r"what (?:else )?can you tell me about yourself|"
            r"tell me more about yourself|"
            r"describe yourself|"
            r"what are you(?:\s|$))\b",
            low,
        )
        or (
            re.search(r"\byoursel(?:f|ves)\b", low)
            and re.search(
                r"\b(know|knew|tell|telling|describe|description|explain|"
                r"detail|detailed|about|of|else)\b",
                low,
            )
        )
    )


def is_identity_depth_followup(user_input: Any) -> bool:
    """Short depth/elaboration requests after an identity answer — stay conversational.

    Length-gated: a full new sentence that happens to contain "in depth" ("give me an in
    depth response about X") is a fresh question, not a two-word nudge like "go deeper". A
    short one that names its own subject ("analyse my screen in depth") is that request.
    """
    low = re.sub(r"\s+", " ", str(user_input or "").strip().lower())
    if not low or len(low.split()) > 8:
        return False
    if re.search(r"\b(?:reasoning modes?|all modes|every mode)\b", low):
        return False
    return bool(_FOR_MORE_RE.search(low)) and _names_nothing_else(low, _FOR_MORE_RE)


# Diagnostics about ELI's own behaviour: told in ELI's own words from their evidence, never shown
# as the raw packet or trace, unless that is what the person asked to see.
EXPLAINED_IN_WORDS = {"META_DIAGNOSTIC", "ROUTING_FAULT_EXPLAIN"}
_ASKS_FOR_RAW = re.compile(
    r"\b(?:show|give|paste|print|dump|send)\b[^.?!]{0,40}\b(?:trace|raw|json|packet|log|logs|plumbing|evidence|debug)\b"
    r"|\b(?:raw|full)\s+(?:trace|output|packet|json|logs?|data|numbers|figures|report|diagnostics?)\b"
    r"|\b(?:data|diagnostic|log)\s+dump\b|\bdebug\s+(?:trace|output|mode)\b", re.I)
_A_QUESTION = re.compile(r"^\W*(?:why|what|how|who|when|where|which|do|does|did|is|are|was|were|can|could|would|should|will)\b", re.I)


def asks_for_raw(text: Any) -> bool:
    """The person asked to see the trace, the packet or the raw output itself."""
    return bool(_ASKS_FOR_RAW.search(str(text or "")))


def asked_outright(text: Any, action: Any) -> bool:
    """Whether a sentence of `text`, said as an instruction and not asked as a question, asks on its
    own for `action` (a search, a song, a file). Then a complaint or a "what's wrong with you"
    elsewhere in the same message does not turn that request into a diagnostic."""
    wanted = normalise_action(action)
    if not wanted or wanted in CONTROL_ACTIONS or wanted in {"CHAT", "NOOP", "UNKNOWN"}:
        return False
    try:
        from eli.execution.router_enhanced import route
        from eli.runtime.pending_proposal import is_consent
    except ImportError:
        return False
    for sentence in re.split(r"(?<=[.!?])\s+", str(text or "")):
        said = sentence.strip()
        # a "yes" is not routed here: the router would take it as agreeing to ELI's open offer
        if not said or said.rstrip("!.").endswith("?") or _A_QUESTION.match(said) or is_consent(said):
            continue
        if normalise_action((route(said) or {}).get("action")) == wanted:
            return True
    return False


def route_control_text(user_input: Any, current_action: Any = None) -> str | None:
    low = re.sub(r"\s+", " ", str(user_input or "").strip().lower())
    act = normalise_action(current_action)

    if re.fullmatch(r"(?:self[- ]?update|update yourself|refresh yourself|refresh all overlays)", low):
        return "SELF_UPDATE"

    if re.search(r"\b(confidence in (?:your|my) last response|which agents contributed|what agents contributed|last response trace|previous response trace|last turn trace)\b", low):
        return "EXPLAIN_LAST_RESPONSE"

    # How long / why slow the last response was -> the grounded timing, not a guessed duration.
    if re.search(r"how\s+long\s+(?:did|does|will)\s+(?:that|this|it|your(?:\s+last)?\s+(?:response|reply|answer))\s+take|(?:took|take|taking)\s+(?:you\s+)?(?:about\s+|roughly\s+|like\s+)?(?:\d|a|an|half|couple|few|several|ages|forever|too\s+long|so\s+long)\b[^?.!\n]{0,45}\bfor\s+(?:that|this|your|the)\s+(?:last\s+)?(?:response|reply|answer|one)\b|(?:that|this|your)\s+(?:last\s+)?(?:response|reply|answer)\s+(?:took|was)\s+[^?.!\n]{0,20}\b(?:slow|forever|ages|too\s+long|so\s+long)\b", low):
        return "EXPLAIN_LAST_RESPONSE"

    # Persona/identity-evolution questions ("how has your persona/identity evolved/changed") are
    # grounded self-report: answer from real identity grounding, not change-chat. Must run before
    # the _is_change_query suppression below, which matches "evolved/changed" and would force them
    # to CHAT although the SELF_REPORT regex already lists them.
    if re.search(
        r"\b(?:persona|identity)\b.{0,40}\b(?:evolv(?:ed|ing)|chang(?:ed|ing)|"
        r"defin(?:ed|ing)|develop(?:ed|ing)|grown?)\b",
        low,
    ) or re.search(
        r"\b(?:evolv(?:ed|ing)|chang(?:ed|ing)|defin(?:ed|ing)|develop(?:ed|ing))\b"
        r".{0,40}\b(?:persona|identity)\b",
        low,
    ):
        return "SELF_REPORT"

    # Questions about identity/persona change over time are conversational —
    # let them stay as CHAT so the LLM can reflect on them naturally.
    _is_change_query = bool(re.search(
        r"\b(changed?|changing|shift(?:ed|ing)?|different\s+since|evolv(?:ed|ing)|alter(?:ed|ing)|adapt(?:ed|ing)|grown?|has\s+(?:it|your|the)\s+\w+\s+changed?)\b",
        low,
    ))
    # Conversational persona/relationship questions ("your likes", "our
    # interactions", "how you feel", "your personality") want a reflective
    # CHAT answer, not a runtime status dump. SELF_REPORT cannot produce these.
    _is_conversational_persona = bool(re.search(
        r"\b(your\s+(?:likes?|dislikes?|favou?rites?|hobbies|interests?|"
        r"feelings?|personality|opinion|thoughts?|mood)|"
        r"our\s+(?:interactions?|conversations?|chats?|relationship|history|"
        r"discussions?|talks?)|"
        r"how\s+(?:do\s+|are\s+|r\s+)?you\s+feel(?:ing)?|"
        r"(?:are|r)\s+you\s+(?:feeling|ok|okay|alright|good|well)\b|"
        r"you\s+(?:are|re)\s+feeling|"
        r"what\s+do\s+you\s+(?:like|think|enjoy)|"
        r"about\s+(?:us|me\s+and\s+you|you\s+and\s+(?:me|i)))\b",
        low,
    ))
    # Persona self-knowledge and depth follow-ups belong in CHAT (persona handoff
    # injects verified self-facts). SELF_REPORT's quick-path one-liner repeats the
    # same 162-char runtime blurb on every follow-up.
    if is_persona_self_knowledge_query(user_input) or is_identity_depth_followup(user_input):
        return None

    if not _is_change_query and not _is_conversational_persona and re.search(
        r"\b("
        r"who are you"
        r"|who you are"
        # PHASE16C_IDENTITY_WHAT_ARE_YOU_BOUNDARY_FIX: match identity questions ("what are you?",
        # "what are you exactly?") but not conversational continuations ("what are you talking
        # about?").
        r"|what are you(?=\s*(?:[?!.,]*\s*$|(?:exactly|really|actually)[?!.,]*\s*$))"
        r"|do you know who you are"
        r"|tell me about yourself"
        r"|tell me .{0,40}who you are"
        r"|as (?:a |an )?(?:person|entity)"
        # Asked ABOUT, not merely mentioned. "nice to see your persona" is a
        # remark; it forced a runtime identity dump over the question that
        # actually followed it ("so you are feeling, fine?").
        r"|(?:what(?:'?s| is| are)?|describe|explain|tell me|show me|list)"
        r"\s+(?:me\s+)?(?:about\s+)?(?:your|the)\s+(?:identity|persona)"

        r"|persona evolved"
        r"|identity evolved"
        r"|defined with .{0,80}memories"
        r"|how .{0,80}(?:persona|identity).{0,80}(?:evolved|defined)"
        r")\b",
        low,
    ):
        return "SELF_REPORT"

    if re.search(
        r"\b("
        r"(?:what|which|latest|current|recent|last).{0,40}(?:image|images|picture|visual|render).{0,40}(?:status|update|job|output|processing|processed|generated)"
        r"|(?:image|images|picture|visual|render).{0,30}(?:status|update|job|processing|processed|generated)"
        r")\b",
        low,
    ):
        return "IMAGE_STATUS"

    if re.search(
        r"\b("
        r"eli identity audit"
        r"|classif(?:y|ication) (?:eli|yourself|you)"
        r"|what (?:exactly )?is eli"
        r"|what should eli be classified as"
        r"|what are you classified as"
        r"|verified (?:eli )?(?:identity|classification) audit"
        r")\b",
        low,
    ):
        return "ELI_IDENTITY_AUDIT"

    if re.search(
        r"\b("
        r"frontier status"
        r"|full system (?:status|audit|wiring|matrix)"
        r"|cross[- ]system (?:status|audit|wiring|matrix)"
        r"|full (?:project|eli) (?:audit|wiring|matrix)"
        r"|memory.*self[- ]aware.*proactive.*image.*world.*labs"
        r"|chat flow.*memory.*self.*proactive.*image.*world.*labs"
        r")\b",
        low,
    ):
        return "FRONTIER_STATUS"

    if re.search(r"\bwhat image (?:is|was|are|were).{0,30}(?:process|processed|processing|generated)\b", low):
        return "IMAGE_STATUS"

    if re.search(r"\b(show me the resolved runtime paths|resolved runtime paths|runtime paths for every critical file|critical file you depend on)\b", low):
        return "RESOLVE_RUNTIME_PATHS"

    if re.search(r"\b(explain|break down|show)\b", low) and re.search(r"\b(cognition|memory|agent|gui|router|executor|pipeline|faiss|faiis|fts5|hyde|rag|sqlite|wal|semantic|canonical)\b", low):
        return "EXPLAIN_COGNITION_RUNTIME"

    if re.search(r"\b(self[- ]?improvement|improvement)\s+log\b", low) or (
        re.search(r"\bexact\s+error\s+message\b", low)
        and re.search(r"\blast\s+failure\b", low)
    ):
        return "SELF_IMPROVEMENT_LOG"

    if re.search(r"\b(run a full runtime audit|run full runtime audit|runtime audit|system audit|health check|diagnostics?|what'?s actually broken|what is actually broken)\b", low):
        return "RUNTIME_AUDIT"

    # META_DIAGNOSTIC: clarification requests about ELI's own background activity. The bare "what
    # updates?" branch needs a disambiguation word (talking about, mean, referring to, doing, going
    # on) so "What updates have you performed?" routes to SELF_REPORT and isn't misread as a
    # confused clarification.
    if re.search(
        r"\b("
        r"what (?:updates?|changes?|routine checks?)\s+(?:are you|do you mean|did you mean|is that|is this|was that)"
        r"|what (?:updates?|changes?|routine checks?)\s+(?:talking about|mean|refer)"
        r"|what do you mean .{0,80}(?:updates?|processing|routine check|up and running|go live)"
        r"|what .{0,80}(?:updates?|processing|routine check|up and running|go live).{0,80}(?:talking about|mean)"
        r"|what (?:the )?(?:fuck|hell|heck) .{0,80}(?:updates?|processing|routine check|up and running|go live)"
        r")\b",
        low,
    ):
        return "META_DIAGNOSTIC"

    if re.search(r"\b(explain exactly how your memory system works internally|memory system works internally|which files.*which db tables.*which functions|memory runtime surface|memory runtime)\b", low):
        return "EXPLAIN_MEMORY_RUNTIME"

    if re.search(r"\b(what do you know about me|what have you stored about me|what do you remember about me|what you actually remember)\b", low):
        if re.search(r"\b(full|in[- ]?depth|which files|db tables|functions|internally|cognition pipeline)\b", low):
            return "PERSONAL_MEMORY_DEEP_EXPLAIN"
        return "PERSONAL_MEMORY_SUMMARY"

    if re.search(r"\bwhy\b.*\b(browser|web|online|search)\b", low):
        return "ROUTING_FAULT_EXPLAIN"

    if (
        ("how do you know" in low and "name" in low)
        or ("where" in low and "name" in low and ("file" in low or "stored" in low or "located" in low))
        or ("which file" in low and "name" in low)
    ):
        return "NAME_SOURCE_AUDIT"

    if re.search(r"\b(explain your cognition pipeline|cognition pipeline from input to output|input to output.*every step|cognitive pipeline)\b", low):
        return "EXPLAIN_COGNITION_RUNTIME"

    if act in CONTROL_ACTIONS:
        return act

    # PHASE15_REDISTRIBUTABLE_META_DIAGNOSTIC_GATE: don't turn ordinary conversational confusion
    # into internal diagnostics. META_DIAGNOSTIC is for prompts that explicitly refer to ELI's
    # response, output, runtime or tooling and ask for fault explanation or tracing.
    _eli_phase15_meta_referent = bool(re.search(
        r"\b(response|answer|output|runtime|pipeline|router|executor|orchestrator|agent|tool|memory|browser|web|online|search|diagnostic|audit|system|eli)\b",
        low,
    ))
    _eli_phase15_meta_failure = bool(re.search(
        r"\b(wrong|broken|failed|failing|failure|issue|problem|root cause|empty|terrible|awful|bad|incorrect|drift|leak|leaking|happening|going on)\b",
        low,
    ))
    _eli_phase15_meta_request = bool(re.search(
        r"\b(debug|diagnose|diagnostic|audit|trace|inspect|explain|why|what)\b",
        low,
    ))
    _eli_phase15_browser_fault = bool(re.search(
        r"\bwhy\b.{0,80}\b(browser|web|online|search|youtube)\b",
        low,
    ))

    if (
        _eli_phase15_browser_fault
        or (
            _eli_phase15_meta_referent
            and _eli_phase15_meta_failure
            and _eli_phase15_meta_request
        )
    ):
        return "META_DIAGNOSTIC"

    return None

def _root() -> Path:
    return Path(__file__).resolve().parents[2]

def _read_json(path: Path) -> Dict[str, Any]:
    try:
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
    except Exception:
        log.debug("suppressed exception", exc_info=True)
    return {}

def _data_dirs() -> tuple[Path, Path]:
    """(artifacts, config) as the running install actually uses them.

    The project root is the install tree; in a packaged build it is a read-only
    AppImage mount holding neither the snapshot nor the live settings, so both
    reads came back empty. Same defect ce40453 fixed in three sibling modules.
    """
    root = _root()
    try:
        from eli.core.paths import get_paths as _gp
        p = _gp()
        return Path(p.artifacts_dir), Path(p.config_dir)
    except Exception:
        return root / "artifacts", root / "config"


def runtime_paths() -> Dict[str, Any]:
    """Return canonical runtime paths for the active install (source, wheel, or AppImage).

    User databases, snapshots, and settings live under the per-user data/config
    dirs from ``get_paths()`` — never under the read-only AppImage mount.
    """
    import sys as _sys

    try:
        from eli.core.paths import get_paths as _gp
        p = _gp()
        root = Path(p.project_root).expanduser().resolve()
        _artifacts = Path(p.artifacts_dir).expanduser().resolve()
        _config = Path(p.config_dir).expanduser().resolve()
        _models = Path(p.models_dir).expanduser().resolve()
        _user_db = Path(p.user_db).expanduser().resolve()
        _agent_db = Path(p.agent_db).expanduser().resolve()
    except Exception:
        root = _root()
        _artifacts, _config = _data_dirs()
        _models = root / "models"
        _user_db = _artifacts / "db" / "user.sqlite3"
        _agent_db = _artifacts / "db" / "agent.sqlite3"

    snap = _read_json(_artifacts / "runtime_snapshot.json")
    cfg = _read_json(_config / "settings.json")

    model_path = str(
        snap.get("model_path")
        or cfg.get("model_path")
        or cfg.get("custom_model_path")
        or cfg.get("bundled_model_path")
        or ""
    ).strip()

    if model_path and not Path(model_path).expanduser().is_absolute():
        candidates = [
            (root / model_path).resolve(),
            (_models / model_path).resolve(),
            (_models / "gguf" / "base" / Path(model_path).name).resolve(),
            (root / "models" / model_path).resolve(),
            (root / "models" / "gguf" / "base" / Path(model_path).name).resolve(),
        ]
        model_path = str(next((c for c in candidates if c.exists()), candidates[0]))

    _venv_py = root / ".venv" / "bin" / "python3"
    _python = str(_venv_py.resolve()) if _venv_py.exists() else _sys.executable

    return {
        "project_root": str(root),
        "data_dir": str(_artifacts),
        "config_dir": str(_config),
        "python": _python,
        "runtime_snapshot": str(_artifacts / "runtime_snapshot.json"),
        "config_settings": str(_config / "settings.json"),
        "model_path": model_path,
        "models_dir": str(_models),
        "user_db": str(_user_db),
        "agent_db": str(_agent_db),
        "persona_base": str(root / "eli" / "cognition" / "persona.txt"),
        "persona_auto": str(root / "eli" / "cognition" / "persona.auto.txt"),
        "snapshot": snap,
    }

def _json_block(title: str, payload: Dict[str, Any]) -> str:
    return title + "\n" + json.dumps(payload, indent=2, ensure_ascii=False, default=str)

def _last_trace(engine: Any = None) -> Dict[str, Any]:
    try:
        meta = dict(getattr(engine, "_last_request_meta", {}) or {}) if engine is not None else {}
        if meta:
            return meta
    except Exception:
        log.debug("suppressed exception", exc_info=True)

    try:
        from eli.runtime.last_trace import load_last_trace
        return dict(load_last_trace() or {})
    except Exception:
        return {}

def _plan_summary(plan: Any) -> str:
    """One readable line describing a plan.

    The plan object used to be str()'d straight into user-visible evidence, so
    "why did you say that" answered with a ~6,000-character Python repr of the
    stage matrix, mode contract, runtime targets and degrade path — printed as
    a single 'line' of the report. Every fact a person wants from it fits here.
    """
    if not plan:
        return "none"
    if isinstance(plan, str):
        return plan[:200]
    if not isinstance(plan, dict):
        return str(plan)[:200]

    bits = []
    ptype = plan.get("type") or plan.get("plan_type")
    if ptype:
        bits.append(str(ptype))
    if plan.get("primary_action"):
        bits.append(f"-> {plan['primary_action']}")
    if plan.get("reasoning_mode"):
        bits.append(f"mode={plan['reasoning_mode']}")
    if plan.get("query_class"):
        bits.append(f"class={plan['query_class']}")
    agents = plan.get("agents_used")
    if isinstance(agents, (list, tuple)) and agents:
        bits.append(f"agents={','.join(str(a) for a in agents)}")
    stages = plan.get("stage_order")
    if isinstance(stages, (list, tuple)) and stages:
        bits.append(f"stages={len(stages)}")
    return " ".join(bits)[:300] if bits else "none"


def _trace_header_line(trace: Dict[str, Any]) -> str:
    """One plain-language line before the raw trace below — template-built from
    fields already in the trace, never LLM-generated (no hallucination risk)."""
    if not trace:
        return ""
    action = str(trace.get("route_action") or trace.get("action") or "").strip()
    if not action:
        return ""
    agg = trace.get("aggregated_confidence")
    if agg is None:
        agg = trace.get("confidence")
    try:
        agg_val = float(agg) if agg is not None else None
    except (TypeError, ValueError):
        agg_val = None
    label = trace.get("confidence_label") or ""
    if agg_val is not None and not label:
        try:
            from eli.cognition.agent_bus import _confidence_label as _lbl
            label = _lbl(agg_val)
        except Exception:
            pass
    agents = trace.get("agents_used") or trace.get("agents") or []
    n_agents = len(agents) if isinstance(agents, (list, tuple)) else 0
    bits = [f"That was a {action} reply"]
    if label:
        bits.append(f"{label} confidence")
    if n_agents:
        bits.append(f"{n_agents} agent{'s' if n_agents != 1 else ''}")
    if trace.get("grounded"):
        bits.append("grounded")
    return " — ".join([bits[0], ", ".join(bits[1:])]) + "." if len(bits) > 1 else bits[0] + "."


def _trace_text(trace: Dict[str, Any]) -> str:
    if not trace:
        return "Previous-response trace evidence:\n- trace_available: false"

    agents = trace.get("agents_used") or trace.get("agents") or []

    agg = trace.get("aggregated_confidence")
    if agg is None:
        agg = trace.get("confidence")
    try:
        agg_val = float(agg) if agg is not None else None
    except (TypeError, ValueError):
        agg_val = None

    if agg_val is None:
        label = trace.get("confidence_label") or ""
    else:
        try:
            from eli.cognition.agent_bus import _confidence_label as _lbl
            label = _lbl(agg_val)
        except Exception:
            label = trace.get("confidence_label") or ""

    grounding = trace.get("grounding_confidence")
    conf_str = "" if agg_val is None else f"{agg_val:.2f}"

    # Lead with the message. "What was the last message you sent, explain it" got request ids, agent
    # names and confidence scores and never the message, because only response_chars was recorded.
    # It's recorded now, so quote it first and let the telemetry support it.
    head: list[str] = []
    _said = str(trace.get("response_text") or "").strip()
    if _said:
        _ell = "…" if trace.get("response_truncated") else ""
        head.append("Last message I sent:")
        head.append(f'  "{_said}{_ell}"')
        _asked = str(trace.get("user_input") or "").strip()
        if _asked:
            head.append(f'  (in reply to: "{_asked}")')
        head.append("")

    return "\n".join(head + [
        "Previous-response trace evidence:",
        f"- request_id: {trace.get('request_id') or ''}",
        f"- route_action: {trace.get('route_action') or trace.get('intent') or trace.get('action') or ''}",
        f"- result_action: {trace.get('result_action') or trace.get('action') or ''}",
        f"- confidence: {conf_str} (aggregated)",
        f"- confidence_label: {label}",
        f"- grounding_confidence: "
        f"{format(grounding, '.2f') if isinstance(grounding, (int, float)) else (grounding if grounding is not None else 'n/a')}",
        f"- agents_used: {', '.join(map(str, agents)) if agents else 'none recorded'}",
        f"- plan: {_plan_summary(trace.get('plan') or trace.get('orchestrator_plan'))}",
        f"- evidence_used: {trace.get('evidence_used')}",
        f"- grounded: {trace.get('grounded')}",
    ])

def _runtime_telemetry_text(limit: int = 8) -> str:
    """Real per-cycle telemetry from the log tables — agent_dispatches (per-agent
    timings/confidence) and runtime_events. This is the actual "raw metric
    breakdown / agent logs" for recent cycles, so ELI answers such requests from
    logged data instead of falsely claiming no logs exist. '' if nothing logged.
    """
    lines: list[str] = []
    try:
        from eli.cognition.agent_bus import recent_dispatches
        rows = recent_dispatches(limit=limit)
        if rows:
            lines.append(f"Recent agent-dispatch telemetry ({len(rows)} cycles, newest first):")
            for r in rows:
                agents = ", ".join(r.get("agents_used") or []) or "none"
                conf = r.get("confidence")
                conf_s = f"{conf:.2f}" if isinstance(conf, (int, float)) else "n/a"
                ms = r.get("elapsed_ms")
                ms_s = f"{ms:.0f}ms" if isinstance(ms, (int, float)) else "n/a"
                lines.append(
                    f"- action={r.get('action')} agents=[{agents}] "
                    f"confidence={conf_s} elapsed={ms_s} ok={r.get('ok')}"
                )
    except Exception:
        log.debug("suppressed exception", exc_info=True)
    try:
        from eli.runtime.evidence_ledger import recent_events
        evs = recent_events(limit=limit)
        if evs:
            lines.append("")
            lines.append(f"Recent runtime_events ({len(evs)}, newest first):")
            for e in evs:
                conf = e.get("confidence")
                conf_s = f" confidence={conf:.2f}" if isinstance(conf, (int, float)) else ""
                lines.append(
                    f"- [{e.get('event_type') or '?'}] action={e.get('action') or ''} "
                    f"source={e.get('source') or ''} outcome={e.get('outcome') or ''}"
                    f"{conf_s} request_id={e.get('request_id') or ''}"
                )
    except Exception:
        log.debug("suppressed exception", exc_info=True)
    return "\n".join(lines).strip()


def _recent_conversation_rows(engine: Any = None, limit: int = 12) -> list[Dict[str, Any]]:
    try:
        memory = getattr(engine, "memory", None)
        user_id = getattr(engine, "user_id", "default")
        if memory is not None and hasattr(memory, "get_recent_conversation"):
            rows = memory.get_recent_conversation(limit=int(limit), user_id=user_id)
            return [dict(row) for row in list(rows or [])]
    except Exception:
        log.debug("suppressed exception", exc_info=True)
    return []

def _meta_diagnostic_report(engine: Any, action: str, user_input: Any, intent: Dict[str, Any] | None, bus_result: Any = None, trace: Dict[str, Any] | None = None) -> Dict[str, Any]:
    recent_rows = _recent_conversation_rows(engine, limit=16)
    last_trace = trace or _last_trace(engine)
    report: Dict[str, Any] = {
        "ok": True,
        "action": action,
        "question": str(user_input or ""),
        "route": {
            "current_action": normalise_action(action),
            "intent_action": normalise_action((intent or {}).get("action")),
            "matched_by": ((intent or {}).get("meta") or {}).get("matched_by"),
            "allow_chat_without_evidence": ((intent or {}).get("meta") or {}).get("allow_chat_without_evidence"),
        },
        "last_trace": last_trace,
        "recent_turn_diagnostics": {},
        "bus": {
            "agents_used": list(getattr(bus_result, "agents_used", []) or []) if bus_result is not None else [],
            "aggregated_confidence": getattr(bus_result, "aggregated_confidence", None) if bus_result is not None else None,
            "confidence_label": getattr(bus_result, "confidence_label", None) if bus_result is not None else None,
            "action_result": getattr(bus_result, "action_result", None) if bus_result is not None else None,
        },
        "runtime_paths": runtime_paths(),
        "image_status": None,
    }

    try:
        from eli.runtime.diagnostic_patterns import recent_turn_diagnostics
        report["recent_turn_diagnostics"] = recent_turn_diagnostics(recent_rows)
    except Exception as exc:
        report["recent_turn_diagnostics"] = {"error": repr(exc)}

    needs_image_status = False
    text = str(user_input or "").lower()
    if any(word in text for word in ("image", "picture", "visual", "render")):
        needs_image_status = True
    try:
        dyn = report.get("recent_turn_diagnostics") or {}
        if dyn.get("dynamic_status_claims") or dyn.get("challenge_after_dynamic_status_claim"):
            needs_image_status = True
    except Exception:
        log.debug("suppressed exception", exc_info=True)

    if needs_image_status:
        try:
            from eli.runtime.evidence_ledger import status_evidence
            report["image_status"] = status_evidence(str(user_input or "image status"))
        except Exception as exc:
            report["image_status"] = {"ok": False, "error": repr(exc)}

    return report

def build_control_evidence(engine: Any, action: Any, args: Dict[str, Any] | None, user_input: Any, intent: Dict[str, Any] | None = None, bus_result: Any = None, trace: Dict[str, Any] | None = None) -> Dict[str, Any]:
    act = normalise_action(action)

    if act == "EXPLAIN_LAST_RESPONSE":
        prev = _last_trace(engine)
        header = _trace_header_line(prev)
        text = _trace_text(prev)
        if header:
            text = f"{header}\n\n{text}"
        # Attach real per-cycle telemetry (agent_dispatches timings + runtime_events) so "give me the
        # raw metric breakdowns / agent logs for that cycle" is answered from logged data. Without it
        # the evidence was just the trace summary, so ELI concluded it had "no logs" and made things up.
        telemetry = _runtime_telemetry_text()
        if telemetry:
            text = f"{text}\n\n{telemetry}"
        return {
            "ok": bool(prev) or bool(telemetry),
            "action": act,
            "content": text,
            "response": text,
            "report": prev,
            "evidence_source": "last_trace+telemetry",
        }

    if act == "META_DIAGNOSTIC":
        report = _meta_diagnostic_report(engine, act, user_input, intent, bus_result, trace)
        text = _json_block("Meta diagnostic evidence packet:", report)
        return {
            "ok": True,
            "action": act,
            "content": text,
            "response": text,
            "report": report,
            "evidence_source": "meta_diagnostic",
        }

    if act == "IMAGE_STATUS":
        try:
            from eli.runtime.evidence_ledger import status_evidence
            report = status_evidence(str(user_input or "image status"))
        except Exception as exc:
            report = {"ok": False, "error": repr(exc), "question": str(user_input or "")}
        text = _json_block("Image/status evidence packet:", report)
        return {
            "ok": bool(report.get("ok", True)),
            "action": act,
            "content": text,
            "response": text,
            "report": report,
            "evidence_source": "evidence_ledger",
        }

    if act == "SELF_UPDATE":
        report: Dict[str, Any] = {
            "ok": True,
            "action": act,
            "paths": runtime_paths(),
            "changed": {},
            "errors": [],
        }

        try:
            from eli.runtime.self_model_refresh import refresh_all_overlays_nonfatal, refresh_world_model_runtime
            overlay = refresh_all_overlays_nonfatal(reason="user_self_update")
            report["changed"]["overlays"] = overlay
            report["changed"]["capability_manifest"] = overlay.get("capability_manifest")
            report["changed"]["world_model_runtime"] = bool(refresh_world_model_runtime())
        except Exception as exc:
            report["ok"] = False
            report["errors"].append(repr(exc))

        evidence_payload = {
            "ok": bool(report.get("ok")),
            "action": act,
            "report": report,
        }
        text = compact_evidence_answer(act, evidence_payload)
        return {
            "ok": bool(report.get("ok")),
            "action": act,
            "content": text,
            "response": text,
            "report": report,
            "evidence_source": "self_model_refresh",
        }

    if act == "USER_IDENTITY_SUMMARY":
        try:
            from eli.runtime.live_introspection import build_report
            rep = build_report(act)
            text = str((rep or {}).get("content") or (rep or {}).get("response") or "")
            if text.strip():
                return {
                    "ok": True,
                    "action": act,
                    "content": text,
                    "response": text,
                    "report": (rep or {}).get("report") or {"source": "live_introspection"},
                    "evidence_source": "live_introspection",
                }
        except Exception:
            log.debug("suppressed exception", exc_info=True)
        try:
            from eli.runtime.personal_memory_surface import personal_memory_surface
            text = str(personal_memory_surface(user_input))
            return {
                "ok": True,
                "action": act,
                "content": text,
                "response": text,
                "report": {"source": "personal_memory_surface"},
                "evidence_source": "personal_memory_surface",
            }
        except Exception:
            log.debug("suppressed exception", exc_info=True)

    try:
        ar = getattr(bus_result, "action_result", None) if bus_result is not None else None
        if isinstance(ar, dict) and ar.get("ok") is True:
            text = str(ar.get("content") or ar.get("response") or ar.get("result") or "").strip()
            if text:
                return {
                    "ok": True,
                    "action": act,
                    "content": text,
                    "response": text,
                    "report": ar.get("report") or ar,
                    "evidence_source": "agent_bus.action_result",
                }
    except Exception:
        log.debug("suppressed exception", exc_info=True)

    try:
        from eli.execution.executor_enhanced import execute
        raw = execute(act, dict(args or {}))
        if isinstance(raw, dict):
            text = str(raw.get("content") or raw.get("response") or raw.get("result") or "").strip()
            if raw.get("ok") is True and text and "Unsupported executor action" not in text:
                return {
                    "ok": True,
                    "action": act,
                    "content": text,
                    "response": text,
                    "report": raw.get("report") or raw,
                    "evidence_source": "executor",
                }
    except Exception:
        log.debug("suppressed exception", exc_info=True)

    try:
        from eli.runtime.live_introspection import build_report
        live = build_report(act, str(user_input or ""))
        if isinstance(live, dict):
            text = str(live.get("content") or live.get("response") or "").strip()
            if live.get("ok") and text:
                return {
                    "ok": True,
                    "action": act,
                    "content": text,
                    "response": text,
                    "report": live.get("report") or live,
                    "evidence_source": "live_introspection",
                }
    except Exception:
        log.debug("suppressed exception", exc_info=True)

    fail = {
        "ok": False,
        "action": act,
        "error": "no_valid_control_evidence",
        "paths": runtime_paths(),
    }
    text = _json_block("control_action_evidence_failure", fail)

    return {
        "ok": False,
        "action": act,
        "content": text,
        "response": text,
        "report": fail,
        "evidence_source": "failure",
    }


_DYNAMIC_FALSE_CLAIMS = (
    "updated my model",
    "updating my model",
    "new settings include updating my model",
    "configured my environment",
    "no memory mapping",
    "no mmap",
    "mlock is being used",
    "no mlock",
    "python 3.12 is my interpreter",
    "i have undergone a self-update",
    "i've just completed a self-update process",
    "how can i assist you today",
    "i'd be happy to",
    "i will conduct",
    "i'll conduct",
    "i will perform",
    "i'll perform",
    "i will run",
    "i'll run",
    "let's start",
    "i'll report back",
    "i will report back",
    "once the audit is complete",
    "what specific information were you looking for",
    "what specific aspect",
    "please clarify",
    "if you need details, please specify",
    "you may need to ask eli directly",
    "i don't have information about a person named eli",
    "your state isn't felt or expressed",
    "feel free to ask",
    "let me know if",
)


# === ELI_PHASE19_CONTROL_TRUTH_LOCK_V1 ===
_ELI_PHASE19_LINE_CLAIM_RX = re.compile(
    r"\blines?\s+((?:\d+\s*(?:(?:,|/|-|and|or)\s*)?)+)",
    re.IGNORECASE,
)
_ELI_PHASE19_MUTATION_CLAIM_RX = re.compile(
    r"\b(?:"
    r"i(?:'|’)?ll\s+(?:delete|remove|fix|patch|edit|change|apply)"
    r"|i\s+will\s+(?:delete|remove|fix|patch|edit|change|apply)"
    r"|i(?:'|’)?ve\s+(?:deleted|removed|fixed|patched|edited|changed|applied)"
    r"|i\s+have\s+(?:deleted|removed|fixed|patched|edited|changed|applied)"
    r"|i\s+(?:deleted|removed|fixed|patched|edited|changed|applied)"
    r"|already\s+(?:deleted|removed|fixed|patched|edited|changed|applied)"
    r")\b",
    re.IGNORECASE,
)

def _eli_phase19_line_claims_supported(out: str, ev: str) -> bool:
    for match in _ELI_PHASE19_LINE_CLAIM_RX.finditer(str(out or "")):
        numbers = re.findall(r"\d+", match.group(1) or "")
        if numbers and any(num not in str(ev or "") for num in numbers):
            return False
    return True

def _eli_phase19_mutation_claim_supported(out: str, ev: str) -> bool:
    m = _ELI_PHASE19_MUTATION_CLAIM_RX.search(str(out or ""))
    if not m:
        return True
    phrase = re.sub(r"\s+", " ", m.group(0).lower()).strip()
    ev_low = re.sub(r"\s+", " ", str(ev or "").lower()).strip()
    return bool(phrase and phrase in ev_low)

# === END ELI_PHASE19_CONTROL_TRUTH_LOCK_V1 ===

# Evidence renders these under a machine-style key (n_gpu_layers, model_path, user_db) while
# prose uses the human phrase ("gpu layers"), so a plain substring check rejected correct answers
# on spelling. That's why these terms were blanket-exempted below, which also let the model state
# them with no evidence. Checking every known spelling closes that hole without false positives.
_CONCRETE_TERM_ALIASES: Dict[str, tuple] = {
    "context size": ("context size", "n_ctx", "context_size"),
    "gpu layers": ("gpu layers", "n_gpu_layers", "gpu_layers"),
    "batch size": ("batch size", "n_batch", "batch_size"),
    "cpu threads": ("cpu threads", "n_threads", "threads"),
    "model path": ("model path", "model_path"),
    "user database": ("user database", "user_db", "user.sqlite3"),
    "agent database": ("agent database", "agent_db", "agent.sqlite3"),
}


def output_violates_evidence(text: Any, evidence_text: Any = "") -> bool:
    out = str(text or "")
    ev = str(evidence_text or "")

    if not out.strip():
        return True

    stripped = out.strip()
    low = out.lower()
    ev_low = ev.lower()

    if stripped.endswith("?") and re.match(
        r"(?is)^\s*(who|what|when|where|why|how|do|does|did|is|are|can|could|should|would)\b",
        stripped,
    ):
        return True

    if any(p in low for p in _BAD_PHRASES):
        return True

    if any(p in low for p in _DYNAMIC_FALSE_CLAIMS):
        return True

    if "memory_entries" in ev_low and re.search(
        r"(?is)\b(?:does not provide|cannot provide|don'?t have)\b.{0,80}\b(?:specific count|count of memories|how many memories)\b",
        out,
    ):
        return True

    if (
        "memory records" in ev_low
        or "active user profile" in ev_low
        or "confirmed active-user" in ev_low
    ) and re.search(
        r"(?is)\b(?:don'?t|do not)\s+store\s+personal\b",
        out,
    ):
        return True

    if "memory records" in ev_low and re.search(
        r"(?is)\b(?:by design|no way for me to know)\b",
        out,
    ):
        return True

    if (
        "i am eli" in ev_low
        or '"name": "eli"' in ev_low
        or "'name': 'eli'" in ev_low
    ) and re.search(r"\byour (?:identity|persona)\b", low):
        return True

    for rx in _BAD_PATH_RX:
        for match in rx.findall(out):
            if str(match) not in ev:
                return True

    # If the answer mentions a concrete runtime parameter, the supporting value
    # must already exist in the evidence packet. This blocks polished guesses.
    concrete_terms = [
        "n_ctx", "context size", "gpu layers", "batch size", "cpu threads",
        "temperature", "mmap", "mlock", "model path", "provider",
        "user database", "agent database", "runtime snapshot",
    ]
    for term in concrete_terms:
        if term in low and term not in ev_low:
            aliases = _CONCRETE_TERM_ALIASES.get(term)
            if aliases and any(alias in ev_low for alias in aliases):
                continue
            return True

    # ELI_PHASE19_CONTROL_TRUTH_CHECKS_V1
    # Exact line references and claims of code mutation are not allowed unless
    # the deterministic evidence packet supports them.
    if not _eli_phase19_line_claims_supported(out, ev):
        return True
    if not _eli_phase19_mutation_claim_supported(out, ev):
        return True

    return False

NO_USABLE_EVIDENCE_TEXT = ("I couldn't find usable evidence for that in my logs or runtime, "
                           "so I won't guess at it.")


def compact_evidence_answer(action: str, evidence_result: Dict[str, Any]) -> str:
    act = normalise_action(action)
    report = evidence_result.get("report")
    content = str(evidence_result.get("content") or evidence_result.get("response") or "").strip()

    if act == "SELF_UPDATE" and isinstance(report, dict):
        paths = report.get("paths") or {}
        changed = report.get("changed") or {}
        errors = report.get("errors") or []
        overlay = changed.get("overlays") or {}
        manifest = changed.get("capability_manifest")
        lines = [
            "Self-update result:",
            f"- ok: {bool(report.get('ok'))}",
            f"- project_root: {paths.get('project_root', '')}",
            f"- model_path: {paths.get('model_path', '')}",
            f"- user_db: {paths.get('user_db', '')}",
            f"- agent_db: {paths.get('agent_db', '')}",
        ]
        if isinstance(manifest, dict):
            summary = manifest.get("summary") or manifest.get("changed")
            total = manifest.get("total")
            if summary:
                lines.append(f"- capability_manifest: {summary}")
            elif total is not None:
                lines.append(f"- capability_manifest: {total} capabilities")
        elif manifest:
            lines.append(f"- capability_manifest: {manifest}")
        lines.append(
            f"- world_model_runtime_refreshed: {bool(changed.get('world_model_runtime', False))}"
        )
        if overlay.get("ok"):
            po = overlay.get("persona_overlay") or {}
            pu = overlay.get("user_profile_overlay") or {}
            ui = overlay.get("user_info_snapshot") or {}
            refresh_bits = []
            if not po.get("skipped"):
                refresh_bits.append("persona overlay")
            if not pu.get("skipped"):
                refresh_bits.append("user profile overlay")
            if ui.get("refreshed"):
                refresh_bits.append("user-info snapshot")
            if refresh_bits:
                lines.append(f"- refreshed: {', '.join(refresh_bits)}")
            elif po.get("skipped") or pu.get("skipped"):
                lines.append("- overlays: checked (debounced — no rewrite needed)")
        if errors:
            lines.append(f"- errors: {errors}")
        lines.append(
            "Persona overlay, user profile overlay, user-info snapshot, capability "
            "manifest, and world-model runtime were refreshed from live state."
        )
        return "\n".join(lines)

    if act == "EXPLAIN_LAST_RESPONSE" and isinstance(report, dict):
        agents = report.get("agents_used") or report.get("agents") or []
        return "\n".join([
            "Last-response trace:",
            f"- request_id: {report.get('request_id', '')}",
            f"- route_action: {report.get('route_action') or report.get('intent') or report.get('action') or ''}",
            f"- result_action: {report.get('result_action') or report.get('action') or ''}",
            f"- confidence: {report.get('confidence') or report.get('aggregated_confidence') or ''}",
            f"- confidence_label: {report.get('confidence_label') or ''}",
            f"- agents_used: {', '.join(map(str, agents)) if agents else 'none recorded'}",
            f"- plan: {report.get('plan') or report.get('orchestrator_plan') or 'none'}",
            f"- evidence_used: {report.get('evidence_used')}",
            f"- grounded: {report.get('grounded')}",
        ])

    if content:
        return content

    # Plain words, never a JSON envelope: this string can be the reply the user reads.
    return NO_USABLE_EVIDENCE_TEXT

def finalise_control_result(engine: Any, user_input: Any, action: str, evidence_result: Dict[str, Any], trace: Dict[str, Any] | None = None, bus_result: Any = None, synthesized_text: Any = None) -> Dict[str, Any]:
    act = normalise_action(action)
    evidence_text = str(evidence_result.get("content") or evidence_result.get("response") or "").strip()
    compact = compact_evidence_answer(action, evidence_result)
    final_text = str(synthesized_text or "").strip()

    if output_violates_evidence(final_text, evidence_text + "\n" + compact):
        final_text = ""

    direct_evidence_actions = {
        "SELF_REPORT",
        "RUNTIME_STATUS",
        "GPU_STATUS",
        "REASONING_MODE_STATUS",
        "USER_IDENTITY_SUMMARY",
        "EXPLAIN_LAST_RESPONSE",
        "EXPLAIN_MEMORY_RUNTIME",
        "EXPLAIN_COGNITION_RUNTIME",
        # Returns full multi-paragraph mode descriptions from reasoning_modes.py —
        # must not be truncated by quick-mode GGUF synthesis (512 tok cap).
        "EXPLAIN_ALL_REASONING_MODES",
        "RUNTIME_AUDIT",
        "IMPORT_AUDIT",
        "GUI_RUNTIME_AUDIT",
        "RESOLVE_RUNTIME_PATHS",
        "MEMORY_STATUS",
        "COGNITION_STATUS",
        "FRONTIER_STATUS",
        "ELI_IDENTITY_AUDIT",
        "MEMORY_RECALL",
        "SELF_ANALYZE",
        "SELF_IMPROVE",
        "SELF_IMPROVEMENT_LOG",
        "SELF_UPDATE",
        "SELF_PATCH",
        "SELF_UPGRADE",
        "SELF_TEST",
        "EXAMINE_CODE",
        "EXPLAIN_FAILURE_LOG",
        "EXPLAIN_GGUF_DIAGNOSTICS",
        "EXPLAIN_LAST_FAILURE",
        # Gaze engine — executor returns status text directly, no GGUF pass.
        "GAZE_ENABLE",
        "GAZE_DISABLE",
        "GAZE_STATUS",
        "GAZE_CALIBRATE",
    }
    # Mode contract: quick passes synthesized_text="" so the compact deterministic evidence is the
    # answer (evidence-final by design). Non-quick modes (CoT/ToT/Self-C/Constitutional) run a
    # single-call control synthesis with the evidence as immutable ground truth, then the governor
    # validates. Synthesis that passes is the answer, compact is the fallback if it failed or was
    # empty.
    if act in direct_evidence_actions and not final_text:
        final_text = compact
    # Any other action with nothing synthesized (quick mode passes "" by design) answers
    # from its own evidence too. META_DIAGNOSTIC wasn't in the set above, so every
    # quick-mode one showed the user a JSON envelope (live, 2026-10-03).
    if not final_text and compact and compact != NO_USABLE_EVIDENCE_TEXT:
        final_text = compact

    # For control actions, do not let the output governor re-expand with generic chat.
    ok = bool(evidence_result.get("ok", False))
    if not final_text:
        ok = False
    agents = list(getattr(bus_result, "agents_used", []) or [])

    if not agents:
        source = str(evidence_result.get("evidence_source") or "executor")
        agents = ["introspection"] if "runtime" in source or "introspection" in source else [source]

    # Confidence: only the bus-aggregated value, with no synthetic fallback. If the bus produced no
    # measurement, label it 'unmeasured' rather than invent 0.96 from `ok` (that stub put a "very
    # high (0.96)" label on turns with no real agent evidence).
    raw_conf = getattr(bus_result, "aggregated_confidence", None)
    if raw_conf is None:
        confidence = None
        confidence_label = "unmeasured"
    else:
        confidence = float(raw_conf or 0.0)
        confidence_label = _confidence_label_full(confidence)

    meta = {
        "request_id": (trace or {}).get("request_id") if isinstance(trace, dict) else "",
        "route_action": action,
        "result_action": action,
        "confidence": confidence,
        "confidence_label": confidence_label,
        "agents_used": agents,
        "plan": getattr(bus_result, "orchestrator_plan", None) or "control_evidence_contract",
        "evidence_used": True,
        "grounded": True,
        "evidence_source": evidence_result.get("evidence_source"),
    }

    try:
        engine._last_request_meta = dict(meta)
        from eli.runtime.last_trace import save_last_trace
        save_last_trace(meta)
    except Exception:
        log.debug("suppressed exception", exc_info=True)

    try:
        if hasattr(engine, "_store_assistant_turn"):
            engine._store_assistant_turn(final_text)
    except Exception:
        log.debug("suppressed exception", exc_info=True)

    # Keep the structured `report` and full `meta` inside the envelope for telemetry and learning,
    # but make `content`/`response` always plain text so a caller that str()s the result still emits
    # the user-facing answer and not the whole envelope.
    if not final_text:
        final_text = NO_USABLE_EVIDENCE_TEXT

    return {
        "ok": ok,
        "action": action,
        "content": final_text,
        "response": final_text,
        "confidence": confidence,
        "confidence_score": confidence,
        "evidence_used": True,
        "grounded": True,
        "report": evidence_result.get("report"),
        "meta": {
            "reasoning": {
                "confidence": confidence,
                "grounded": True,
                "evidence_used": True,
            },
            "trace": trace or {},
            "control_contract": meta,
        },
        "trace": trace,
    }
