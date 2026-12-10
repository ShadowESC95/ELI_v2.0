"""A message read as what it tells ELI to do and what it only says.

Two jobs, one vocabulary (`COMMAND_VERBS`, the verbs a command starts with):

  * `split_commands`  one utterance chaining several commands, into its parts;
  * `read_message`    a message of several sentences, into the ones that are instructions
                      and the rest, which is talk. `instruction` is its test of form.

`split_commands` splits one utterance that chains several imperative commands into its parts.

    "close steam and set an alarm for 7am"   → ["close steam", "set an alarm for 7am"]
    "open spotify then play vincent's tale"   → ["open spotify", "play vincent's tale"]

The engine runs each part through its normal pipeline (route → agents → execute) and
combines the results — so a single sentence can trigger several actions.

Guards against false splits (the hard part):
  • must START with an imperative verb (so questions / statements aren't split);
  • EVERY segment must also start with an imperative verb — so "play tom and jerry",
    "open the file and folder manager", "set the volume and brightness" stay whole;
  • no "?" (compound questions are handled by the engine's question splitter);
  • 2–5 segments.

Pure/deterministic — no model, no I/O. The engine additionally verifies ≥2 segments
route to real actions before executing, as a second safety net.
"""
from __future__ import annotations

import logging
import re
from typing import List, Optional

log = logging.getLogger(__name__)

# Conjunctions that separate chained commands. "and then" / "and also" before bare
# "and"/"then" so they're consumed as one separator.
_CONJ_RX = re.compile(
    r"\s+(?:and then|and also|;|,\s*then\s+|\bthen\b|\band\b)\s+", re.I)

# "analyse and summarise report.docx" is ONE request (synonyms for "engage with this
# file"), not two — but "analyse" and "summarise" each pass _IMP_START on their own, so
# it split into ["Analyse", "summarise report.docx"], the first with no object at all.
# The router's own SUMMARIZE_FILE pattern already treats these as one compound verb;
# don't steal the match before it gets there.
_FILE_ENGAGE_VERBS = re.compile(r"^\s*(?:summari[sz]e|analyse|analyze|read|look\s+at)\b", re.I)

# Imperative verbs a real command starts with: the splitter's model of what ELI can be told
# to do. It had drifted from the capability manifest, so "do a web search and open the browser"
# and "open firefox then maximise it" didn't split. Only real imperatives are added; most manifest
# verbs are nouns from action names (GPU_STATUS) and would split ordinary phrases. The companion
# test locks both directions.
_SPLIT_VERBS = (
    r"open|launch|start|play|pause|stop|close|quit|kill|set|get|fetch|show"
    r"|check|run|remind|turn|mute|unmute|screenshot|take|send|search|find|read"
    r"|generate|create|write|build|schedule|update|download|enable|disable|email"
    r"|message|post|analyse|analyze|examine|review|make|give me|tell me to"
    # capability-derived imperatives
    r"|do|add|cancel|clear|confirm|convert|decline|design|diagnose|dictate"
    r"|execute|exit|explain|fix|focus|help|hide|import|list|listen"
    r"|maximise|maximize|minimise|minimize|next|previous|prepare|refresh"
    r"|remove|rename|repeat|resolve|restore|resume|say|shuffle|skip|speak"
    r"|summarise|summarize|switch|test|tile|train|transcribe"
    # desktop-control imperatives
    r"|click|press|type|copy|paste|scroll|move|select|record|toggle"
    r"|install|uninstall|connect|disconnect|increase|decrease|lower|raise"
    # what a picture to make starts with (GENERATE_IMAGE, portable_intent_contract._ASK_FOR_A_PICTURE):
    # "draw a cat, then open spotify" was one request for chat
    r"|draw|paint|sketch|illustrate|render|produce"
)
_IMP_START = re.compile(r"^\s*(" + _SPLIT_VERBS + r")\b", re.I)
# Verbs a command also starts with that do not divide a sentence in two: "save it and tell me when
# it is done" is one request. With the ones above this is the one list of what a command starts
# with (the intent resolver kept a second, shorter one).
_ALSO_STARTS = "call|delete|describe|forget|give|improve|look|remember|save|store|tell|volume"
_COMMAND_START = re.compile(r"^\s*(" + _SPLIT_VERBS + "|" + _ALSO_STARTS + r")\b", re.I)
COMMAND_VERBS = tuple(sorted({v for v in (_SPLIT_VERBS + "|" + _ALSO_STARTS).split("|") if " " not in v}))

