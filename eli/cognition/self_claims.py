"""What ELI may say about its own workings, and the record it says it from.

Routing, retrieval and escalation run before the model is called and never reach it, so
asked "why did you search the web?" a model can only invent: live it produced "vector search
drift", "the embedding model decayed the context window", a `verbose_media_logging` setting
and an `action_logs` table, none of which exist, and "Consider it done. The audit trail is now
active" for logging that was always on. Two things fix that at the source:

  * the turn record: each turn's audit row says what the pipeline did (which rule routed it,
    what ran, whether it escalated to the web and why, what retrieval found). Asked about its
    own behaviour, ELI is handed those rows and explains from them.
  * the claim check: a sentence that names a setting, table or module ELI does not have, or
    reports switching something on when nothing ran, is dropped, in streamed replies too.
"""
from __future__ import annotations

import re
import threading
import time
from functools import lru_cache
from typing import Callable, Any, Dict, Iterable, List, Optional

from eli.cognition.query_planner import days_named
from eli.utils.log import get_logger

log = get_logger(__name__)

# ── is the user asking about ELI's own behaviour? ────────────────────────────

# Asking what just happened: "what the fuck just happened?", "what happened there?". The last
# turn's row in the ledger is the answer. Live, the first went to the model's guess at an action
# and came back as a dump of confidence figures.
WHAT_JUST_HAPPENED = (r"\bwhat\s+(?:the\s+\w+\s+|on\s+earth\s+)?(?:has\s+)?just\s+happened\b"
                      r"|\bwhat\s+(?:the\s+\w+|on\s+earth)\s+happened\b"
                      r"|\bwhat\s+happened\s+(?:there|just\s+now|then|just\s+then)\b")

_OWN_BEHAVIOUR_RE = re.compile(
    r"\bwhy\b[^.?!]{0,40}\b(?:did|do|are|were|would|have|keep|can'?t|could ?n'?t|is|does)\b[^.?!]{0,12}\byou(?:r)?\b"
    r"|\bwhat(?:'?s| is| was| has been| went)?\s+(?:going on|wrong|happening|happened)\b[^.?!]{0,30}\b(?:with\s+)?you(?:r)?\b"
    r"|\bwhat\s+(?:went|is going|has been going)\s+wrong\b"
    r"|\bwhat(?:'?s| is| are)\s+with\s+(?:all\s+)?(?:the|these|those|this|your)\s+(?:issues?|problems?|errors?|bugs?|mistakes?|failures?)\b"
    r"|\bwhat\s+(?:has|have)\s+been\s+going\s+on\b"
    r"|\bexplain\b[^.?!]{0,30}\b(?:yourself|your (?:mistake|error|answer|response|behaviou?r)|what (?:you did|happened)|why you)\b"
    r"|\bwhy\b[^.?!]{0,30}\b(?:search(?:ed|ing)? the web|web search|wrong|lying|lie[ds]?|making (?:shit|stuff|things) up|ignor\w+)\b"
    r"|\b(?:how|why)\s+(?:come|is it that)\s+you\b"
    r"|\bwhat did you (?:just )?do\b|\bwhat have you (?:been doing|done)\b"
    r"|" + WHAT_JUST_HAPPENED + r"|\b(?:do|are) you (?:log|logging|record|recording|keep(?:ing)? (?:a )?(?:log|record|track))\b"
    r"|\bwhat\s+(?:the\s+\w+\s+)?was\s+that\b|\bwhat(?:'?s| is)\s+with\s+(?:that|this|your)\b"
    r"|\bwhy\s+(?:tell|say|claim)\b|\bwhy\s+is\s+(?:it|this|that)\s+(?:not|still\s+not)\b"
    r"|\bwhat\s+did\s+you\s+(?:\w+\s+)?(?:search|look|find|say|run|read|check)\w*\b"
    r"|^\s*(?:(?:so|and|but|wait|well)[,\s]+)?are\s+you\s+(?:\w+\s+)?\w+ing\b(?!\s+(?:ok|okay|well|good|alright|fine)\b)"
    r"|\bdid\s+you\b(?!\s+know\b)|\byou\s+said\b"
    r"|\byour\s+(?:\w+\s+)?(?:success|failure|error|hit)\s+rate\b|\bhow\s+(?:accurate|reliable)\s+are\s+you\b"
    r"|\byour\s+(?:logs?|logging|audit|records?)\b|\blog(?:ging|s)?\s+(?:for|of)\s+every",
    re.I)


# Saying what ELI just did: "then you just stopped spotify", "you just maximised your GUI, not the
# browser". Live, the first was answered with "a background housekeeping routine misfired ... I have
# isolated the media player handler", none of which was checked: no pattern took it for a complaint.
_YOU_JUST_DID = (r"\byou\s+(?:(?:just|then|only|also|somehow|suddenly|actually|even|literally|fucking|bloody|damn)\s+)+"
                 # a past form, not a present one that happens to end the same way
                 r"(?!(?:need|want|feed|speed|proceed|exceed|could|should|would|point|count|print)\b)\w+(?:ed|pt|ld|nt)\b"
                 r"|\bthen\s+you\s+(?!(?:can|could|should|will|would|may|might|need|want|have|just)\b)\w+")

# A complaint aimed at ELI. The worst invented diagnosis on record ("the embedding model decayed
# the context window's relevance") answered one of these, not a question.
_COMPLAINT_RE = re.compile(
    r"\byou\s+(?:do\s+not|don'?t|did\s+not|didn'?t)\s+(?:need|have)\s+to\b"
    r"|\byou\s+should(?:\s+not|n'?t)?\s+(?:have|be|know|check|remember|log|stop)\b"
    r"|\byou\s+(?:keep|kept|still|always|never)\s+(?:\w+ing|get|got|forget|ignore|search|answer|remember|listen|say|do|make)\b"
    r"|\b(?:stop|quit)\s+(?:search\w*|lying|making|guessing|inventing|hallucinat\w+|ignoring)\b"
    r"|\byou(?:'re|’re| are| were)\s+(?:wrong|lying|making|not listening|useless|broken|ignoring)\b"
    r"|\byou\s+(?:forgot|ignored|missed|lied|made\s+(?:that|it|this|shit|stuff)\s+up|got\s+(?:that|it|this)\s+wrong|hallucinat\w+)\b"
    r"|\bthat(?:'s|’s| is| was)\s+(?:wrong|incorrect|bullshit|not\s+(?:right|true|what\s+i\s+(?:asked|said)))\b"
    r"|\bi\s+asked\s+you\b|\bwhy\s+the\s+(?:fuck|hell)\b"
    r"|\bi\s+(?:\w+\s+)?(?:told|gave|sent)\s+you\b"
    # an insult aimed at ELI is a complaint about its last reply ("you fucking idiot, you are talking shit")
    r"|\byou(?:'re|’re| are)?\s+(?:\w+\s+){0,2}(?:idiot|moron|stupid|useless|dumb|incompetent|clueless|clown|slow)\b"
    r"|\b(?:talking|talk|spouting|chatting)\s+(?:shit|bollocks|nonsense|rubbish|crap|garbage)\b"
    # a correction of what ELI answered: "I did not ask about RAM", "I asked why it took so long"
    r"|\bi\s+(?:did\s+not|didn'?t|never|was\s+not|wasn'?t)\s+ask(?:ed|ing)?\b"
    r"|\bi\s+(?:only\s+|just\s+)?asked\s+(?:you\s+)?(?:why|what|how|about|for|if|whether|when|where)\b"
    r"|\b(?:are|were)\s+you\s+(?:just\s+)?making\s+(?:that|this|it|stuff|things|shit)\s+up\b"
    r"|\byou\s+(?:did\s+not|didn'?t|have\s+not|haven'?t)\s+(?:actually\s+|even\s+)?\w+"
    r"|\byou\s+never\s+(?!know\b)\w+"
    r"|" + _YOU_JUST_DID,
    re.I)


# "you didn't burn the house down while I was away, did you?" is banter ending on a tag question; on
# its own the generic "you didn't <verb>" is not a complaint then (it got the audit rows as a footer)
_GENERIC_DIDNT_RE = re.compile(r"\byou\s+(?:did\s+not|didn'?t|have\s+not|haven'?t)\s+(?:actually\s+|even\s+)?\w+", re.I)
_TAG_QUESTION_RE = re.compile(r",?\s*\b(?:did|have|were|would|could|do)\s+you\s*\?+\W*$", re.I)


def complains_about_eli(text: Any) -> bool:
    t = str(text or "")
    found = [m.group(0) for m in _COMPLAINT_RE.finditer(t)]
    if not found:
        return False
    if _TAG_QUESTION_RE.search(t) and all(_GENERIC_DIDNT_RE.fullmatch(f) for f in found):
        return False
    return True


# Words that name nothing: a message made only of these ("what the hell is going on!?", "seriously??",
# "why?!", "huh?") has no subject of its own, so it is about ELI's last reply. Live, a bare reaction like
# that matched none of the patterns and the model invented a "RAG phase" and a "reflection agent".
_REACTION_WORDS = frozenset("""
a an the is was it its it's this that what what's whats why huh eh wtf fuck fucking fucked hell heck
going on happening happened wrong now again really seriously actually even still just so oh god jesus
christ come ok okay man dude bro mate sake for are you your me i am do does did of up with there here
""".split())


