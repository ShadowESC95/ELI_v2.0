"""Whether what the model wrote is a reply a person can be shown.

A weak or heavily compressed model (ELI was run with a 2-bit file of a model with one billion active
parameters) sometimes writes its reasoning about the request as plain prose, with no marker for ELI
to cut it at ("Okay, let's break down what the user is asking for..."), stops after a word
("Hello,"), or gives nothing readable ("-", a lone "<br>" or "</thought>", "END OF THINKING"). ELI
showed each of those as its answer.

    problem(text, asked)    EMPTY, REASONING, CUT_SHORT, or None for a reply
    ready(head)             enough of a streamed reply's start to judge it
    held_back(kind)         what ELI says instead, when asking again did not help
"""

from __future__ import annotations

import re
from typing import Optional

EMPTY = "empty"
REASONING = "reasoning"
CUT_SHORT = "cut short"

# Opens the way reasoning about a request does ...
_OPENING = re.compile(
    r"(?is)^\W*(?:(?:okay|ok|alright|all\s+right|so|hmm+|well|right)\b[\s,.!-]*)?"
    r"(?:let(?:'s|\s+me|\s+us)\s+(?:break\s+(?:this\s+|it\s+)?down|think|analy[sz]e|figure\s+out|parse|unpack)\b"
    r"|(?:first|to\s+start),?\s+(?:i|we)\s+(?:need|should|have)\s+to\b"
    r"|i\s+need\s+to\s+(?:figure\s+out|understand|work\s+out|determine|decide)\b)"
)
# ... about the request, the instructions or the person, named in the third person ...
_ABOUT_REQUEST = re.compile(
    r"(?i)\b(?:the\s+user|the\s+(?:request|instructions?|system\s+prompt|prompt|query|guidelines|rules|format)"
    r"|what\s+(?:they|he|she)(?:'re|\s+are|'s|\s+is)\s+asking)\b"
)
# ... or talks about "the user" doing something: a reply to them says "you". So does the prompt's profile, as it
# is written there ("User prefers …", "User is named …"), which a small model gave back as its answer.
_THE_USER = re.compile(
    r"(?i)\bthe\s+user(?:'s|’s)?\s+(?:is|was|has|had|wants?|wanted|asks?|asked|says?|said|seems?|might|may|"
    r"just|provided|providing|greets?|greeted|greeting|request|message|query|question|input|mood|tone|"
    r"prefers?|likes?|dislikes?|works?|needs?|expressed|mentioned|returned|confirmed|challenged|appears?)\b"
    r"|(?-i:\bUser\s+(?:is|was|has|wants|prefers|likes|dislikes|works|needs|manages|occasionally|actively|"
    r"follows|asked|said|expressed|mentioned|corrects|returned|confirmed|challenged)\b)"
)
# ELI spoken of by name in the third person, as its prompt speaks of it ("ELI is designed to respond naturally").
_ELI_BY_NAME = re.compile(
    r"(?i)\bELI(?:'s|’s)?\s+(?:is|was|does|did|has|should|must|will|would|can|explains|attempts|responds|brings|"
    r"asks|tries|invites|clarifies|clarified|aims|maintains|designed)\b"
)
_WORD = re.compile(r"[^\W_]+", re.UNICODE)
# Markup and the markers a reasoning model puts round its working: not words of a reply.
_MARKUP = re.compile(r"</?[A-Za-z][^>]{0,80}>|&[a-z]+;|<\|[^|>]{1,40}\|>")
# The boundary of the working said in words ("END OF THINKING", "Final answer:") with nothing after it.
_BOUNDARY_ONLY = re.compile(
    r"(?is)^\W*(?:(?:the\s+)?(?:end|start|beginning|close)\s+of\s+(?:the\s+)?(?:thinking|thoughts?|reasoning|analysis)"
    r"|(?:thinking|thoughts?|reasoning|analysis|final\s+answer|answer|response|reply))\W*$")
_YOU = re.compile(r"(?i)\byou(?:r|rs|'re|'ve|'ll|'d)?\b")
_SENTENCE_END = re.compile(r"[.!?…](?:\s|$)|\n")
# How much of a streamed reply is held back before it is shown, at most.
HEAD_CHARS = 240


def words_of(text: object) -> list:
    """The words of `text`, its markup and a reasoning model's markers left out."""
    return _WORD.findall(_MARKUP.sub(" ", str(text or "")))


def only_markup(text: object) -> bool:
    """`text` is markup or a reasoning model's marker and nothing else ("<br>", "</thought>")."""
    t = str(text or "")
    return bool(_MARKUP.search(t)) and not words_of(t)


def tells_of_the_conversation(text: object, asked: object = "") -> bool:
    """`text` speaks of the person as "the user", or of ELI by its name, in the third person: the prompt's
    register, not a reply's. Not when the person's own message speaks of users or of ELI."""
    t, low = str(text or ""), str(asked or "").lower()
    return bool((not re.search(r"\busers?\b", low) and _THE_USER.search(t))
                or (not re.search(r"\beli\b", low) and _ELI_BY_NAME.search(t)))


def problem(text: object, asked: object = "") -> Optional[str]:
    """What is wrong with `text` as a reply to `asked` (the person's message), or None when it is
    one. "The user" in a reply counts against it only when the person did not speak of users."""
    t = str(text or "").strip()
    words = words_of(t)
    if not words or _BOUNDARY_ONLY.match(_MARKUP.sub(" ", t)):
        return EMPTY
    head = t[:400]
    if tells_of_the_conversation(head, asked):
        return REASONING
    if _OPENING.match(t):
        # reasoning speaks of the person; a reply speaks to them
        end = _SENTENCE_END.search(head)
        first = head[: end.end()] if end else head
        named = _ABOUT_REQUEST.search(first)
        if named and named.group(0).lower() not in str(asked or "").lower() and not _YOU.search(first):
            return REASONING
    if len(words) <= 2 and t[-1] in ",;:-–—(":
        return CUT_SHORT
    return None


def ready(head: str) -> bool:
    """Enough of a streamed reply's start to judge it: a finished sentence of three words or more,
    or HEAD_CHARS characters."""
    if len(head) >= HEAD_CHARS:
        return True
    end = _SENTENCE_END.search(head)
    return bool(end) and len(_WORD.findall(head[: end.end()])) >= 3


def held_back(kind: str) -> str:
    """What ELI says when the model's reply could not be shown, asking again included."""
    if kind == REASONING:
        what = "My model wrote out its working or its instructions instead of a reply, so I've held it back."
    else:
        what = "My model gave me nothing to say there."
    return f"{what} Say that again, or pick a stronger model if it keeps happening."