# "write a module with insert, delete and search", "a parser that can read and write csv": verbs in a
# list inside what is being asked for, not instructions of their own. Run together, a sentence goes to
# the router whole; divided wrongly, each half is carried out.
_INSIDE_A_PHRASE = r"\b(?:with|that|which|to|can|could|using|supporting|implementing|including)\s+(?:[\w-]+,\s*)*"
_ENDS_ON_A_LISTED_VERB = re.compile(_INSIDE_A_PHRASE + r"(?:" + _SPLIT_VERBS + "|" + _ALSO_STARTS + r")\s*$", re.I)
_ENDS_ON_A_LISTED_WORD = re.compile(_INSIDE_A_PHRASE + r"[\w-]+\s*$", re.I)
_LISTED_VERB_GOES_ON = re.compile(r"^\s*(?:" + _SPLIT_VERBS + "|" + _ALSO_STARTS + r")\s*(?:,|and\b)", re.I)


def _same_list(before: str, after: str) -> bool:
    return bool(_ENDS_ON_A_LISTED_VERB.search(before)
                or (_ENDS_ON_A_LISTED_WORD.search(before) and _LISTED_VERB_GOES_ON.match(after)))


def _trim_trailing_chatter(seg: str) -> str:
    """Drop a conversational sentence fused onto the end of a command segment, e.g.
    'play evil by orlo. haha no, you already told me about that' →
    'play evil by orlo'. Without this the trailing banter became part of the media
    title and was searched verbatim.

    Conservative on purpose: only cut at a '. ' / '! ' / '? ' boundary when the tail is
    ≥3 words and is NOT itself imperative — so short titles with internal punctuation
    ('play mr. brightside') and any genuinely chained command survive untouched."""
    for mt in re.finditer(r"[.!?]\s+", seg):
        head = seg[:mt.start()].strip(" ,.")
        tail = seg[mt.end():].strip()
        if not head or _IMP_START.search(tail):
            continue
        if len(tail.split()) >= 3:
            return head
    return seg


def split_commands(text: str, *, max_parts: int = 5) -> Optional[List[str]]:
    """Return the imperative command segments if `text` chains ≥2 of them, else None."""
    t = (text or "").strip()
    if not t or "?" in t:
        return None
    if not _IMP_START.search(t):
        return None
    parts, start = [], 0
    for brk in _CONJ_RX.finditer(t):
        if not _same_list(t[start:brk.start()], t[brk.end():]):
            parts.append(t[start:brk.start()])
            start = brk.end()
    parts = [p.strip(" ,.") for p in parts + [t[start:]] if p.strip(" ,.")]
    if not (2 <= len(parts) <= max_parts):
        return None
    if not all(_IMP_START.search(p) for p in parts):
        return None
    if all(_FILE_ENGAGE_VERBS.search(p) for p in parts):
        return None
    return [_trim_trailing_chatter(p) for p in parts]


# ── instructions and talk ────────────────────────────────────────────────────
#
# Rules that fire on a word carried commands out from inside sentences that were not telling ELI
# to do anything: a complaint ("...you did not open spotify or play any song just now, you need
# to stop lying to me...") stopped the film that was playing, and a sentence of ELI's own
# explanation ("Spotify received that stop signal, paused the track, ...") was stored as a step
# and run on "yes". What follows is about the form of a sentence only. No action is named here.