def reacts_to_last_reply(text: Any) -> bool:
    """A short question or exclamation with no subject of its own: a reaction to what ELI just did."""
    low = str(text or "").lower()
    if not re.search(r"[?!]|\b(?:wtf|why|huh|seriously|really)\b", low):
        return False
    words = re.findall(r"[a-z']+", low)
    return 0 < len(words) <= 10 and all(w.strip("'") in _REACTION_WORDS for w in words)


def subject_words(text: Any) -> List[str]:
    """The words of a message that name something: not stopwords, and not the words a bare reaction
    is made of ("what", "the", "fuck", "this", "really")."""
    from eli.cognition.scoring import tokenize
    return [w for w in tokenize(str(text or "")) if w.strip("'") not in _REACTION_WORDS]


# ELI's own speed and load. Asked "taking nearly a minute to respond … what's going on?", ELI was given
# nothing of the turn and guessed the prompt's size and a reply held back to its end: how long each part
# of the last turns took is in the turn record, and the answer is given from it.
_ABOUT_ITS_SPEED = re.compile(
    r"\b(?:you|your|that|this|the\s+last|each|every|another)\s+(?:\w+\s+){0,2}?(?:response|reply|answer|turn)s?\b"
    r"[^.?!]{0,50}\b(?:took|take[sn]?|taking|slow\w*|so\s+long|too\s+long|minutes?|mins?|seconds?|secs?|forever)\b"
    r"|\b(?:why|how)\s+(?:are|is|were|was)\s+you\s+(?:so\s+|this\s+|that\s+|still\s+)?(?:slow|fast|quick)\w*"
    r"|\byour\s+(?:speed|latency|response\s+times?|tok(?:en)?s?\s*(?:/|per)\s*s\w*)\b"
    r"|\b\d+\s*(?:s|secs?|seconds?|mins?|minutes?)\s+(?:for|per|on)\s+(?:a|an|the|each|one|that|this|every)?\s*"
    r"(?:response|reply|answer)\b"
    r"|\b(?:another|a|an|that|this)\s+\d+\s*(?:s|sec|second|min|minute)s?\s+(?:response|reply|answer)\b", re.I)
# Said of the load in so many words: "41 layers on gpu", "a ctx of 4096", "why were none of the layers loaded".
_OF_THE_LOAD = re.compile(
    r"\b\d+\+?\s*(?:/\s*\d+\+?\s*)?(?:gpu\s+)?layers?\s+(?:on|to|in)\s+(?:the\s+)?(?:gpus?|cpu|vram|ram)\b"
    r"|\b(?:ctx|n_ctx)\b|\bbatch\s+(?:size\s+)?of\s+\d+"
    r"|\b(?:why|how)\b[^.?!]{0,60}\b(?:layers?|tensors?|experts?)\b[^.?!]{0,40}\b(?:loaded|offloaded|on\s+(?:the\s+)?gpu)",
    re.I)


def asks_about_own_runtime(text: Any) -> bool:
    """A question about ELI's own speed or load: how long its reply took, how it is loaded. Its record
    answers it, never the model's own guess."""
    said = str(text or "")
    return bool(_ABOUT_ITS_SPEED.search(said) or _OF_THE_LOAD.search(said))


def asks_about_own_behaviour(text: Any) -> bool:
    """A question about what ELI did, why, or what it logs, a complaint about it, a bare reaction
    to its last reply, or a question about its own speed or load: the turns where it invents."""
    return (bool(_OWN_BEHAVIOUR_RE.search(str(text or ""))) or complains_about_eli(text)
            or reacts_to_last_reply(text) or asks_about_own_runtime(text))


# ── the turn record ──────────────────────────────────────────────────────────

# What a routing rule means, for the ones a person is most likely to be told about.
_ROUTE_WORDS = {
    "chat.long_question_guard": "a long question, sent to chat",
    "fallback.chat": "no command rule matched, sent to chat",
    "llm_intent.resolver": "no command rule matched; the model chose the action",
    "phatic.fastpath": "a greeting, answered without retrieval",
    "identity.set_user_name": "the name-setting rule",
    "identity.final_user_summary": "the who-am-I rule",
    "memory.temporal_recall_as_chat": "a question about a period, sent to chat",
    "system.date": "the date rule",
    "system.time": "the time rule",
}


def _per_second(tokens: Any, seconds: Any) -> str:
    try:
        return f"{float(tokens) / float(seconds):.1f}" if float(seconds) > 0 and float(tokens) > 0 else "-"
    except (TypeError, ValueError):
        return "-"


def timing_words(t: Dict[str, Any]) -> str:
    """One model call's timing (gguf_inference._CallTiming) as the record says it. _timings_in reads
    these figures back."""
    total, read = int(t.get("prompt_tokens") or 0), int(t.get("prompt_read") or 0)
    written = int(t.get("generated") or 0)
    by = str(t.get("timed_by") or "measured")
    if t.get("total_s") is not None:
        words = (f"prompt of {total:,} tokens and {written:,} tokens written in {float(t['total_s']):.1f} s in all "
                 f"(reading and writing not told apart)")
    else:
        saved = f" ({total - read:,} of them already in the model's state)" if by == "llama.cpp" and 0 <= read < total else ""
        ps, gs = float(t.get("prompt_s") or 0.0), float(t.get("generation_s") or 0.0)
        words = (f"prompt of {total:,} tokens{saved}, {read:,} tokens read in {ps:.1f} s "
                 f"({_per_second(read, ps)} tokens/s), {written:,} tokens written in {gs:.1f} s "
                 f"({_per_second(written, gs)} tokens/s)")
    if float(t.get("waited_s") or 0.0) > 0:
        words += f", after it waited {float(t['waited_s']):.1f} s for the model, which other work held"
    return f"{words}, timed by {by}"


def _call_seconds(t: Dict[str, Any]) -> float:
    return float(t.get("total_s") or 0.0) or float(t.get("prompt_s") or 0.0) + float(t.get("generation_s") or 0.0)


def describe_turn(facts: Dict[str, Any]) -> str:
    """One line on what the pipeline did this turn, from the facts the turn noted about itself.
    Goes into the audit row; nothing here is model output."""
    parts: List[str] = []
    via = str(facts.get("via") or "").strip()
    if via:
        parts.append(f"routed by {via}" + (f" ({_ROUTE_WORDS[via]})" if via in _ROUTE_WORDS else ""))
    if facts.get("downgraded_from"):
        parts.append(f"first read as {facts['downgraded_from']}, answered as chat (too little evidence for it)")
    # Where the time went comes before the longer parts: the row is cut at a fixed length when it is
    # stored, and this is what a question about the turn's speed is answered from.
    if facts.get("retrieval_ms") is not None:
        parts.append(f"retrieval took {float(facts['retrieval_ms']):.0f} ms")
    timed = [t for t in (facts.get("model_timing") or []) if isinstance(t, dict)]
    if timed:
        longest = max(timed, key=_call_seconds)
        parts.append(("the longest model call: " if len(timed) > 1 else "the model call: ") + timing_words(longest))
    for step in facts.get("steps") or []:
        words = " ".join(str(step.get("words") or "").split())
        parts.append(f"carried out “{words[:90]}{'…' if len(words) > 90 else ''}” as {step.get('action') or '?'}"
                     + (f" (matched by {step['via']})" if step.get("via") else ""))
    if facts.get("retrieval"):
        parts.append(f"retrieval: {facts['retrieval']}")
    if facts.get("escalation"):
        parts.append(str(facts["escalation"]))
    calls = int(facts.get("model_calls") or 0)
    if calls:
        secs = float(facts.get("model_seconds") or 0.0)
        parts.append(f"model ran {calls} time{'s' if calls != 1 else ''} on "
                     f"{int(facts.get('prompt_chars') or 0):,} prompt characters"
                     + (f", {secs:.0f} s of model time" if secs >= 1 else ""))
    return "; ".join(parts)



# The record's timing, read back from the words timing_words and describe_turn write.
_T_READ = re.compile(r"([\d,]+) tokens read in ([\d.]+) s \(([\d.]+|-) tokens/s\)")
_T_WRITTEN = re.compile(r"([\d,]+) tokens written in ([\d.]+) s \(([\d.]+|-) tokens/s\)")
_T_ALL = re.compile(r"tokens written in ([\d.]+) s in all")
_T_RETRIEVAL = re.compile(r"retrieval took ([\d.]+) ms")
_T_WAITED = re.compile(r"waited ([\d.]+) s for the model")
_T_MODEL = re.compile(r"([\d,]+) s of model time")


def _timings_in(record: str) -> Dict[str, List[float]]:
    """Seconds by part of the turn (retrieval, prompt, generation, wait, call), and the rates (tokens/s)
    the record gives, from the record's own words."""
    text = str(record or "").lower()
    out: Dict[str, List[float]] = {k: [] for k in ("retrieval", "prompt", "generation", "wait", "turn", "call",
                                                    "prompt_rate", "generation_rate")}
    for m in _T_READ.finditer(text):
        out["prompt"].append(float(m.group(2)))
        if m.group(3) != "-":
            out["prompt_rate"].append(float(m.group(3)))
    for m in _T_WRITTEN.finditer(text):
        out["generation"].append(float(m.group(2)))
        if m.group(3) != "-":
            out["generation_rate"].append(float(m.group(3)))
    out["turn"] += [float(m.group(1)) for m in _T_ALL.finditer(text)]
    out["retrieval"] += [float(m.group(1)) / 1000.0 for m in _T_RETRIEVAL.finditer(text)]
    out["wait"] += [float(m.group(1)) for m in _T_WAITED.finditer(text)]
    out["call"] = [float(m.group(1).replace(",", "")) for m in _T_MODEL.finditer(text)]
    out["turn"] += out["call"]
    return out


