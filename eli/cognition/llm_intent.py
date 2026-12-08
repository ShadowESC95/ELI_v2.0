#!/usr/bin/env python3
"""Model-grounded intent resolver (local GGUF, model-agnostic).

This is the fallback that lets ELI *understand* a request the deterministic
router didn't match — instead of dropping to a blind chat that can't act (and
may hallucinate facts like the date). It is grounded in ELI's REAL action
catalogue (``SUPPORTED_ACTIONS``, the single source of truth), so the model can
only resolve to actions that actually exist, and it must answer CHAT for genuine
conversation. No per-phrase hardcoding: the model generalises from its own
toolset.
"""
import hashlib
import json
import re
from functools import lru_cache
import threading
from typing import Dict, Any, List

from . import gguf_inference

from eli.utils.log import get_logger
log = get_logger(__name__)

_cache: Dict[str, Any] = {}
_cache_lock = threading.Lock()
_CACHE_MAX = 256  # prevent unbounded growth

# Actions not offered to the model as intent targets: confirm/cancel/internal/no-op surfaces reached
# through dedicated flows. Derived by name, so the catalogue stays the single source of truth.
_INTERNAL_ACTIONS = frozenset({
    "CHAT", "NOOP", "ANSWER", "DIRECT_RESPONSE", "TEMPLATE", "SEQUENCE_STEP",
    "CONFIRM_CODE_FIX", "CANCEL_CODE_FIX", "CONFIRM_HABIT", "DECLINE_HABIT",
    "CONFIRM_PENDING_REMEDIATION", "CANCEL_PENDING_REMEDIATION",
    "PREPARE_REMEDIATION", "DIAGNOSE_WRAPPERS", "CHECK_CHRONAL_ALIGNMENT",
})


# Actions that change who ELI thinks the user is, how ELI itself is set up, its code, or the
# machine, or that erase data. They need the user to have said so (the router's exact phrases),
# never a model's guess: "Eli, can you not tell me who i am??" was guessed as PERSONA_LOCK_CLEAR,
# and the agent bus ran it before the turn was downgraded to chat.
_EXPLICIT_ONLY_ACTIONS = frozenset({
    "PERSONA_LOCK_SET", "PERSONA_LOCK_CLEAR", "PERSONA_REFRESH", "SET_USER_NAME", "SET_AI_MODE",
    "SET_VOICE", "SET_TONE", "CLEAR_TONE", "SET_COMMUNICATION_STYLE", "CLEAR_CHAT_HISTORY",
    "REMOVE_EVENT", "MEMORY_FORGET", "PLUGIN_INSTALL", "PLUGIN_UNINSTALL", "PLUGIN_ENABLE", "PLUGIN_DISABLE",
    "MCP_ADD", "MCP_REMOVE", "MCP_CALL", "SELF_PATCH", "SELF_UPDATE", "SELF_UPGRADE",
    "RUN_CMD", "SHELL_EXEC", "LORA_TRAIN", "TRAIN_VOICE", "WAKE_SET", "WAKE_ENROLL",
    "WAKE_TRAIN", "GAZE_CALIBRATE", "GAZE_CLICK", "GAZE_ENABLE", "GAZE_DISABLE",
    "PROACTIVE_START", "PROACTIVE_STOP",
})


def _catalogue() -> List[str]:
    """The live action catalogue, minus internal/confirm surfaces and explicit-only
    actions. Lazy import avoids a circular dependency at module load."""
    try:
        from eli.execution.executor_enhanced import SUPPORTED_ACTIONS
        acts = [a for a in SUPPORTED_ACTIONS
                if a not in _INTERNAL_ACTIONS and a not in _EXPLICIT_ONLY_ACTIONS]
        # stable, de-duplicated
        seen, out = set(), []
        for a in acts:
            if a not in seen:
                seen.add(a); out.append(a)
        return out
    except Exception:
        return []