# What may stand in front of an instruction without changing it: a greeting, an address, a
# courtesy, a joining word.
_LEAD = re.compile(
    r"^\s*(?:(?:and|but|so|then|also|now|ok|okay|alright|right|well|hey|hi|hello|yo|eli|please|pls|kindly|"
    r"just|quickly|buddy|bud|mate|man|good|great|nice|cool|thanks|thank you|cheers)\b[\s,.!:;-]*"
    # "see, ..." and "look, ..." call for attention; "see if ..." and "look up ..." are verbs
    r"|(?:see|look|listen)\s*[,.!:;-]+\s*)*",
    re.I)
# The frame of a request. What follows it is the instruction.
_REQUEST = re.compile(
    r"^(?:(?:can|could|would|will|won'?t) (?:you|u)(?: (?:please|kindly|just|now|also|quickly))*"
    r"|i(?:'d| would) (?:like|love)(?: (?:you|for you))? to|i (?:want|need)(?: you)? to|i wanna"
    r"|you (?:can|could|may)(?: (?:now|just|also))?|go ahead and|let'?s|time to"
    r"|why (?:don'?t|not) (?:you|u|we)(?: just)?|how about (?:you|u|we)(?: just)?)\s+", re.I)
# A sentence about something, or asking about it: it starts with who or what it is about, or with
# the verb that asks. An instruction starts with what to do.
_ABOUT = re.compile(
    r"^(?:you|u|i|it|he|she|they|we|that|this|these|those|there|someone|something|nothing|everything|"
    r"you'?re|you'?ve|you'?d|i'?m|i'?ve|i'?d|it'?s|that'?s|there'?s|"
    r"why|what(?:'?s)?|who(?:'?s)?|whose|where(?:'?s)?|when|which|how(?:'?s)?|"
    r"did|didn'?t|haven'?t|has|hasn'?t|hadn'?t|was|wasn'?t|were|weren'?t|is|isn'?t|are|aren'?t|am|does|doesn'?t|"
    # "have you opened it?" asks; "have the summary ready by tomorrow" tells
    r"(?:do|have|had) (?:you|u|i|we|they|it|he|she|that|this))\b(?![.-]\w)", re.I)
# Where a sentence about something turns to telling ELI what to do: "this is great, play it again".
# Speech arrives without punctuation ("that was great can you play some jazz"), so a request's own
# frame marks the turn as well.
_CLAUSE_END = re.compile(
    r"[,;]\s+|\s+[-–—]\s+"
    r"|\s+(?=(?:can|could|would|will) (?:you|u)\b|i(?:'d| would) like you to\b|i (?:want|need) you to\b|please\s+\w)")
_SENTENCE_END = re.compile(r"(?<=[.!?])[\s]+(?=[^\s])|\n+")
# "mr. brightside", "vs. the world", "feat. red tamsin", initials ("p.s. i love you", "r.e.m."): a
# full stop that does not end a sentence.
_ABBREVIATION = re.compile(r"\b(?:mr|mrs|ms|dr|st|vs|feat|ft|no|vol|pt|jr|sr|inc|ltd|e\.g|i\.e|etc|[a-z])\.$", re.I)


def sentences(text: str) -> List[str]:
    """The sentences of a message, in order. A title's full stop is not an end."""
    out: List[str] = []
    for piece in _SENTENCE_END.split(str(text or "").strip()):
        piece = piece.strip()
        if not piece:
            continue
        if out and _ABBREVIATION.search(out[-1]):
            out[-1] = f"{out[-1]} {piece}"
        else:
            out.append(piece)
    return [part for sentence in out for part in _at_the_turn(sentence)]


# Where one instruction ends and the next begins inside a sentence: a comma or semicolon (with or
# without "and"/"then"), or "and"/"then" on their own.
_NEXT_INSTRUCTION = re.compile(r"\s*[,;]\s*(?:and\s+(?:then\s+)?|then\s+)?|\s+(?:and\s+then|and|then)\s+", re.I)


# "check the last, say 7-8 messages, ...": "say" before an amount is an aside, not "speak"
_ASIDE = re.compile(r"say\s+(?:about\s+|around\s+|roughly\s+|maybe\s+)?\d", re.I)