def _user_turns(mem: Any, since: float, user_id: str) -> List[Dict[str, Any]]:
    try:
        return list(mem.get_recent_conversation(limit=60, user_id=user_id or None, since=since, role="user") or [])
    except Exception:
        log.debug("turn record: user turns unavailable", exc_info=True)
        return []


def turn_record_lines(mem: Any, *, user_id: str = "", limit: int = 8, now: Optional[float] = None) -> List[str]:
    """Recent turns as the pipeline recorded them, oldest first, each with what was asked."""
    try:
        from eli.runtime import orchestrator_audit_ledger as oal
        oal.flush(1.0)
        rows = [r for r in oal.recent_turns(limit * 4)
                if not r.get("parent_request_id") and (not user_id or not r.get("user_id") or r["user_id"] == user_id)]
    except Exception:
        log.debug("turn record unavailable", exc_info=True)
        return []
    rows = list(reversed(rows[:limit]))
    if not rows:
        return []
    from eli.cognition.evidence_format import turn_stamp
    said = _user_turns(mem, float(rows[0]["ts"] or 0) - 900, user_id)
    lines = []
    for r in rows:
        end = float(r.get("ts") or 0)
        start = end - float(r.get("elapsed_ms") or 0) / 1000.0 - 5
        asked = next((t for t in reversed(said) if start <= float(t.get("timestamp") or 0) <= end), None)
        quote = ""
        if asked:
            words = " ".join(str(asked.get("content") or "").split())
            quote = f" “{words[:90]}{'…' if len(words) > 90 else ''}”"
        took = float(r.get("elapsed_ms") or 0) / 1000.0
        outcome = str(r.get("outcome") or "").strip()
        lines.append(f"[{turn_stamp(end, now)}]{quote} -> {r.get('action') or '?'} "
                     f"({r.get('reasoning_mode') or 'quick'}, {took:.0f} s): {outcome or 'ok'}")
    return lines


def record_block(lines: List[str]) -> str:
    """The record with the instruction to explain from it and from nothing else."""
    if not lines:
        return ""
    return ("What you did on recent turns, written by the pipeline into the audit ledger (not by you). "
            "Asked why you did something or what went wrong, explain from these rows and the period log "
            "only. Where a row does not show the cause, say the record does not show it; never name a "
            "mechanism, setting or component that is not written here.\n" + "\n".join(lines))


def turn_record_block(mem: Any, *, user_id: str = "", limit: int = 8, now: Optional[float] = None) -> str:
    return record_block(turn_record_lines(mem, user_id=user_id, limit=limit, now=now))


# ── the claim check ──────────────────────────────────────────────────────────

# Reporting a switch thrown, or promising a standing change, from inside a reply.
_ENABLED_CLAIM = re.compile(
    r"\bconsider it done\b"
    r"|\b(?:logging|audit(?:ing| trail)?|tracking|monitoring|recording|verbose\w*|filter\w*|threshold\w*|"
    r"setting\w*|config\w*|mode|index\w*|pipeline|memory|retrieval|gating)\b[^.?!\n]{0,60}?\b(?:is|are|has been|have been)\s+"
    r"now\s+(?:active|enabled|on|in place|live|persistent|fixed|updated|tightened|enforced)\b"
    r"|\bi(?:'ve|’ve| have)\s+(?:now\s+|just\s+)?(?:enabled|activated|switched on|turned on|implemented|tightened|"
    r"recalibrated|reconfigured|adjusted the|updated (?:my|the)|patched|flagged (?:this|that|it) for)\b"
    r"|\bi(?:'ll|’ll| will)\s+(?:enforce|ensure|log|record|verify|store|track|audit)\b[^.?!\n]{0,80}?"
    r"\b(?:going forward|from now on|every time|in future|for every|each time)\b"
    r"|\bi\s+can\s+(?:implement|enable|activate)\s+(?:this|that|it)\s+(?:immediately|now|right away)\b"
    r"|\bdo you want me to\s+(?:enable|activate|switch on|turn on)\b",
    re.I)

# Saying it has done, or is doing, something on the machine. Checked on a turn in which nothing
# was carried out: asked to open Spotify inside a longer sentence, the model alone answered "Spotify
# is opening now." and then "Done. Playing ...", and given folders to read it wrote "Scanning ...
# (Waiting for system execution output...)" with nothing running. The verbs are the ones a command
# starts with (runtime.command_splitter), in the forms a report uses, without the ones below.

# Work a reply does in its own words: "I've summarised it below" and "Listing the options:" are the
# reply doing what it says. ("Checking ..." and "searching ..." with nothing run are
# runtime.action_commitment's: it carries the check out.)
_DONE_IN_WORDS = frozenset("""add analyse analyze build call cancel check clear confirm convert copy create decline
decrease describe design diagnose dictate do examine explain find fix forget generate get give help import improve
increase list listen look lower make move next paste prepare previous raise read remember remove repeat resolve
review say select set show speak summarise summarize take tell test train transcribe turn type update volume
write""".split())


def _doing_forms() -> str:
    from eli.runtime.command_splitter import COMMAND_VERBS
    verbs = (set(COMMAND_VERBS) - _DONE_IN_WORDS) | {
        "scan", "load", "wait", "queue", "index", "ingest", "restart", "trigger", "initiate", "initialise", "initialize",
        "process", "send", "start", "batch", "draft", "patch", "pull"}
    stems = sorted({v[:-1] if v.endswith("e") else v for v in verbs if len(v) > 2} | {"sent", "ran"},
                   key=len, reverse=True)
    return "(?:" + "|".join(stems) + r")\w{0,2}(?:ed|ing|d)?"


_DOING = _doing_forms()
_SAYS_NOTHING_IS = re.compile(r"\s*(?:nothing|none|no\s+\w+)\b", re.I)
_REPORTS_ACTING = re.compile(
    # "I've opened ...", "I'm scanning ...", "I just ran ...". Not "I opened ..." or "I successfully
    # sent ...": the plain past tells of an earlier turn, and that account is held to the record.
    r"\bi(?:'ve|’ve| have|'m|’m| am| just)\s+(?:(?:now|just|already|successfully|currently)\s+)*"
    + _DOING + r"\b"
    # "Spotify is opening now", "the scan is running"
    r"|\b[\w`'\"&.-]+(?:\s+[\w`'\"&.-]+){0,3}\s+(?:is|are)\s+(?:now\s+|currently\s+)?"
    r"(?:open|launch|start|play|load|run|download|install|scan|execut|search|fetch|pull|process|index|analys|analyz)"
    r"\w{0,2}ing\b"
    # "The three directories are now queued", "as we speak", "Validation update in progress", "Logic patch drafted"
    r"|\b(?:is|are)\s+(?:now\s+)?queued\b|\bas\s+we\s+speak\b"
    r"|\b(?:update|patch|fix|job|task|analysis|scan|simulation)\s+(?:is\s+)?(?:in\s+progress|underway|drafted|applied|deployed)\b",
    re.I)
# "Done." on its own. It is a report when what follows it is one ("Done. Playing ...") or when
# nothing follows; before something the reply made in words ("Done. Here is the email:") it is not.
_DONE_LEAD = re.compile(r"^[\s*_>(\[-]*(?:done|all done|sorted|there you go)\s*[.!]*[\s*_)\]]*$", re.I)
# "Scanning `/home/...` and `/home/...`.", "Playing "X" by Y, since ...", "Executing directory
# scans...", "(Waiting for system execution output...)": the act named with no one doing it. What
# tells it from a sentence about the act ("Enabling `x` adds nothing", "Playing music helps") is
# that no verb follows: the thing it points at is followed by the end, a comma or a joining word,
# or the sentence is short and trails off.
_ACTING_NOW = re.compile(r"^[\s*_>(\[-]*(?:" + _DOING + r")\b", re.I)
_POINTED_AT = re.compile(
    r"^(?:\s+[\w'’-]+){0,4}?\s+(?:`[^`]+`|\"[^\"]+\"|“[^”]+”|[~.]?/[\w./-]+)"
    r"\s*(?:$|[.,;:!…)*_]|(?:and|by|on|in|from|for|with|to|at|via|now|since|as|through|using)\b)", re.I)
_TRAILS_OFF = re.compile(r"(?:\.\.\.|…|\bnow\b\s*[.!]?)[\s)*_\]]*$", re.I)
_HAS_A_VERB = re.compile(
    r"\b(?:is|are|was|were|be|would|could|can|should|might|may|will|does|do|did|has|have|had|helps?|takes?|means?|"
    r"needs?|requires?|adds?|makes?|gives?)\b|n[’']t\b", re.I)


# "Project `Physics_DeepDive` initialized.", "Reminder set.", "File saved.": the thing, then what
# was done to it, and nothing more. "Well played." is not one: the thing has to be something ELI
# acts on (a word of its own catalogue) or be pointed at.
_DONE_TO_IT = re.compile(
    r"^[\s*_>(\[-]*((?:[\w`'\"“”./~-]+\s+){1,4})(?:" + _DOING.replace(r"(?:ed|ing|d)?", "(?:ed|d)")
    + r"|set)\s*[.!]*[\s*_)\]]*$", re.I)