def model_may_choose(action: Any) -> bool:
    """Whether a model may pick `action` on its own: it is in the catalogue the resolver offers
    (a real action, neither internal nor explicit-only). Asked before running any action a model
    proposed, the next tool of the orchestrator's ReAct loop or an alternative after a failure."""
    return str(action or "").strip().upper() in set(_catalogue())


def _catalogue_prompt_lines(catalogue: List[str]) -> str:
    """"NAME: description" per action, from the same curated map the capabilities
    doc renders from — bare names alone left near-neighbours (ANALYZE_PDF vs
    SUMMARIZE_FILE, FIX_FILE vs CODE_SOLVE) indistinguishable to the model."""
    try:
        from eli.tools.registry.capabilities_doc import _C
    except Exception:
        _C = {}
    lines = []
    for a in catalogue:
        desc = _C.get(a, (None, None, None))[1]
        lines.append(f"{a}: {desc}" if desc else a)
    return "\n".join(lines)


# A few diverse FORMAT examples (teach arg extraction + the CHAT default). These
# illustrate the output shape and generalise — they are not a per-phrase routing
# table. Kept short and cross-domain on purpose.
_FEW_SHOT = (
    '{"q":"what day is it","action":"DATE","args":{},"confidence":0.95}\n'
    '{"q":"set the volume to 40 percent","action":"VOLUME",'
    '"args":{"level":40},"confidence":0.95}\n'
    '{"q":"open the communication hub","action":"OPEN_COMMUNICATION_HUB",'
    '"args":{},"confidence":0.9}\n'
    '{"q":"solve /home/u/x.py","action":"CODE_SOLVE",'
    '"args":{"path":"/home/u/x.py"},"confidence":0.9}\n'
    '{"q":"what is in the note you just wrote","action":"LIST_NOTES",'
    '"args":{},"confidence":0.8}\n'
    '{"q":"i am so happy to be alive","action":"CHAT","args":{},"confidence":0.95}\n'
    '{"q":"good morning","action":"CHAT","args":{},"confidence":0.95}\n'
    '{"q":"hey eli","action":"CHAT","args":{},"confidence":0.95}\n'
    '{"q":"do you remember what we talked about last week","action":"MEMORY_RECALL",'
    '"args":{"query":"last week conversation topics"},"confidence":0.9}\n'
)


# backend without grammar support (Ollama, remote), so this stays model-agnostic.
_GRAMMAR_CACHE: Dict[str, Any] = {}


def _action_grammar(catalogue: List[str]):
    """A GBNF grammar admitting only {"action": <one of catalogue>, "args": {...},
    "confidence": <number>}. Cached per catalogue signature; None if unavailable."""
    if not catalogue:
        return None
    # Admit exactly what the resolver below accepts — the catalogue plus CHAT. Omitting
    # CHAT would make ordinary small talk unrepresentable and force every greeting to be
    # answered as a command.
    names = sorted(set(catalogue) | {"CHAT"})
    key = hashlib.sha1("|".join(names).encode()).hexdigest()
    if key in _GRAMMAR_CACHE:
        return _GRAMMAR_CACHE[key]
    grammar = None
    try:
        from llama_cpp import LlamaGrammar
        alts = " | ".join('"\\"%s\\""' % a for a in names)
        gbnf = (
            'root    ::= "{" ws "\\"action\\":" ws action ws "," ws "\\"args\\":" ws object'
            ' ws "," ws "\\"confidence\\":" ws number ws "}"\n'
            'action  ::= ' + alts + '\n'
            'object  ::= "{" ws ( string ":" ws value ("," ws string ":" ws value)* )? "}"\n'
            'value   ::= object | array | string | number | "true" | "false" | "null"\n'
            'array   ::= "[" ws ( value ("," ws value)* )? "]"\n'
            'string  ::= "\\"" ([^"\\\\] | "\\\\" ["\\\\/bfnrt])* "\\""\n'
            'number  ::= "-"? [0-9]+ ("." [0-9]+)?\n'
            'ws      ::= [ \\t\\n]*\n'
        )
        grammar = LlamaGrammar.from_string(gbnf, verbose=False)
    except Exception:
        log.debug("llm_intent: grammar unavailable — using free-text JSON", exc_info=True)
        grammar = None
    _GRAMMAR_CACHE[key] = grammar
    return grammar