def _starts_instruction(text: str) -> bool:
    text = _LEAD.sub("", text, count=1)
    return not _ASIDE.match(text) and bool(_REQUEST.match(text) or _COMMAND_START.match(text))


def _instructions_in(sentence: str) -> List[str]:
    """An instruction sentence as the instructions it chains: "open steam, set an alarm for 30
    minutes, and tell me the meaning of life" is three. A comma or "and" divides only where what
    follows starts an instruction, so "open firefox, chrome and steam" and "play tom and jerry"
    stay whole."""
    parts: List[str] = []
    start = 0
    for brk in _NEXT_INSTRUCTION.finditer(sentence):
        # both sides must be instructions: "so, you can see my screen?" is one question, not "so" and
        # a request
        if (brk.start() > start and _starts_instruction(sentence[brk.end():])
                and _starts_instruction(sentence[start:brk.start()])
                and not _same_list(sentence[start:brk.start()], sentence[brk.end():])):
            parts.append(sentence[start:brk.start()])
            start = brk.end()
    parts.append(sentence[start:])
    return [p.strip(" ,;") for p in parts if p.strip(" ,;")]


def _at_the_turn(sentence: str) -> List[str]:
    """A sentence about something that goes on to tell ELI what to do, as its two parts."""
    if instruction(sentence):
        return [sentence]
    for brk in _CLAUSE_END.finditer(sentence):
        rest = _LEAD.sub("", sentence[brk.end():], count=1)
        if _REQUEST.match(rest) or _COMMAND_START.match(rest):
            cut = brk.start() + (1 if sentence[brk.start()] in ",;" else 0)
            return [sentence[:cut].strip(), sentence[brk.end():].strip()]
    return [sentence]


def starts_with_command(text: str, *, after_lead: bool = False) -> bool:
    """Whether the text starts with a verb a command starts with (the one list). With
    `after_lead`, a greeting or courtesy in front of it is passed over first."""
    said = str(text or "")
    return bool(_COMMAND_START.match(_LEAD.sub("", said, count=1) if after_lead else said))


# The frames that ask ELI. "i want to ..." and "i need to ..." are in `_REQUEST` because a command
# may follow them ("i want to play some jazz"), but on their own they say what the user wants or
# has to do ("i need to study tonight"), not what ELI should.
_ASKS_ELI = re.compile(
    r"^(?:(?:can|could|would|will|won'?t) (?:you|u)\b|i(?:'d| would) (?:like|love) (?:you|for you) to\b"
    r"|i (?:want|need) you to\b|go ahead and\b|why (?:don'?t|not) (?:you|u)\b|how about (?:you|u)\b)", re.I)


def is_request(sentence: str) -> bool:
    """Whether the sentence asks ELI for something by its frame: "could you ...", "i'd like you to ..."."""
    return bool(_ASKS_ELI.match(_LEAD.sub("", str(sentence or "").strip(), count=1)))


# Someone saying something, by how it starts: "i know what day it is", "you can see what i'm watching".
_SAYS = re.compile(r"^(?:i|i'm|i've|i'll|we|we're|you|you're|he|she|they|they're|it|it's|that|that's|there|there's|"
                   r"this|don't|dont|do not)\b", re.I)
_SAYS_WHAT_THEY_WANT = re.compile(
    r"^(?:i|we)\s+(?:want|need|wonder|would\s+like|'d\s+like)\b|^i'd\s+like\b|^you\s+tell\b"
    r"|^(?:i\s+am|i'?m|we\s+are|we'?re)\s+(?:looking\s+for|after|trying\s+to\s+(?:find|get|see))\b"
    # the same question again, "i said the day and time"; not "i said it's raining"
    r"|^i\s+(?:said|asked|meant)\b(?!\s+(?:i|i'm|we|you|you're|he|she|they|it|it's|that)\b)", re.I)


def says_rather_than_asks(text: str) -> bool:
    """A message that states something and asks for nothing: no question in it, no instruction, and
    every sentence opens on who or what it is about. A word in it is not a request for that thing."""
    said = str(text or "").strip()
    if not said or "?" in said:
        return False
    for sentence in sentences(said):
        rest = _LEAD.sub("", sentence, count=1)
        if instruction(sentence) or is_request(sentence) or _SAYS_WHAT_THEY_WANT.match(rest) or not _SAYS.match(rest):
            return False
    return True