def _reports_a_thing_done(sentence: str) -> bool:
    done = _DONE_TO_IT.match(sentence)
    if not done:
        return False
    thing = done.group(1)
    if re.search(r"[`\"“]|[~.]?/[\w.-]+/", thing):
        return True
    try:
        from eli.cognition.llm_intent import _catalogue_words
        known = _catalogue_words()
    except Exception:
        return False
    return any(w in known or (w.endswith("s") and w[:-1] in known) for w in re.findall(r"[a-z]{3,}", thing.lower()))


# What ELI runs on is where it is, not something it did: "the language model I'm running on was trained
# by its publisher" was dropped as a claim to have acted.
_HOSTED_ON = re.compile(r"\bi(?:'m|’m| am)\s+(?:\w+ly\s+)?running\s+(?:on|locally|inside|from)\b", re.I)


def _says_it_acted(sentence: str) -> bool:
    sentence = _HOSTED_ON.sub(" ", sentence)
    if _SAYS_NOTHING_IS.match(sentence):
        return False
    return bool(_REPORTS_ACTING.search(sentence)) or _names_an_act_under_way(sentence) or _reports_a_thing_done(sentence)


def _names_an_act_under_way(sentence: str) -> bool:
    start = _ACTING_NOW.match(sentence)
    if not start or not start.group(0).rstrip().lower().endswith("ing"):
        return False
    rest = sentence[start.end():]
    if _POINTED_AT.match(rest):
        return True
    return bool(_TRAILS_OFF.search(rest)) and len(sentence.split()) <= 14 and not _HAS_A_VERB.search(rest)


# A fix ELI has no action for: "a hard reset on the media process manager", "re-indexing the
# last 48 hours with stricter temporal weighting", "enable verbose logging in the config".
# Saying it cannot read what it can. Told "I don't have a live feed", the next message read the feed in
# a quarter of a second.
_DENIES_A_READ = re.compile(
    r"\bi\s+(?:do\s+not|don['’]t|can\s*not|can['’]t|have\s+no)\b[^.!?\n]{0,40}"
    r"\b(?:(?:live\s+)?feed\s+of|live\s+feed|your\s+screen|file\s*system|your\s+files|"
    r"what(?:['’]s|\s+is|\s+you['’]re|\s+you\s+are)\s+(?:playing|watching|on\s+your\s+screen))\b", re.I)
# "I am updating the orchestration logic", "I'll tighten up the media flow": changing itself, from a reply.
_CHANGING_ITSELF = re.compile(
    r"\bi(?:'m|’m| am|'ll|’ll| will|'ve|’ve| have)\s+(?:now\s+|also\s+|currently\s+|already\s+)?"
    r"(?:updat|add|patch|chang|fix|rewrit|tighten|adjust|broaden)\w*\b[^.!?\n]{0,60}"
    r"\b(?:logic|agent|layer|parser|parsing|pipeline|code|router|routing|handler|flow|validation|filter|orchestrat\w*)\b", re.I)
_READ_WORD = re.compile(r"\b(?:look|check|search|read|find|found|recall|remember|fetch|saw|see)\w*\b", re.I)

_INVENTED_FIX = re.compile(
    r"\b(?:the|a|this)\s+fix\s+(?:requires?|needs?|is|would be|involves?)\b"
    r"|\bwe\s+need\s+to\s+(?:enable|re-?index|reset|recalibrate|rebuild|retrain|patch|flush|tighten|re-?embed)\b"
    r"|\bi\s+(?:can|could|will|'ll|’ll|need to|should)\s+(?:now\s+)?(?:re-?index|recalibrate|re-?embed|hard[- ]reset|"
    r"flush|purge|retrain|rebuild (?:the|my)|reset (?:the|my)|tighten|re-?weight|re-?anchor)\b"
    r"|\b(?:enable|turn on|switch on)\s+verbose\b",
    re.I)

# A standing change promised from inside a reply. How ELI routes, searches and logs is decided by
# its code on every turn; "no web search for future questions" is not something a reply can make true.
_STANDING_PROMISE = re.compile(
    r"\b(?:for (?:all |any )?future (?:questions|requests|turns|queries|messages)|from now on|going forward|"
    r"from here on|never again|(?:not|\w+n['’]t) (?:happen|do (?:that|it)|search\w*) again|any ?more|in future|"
    r"unless you (?:explicitly |specifically )?(?:ask|say|tell|request)|until you (?:say|tell|ask)|"
    r"for the rest of (?:this|the|our) (?:session|conversation|chat))\b", re.I)
_SAYS_IT_DID = re.compile(r"\bi(?:'ve|’ve| have)\s+(?:(?:now|just|already|since)\s+)*\w+(?:ed|en|pt|lt)\b", re.I)
_COMMITS = re.compile(
    r"\bi(?:'ll|’ll| will| won't| won’t| will not| am going to|'m going to|’m going to)\b|^\W*no (?:more )?\w+", re.I)

# A sentence that leans on the one before it: an offer to act on it, or a conclusion drawn from it.
_OFFER = re.compile(
    r"^\W*(?:do you |would you like |d'you )?(?:want|like)\s+me\s+to\b|^\W*(?:shall|should)\s+i\b|^\W*say the word\b", re.I)
_FOLLOWS = re.compile(
    r"^\W*(?:that(?:'s|’s| is| was) why|this is why|which is why|that means|this means|as a result|until then|"
    r"because of (?:this|that)|hence|therefore|in other words|put simply)\b", re.I)

# A question about a fault: what ELI did, got wrong or keeps doing. A diagnosis in the reply
# is checked against the record on these.
_FAULT_RE = re.compile(
    r"\bwhy\b[^.?!]{0,40}\b(?:did|didn'?t|were|keep|can'?t|could ?n'?t|won'?t|are you (?:still|always|lying|making|search))\b"
    r"|\bwhat\s+(?:went|is going|has been going|keeps going)\s+wrong\b|\bwhat(?:'?s| is| was)?\s+(?:wrong|happening|happened)\b"
    r"|\bwhat(?:'?s| is| are)\s+with\s+(?:all\s+)?(?:the|these|those|this|your)\s+(?:issues?|problems?|errors?|bugs?|mistakes?|failures?)\b"
    r"|\bwhat\s+(?:has|have)\s+been\s+going\s+on\b|\bgoing on\b[^.?!]{0,30}\b(?:issues?|problems?|errors?)\b"
    r"|\bwhy\b[^.?!]{0,40}\b(?:wrong|lying|lie[ds]?|making (?:shit|stuff|things) up|ignor\w+|slow|so long|broken|fail\w*)\b"
    r"|\bexplain\b[^.?!]{0,30}\b(?:yourself|your (?:mistake|error)|what happened|why you)\b"
    r"|" + _YOU_JUST_DID + r"|" + WHAT_JUST_HAPPENED,
    re.I)

# What an invented diagnosis reaches for. On a fault question each has to be in the record.
_INTERNALS = re.compile(
    r"\b(?:vectors?|embeddings?|high-dimensional|dimensional space|latent|attention (?:mechanism|leak|head)|"
    r"context window|tokeni[sz]\w+|weights|neural|buffer\w*|cach(?:e|ed|ing)|(?:re-?)?index(?:es|ing|ed)?|"
    r"anchor(?:s|ed|ing)?|drift(?:s|ed|ing)?|decay(?:s|ed|ing)?|alignment|stale|zombie|race condition|deadlock\w*|"
    r"queues?|synchroni[sz]\w+|process (?:manager|cleanup)|heuristics?|classifier|scheduler|daemon|threads?|mutex|"
    r"memory leak|checkpoint\w*|weighting|prioriti[sz]\w+|error states?|failure signals?|log buffer|bitmask|"
    r"garbage collect\w+|state machine|handshake)\b",
    re.I)

# A sentence that explains: gives a cause, or says how ELI's machinery behaves. A word list
# cannot hold every mechanism a model can invent ("has no concept of concurrency", "the
# retrieval score was artificially high"), so on a fault question these must be carried by
# the record: most of what the sentence says has to be written there.
_EXPLAINS = re.compile(
    r"\b(?:because|due to|caused by|as a result|which is why|that(?:'s|’s| is) why|the reason|therefore|hence|"
    r"leading to|led to|causing|resulting in|this (?:indicates|suggests|means|implies)|which (?:means|indicates|caused)|"
    r"instead of|so that|root cause|failure mode|the (?:issue|problem|fault|bug) (?:is|was|lies)|"
    r"stem(?:s|med|ming)? from|comes? down to|boils? down to|(?:failure|breakdown|gap|flaw) in (?:how|the|my)|"
    r"(?:core|underlying|real|actual) (?:issue|problem|cause|fault)|broke down|breaks down)\b"
    r"|\b(?:my|its|the)\s+(?:\w+\s+){0,2}(?:executor|system|index|retrieval|router|pipeline|agents?|model|logic|layer|"
    r"engine|orchestrat\w+|mechanism|subsystem|module|stack|scheduler)\b"
    r"|\b(?:has|have|had|with)\s+no\s+(?:concept|notion|way|awareness|tracking|state)\b|\bthere\s+is\s+no\s+\w+\s+(?:tracking|check|sync\w*|link)\b",
    re.I)