# Canonical arg key -> names a model plausibly invents for it. The grammar constrains the action
# name, not `args`, so the model gave OPEN_APP {"app_name": ...} where the executor reads
# "name"/"app". Additive only: fill the canonical key if absent, never rename or drop.
_ARG_ALIASES: Dict[str, tuple] = {
    "name":    ("app_name", "application", "app", "program", "target", "title"),
    "path":    ("file_path", "filepath", "file", "directory", "folder", "dir", "location"),
    "query":   ("search_query", "search", "q", "topic", "question"),
    "message": ("text", "content", "body"),
    "level":   ("value", "amount", "percent", "percentage", "volume"),
    "url":     ("link", "address", "website", "site"),
    "command": ("cmd",),
    "device":  ("device_name",),
}


def normalize_args(args: Dict[str, Any]) -> Dict[str, Any]:
    """Fill in canonical arg names alongside whatever the model called them."""
    if not isinstance(args, dict) or not args:
        return args if isinstance(args, dict) else {}
    out = dict(args)
    for canonical, aliases in _ARG_ALIASES.items():
        if str(out.get(canonical) or "").strip():
            continue
        for alias in aliases:
            val = out.get(alias)
            if val is not None and str(val).strip():
                out[canonical] = val
                break
    # An app/file target is read as "target" by some effectors and "name" by
    # others; mirror whichever one we ended up with.
    if str(out.get("name") or "").strip() and not str(out.get("target") or "").strip():
        out["target"] = out["name"]
    return out


_SOCIAL_OPENER = re.compile(
    r"^\s*(?:good\s+)?(?:morning|afternoon|evening|night|hi|hey|hello|hiya|yo|howdy|sup)\b"
    r"|\b(?:(?:are\s+)?you\s+(?:back|there|awake|alive|up|ok|okay|alright|good|well)"
    r"|how\s+(?:are|r)\s+(?:you|ya|u)|how'?s\s+(?:it\s+going|the\s+head|you)"
    r"|what'?s\s+up|how\s+have\s+you\s+been)\b", re.I)
_ACTION_WORD = re.compile(
    r"\b(?:open|close|play|pause|stop|skip|set|search|find|look|show|read|start|turn|remind|"
    r"timer|alarm|volume|news|weather|file|folder|app|launch|send|create|write|make|delete|"
    r"install|run|check|fetch|download|summari[sz]e|translate|convert)\b", re.I)


def is_social_checkin(text: str) -> bool:
    """A greeting or how-are-you with nothing to act on. The resolver's catalogue prompt
    is ~3k tokens: "Afternoon Eli, you back to life yet?" spent 34 s in it before the
    reply even started (live, 2026-10-03, 35B MoE)."""
    t = " ".join(str(text or "").split())
    return (len(t.split()) <= 12 and bool(_SOCIAL_OPENER.search(t))
            and not _ACTION_WORD.search(t))


@lru_cache(maxsize=1)
def _catalogue_words() -> frozenset:
    """Every word in what ELI can do: the action names, what each does, how it is asked for."""
    try:
        from eli.execution.route_contracts import _GRAMMAR
        from eli.tools.registry.capabilities_doc import _C
    except Exception:
        return frozenset()
    words = set()
    for name, (_cat, desc, phrases) in _C.items():
        words.update(re.findall(r"[a-z]{3,}", " ".join([name.replace("_", " "), desc or "", *(phrases or [])]).lower()))
    return frozenset(words - _GRAMMAR - _SAID_OF_ANYTHING)


# In the catalogue's own example phrases ("good morning", "well done") and in any remark.
_SAID_OF_ANYTHING = frozenset("good well nice great fine one two get got see thing things way back right".split())


def shares_with_catalogue(text: str) -> bool:
    """Whether the message has a word in common with anything ELI can do."""
    known = _catalogue_words()
    return any(w in known or (w.endswith("s") and w[:-1] in known) for w in re.findall(r"[a-z]{3,}", str(text or "").lower()))