def instruction(sentence: str) -> str:
    """What a sentence tells ELI to do, without what stands in front of it:
    "ok, could you open spotify please" -> "open spotify please". "" when the sentence is not
    telling ELI to do anything: it is about something ("you did not open spotify", "it stopped")
    or asks about it ("did you open spotify?", "why is nothing playing?")."""
    said = str(sentence or "").strip()
    rest = _LEAD.sub("", said, count=1)
    framed = _REQUEST.match(rest)
    if framed:
        rest = _LEAD.sub("", rest[framed.end():], count=1)
    elif _ABOUT.match(rest):
        return ""
    return rest.strip() or said


def read_message(text: str, *, chains: bool = False) -> List[dict]:
    """The message sentence by sentence: [{"said": the part, "tells": the instruction in it or ""}].
    With `chains`, an instruction sentence also comes apart into the instructions it chains ("open
    steam, set an alarm for 30 minutes"); the router asks for that only when one command took the
    whole message. Which instructions are commands ELI has is the router's to say; this is only the
    form. A message of one sentence comes back as one entry."""
    parts = [part for s in sentences(text)
             for part in (_instructions_in(s) if chains and instruction(s) else [s])]
    several = len(parts) > 1
    return [{"said": p, "tells": "" if _asks_rather_than_tells(p) or (several and labels_material(p)) else instruction(p)}
            for p in parts]


# A heading and a colon in front of what follows: "Note:", "Context:", "Information supplied:".
_LABEL = re.compile(r"^\s*[A-Za-z][\w'-]*(?:\s+[A-Za-z][\w'-]*){0,2}\s*:\s+(?=\S)")


def labels_material(sentence: str) -> bool:
    """A sentence that labels what it holds ("Note: Elm is not Laurel"). Beside a question or other
    sentences it is material for them, not something to carry out: "Context: … Note: Aspen has code
    X. What is Aspen's code?" wrote a note to disk. It still tells when what follows the label is an
    instruction ("Task: open steam"). A message that is nothing but "note: buy milk" is not read
    sentence by sentence, so it stays the request to write it down."""
    m = _LABEL.match(str(sentence or ""))
    return bool(m) and not _starts_instruction(sentence[m.end():])


def _asks_rather_than_tells(sentence: str) -> bool:
    """A question that is not a request: "who is that by the way?" asks, and a rule matching its words
    is no instruction to carry out. "can you open it?" asks for an act; "play some jazz?" starts with it."""
    said = _LEAD.sub("", str(sentence or "").strip(), count=1)
    return (said.rstrip(" )\"'’”").endswith("?")
            and not (_REQUEST.match(said) or is_request(said) or starts_with_command(said)))


# "no dude, orbit and northwind", "i meant the other one": what a correction starts with, before what
# it names
_CORRECTION_LEAD = re.compile(
    r"^\s*(?:(?:no+|nope|nah|not\s+(?:that|this|it)(?:\s+one)?|wrong)\b[\s,.!:-]*"
    r"(?:(?:dude|man|mate|bro|buddy|bud|pal|eli|mister|sir)\b[\s,.!:-]*)?"
    r"(?:i\s+(?:meant|said|asked\s+(?:about|for))\b[\s,:-]*)?"
    r"|i\s+(?:meant|said|asked\s+(?:about|for))\b[\s,:-]*)", re.I)


def correction(text: str) -> str:
    """What a correction names, without its lead: "no dude, ORBIT and Northwind" -> "ORBIT and
    Northwind". "" when the message does not start as a correction."""
    said = str(text or "").strip()
    m = _CORRECTION_LEAD.match(said)
    return said[m.end():].strip(" .!,") if m and m.end() > 0 else ""


def without_correction_lead(text: str) -> str:
    """The message without a correction's lead, or as it was."""
    return correction(text) or str(text or "").strip()