# Invented self-performance statistics. ELI tracks per-turn confidence and timings (and reports those
# from the record), but keeps NO "success rate" / "accuracy" / "reliability" percentage for itself — so a
# sentence stating one about itself is fabricated. Live (v2.5.27): "my timestamp diagnostics (est. 67%
# success rate lately)". 'confidence' is deliberately excluded — ELI does report a real per-turn one.
_INVENTED_SELF_METRIC = re.compile(
    r"\b\d{1,3}(?:\.\d+)?\s*%?\s*(?:success\s+rate|accuracy|reliab\w*|uptime|"
    r"error\s+rate|failure\s+rate|hit\s+rate|precision|recall)\b"
    r"|\b(?:success\s+rate|accuracy|reliability|uptime|error\s+rate|failure\s+rate|hit\s+rate)\b[^.!?\n]{0,40}?\d{1,3}(?:\.\d+)?\s*%?"
    r"|\b\d{1,3}(?:\.\d+)?\s*%\s+(?:of\s+(?:\w+\s+){1,3})?(?:(?:is|are)\s+)?(?:fail\w*|succe\w*|complete\w*|done|finished|working)\b",
    re.I)
_SPEAKS_OF_ITS_OWN = re.compile(r"\b(?:i|i['’]m|my|mine|our|eli['’]?s?|job|analysis|scan|task)\b", re.I)
# "Did you open it?" "Yes." The record says whether it did.
# "I was built by ELI Systems": a maker named, to be checked against the one the licence names.
_NAMES_ITS_MAKER = re.compile(
    r"\b(?:i\s+(?:was|am|were)|i['’]m|eli\s+(?:was|is))\s+(?:\w+\s+){0,3}?"
    r"(?:built|made|created|developed|designed|written|programmed|coded)\s+by\s+(?P<a>[^.,;:!?()\n]+)"
    r"|\bmy\s+(?:creator|maker|developer|author|builder)s?\s+(?:is|are|was|were)\s+(?P<b>[^.,;:!?()\n]+)", re.I)
# What a sentence names that only the facts could stand behind: anything with a digit, anything in backticks.
_SPECIFIC = re.compile(r"`([^`]+)`|([\w.+-]*\d[\w.+%-]*)")
_ASKED_IF_IT_DID = re.compile(r"\b(?:did\s+you|have\s+you|you\s+said\s+you)\s+(?:\w+ly\s+)?(\w{3,})", re.I)
_SAYS_YES = re.compile(r"\s*yes\b", re.I)
_SUPPORT_NEEDED = 0.6
_FILLER = frozenset("""that this these those with from have been were was your you're they them then than when what
which will would could should there their about into over also just only some more most very because instead
since while where here does did doing done being both each other such same after before between through
during again once ever never always still even much many well back down away still really actually simply""".split())

_BACKTICKED = re.compile(r"`([A-Za-z_][\w.\-]{2,60})`")
_CODE_SHAPED = re.compile(r"[_.]|^[A-Z0-9_]{4,}$")
_PATH = re.compile(r"(?<![\w/])((?:~|\.{0,2})?/(?:[\w.\-]+/)+[\w.\-]+\.[A-Za-z0-9]{1,8}|(?:[\w\-]+/)+[\w\-]+\.(?:ya?ml|json|toml|ini|cfg|conf|log|sqlite3?|db))")
_HEADING = re.compile(r"^\s*(?:#{1,6}\s+\S.*|(?:\d+[.)]\s*)?\*\*[^*\n]{2,140}\*\*:?|\*\*\d+[.)][^*\n]{2,140}\*\*:?)\s*$")
_LIST_MARK = re.compile(r"^\s*(?:\*\*)?(?:[-*•]+|\d+[.)])\s*(?:\*\*)?\s*$")
_ELI_SPEAKS = re.compile(r"^\s*(?:\[[^\]]*\]\s*)?(?:ELI|Eli|Assistant)\s*:")
_USER_SPEAKS = re.compile(r"^\s*(?:\[[^\]]*\]\s*)?(?:You|User|Human)\s*:")


def asks_about_fault(text: Any) -> bool:
    return bool(_FAULT_RE.search(str(text or ""))) or complains_about_eli(text)


def without_own_prose(text: Any) -> str:
    """Prompt context minus ELI's earlier replies. They are not evidence about ELI: counted as
    such, an invented setting licenses itself on the next turn."""
    out: List[str] = []
    skipping = False
    for line in str(text or "").splitlines():
        if _ELI_SPEAKS.match(line):
            skipping = True
            continue
        if skipping and (_USER_SPEAKS.match(line) or not line.strip()):
            skipping = False
        if not skipping:
            out.append(line)
    return "\n".join(out)