def is_plain_statement(text: str) -> bool:
    """Conversation, not a command: no question, and no sentence that tells ELI to do something
    (it starts with a command's verb, or is framed as a request). Nothing for an intent model to resolve.

    A message can lead with chat ("Sorry, been busy — here's my file [File: x.docx]")
    and still carry an attachment worth resolving; the first-word check alone missed
    this and skipped the resolver entirely, so the model never learned a file existed.

    A short message used to be resolved whatever it said: "doing well, good redemption bud"
    waited 24 s on a 35B model for the answer CHAT. It is resolved now only when it has a word in
    common with something ELI can do ("fire up spotify").
    """
    t = " ".join(str(text or "").split())
    if not t or "?" in t:
        return False
    if any(tag in t for tag in ("[Image:", "[File:", "[PDF:")):
        return False
    try:
        from eli.execution.router_enhanced import _attachment_marker_path
        if _attachment_marker_path(t):
            return False
    except Exception:
        pass
    from eli.runtime.command_splitter import is_request, sentences, starts_with_command
    if re.search(r"\bplease\b", t, re.I) or any(
            is_request(part) or starts_with_command(part, after_lead=True) for part in sentences(t)):
        return False
    return len(t.split()) >= 6 or not shares_with_catalogue(t)


def parse_with_llm(text: str) -> Dict[str, Any]:
    """Resolve a free-text request to one of ELI's real actions, or CHAT.

    Returns ``{"action", "args", "confidence"}``. The action is guaranteed to be
    a member of the live catalogue or ``CHAT`` (anything else is coerced to
    CHAT). Degrades to CHAT on any failure (e.g. model not loaded)."""
    text = str(text or "").strip()
    if not text:
        return {"action": "CHAT", "args": {"message": text}, "confidence": 0.5}

    # A real file marker is a structured, deterministic fact — don't spend a 199-way
    # LLM guess on it. Empirically the model confused this with ANALYZE_PDF/READ_FILE
    # regardless of prompt tuning; SUMMARIZE_FILE's own extension dispatch is what
    # actually gets it right (PDF/image/etc all redirect correctly from there).
    _tag_m = re.search(r"\[(?:Image|File|PDF):\s*(.+?)\]", text)
    _marker_path = _tag_m.group(1).strip() if _tag_m else None
    if not _marker_path:
        try:
            from eli.execution.router_enhanced import _attachment_marker_path
            _marker_path = _attachment_marker_path(text)
        except Exception:
            _marker_path = None
    if _marker_path:
        return {"action": "SUMMARIZE_FILE", "args": {"path": _marker_path},
                "confidence": 0.9, "meta": {"matched_by": "llm_intent.file_marker"}}

    catalogue = _catalogue()
    if not catalogue:
        return {"action": "CHAT", "args": {"message": text}, "confidence": 0.5}

    valid = set(catalogue) | {"CHAT"}
    try:
        system = (
            "You are ELI's intent resolver. Map the user's message to the single "
            "best matching action from the provided list, extracting any obvious "
            "arguments. If the message is conversation, an opinion, a feeling, a "
            "complaint, small talk, a greeting or salutation (e.g. 'morning', "
            "'good morning', 'hey'), or does not clearly map to an action, answer "
            "CHAT. Use ONLY action names from the list. Output ONE JSON object: "
            '{"action": <NAME or CHAT>, "args": {...}, "confidence": <0..1>}.'
            # The list and the examples are the same on every call, so they belong to the part of
            # the prompt whose model state is kept between calls (gguf_inference); only the
            # message is read anew. In the user turn they were read again each time (22-24 s on
            # a 35B model).
            + "\n\nACTIONS (choose exactly one, or CHAT):\n"
            + _catalogue_prompt_lines(catalogue)
            + "\n\nEXAMPLES (format only):\n" + _FEW_SHOT
        )
        prompt = f'USER: "{text}"\nJSON:'
        # Constrain the decoder to the live catalogue when the backend supports it, so the model
        # can't invent a capability or emit unparseable JSON. Without grammar support, fall through
        # to the free-text path below.
        _grammar = _action_grammar(catalogue)
        response = None
        if _grammar is not None:
            try:
                response = gguf_inference.chat_completion(
                    prompt, system=system, max_tokens=200, temperature=0.1,
                    grammar=_grammar,
                )
                log.debug("llm_intent: grammar-constrained decode over %d actions", len(catalogue))
            except TypeError:
                response = None  # backend does not accept a grammar kwarg
            except Exception as exc:
                # A stopped decode (llama.cpp's "aborted", code 2: ELI's own abort, as at shutdown) is not a grammar
                # failure: no traceback, and no second call that is stopped too; the caller says it in one line.
                if re.search(r"llama_decode returned 2\b", str(exc)):
                    raise
                log.debug("llm_intent: grammar decode failed — falling back", exc_info=True)
                response = None
        if response is None:
            response = gguf_inference.chat_completion(
                prompt, system=system, max_tokens=200, temperature=0.1,
            )

        # Tolerate markdown-fenced JSON (Phi-4 emits ```json, Qwen bare JSON) and leave enough
        # budget that long-arg JSON isn't cut off mid-object. Both made routing collapse to CHAT and
        # the model claim it ran the command.
        _resp = re.sub(r"```(?:json)?|```", " ", response or "")
        m = re.search(r"\{.*\}", _resp, re.DOTALL)
        if not m:
            return {"action": "CHAT", "args": {"message": text}, "confidence": 0.5}
        parsed = json.loads(m.group())
        action = str(parsed.get("action") or "CHAT").strip().upper()
        if action not in valid:
            action = "CHAT"
        args = parsed.get("args")
        if not isinstance(args, dict):
            args = {}
        args = normalize_args(args)
        try:
            conf = float(parsed.get("confidence", 0.6))
        except Exception:
            conf = 0.6
        conf = max(0.0, min(1.0, conf))
        if action == "MEMORY_RECALL":
            # A question about a period ("your exact memory over the past 3 days") is answered
            # by the chat path, which reads every turn and action in it. MEMORY_RECALL is a topic
            # search with no dates: live it returned a 25 September row for "past 3 days".
            try:
                from eli.cognition.query_planner import parse_window
                if parse_window(text):
                    action = "CHAT"
            except Exception:
                log.debug("window check failed", exc_info=True)
        if action in ("DATE", "TIME", "GET_DATE", "GET_TIME"):
            # The clock action answers with the date and nothing else; a question that also
            # asks "how many days ago was ..." needs chat (the router already declines it).
            try:
                from eli.cognition.query_planner import asks_date_arithmetic
                if asks_date_arithmetic(text):
                    action = "CHAT"
            except Exception:
                log.debug("date check failed", exc_info=True)
        if action == "CHAT":
            args = {"message": text}
        elif action == "MEMORY_RECALL" and not str(args.get("query") or "").strip():
            # Grammar allows {} but MEMORY_RECALL requires a query — use the user turn.
            args["query"] = text
        return {"action": action, "args": args, "confidence": conf,
                "meta": {"matched_by": "llm_intent.resolver"}}
    except Exception as e:
        log.debug(f"[LLM_INTENT] resolve failed: {e}")
        return {"action": "CHAT", "args": {"message": text}, "confidence": 0.5,
                "meta": {"matched_by": "llm_intent.failed"}}


def parse_cached(text: str) -> Dict[str, Any]:
    """Cached resolver (avoids re-inferring identical phrasings)."""
    key = str(text or "").strip().lower()
    with _cache_lock:
        if key in _cache:
            return _cache[key]
    result = parse_with_llm(text)
    with _cache_lock:
        if len(_cache) >= _CACHE_MAX:
            for k in list(_cache.keys())[: _CACHE_MAX // 2]:
                _cache.pop(k, None)
        _cache[key] = result
    return result