# The closed class of words that complete a command after its verb or noun: "volume down", "turn it
# off", "skip back".
COMPLETERS = ("up", "down", "on", "off", "in", "out", "back", "forward", "next", "previous", "louder", "quieter",
               "higher", "lower", "more", "less", "again", "all", "full", "half")


def _command_words() -> frozenset:
    """Every word ELI's commands are made of: the verbs above, the words of each capability's
    example phrases (eli/tools/registry/capabilities_doc.py), and the completers."""
    global _COMMAND_WORDS
    if _COMMAND_WORDS is None:
        words = set(COMMAND_VERBS) | set(COMPLETERS)
        try:
            from eli.tools.registry.capabilities_doc import _C
            for action, (_cat, _desc, phrases) in _C.items():
                if action != "CHAT":
                    for phrase in phrases:
                        words.update(re.findall(r"[a-z]+", phrase.lower()))
        except Exception:
            log.debug("capability phrases unavailable", exc_info=True)
        _COMMAND_WORDS = frozenset(w for w in words if len(w) >= 2)
    return _COMMAND_WORDS


_COMMAND_WORDS: Optional[frozenset] = None


def _one_edit_apart(a: str, b: str) -> bool:
    """One letter added, dropped, changed, or two neighbours swapped."""
    if a == b or abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        diff = [i for i in range(len(a)) if a[i] != b[i]]
        return len(diff) == 1 or (len(diff) == 2 and diff[1] == diff[0] + 1
                                  and a[diff[0]] == b[diff[1]] and a[diff[1]] == b[diff[0]])
    short, long_ = (a, b) if len(a) < len(b) else (b, a)
    return any(long_[:i] + long_[i + 1:] == short for i in range(len(long_)))


def misspelt_commands(text: str, *, max_words: int = 4) -> List[tuple]:
    """For a short message with a word one letter away from a command word ("vol don"), each
    reading with that word corrected, as (reading, the corrected word): ("vol down", "down"). The
    router keeps a reading that is a command and does not carry the corrected word as what the
    command acts on ("my name is listed" is not "my name is listen"). Empty for longer messages and
    for words that are command words already."""
    words = str(text or "").split()
    if not words or len(words) > max_words:
        return []
    vocab = _command_words()
    readings: List[str] = []
    for i, word in enumerate(words):
        low = word.lower().strip(".,!?")
        if len(low) < 3 or low in vocab or not low.isalpha():
            continue
        # the mark after the word ends the sentence and stays: "can you generate images?" is still a
        # question when "images" is read as "image"
        mark = word[len(word.rstrip(".,!?")):]
        for near in sorted(w for w in vocab if w[0] == low[0] and _one_edit_apart(low, w)):
            readings.append((" ".join(words[:i] + [near + mark] + words[i + 1:]), near))
    return readings


def tells_eli_to_do(text: str) -> bool:
    """Whether any sentence of the message tells ELI to do something: "you are making things up.
    look it up!" complains and instructs; "why did that take so long?" only asks."""
    return any(part["tells"] and starts_with_command(part["tells"]) for part in read_message(text))


def holds_more_than_one(value: str) -> bool:
    """Whether a command's target (an app, site, file or search) reads as more than one sentence
    or instruction: the command took the rest of the message as its target, as "open steam, set
    an alarm for 30 minutes, and tell me the meaning of life" opening an app by that whole name,
    a search for "ORBIT and tell me what you can see", or "open spotify. thanks a lot mate"
    looking for an app called "spotify. thanks a lot"."""
    value = str(value or "")
    if len(sentences(value)) >= 2:
        return True
    return any(brk.start() > 0 and _starts_instruction(value[brk.end():]) for brk in _NEXT_INSTRUCTION.finditer(value))


__all__ = ["split_commands", "sentences", "instruction", "read_message", "tells_eli_to_do", "holds_more_than_one",
           "correction", "without_correction_lead", "misspelt_commands",
           "starts_with_command", "is_request", "COMMAND_VERBS"]