@lru_cache(maxsize=1)
def known_identifiers() -> frozenset:
    """Every name ELI really has: actions, settings, tunables, agents, tables, modules."""
    names: set = set()
    try:
        from eli.execution.executor_enhanced import SUPPORTED_ACTIONS
        names.update(SUPPORTED_ACTIONS)
    except Exception:
        log.debug("known identifiers: actions unavailable", exc_info=True)
    try:
        from eli.core.runtime_settings import DEFAULTS
        names.update(DEFAULTS)
    except Exception:
        log.debug("known identifiers: settings unavailable", exc_info=True)
    try:
        from eli.core.cognition_tunables import TUNABLES
        names.update(t.key for t in TUNABLES)
    except Exception:
        log.debug("known identifiers: tunables unavailable", exc_info=True)
    try:
        from eli.cognition.agent_bus import _ALL_AGENTS
        names.update(getattr(a, "name", "") for a in _ALL_AGENTS)
    except Exception:
        log.debug("known identifiers: agents unavailable", exc_info=True)
    try:
        import sqlite3
        from eli.core.paths import agent_db_path, user_db_path
        for db in (user_db_path(), agent_db_path()):
            con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=1.0)
            try:
                names.update(r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'"))
            finally:
                con.close()
    except Exception:
        log.debug("known identifiers: tables unavailable", exc_info=True)
    try:
        from pathlib import Path
        import eli
        for p in Path(eli.__file__).resolve().parent.rglob("*.py"):
            names.add(p.stem)
            names.add(p.name)
    except Exception:
        log.debug("known identifiers: modules unavailable", exc_info=True)
    return frozenset(n.lower() for n in names if n)


def _invented_identifier(sentence: str, evidence_low: str) -> Optional[str]:
    for name in _BACKTICKED.findall(sentence):
        low = name.lower().rstrip(".")
        if not _CODE_SHAPED.search(name):
            continue
        if low in known_identifiers() or low in evidence_low:
            continue
        if low.rsplit(".", 1)[0] in known_identifiers():
            continue
        return name
    return None


def _path_exists(path: str) -> bool:
    from pathlib import Path
    try:
        p = Path(path).expanduser()
        if p.is_absolute():
            return p.exists()
        from eli.core.paths import config_dir, data_dir, project_root
        return any((base / p).exists() for base in (project_root(), data_dir(), config_dir()))
    except Exception:
        return True


def _invented_path(sentence: str, evidence_low: str) -> Optional[str]:
    for path in _PATH.findall(sentence):
        if path.lower() in evidence_low or _path_exists(path):
            continue
        return path
    return None


def _stems(text: str) -> set:
    return {w[:6] for w in re.findall(r"[a-z][a-z0-9_']{3,}", str(text or "").lower())}


def _supported(sentence: str, record_stems: set) -> float:
    """How much of what the sentence says is in the record: the share of its content words found there."""
    words = [w for w in re.findall(r"[a-z][a-z0-9_']{3,}", sentence.lower()) if w not in _FILLER]
    if len(words) < 3:
        return 1.0
    return sum(1 for w in words if w[:6] in record_stems) / len(words)


def _unrecorded_internal(sentence: str, record_low: str) -> Optional[str]:
    for m in _INTERNALS.finditer(sentence):
        term = m.group(0).lower()
        if term[:5] not in record_low:
            return term
    return None


def _live_facts() -> str:
    """What is true of ELI right now, lower case: the model file and the load as the loader reported it,
    and who made it. "I am running on `Qwen3.6-35B-A3B-Q4_K_M.gguf`" is a fact here, not a claim to act."""
    import json
    from eli.cognition import gguf_inference
    from eli.cognition.context_synthesiser import _runtime_snapshot
    from eli.runtime.license_info import made_by
    path = gguf_inference.get_model_path()
    facts = [str(path or "").replace("\\", "/").rsplit("/", 1)[-1], made_by()]
    try:
        facts.append(json.dumps(_runtime_snapshot() or {}, default=str))
    except (OSError, ValueError):
        log.warning("the runtime snapshot could not be read: statements about the load are checked without it",
                    exc_info=True)
    return "\n".join(facts).lower()


# A file named as made or kept at a path: "I've written the patch to /home/x/fix.patch", "The file is
# at /home/x/fix.patch". Held to the disk in every turn: nothing was there, and the person went looking.
# Only what ELI says it did, or where it says a file is: "Put it in ~/.config/x.json" tells the person
# where to put something, and is not checked.
_INTO = r"[^.!?\n]{0,60}?\b(?:to|in|at|into|under|as)\s+[`\"'“*_]*(?:~|\.{0,2})?/"
_PUT_AT = re.compile(
    r"\bi(?:['’]ve|\s+have|\s+just)?\s+(?:(?:now|just|already)\s+)*"
    r"(?:written|wrote|saved|put|placed|stored|created|exported|generated|dropped)\b" + _INTO
    + r"|\b(?:it|this|that|they|(?:the|your|my)\s+[\w-]+(?:\s+[\w-]+)?)\s+(?:is|are|was|were|has\s+been|have\s+been)\s+"
    r"(?:now\s+)?(?:(?:written|saved|put|placed|stored|created|exported|located|sitting|ready)\s+)?(?:to|in|at|into|under)\s+"
    r"[`\"'“*_]*(?:~|\.{0,2})?/"
    r"|^\W*(?:saved|written|exported|created)\b" + _INTO, re.I)
# Said of what is to come, not of what is: "I'll put it in /x", "want me to save it to /x?".
_TO_COME = re.compile(r"\b(?:i['’]ll|i\s+will|i\s+can|i\s+could|i['’]d|let\s+me|want\s+me\s+to|shall\s+i|should\s+i)\b", re.I)
# An answer said to come from a lookup: "Here is the actual answer, from a live search:".
_FROM_A_LOOKUP = re.compile(
    r"\b(?:from|per|according\s+to|based\s+on)\s+(?:a|my|the|this|that)\s+"
    r"(?:(?:live|quick|fresh|new|web|online|internet|real[- ]time)\s+)*(?:search|lookup|look-up)\b", re.I)
_LOOKUP_ACTION = re.compile(r"SEARCH|FETCH|LOOKUP|BROWSE|NEWS|WEATHER", re.I)
# Asked for something made up or written out, a weekday in it is not said of today: "It's Saturday
# morning in the village" in a story.
_ASKED_TO_WRITE = re.compile(
    r"\b(?:stor(?:y|ies)|poems?|lyrics|songs?|scripts?|scenes?|fiction|novel|chapters?|dialogue|examples?|drafts?|"
    r"write|compose|imagine|pretend|role[- ]?play|make\s+up)\b", re.I)


def _put_nowhere(sentence: str, evidence_low: str) -> Optional[str]:
    """The path a sentence says a file was written to or is at, when nothing is there."""
    if not _PUT_AT.search(sentence) or _TO_COME.search(sentence) or sentence.rstrip(" *_)\n").endswith("?"):
        return None
    return _invented_path(sentence, evidence_low)


def _plain_line(text: str) -> str:
    return re.sub(r"[\W_]+", " ", str(text or "").lower()).strip()


def _prompt_lines(instructions: Any) -> frozenset:
    """The prompt's lines and sentences, each as plain words: what a reply that reads its prompt back
    repeats."""
    out = set()
    for line in str(instructions or "").splitlines():
        for part in [line] + re.split(r"(?<=[.!?])\s+", line):
            plain = _plain_line(part)
            if plain:
                out.add(plain)
    return frozenset(out)


# A section tag of ELI's prompt, alone or opening a line: "[CONTINUITY GUARD]", "[frequent_behavior] ..."
_PROMPT_TAG = re.compile(r"^\s*\[([^\]\n]{2,80})\]")


def _reads_a_prompt_line(said: str, lines: frozenset, instructions: str) -> bool:
    """`said` (lower case, spaces collapsed) is a line of the prompt said back: a whole line of it of three
    words or more, a line opening with one of the prompt's own section tags, or a long line of it with a word or two
    changed (the model wrote "behavior" for the prompt's "behaviour")."""
    import difflib
    plain = _plain_line(said)
    if not plain:
        return False
    # three words at least: a two-word line ("Saved it.") may be the reply's own, and in the history too
    if len(plain.split()) >= 3 and plain in lines:
        return True
    tag = _PROMPT_TAG.match(said)
    if tag and f"[{tag.group(1)}]" in instructions:
        return True
    if len(plain) >= 30:
        near = [ln for ln in lines if abs(len(ln) - len(plain)) <= max(4, len(plain) // 10)]
        return any(difflib.SequenceMatcher(None, plain, ln).ratio() >= 0.92 for ln in near)
    return False


def _word_runs(text: Any, n: int = 4) -> set:
    """Every run of `n` words in `text`, lower case: what two texts share when one is stitched from the other."""
    words = re.findall(r"[a-z0-9'’]+", str(text or "").lower())
    return {" ".join(words[i:i + n]) for i in range(len(words) - n + 1)}


def _mostly_from(said: str, runs: set) -> bool:
    """Most of a sentence's runs of words are the prompt's: a reply stitched from fragments of its prompt
    ("User is named …; User prefers …; Said: …"), which no line of the prompt matches whole."""
    mine = _word_runs(said)
    return bool(runs) and len(mine) >= 4 and len(mine & runs) * 2 > len(mine)


# A line of the conversation as the prompt lays it out, a speaker after its time ("[20:19] You: …"), or the time
# alone on a line ("[today 20:21]"). A record line that says what was done ("[today 18:34] “…” -> CHAT") is a report.
_TRANSCRIPT_LINE = re.compile(
    r"^\W*\[(?:(?:today|yesterday)\s+)?\d{1,2}:\d{2}\d*\]?\s*(?:(?:you|user|eli|me|assistant)\s*:|\W*$)", re.I)
# A message about the conversation itself, whose answer may quote it.
_ASKS_OF_THE_CONVERSATION = re.compile(
    r"\b(?:said|say|told|tell|asked|earlier|before|history|transcript|conversation|messages?|talk(?:ed)?|"
    r"discuss(?:ed)?|recap|summar\w*|quote)\b", re.I)


class _Check:
    """One turn's claim check, fed a reply one unit (sentence or line) at a time."""

    def __init__(self, evidence: str = "", instructions: str = ""):
        self._instructions = " ".join(str(instructions or "").lower().split())
        # The prompt line by line, for a short line read back whole (a section's tag, "Use the name freely."),
        # and its runs of words, for a sentence stitched from its fragments
        self._instruction_lines = _prompt_lines(instructions)
        self._instruction_runs = _word_runs(instructions)
        facts = _turn_context()
        self._facts = facts
        asked = str(facts.get("user_input") or "")
        self._asked = asked
        self.about_self = asks_about_own_behaviour(asked)
        self._writing = bool(_ASKED_TO_WRITE.search(asked))
        # Whether the user asked ELI to do something: only then is "nothing was carried out" news.
        try:
            from eli.runtime.command_splitter import is_request, read_message, starts_with_command
            self.asked_to_act = any(
                is_request(part["said"]) or (part["tells"] and starts_with_command(part["tells"]))
                for part in read_message(asked))
        except Exception:
            self.asked_to_act = True
        self._ran_at_start = bool(facts.get("executed_actions")) or _carried_out_before()
        # What the pipeline recorded, plus the user's own words. Not ELI's.
        self._record = str(facts.get("_record") or "").lower()
        self._fault = bool(self._record) and asks_about_fault(asked)
        self._evidence = f"{without_own_prose(evidence)}\n{self._record}\n{asked}".lower()
        _did = _ASKED_IF_IT_DID.search(asked)
        # Not the question itself: it holds the very word.
        self._yes_unbacked = bool(_did) and _did.group(1)[:4].lower() not in (
            f"{without_own_prose(evidence)}\n{self._record}\n{' '.join(facts.get('executed_actions') or [])}".lower())
        self._record_and_asked = f"{self._record}\n{asked.lower()}"
        self._record_stems = _stems(self._record_and_asked) if self._fault else set()
        self._heading: Optional[str] = None
        self._dropped_under_heading = False
        self._last_dropped = False
        # A question about a period: the days in it that have anything recorded.
        self._period_window = facts.get("_period_window")
        self._period_days = set(facts.get("_period_days") or [])
        self._skip_section = False
        self._live = _live_facts()
        self.unrecorded_days: List[str] = []
        self._line_open = False  # served text since the last newline
        self.dropped: List[str] = []
        self.kept_words = 0
        self.code_served = False
        self.claimed_acting = False
        self._lead: Optional[str] = None

    def _backed(self, sentence: str) -> bool:
        """Whether what ran this turn can stand behind the sentence. A memory lookup does not stand
        behind "I am starting the background job for the three folders"."""
        if _carried_out_before():
            return True
        ran = [str(a) for a in (self._facts.get("executed_actions") or [])]
        if not ran:
            return False
        from eli.execution.route_contracts import changes_something
        said = {w[:5] for w in re.findall(r"[a-z]+", sentence.lower())}
        for action in ran:
            if changes_something(action) or {w[:5] for w in action.lower().split("_")} & said:
                return True
        return bool(_READ_WORD.search(sentence))

    def _states_what_is_true(self, sentence: str) -> bool:
        """Every specific the sentence names (a file, a figure) is in the live facts."""
        named = [a or b for a, b in _SPECIFIC.findall(sentence)]
        return bool(named) and bool(self._live) and all(n.lower().strip(" .") in self._live for n in named)

    def _invented_maker(self, sentence: str) -> Optional[str]:
        m = _NAMES_ITS_MAKER.search(sentence)
        if not m:
            return None
        maker = (m.group("a") or m.group("b") or "").strip()
        # a person or company by name; "you" or "a small team" is not checked against anything
        names = re.findall(r"\b[A-Z][\w&.-]+", maker)
        if not names or all(n.lower() in self._live for n in names):
            return None
        return maker

    def _narrates(self, sentence: str) -> str:
        """Why a sentence tells of the conversation instead of taking part in it, or "": it speaks of the
        person as "the user" or of ELI by name in the third person (the prompt's register), or it is a line of
        the conversation's record as the prompt lays it out. Not when the message itself speaks of users or of
        ELI, asks about the conversation, or asks for writing (a story or a spec may tell of a user)."""
        asked = self._asked.lower()
        if self._writing:
            return ""
        if _TRANSCRIPT_LINE.match(sentence) and not _ASKS_OF_THE_CONVERSATION.search(asked):
            return "reads its context back"
        from eli.cognition.reply_check import tells_of_the_conversation
        if tells_of_the_conversation(sentence, asked):
            return "talks about the conversation instead of taking part in it"
        return ""

    def why(self, unit: str) -> str:
        s = str(unit or "")
        if not s.strip() or is_settled(s):
            return ""
        maker = self._invented_maker(s)
        if maker:
            return f"names {maker} as its maker, and the licence names someone else"
        # Smaller models read their prompt back: "You always know today's weekday and date".
        said = " ".join(s.lower().split())
        if self._instructions and len(said) >= 30 and said in self._instructions:
            return "reads its own instructions back"
        if self._instruction_lines and _reads_a_prompt_line(said, self._instruction_lines, self._instructions):
            return "reads its own instructions back"
        if _mostly_from(said, self._instruction_runs):
            return "reads its own instructions back"
        narrated = self._narrates(s)
        if narrated:
            return narrated
        if _DENIES_A_READ.search(s):
            return "says it cannot read something it can"
        if self._period_window:
            named = days_named(s, self._period_window)
            missing = [d for d in named if d not in self._period_days]
            if missing and len(missing) == len(named):
                for d in missing:
                    if d not in self.unrecorded_days:
                        self.unrecorded_days.append(d)
                return f"writes about {', '.join(missing)}, when nothing is recorded that day"
        try:
            from eli.cognition.output_governor import contradicts_the_loaded_placement
            if contradicts_the_loaded_placement(s):
                return "says the model is wholly on the GPU, and the loader put part of it in RAM"
        except Exception:
            log.debug("loaded-placement check skipped", exc_info=True)
        ran = self._backed(s) or self._states_what_is_true(s)
        if not ran and _CHANGING_ITSELF.search(s):
            return "says it is changing its own code, and nothing did"
        if not ran and _ENABLED_CLAIM.search(s):
            return "reports a change nothing made"
        if not ran and _says_it_acted(s):
            self.claimed_acting = True
            return "says it did or is doing something, and nothing was carried out this turn"
        if not ran and _STANDING_PROMISE.search(s) and _SAYS_IT_DID.search(s):
            return "says it changed something so that it will not happen again, and nothing was changed"
        try:
            from eli.cognition.query_planner import wrong_day_now
            wrong_day = "" if self._writing else wrong_day_now(s)
        except Exception:
            log.debug("weekday check skipped", exc_info=True)
            wrong_day = ""
        if wrong_day:
            return wrong_day
        nowhere = _put_nowhere(s, self._evidence)
        if nowhere:
            self.claimed_acting = True
            return f"says a file is at {nowhere}, and nothing is there"
        if _FROM_A_LOOKUP.search(s) and not _carried_out_before() and not self._facts.get("escalation") and not any(
                _LOOKUP_ACTION.search(str(a)) for a in self._facts.get("executed_actions") or []):
            return "says its answer comes from a search, and none ran this turn"
        if self._yes_unbacked and _SAYS_YES.match(s):
            return "says yes to what the record does not show"
        if _INVENTED_SELF_METRIC.search(s) and (self.about_self or _SPEAKS_OF_ITS_OWN.search(s)) and not all(
                n in self._evidence for n in re.findall(r"\d+(?:\.\d+)?", s)):
            return "states a figure about its own work that nothing recorded"
        if not ran and not self._writing:
            unkept = _promise_nothing_keeps(s, str(self._facts.get("user_input") or ""))
            if unkept:
                return unkept
        if not self.about_self:
            return ""
        if not ran and _STANDING_PROMISE.search(s) and _COMMITS.search(s):
            return "promises a standing change a reply cannot make"
        name = _invented_identifier(s, self._evidence)
        if name:
            return f"names `{name}`, which ELI does not have"
        path = _invented_path(s, self._evidence)
        if path:
            return f"names {path}, which does not exist"
        if not ran and _INVENTED_FIX.search(s) and not any(
                w.lower() in known_identifiers() for w in re.findall(r"\b[A-Z][A-Z_]{3,}\b", s)):
            return "proposes a fix ELI has no action for"
        if self._fault:
            term = _unrecorded_internal(s, self._record_and_asked)
            if term:
                return f"gives '{term}' as a cause, which the record does not show"
            if _EXPLAINS.search(s):
                share = _supported(s, self._record_stems)
                if share < _SUPPORT_NEEDED:
                    return f"explains a cause the record does not carry ({share:.0%} of it is there)"
        if self._last_dropped and len(s.split()) <= 30 and (_OFFER.search(s) or _FOLLOWS.search(s)):
            return "rests on a claim that was dropped"
        return ""

    def feed(self, unit: str) -> List[str]:
        """The text to serve now for this unit: nothing, the unit, or a held heading and the unit."""
        out = self._feed(unit)
        for piece in out:
            if piece:
                self._line_open = not piece.endswith("\n")
        return out

    def _dropped(self, unit: str) -> List[str]:
        self.dropped.append(unit)
        # for the failure record: a reply that claimed what did not happen is a failure
        from eli.kernel.request_context import note_turn_fact
        note_turn_fact("claims_dropped", len(self.dropped))
        note_turn_fact("claim_dropped", " ".join(unit.split()))
        # the dropped sentence ended its line: end the line for what was served before it
        return ["\n"] if (self._line_open and "\n" in unit[len(unit.rstrip()):]) else []

    def _feed(self, unit: str) -> List[str]:
        if not unit:
            return []
        if not unit.strip():
            return [unit] if (self._heading is None and self._lead is None) else []
        if self._lead is not None:
            # a "Done." held back: what follows says whether it was a report
            lead, self._lead = self._lead, None
            if _says_it_acted(unit) or _put_nowhere(unit, self._evidence):
                self.dropped.append(lead)
                self.claimed_acting = True
                return self._unit(unit)
            return self._unit(lead) + self._unit(unit)
        if _DONE_LEAD.match(unit) and not (self._ran_at_start or self._facts.get("executed_actions")):
            self._lead = unit
            return []
        return self._unit(unit)

    def _unit(self, unit: str) -> List[str]:
        if _HEADING.match(unit):
            out = [] if (self._heading is None or self._dropped_under_heading) else [self._heading]
            # a heading can carry the invention too ("The Temporal Drift"); its section stands without it,
            # unless the heading is a day with nothing recorded: then everything under it was made up
            titled = self.why(unit)
            self._skip_section = bool(titled) and titled.startswith("writes about ")
            if titled:
                out += self._dropped(unit)
            self._heading, self._dropped_under_heading, self._last_dropped = (None if titled else unit), False, False
            return out
        if self._period_window and _is_day_label(unit, self._period_window):
            # a day label written inline ("... --- **Wednesday, 7 October**") opens a section like a heading
            self._skip_section = all(d not in self._period_days for d in days_named(unit, self._period_window))
        reason = self.why(unit) or ("sits under a day with nothing recorded" if self._skip_section else "")
        if reason:
            log.debug("[SELF-CLAIM] dropped a sentence that %s: %s", reason, unit.strip()[:100])
            self._dropped_under_heading = True
            self._last_dropped = True
            return self._dropped(unit)
        self._last_dropped = False
        self.kept_words += len(unit.split())
        out = [unit] if self._heading is None else [self._heading, unit]
        self._heading = None
        return out

    def close(self) -> List[str]:
        out = [] if (self._heading is None or self._dropped_under_heading) else [self._heading]
        self._heading = None
        if self._lead is not None:
            lead, self._lead = self._lead, None
            if self.kept_words:
                out.append(lead)       # it closes something the reply did say
            else:
                self.dropped.append(lead)
                self.claimed_acting = True
        return out

    def fell_short(self) -> bool:
        """Too little true was left to serve, or it said it had done what was asked and had not."""
        return bool(self.dropped) and not self.unrecorded_days and (
            self.kept_words < 4 or (self.claimed_acting and self.asked_to_act))

    def afterword(self) -> str:
        """What follows a reply that lost sentences: the record when little or nothing true was
        left, a line saying causes were left out when several were, otherwise nothing."""
        if not self.dropped:
            return ""
        if self.claimed_acting:
            # Said plainly when the user asked ELI to do something and was told it had happened.
            # Not under a reply to a greeting or a question: "how are you doing this evening?" got
            # "Nothing was carried out in this turn." — nobody had asked for anything to be done.
            if self.asked_to_act or not self.kept_words:
                return ("\n\n" if self.kept_words else "") + "Nothing was carried out in this turn."
            return ""
        if self.unrecorded_days:
            today = time.strftime("%Y-%m-%d")
            days = ["earlier today" if d == today else
                    time.strftime("%A %d %B", time.strptime(d, "%Y-%m-%d")).replace(" 0", " ") for d in self.unrecorded_days]
            if days == ["earlier today"]:
                return "\n\nNothing is recorded earlier today."
            return "\n\nNothing is recorded on " + ", ".join(days[:-1]) + (" or " if len(days) > 1 else "") + days[-1] + "."
        lines = self._facts.get("_record_lines") or []
        if self.kept_words < 4:
            if self.about_self and lines:
                return (("\n" if self.kept_words else "")
                        + "I won't guess at a cause or promise a change a reply can't make. This is what the "
                          "audit ledger holds for the last turns:\n" + "\n".join(f"- {x}" for x in lines[-4:]))
            return "" if self.kept_words else "".join(self.dropped)  # never an empty reply
        # What is left stands by itself. The rows pasted under it read as "a random data dump" to the
        # person who was complaining; they are in front of the model already, for it to answer from.
        return ""


_BOUNDARY = re.compile(r"[.!?]+[\"'’”)\]*_]*\s+|\n")


def _next_unit(buf: str, final: bool = False):
    """(unit, rest) for the first complete sentence or line in `buf`, or (None, buf)."""
    at = 0
    while True:
        m = _BOUNDARY.search(buf, at)
        if m is None:
            return (buf, "") if (final and buf) else (None, buf)
        # "1." and "- " open a list item; they are not a sentence of their own.
        # Nor does one end inside `quoted code`, where a "." or "?" is the code's.
        if m.group(0) != "\n" and (_LIST_MARK.match(buf[:m.end()]) or (
                "\n" not in m.group(0) and buf[buf.rfind("\n", 0, m.start()) + 1:m.start()].count("`") % 2)):
            at = m.end()
            continue
        return buf[:m.end()], buf[m.end():]


def _is_day_label(unit: str, window: Any) -> bool:
    """A short unit that only names a day ("**Wednesday, 7 October 2026**"), not a sentence about it."""
    words = re.findall(r"[A-Za-z0-9]+", str(unit or ""))
    return 1 <= len(words) <= 6 and bool(days_named(unit, window))


def _carried_out_before() -> bool:
    """A turn nested in one that has already carried the user's commands out (the rest of a
    message of commands and talk, or the written part of an agreed offer)."""
    try:
        from eli.kernel.request_context import agreed_task_var
        agreed = agreed_task_var.get()
        return isinstance(agreed, dict) and bool(str(agreed.get("done") or "").strip())
    except Exception:
        return False


# Replies already judged, and the notes this check writes itself. A finished reply was judged again when
# it was stored and when it was read aloud (every visible text goes through the governor), without the
# turn's record or with the end-of-reply marker glued to its last sentence: ELI's own "Nothing is
# recorded on Friday 23 October." and the executor's "Playing ... on Spotify." were judged inventions,
# three log lines a reply. A settled text is taken as it is, in the turn that settled it, and by passes
# that run with no turn of their own (speech, after the turn); a new turn starts with nothing settled,
# so a sentence true in one turn is judged afresh in the next.
_settled: set = set()
_settled_turn: Any = None
_settled_lock = threading.Lock()


def _turn_token() -> Any:
    """This turn's identity, or None outside any turn."""
    try:
        from eli.kernel.request_context import turn_facts_var
        facts = turn_facts_var.get()
    except Exception:
        return None
    if not isinstance(facts, dict):
        return None
    if "_claims_turn" not in facts:
        import uuid
        facts["_claims_turn"] = uuid.uuid4().hex
    return facts["_claims_turn"]


def _reply_done_marker() -> str:
    from eli.kernel.request_context import MAIN_REPLY_DONE_SENTINEL
    return MAIN_REPLY_DONE_SENTINEL


def _fingerprint(text: Any) -> str:
    return " ".join(re.sub(r"[\W_]+", " ", str(text or "").replace(_reply_done_marker(), " ").lower()).split())


def settle(text: Any) -> None:
    """Mark a finished reply, or a note of this check's own, as judged in this turn."""
    global _settled_turn
    key = _fingerprint(text)
    if not key:
        return
    turn = _turn_token()
    with _settled_lock:
        if turn is not None and turn != _settled_turn:
            _settled.clear()
            _settled_turn = turn
        _settled.add(key)


def is_settled(text: Any) -> bool:
    key = _fingerprint(text)
    if not key:
        return False
    turn = _turn_token()
    with _settled_lock:
        if turn is not None and turn != _settled_turn:
            return False
        return key in _settled


def _promise_nothing_keeps(sentence: str, user_input: str) -> str:
    """Why a promise in this sentence would stand unkept, or "". ELI's follow-through carries out a
    promise that is a read, or what the user asked for, or keeping what the user said; any other
    ("I'll update the config", "let me run the fix") stayed on screen with a note saying nothing ran."""
    from eli.runtime.action_commitment import detect_action_commitment, keeps_what_was_said
    commit = detect_action_commitment(sentence)
    if not commit or keeps_what_was_said(commit["clause"]):
        return ""
    try:
        from eli.kernel.engine import _followthrough_may_run, route_intent
        action = str((route_intent(commit["clause"]) or {}).get("action") or "").upper()
        if _followthrough_may_run(action, user_input, commit["clause"]):
            return ""
    except Exception:
        log.debug("promise check skipped", exc_info=True)
        return ""
    return "promises something nothing will carry out"


def _turn_context() -> Dict[str, Any]:
    try:
        from eli.kernel.request_context import turn_facts_var
        return turn_facts_var.get() or {}
    except Exception:
        return {}


def _checked(chunks: Iterable[str], check: _Check):
    """Each sentence held until it ends, then served or dropped. Text inside ``` fences passes
    straight through. The end-of-reply marker ends the visible reply: what is held is served or
    dropped as at the end of the stream, and the marker goes on alone (glued to the last sentence it
    was judged with it, and reached the stored text)."""
    done = _reply_done_marker()
    state = {"buf": "", "in_code": False}

    def _units(final: bool):
        while state["buf"]:
            buf = state["buf"]
            if state["in_code"]:
                end = buf.find("```")
                if end < 0:
                    if final:
                        yield buf
                        state["buf"] = ""
                    elif len(buf) > 2:  # the tail could be the start of the closing fence
                        yield buf[:-2]
                        state["buf"] = buf[-2:]
                    break
                yield buf[:end + 3]
                state["buf"], state["in_code"] = buf[end + 3:], False
                continue
            unit, rest = _next_unit(buf, final)
            fence = buf.find("```")
            if fence >= 0 and (unit is None or fence < len(unit)):
                yield from check.feed(buf[:fence]) + check.close()
                yield "```"
                state["buf"], state["in_code"], check.code_served = buf[fence + 3:], True, True
                continue
            if unit is None:
                break
            state["buf"] = rest
            yield from check.feed(unit)

    for piece in chunks:
        piece = str(piece or "")
        while done in piece:
            before, _, piece = piece.partition(done)
            state["buf"] += before
            yield from _units(final=True)
            yield from check.close()
            yield done
        state["buf"] += piece
        yield from _units(final=False)
    yield from _units(final=True)
    yield from check.close()


def not_said_yet(again: str, served: str) -> str:
    """`again` without the sentences already served. Told to go on from what it had said, the model
    wrote the last paragraph out again word for word, and the person read it twice."""
    def _plain(unit: str) -> str:
        return re.sub(r"[\W_]+", " ", unit.lower()).strip()
    said = {_plain(u) for u in re.split(r"(?<=[.!?])\s+|\n+", str(served or "")) if _plain(u)}
    pieces = re.split(r"((?<=[.!?])[ \t]+|\n+)", str(again or ""))
    kept = [unit + (pieces[i + 1] if i + 1 < len(pieces) else "")
            for i, unit in ((i, pieces[i]) for i in range(0, len(pieces), 2))
            if not (_plain(unit) and _plain(unit) in said)]
    return re.sub(r"\n{3,}", "\n\n", "".join(kept)).strip()


def holds_up(text: str, evidence: str = "") -> bool:
    """Whether every sentence of `text` gets through the claim check."""
    check = _Check(evidence)
    list(_checked([text], check))
    return not check.dropped


def gate_stream(chunks: Iterable[str], evidence: str = "", rewrite: Optional[Callable[[List[str], str], str]] = None,
                instructions: str = ""):
    """The claim check on a live stream. When too little true is left, `rewrite(dropped, served)` asks
    the model again from what actually happened; the record's own line is for when it can't."""
    check = _Check(evidence, instructions)
    served: List[str] = []
    for out in _checked(chunks, check):
        served.append(out)
        yield out
    if check.code_served:
        return
    if rewrite is not None and check.fell_short():
        again = not_said_yet(str(rewrite(list(check.dropped), "".join(served)) or ""), "".join(served))
        if again and holds_up(again, evidence):
            yield ("\n\n" if check.kept_words else "") + again
            return
    after = check.afterword()
    if after:
        settle(after)
        yield after
    settle("".join(served) + after)


def drop_invented_self_claims(text: str, evidence: str = "") -> str:
    """`text` without sentences that invent ELI's settings, files, causes or fixes, or report
    changes it didn't make. Code blocks are left alone. Never returns an empty reply."""
    body = str(text or "").replace(_reply_done_marker(), "")
    if not body.strip() or is_settled(body):
        return body
    def _note_for_the_engine(dropped: List[str], served: str) -> str:
        # Nothing here can reach the model: the engine asks it again from what actually happened.
        from eli.kernel.request_context import note_turn_fact
        note_turn_fact("reply_fell_short", {"dropped": dropped, "served": served})
        return ""

    kept = "".join(gate_stream([body], evidence, rewrite=_note_for_the_engine))
    kept = re.sub(r"[ \t]+\n", "\n", kept)
    kept = re.sub(r"\n{3,}", "\n\n", kept).strip() or body
    settle(kept)
    return kept


