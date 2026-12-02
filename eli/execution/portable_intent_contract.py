from __future__ import annotations
def _eli_phase10_blocks_media_intent(text: str) -> bool:
    """
    Hard block document/code/analysis prompts from PLAY_MEDIA.
    This prevents long academic PDF prompts being interpreted as songs.
    """
    s = str(text or "").lower().strip()

    # This blocker stops long academic prompts being heard as song requests, but try_route used it
    # as an early return for the whole contract, so one word ("theory") disabled app, window,
    # browser and shell routes. An utterance opening with an app/window verb isn't a play request.
    import re as _re10
    if _re10.match(
        r"^(?:please\s+|pls\s+|kindly\s+)?"
        r"(?:(?:could|can|would|will)\s+you(?:\s+please)?\s+)?"
        r"(?:open|opens|launch|close|closed|quit|exit|"
        r"minimi[sz]e|maximi[sz]e|hide|focus)\b",
        s,
    ):
        return False

    if len(s) > 260:
        return True

    blockers = (
        ".pdf", "[pdf content", "pdf content", "analyse", "analyze",
        "summarise", "summarize", "read and summarise", "read and summarize",
        "abstract", "research", "experiment", "hypothesis", "dataset",
        "simulation", "scientific", "framework", "theory",
        "audit", "router", "executor", "gguf_inference", "orchestrator",
        "python files", "codebase",
    )
    return any(b in s for b in blockers)


import logging
import re
from typing import Optional

log = logging.getLogger(__name__)


def _known_user_dir(target: str) -> str:
    """Path when *target* names a well-known user folder, else "". Lazy import
    keeps this module free of a hard dependency at import time."""
    try:
        from eli.utils.platform_compat import known_user_dir
        return known_user_dir(target)
    except Exception:
        return ""


def normalise_voice_text(text: str) -> str:
    text = str(text or "").strip().lower()
    text = text.replace("’", "'").replace("“", '"').replace("”", '"')
    text = text.replace(" per cent", "%").replace(" percent", "%")
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def _clean_target(text: str) -> str:
    s = re.sub(r"\s+", " ", str(text or "")).strip(" .,:;")
    return re.sub(r"\s+", " ", s).strip(" .,:;")


_WINDOW_WORDS_RE = re.compile(r"^(?:the|my|that|this)\s+|\s+(?:window|app|application|program)$", re.I)
_A_TAB_RE = re.compile(r"\s+tab(?:\s+(?:in|on|of)\s+(?:the\s+|my\s+)?[\w\s-]{1,30})?$", re.I)


def window_target(text: str) -> dict:
    """The window a command names, without the words around it: "the browser window" ->
    {"name": "browser"}; "the futurama tab in browser" -> {"name": "futurama", "tab": True}.
    The name is "" for "this window", "it", "the window": the one in front."""
    from eli.system.portable_app_control import BARE_WINDOW_TARGETS
    s = _clean_target(text)
    tab = bool(_A_TAB_RE.search(s))
    if s.lower() not in BARE_WINDOW_TARGETS:
        s = _A_TAB_RE.sub("", s)
        for _ in range(2):
            s = _WINDOW_WORDS_RE.sub("", s).strip()
    name = "" if s.lower() in BARE_WINDOW_TARGETS else s
    return {"name": name, "tab": True} if (tab and name) else {"name": name}


_MEDIA_SERVICE_ALIASES = {
    "spotify": "spotify",
    "youtube": "youtube",
    "yt": "youtube",
    "you tube": "youtube",
    "soundcloud": "soundcloud",
    "netflix": "netflix",
    "net flix": "netflix",
    "prime": "primevideo",
    "prime video": "primevideo",
    "primevideo": "primevideo",
    "amazon prime": "primevideo",
    "amazon": "primevideo",
    "disney": "disneyplus",
    "disney+": "disneyplus",
    "disney plus": "disneyplus",
    "disneyplus": "disneyplus",
    "hulu": "hulu",
    "hbo": "max",
    "hbo max": "max",
    "hbomax": "max",
    "max": "max",
    "paramount": "paramountplus",
    "paramount+": "paramountplus",
    "paramount plus": "paramountplus",
    "paramountplus": "paramountplus",
    "peacock": "peacock",
    "peacock tv": "peacock",
    "apple tv": "appletv",
    "apple tv+": "appletv",
    "appletv": "appletv",
    "plex": "plex",
    "crunchyroll": "crunchyroll",
    "discovery": "discoveryplus",
    "discovery+": "discoveryplus",
    "discovery plus": "discoveryplus",
    "discoveryplus": "discoveryplus",
    "tubi": "tubi",
    "tubi tv": "tubi",
    "pluto": "pluto",
    "pluto tv": "pluto",
    "twitch": "twitch",
}


def _normalise_media_service(target: str) -> str:
    key = _clean_target(target).lower()
    key = re.sub(r"\s+", " ", key)
    return _MEDIA_SERVICE_ALIASES.get(key, key)


# Words that signal the utterance is a question/instruction about an app, not
# a launch command. If any of these appear in the tail, OPEN_APP/CLOSE_APP/etc.
# should NOT capture the entire sentence as the app name.
_APP_TAIL_REJECT_TOKENS = frozenset({
    "and", "or", "but", "so", "then", "tell", "show", "explain", "describe",
    "say", "report", "what", "why", "how", "when", "where", "who", "which",
    "please", "thanks", "thank", "to", "for", "about", "regarding", "if",
    "whether", "could", "would", "should", "can", "may", "might", "do",
    "does", "did", "is", "are", "was", "were", "the",
    # Prepositions and search verbs: "open a browser on kite" was taken whole as an app called "a
    # browser on kite" and offered for install. "of" is deliberately absent: plenty of apps are named
    # "<x> of <y>".
    "on", "in", "into", "onto", "with", "from", "via", "using",
    "search", "searching", "find", "google", "lookup",
    # Deictic / meta words — "run that command" is not an app named "that command".
    "that", "this", "it", "command",
})


# A generic browser request is a browser request, not an app called "browser kite". OPEN_BROWSER
# already accepts a query and makes a search page; this contract matched first at 0.995 and shadowed
# it.
_BROWSER_HEAD_RE = re.compile(r"^(?:(?:a|an|the)\s+)?(?:(?:web|internet)\s+)?browsers?\b", re.I)
_BROWSER_JOINER_RE = re.compile(r"^(?:on|for|about|to|at|with|and|then|showing)\s+", re.I)
_BROWSER_VERB_RE = re.compile(r"^(?:search(?:\s+for)?|look\s*up|lookup|find|google|browse)\s+", re.I)


def _browser_open_target(target: str):
    """Return the search query for a generic browser request, else None.

    ""   -> open the browser with no query
    "kite"-> open the browser on a search for kite
    None -> not a browser request at all
    """
    s = str(target or "").strip()
    m = _BROWSER_HEAD_RE.match(s)
    if not m:
        return None
    rest = s[m.end():].strip(" .,:;-")
    # The query ends at the first sentence break: "…search for kite. open a
    # browser search page" is one subject followed by a restated instruction,
    # and the instruction is not part of what to search for.
    rest = re.split(r"(?<=\w)[.!?](?:\s|$)", rest, maxsplit=1)[0].strip()
    rest = re.sub(r"\s*(?:,|and)?\s*(?:then\s+)?open\s+(?:a|an|the)?\s*"
                  r"(?:web\s+)?browser(?:\s+search)?(?:\s+page)?\s*$",
                  "", rest, flags=re.I).strip()
    for _ in range(3):
        before = rest
        rest = _BROWSER_JOINER_RE.sub("", rest).strip()
        rest = _BROWSER_VERB_RE.sub("", rest).strip()
        if rest == before:
            break
    return rest.strip(" .,:;-")


_ELI_FEATURES: Optional[dict] = None
# OPEN_ actions that open something other than one of ELI's own features.
_NOT_FEATURES = frozenset({"OPEN_APP", "OPEN_URL", "OPEN_BROWSER", "OPEN_IN_IDE", "OPEN_FILE_SYSTEM"})


def _eli_feature(target: str) -> str:
    """The action of ELI's own that "open/start <target>" names, or "". Each of these went to
    OPEN_APP and offered to install a program called "dictation" or "system settings".

    Read from the capability list (eli/tools/registry/capabilities_doc.py) two ways: an OPEN_ action
    by its own name and its description ("OPEN_MEDIA_HUB", "Open the media hub": "media hub"), and
    the object of an "open/start/launch/run ..." phrase listed for any other action ("start
    dictation"). The names hold when a listed phrase is reworded."""
    global _ELI_FEATURES
    if _ELI_FEATURES is None:
        found: dict = {}

        def _bare(text: str) -> str:
            text = re.sub(r"\s*\(.*?\)\s*", " ", str(text or "")).strip().lower()
            return re.sub(r"^(?:the|a|an|my)\s+", "", text)

        try:
            from eli.tools.registry.capabilities_doc import _C
            for action, (_cat, desc, phrases) in _C.items():
                if action.startswith("OPEN_") and action not in _NOT_FEATURES:
                    found.setdefault(_bare(action[5:].replace("_", " ")), action)
                    m = re.match(r"^open\s+(.+)$", str(desc or ""), re.I)
                    if m:
                        found.setdefault(_bare(m.group(1)), action)
                if action in _NOT_FEATURES:
                    continue
                for phrase in phrases:
                    m = re.match(r"^\W*(?:open|start|launch|run)\s+(.+?)\W*$", str(phrase), re.I)
                    if m and "<" not in m.group(1) and not re.search(r"\b[A-Z]\b|\bX\b", m.group(1)):
                        found.setdefault(_bare(m.group(1)), action)
        except Exception:
            log.debug("capability list unavailable", exc_info=True)
        _ELI_FEATURES = found
    said = re.sub(r"^(?:the|a|an|my)\s+", "", str(target or "").strip().lower())
    return _ELI_FEATURES.get(said, "") if said else ""


def _names_an_eli_feature(target: str) -> bool:
    """Whether "open/start <target>" names one of ELI's own features rather than a program."""
    return bool(_eli_feature(target))


def _looks_like_app_target(target: str) -> bool:
    """
    A real OPEN/CLOSE/RUN target is a short app/binary identifier.
    Reject anything that looks like a sentence: multiple words containing
    natural-language fillers, conjunctions, or wh-words.
    """
    s = str(target or "").strip()
    if not s:
        return False
    tokens = s.split()
    if len(tokens) > 4:
        return False
    if any(tok.lower() in _APP_TAIL_REJECT_TOKENS for tok in tokens):
        return False
    # First token must look like an app/binary name: letters/digits/dot/dash/underscore.
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._\-+]{0,40}", tokens[0]):
        return False
    # "start over", "run away", "start with the outline": the verb is not opening anything.
    if tokens[0].lower() in _NOT_AN_APP_NAME:
        return False
    return True


# Words that follow "start"/"run"/"open" in ordinary speech and are never what gets opened.
_NOT_AN_APP_NAME = frozenset((
    "over", "again", "away", "now", "up", "off", "out", "with", "by", "from", "on", "at", "in", "to", "through",
    "that", "this", "it", "them", "me", "us", "as", "for", "into", "around", "ahead", "fresh", "afresh", "here", "there",
))


# Common TLDs the user might dictate. STT drops the dot, so "open github com"
# arrives as the two-token target "github com" and "open github dot com" as
# "github dot com" — both are web addresses, not installable apps.
_URL_TLDS = frozenset({
    "com", "org", "net", "io", "gov", "edu", "co", "uk", "ie", "dev",
    "app", "ai", "me", "info", "xyz", "tv", "fm", "cloud", "online", "site",
})

# The endings that are also ordinary words. Said without a dot after a name they describe the
# thing ("nasa site", "apple tv", "notes app", "google cloud"), so they make an address only
# when written or spoken with the dot: "open nasa site" used to open https://nasa.site.
_SPOKEN_TLDS = _URL_TLDS - {"site", "app", "tv", "me", "info", "cloud", "online", "dev", "ai", "fm", "co"}

# Named sites users say without a TLD — open in the browser, not as an installed app.
from eli.execution.app_aliases import WEBSITE_ALIASES


# Dotted names that are files, not websites: "open notes.txt" is a file.
_FILE_EXTENSIONS = frozenset({
    "txt", "md", "pdf", "doc", "docx", "odt", "rtf", "xls", "xlsx", "ods", "csv", "tsv",
    "ppt", "pptx", "odp", "json", "yaml", "yml", "toml", "ini", "cfg", "conf", "log", "xml",
    "py", "js", "ts", "jsx", "tsx", "sh", "bash", "c", "h", "cpp", "hpp", "rs", "go", "java",
    "kt", "rb", "php", "lua", "sql", "db", "sqlite", "sqlite3", "gguf", "bin", "safetensors",
    "png", "jpg", "jpeg", "gif", "webp", "bmp", "svg", "ico", "tif", "tiff", "mp3", "wav", "flac", "ogg",
    "m4a", "mp4", "mkv", "avi", "mov", "webm", "zip", "tar", "gz", "xz", "7z", "rar", "deb",
    "rpm", "appimage", "exe", "msi", "dmg", "iso", "desktop", "html", "htm", "css", "ipynb",
})
# "open cinejoy.pk in web" / "... in the browser": says where to open it, not what it is.
_IN_WEB_SUFFIX_RE = re.compile(
    r"\s+(?:in|on|with|using)\s+(?:the\s+|a\s+|my\s+)?(?:web(?:\s+browser)?|browser|"
    r"internet|chrome|chromium|firefox|brave)\s*$", re.I)


_ORDINALS = {"first": 1, "1st": 1, "top": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3, "fourth": 4, "4th": 4,
             "fifth": 5, "5th": 5}
_A_PAGE = r"(?:web\s?sites?|sites?|web\s?pages?|home\s?pages?|pages?|links?|urls?|address(?:es)?|results?|articles?)"
_AGAIN = r"(?:\s+(?:again|you (?:just )?(?:found|mentioned|listed|gave me|showed me|linked)|from (?:before|earlier|above)))?"
# "that website", "the second link". A bare "it" or "that" points at a page only when the
# command says where to open it ("open it in the browser").
_POINTS_AT_A_PAGE_RE = re.compile(
    r"(?:that|this|the|the same|those|these)(?:\s+(?P<which>" + "|".join(_ORDINALS) + r"))?\s+" + _A_PAGE + _AGAIN, re.I)
_POINTS_BACK_RE = re.compile(r"(?:it|that|this|them|those|these|(?:that|the) (?:same )?one)" + _AGAIN, re.I)
_AFTERTHOUGHT_RE = re.compile(r"(?:\s+(?:instead|then|please|now|for me|too|as well))+\s*$", re.I)
_NOT_A_NAME = frozenset(("my", "the", "a", "an", "this", "that", "our", "your", "some", "any", "web", "new", "which", "what"))
_NAMED_SITE_RE = re.compile(
    r"(?:the\s+|my\s+)?(?P<name>[\w&.'’+-]+(?:\s+[\w&.'’+-]+){0,4}?)(?:'s|’s)?\s+(?:official\s+)?"
    r"(?:web\s?site|site|web\s?page|home\s?page)", re.I)


def _looks_like_url_target(target: str) -> bool:
    """True when an OPEN target is a web address rather than an app name."""
    s = _IN_WEB_SUFFIX_RE.sub("", str(target or "").strip().lower())
    if not s:
        return False
    if re.match(r"https?://", s):
        return True
    collapsed = re.sub(r"\s+dot\s+", ".", s)
    # Spoken "<name> com" (dot dropped by STT): two tokens, trailing TLD word.
    toks = collapsed.split()
    if len(toks) == 2 and toks[1] in _SPOKEN_TLDS and re.fullmatch(r"[a-z0-9\-]+", toks[0]):
        return True
    # A single dotted name with any real TLD: "github.com", "docs.python.org",
    # "cinejoy.pk". The fixed TLD list made "open cinejoy.pk" an app to install.
    m = re.fullmatch(r"(?:www\.)?[a-z0-9\-]+(?:\.[a-z0-9\-]+)*\.([a-z]{2,24})/?(?:[/?#]\S*)?", collapsed)
    if m and m.group(1) not in _FILE_EXTENSIONS:
        return True
    # Embedded dotted domain from the known list, e.g. "github.com page".
    if re.search(r"\b[a-z0-9\-]+\.(?:%s)\b" % "|".join(_URL_TLDS), collapsed):
        return True
    return False


def web_open_target(target: str):
    """(action, args) when an OPEN target is a website or names the browser, else None.

    "cinejoy.pk in web" -> OPEN_URL https://cinejoy.pk; "quantum news in the browser"
    -> OPEN_BROWSER with that query. Shared by the router's literal pre-empt and the
    portable contract so the two can't disagree."""
    raw = str(target or "").strip()
    if _looks_like_url_target(raw):
        return "OPEN_URL", {"url": _build_url(raw)}
    rest = _IN_WEB_SUFFIX_RE.sub("", _AFTERTHOUGHT_RE.sub("", raw)).strip(" .,")
    rest = _AFTERTHOUGHT_RE.sub("", rest).strip(" .,")
    # "that website", "the second link": an address named earlier in the conversation.
    points = _POINTS_AT_A_PAGE_RE.fullmatch(rest)
    if points:
        return "OPEN_URL", {"refers_to": rest, "which": _ORDINALS.get((points.group("which") or "").lower(), 1)}
    if _IN_WEB_SUFFIX_RE.search(raw) and _POINTS_BACK_RE.fullmatch(rest):
        return "OPEN_URL", {"refers_to": rest, "which": 1}
    # "nasa website", "the bbc's home page": a site known by its name. Its address is found
    # when the command runs (eli.runtime.site_address), never made up from the name.
    site = _NAMED_SITE_RE.fullmatch(rest)
    if site and site.group("name").strip().lower() not in _NOT_A_NAME:
        name = re.sub(r"['’]s$", "", site.group("name").strip())
        known = WEBSITE_ALIASES.get(name.lower())
        return "OPEN_URL", ({"url": known} if known else {"site": name})
    if _IN_WEB_SUFFIX_RE.search(raw):
        return "OPEN_BROWSER", ({"query": rest} if rest else {})
    return None


def _build_url(target: str) -> str:
    """Normalise a dictated web address into a real https URL."""
    s = _IN_WEB_SUFFIX_RE.sub("", str(target or "").strip().lower())
    if re.match(r"https?://", s):
        return s
    s = re.sub(r"\s+dot\s+", ".", s)
    toks = s.split()
    if len(toks) == 2 and toks[1] in _SPOKEN_TLDS:
        s = toks[0] + "." + toks[1]
    s = re.sub(r"\s+", "", s)
    return "https://" + s


_SCRIPT_LANGUAGE_ALIASES = {
    "py": "python",
    "python3": "python",
    "node": "javascript",
    "nodejs": "javascript",
    "js": "javascript",
    "ts": "typescript",
    "sh": "bash",
    "shell": "bash",
    "csharp": "c#",
    "rs": "rust",
    "golang": "go",
    "ps": "powershell",
    "pwsh": "powershell",
}

_SCRIPT_LANGUAGE_NAMES = frozenset({
    "python", "bash", "zsh", "javascript", "typescript", "c", "c++", "cpp",
    "c#", "java", "rust", "go", "ruby", "php", "lua", "r", "swift",
    "kotlin", "scala", "sql", "html", "css", "json", "yaml", "yml",
    "julia", "fortran", "perl", "powershell",
})

_SCRIPT_LANGUAGE_REJECTS = frozenset({
    "a", "an", "the", "ide", "labs", "tab", "default", "previous",
    "following", "this", "that", "advanced", "basic", "simple", "new",
    "powerful", "potent",
})


def _normalise_script_language(candidate: str) -> str | None:
    value = str(candidate or "").strip().lower().rstrip(".,:;")
    if not value or value in _SCRIPT_LANGUAGE_REJECTS:
        return None
    value = _SCRIPT_LANGUAGE_ALIASES.get(value, value)
    if value in _SCRIPT_LANGUAGE_NAMES:
        return value
    return None


# Where a word names a programming language: as the kind of code to be written ("write a go program",
# "build me a small rust cli"), after in/using/with ("a script in go", "written in rust"), or as what a
# code verb writes ("write some lua to parse a log"). Go, bash, ruby, rust, java and swift are ordinary
# words too, and anywhere else they are those: "make a list of places to go" and "write it down and go"
# were Go scripts. A name that is nothing but a language ("typescript") is one wherever it stands.
_LANGUAGE_WORD = r"([a-z][a-z0-9+#.\-]{0,20})"
_LANGUAGE_PLACES = (
    re.compile(r"\b(?:write|create|generate|make|build|code|develop|implement|give\s+me)\s+(?:me\s+|us\s+)?"
               r"(?:(?:a|an|the|some|my|another|simple|small|quick|short|tiny|little|basic|new)\s+){0,3}"
               + _LANGUAGE_WORD + r"\s+(?:script|code|program(?:me)?|function|module|class|app|tool|snippet|cli|"
               r"one-?liner)s?\b"),
    re.compile(r"\b(?:in|using|with|written\s+in)\s+" + _LANGUAGE_WORD + r"(?![\w+#])"),
    re.compile(r"\b(?:write|code|program)\s+(?:me\s+|us\s+)?(?:some\s+|a\s+(?:bit|little)\s+(?:of\s+)?)?"
               + _LANGUAGE_WORD + r"\s+(?:to|that|which|for)\b"),
)
_ONLY_A_LANGUAGE = frozenset({"python", "python3", "javascript", "typescript", "golang", "kotlin", "powershell",
                              "pwsh", "csharp", "c++", "cpp", "c#", "fortran", "php", "lua", "zsh", "nodejs"})


def named_language(text: str) -> Optional[str]:
    """The programming language a request names as a language (the first one said), or None."""
    norm = normalise_voice_text(text)
    found = [(m.start(1), _normalise_script_language(m.group(1)))
             for rx in _LANGUAGE_PLACES for m in rx.finditer(norm)]
    found += [(m.start(), _normalise_script_language(m.group()))
              for m in re.finditer(r"(?<![\w+#.])[a-z][a-z0-9+#]*(?![\w+#])", norm) if m.group() in _ONLY_A_LANGUAGE]
    return min(((at, lang) for at, lang in found if lang), default=(0, None))[1]


def infer_script_language(text: str) -> str:
    norm = normalise_voice_text(text)

    language = named_language(norm)
    if language:
        return language

    if (
        re.search(r"\b(?:generate|write|create|build|make|define|implement|develop|code)\b", norm)
        and re.search(r"\b(?:script|code|program|class|function|module|object|constructor|inherit)\b", norm)
    ):
        return "python"

    return "auto"


# ── a picture to make ────────────────────────────────────────────────────────
# A request for a picture made by ELI's image engine: "generate an image of a red fox in snow", "draw me
# a lighthouse", "paint a picture of a sunset", "make a logo for a bakery". Only the desktop chat box
# knew these; on the web app, the API and MCP "draw an image of a boat by the harbour" played a song on
# Spotify and "make an image of a cat" went to chat.
_ASK_FOR_A_PICTURE = re.compile(
    r"^(?:(?:please|pls|eli|hey|ok(?:ay)?|now|just|so)[\s,]+)*"
    r"(?:(?:can|could|would|will)\s+you\s+(?:please\s+)?|i(?:'d|\s+would)\s+like\s+(?:you\s+to\s+)?"
    r"|i\s+want\s+you\s+to\s+|go\s+ahead\s+and\s+)?(?:please\s+)?"
    r"(?P<verb>generate|create|make|draw|paint|render|design|produce|sketch|illustrate)\s+(?:me\s+|us\s+)?", re.I)
# The picture as the thing made, with what describes it ("an image", "a watercolour painting", "three
# pictures"). A plain image or picture says nothing about the result; a painting or a logo does.
_PICTURE_WORD = (r"(?:image|picture|pic|photo(?:graph)?|drawing|painting|illustration|sketch|portrait|artwork|"
                 r"art(?:\s+piece)?|wallpaper|poster|logo|icon|cover(?:\s+art)?|graphic|render(?:ing)?)s?\b")
_A_PICTURE = re.compile(r"(?:(?:a|an|the|some|another|one|two|three|four|\d+)\s+)?(?:(?!of\b)[\w-]+\s+){0,3}?"
                        + _PICTURE_WORD, re.I)
_ONLY_A_PICTURE = re.compile(r"(?:(?:a|an|the|some|another|one|two|three|four|\d+)\s+)?(?:image|picture|pic|photo)s?",
                             re.I)
_AN_IMAGE_OF = re.compile(r"^(?:an?\s+)?(?:image|picture|drawing|painting)\s+of\s+", re.I)
# What comes between the picture and what it shows.
_SHOWING = re.compile(r"^(?:of|showing|depicting|with|for|about|featuring|that\s+shows|where|in\s+which)\s+", re.I)
# A picture word that names something other than a new picture: an image file, an image's status.
_NOT_A_NEW_PICTURE = re.compile(r"^(?:file|files|folder|directory|status|format|viewer|editor|size|path)\b", re.I)
# "draw" and "paint" where nothing is pictured: "draw a conclusion", "paint the fence".
_NOT_PICTURED = re.compile(
    r"^(?:(?:a|an|the|my|your|some)\s+)?(?:conclusions?|lines?|breath|bath|blank|crowd|cards?|cheque|check|salary|"
    r"lessons?|comparisons?|distinctions?|parallels?|attention|straws?|curtains?|blinds?|water|blood|fire|level|up|on|"
    r"from|out|back|near|closer|close|together|in|wall|walls|fence|house|room|door|nails|ceiling|town)\b", re.I)
_COURTESY_END = re.compile(r"(?:[\s,]+(?:please|pls|thanks|thank\s+you|for\s+me|now))*[\s.!]*$", re.I)


def image_request_prompt(text: str) -> Optional[str]:
    """What a request for a picture is to show: "a red fox in snow" in "generate an image of a red fox
    in snow", "a logo for a bakery" in "make a logo for a bakery". "" when it asks for a picture without
    saying of what ("draw a picture"); None when the text does not ask for a picture to be made. The
    router and the desktop chat box both read requests with this."""
    said = re.split(r"(?<=[.!?])\s+(?=\S)", re.sub(r"\s+", " ", str(text or "")).strip(), maxsplit=1)[0]
    head = _ASK_FOR_A_PICTURE.match(said)
    if not head:
        bare = _AN_IMAGE_OF.match(said)
        return _COURTESY_END.sub("", said[bare.end():]).strip() if bare else None
    rest = said[head.end():]
    picture = _A_PICTURE.match(rest)
    if picture:
        tail = _COURTESY_END.sub("", " " + rest[picture.end():]).strip(" ?")
        plain = bool(_ONLY_A_PICTURE.fullmatch(picture.group(0).strip()))
        # an image file, a photo album, a picture-perfect cake: the word is not the thing made
        if _NOT_A_NEW_PICTURE.match(tail) or (plain and tail and not _SHOWING.match(tail)):
            return None
        shows = _SHOWING.sub("", tail).strip()
        if not shows:
            return ""
        return shows if plain else _COURTESY_END.sub("", " " + rest).strip(" ?")
    if head.group("verb").lower() in ("draw", "paint", "sketch", "illustrate") and rest and not _NOT_PICTURED.match(rest):
        return _COURTESY_END.sub("", rest).strip(" ?") or None
    return None


# Code asked for with its testing or verification: "write a script that renames files and test it",
# "implement a function that reverses a string and make sure it works". One task for the verified
# coding agent (CODE_SOLVE), which writes, runs and repairs it. Read as a script to write and a second
# command "test it", the script was written unchecked and "test it" went to chat.
_TESTED_CODE_RE = re.compile(
    r"\b(?:code[\s_-]?solve"
    r"|solve\s+(?:this\s+|the\s+)?(?:coding|programming|algorithm|leetcode|kata)"
    r"|(?:implement|write|build|create|make|generate|develop|fix|code)\b[^.?!]*\b(?:and|with|then|that)\b[^.?!]*"
    r"\b(?:tested|test|tests|verify|verified|unit\s+tests?|passes?\s+tests?|make\s+sure\s+it\s+(?:works|passes|runs))\b"
    r"|verified\s+(?:code|solution|implementation)"
    r"|use\s+the\s+coding\s+agent)\b", re.I)
# What makes it code: a verb that only code takes, or a thing that is code.
_CODE_CONTEXT_RE = re.compile(
    r"\b(?:implement|code|refactor|debug|coding|programming|algorithm|leetcode|kata)\b"
    r"|\b(?:script|code|program(?:me)?|module|tool|app|function|class|method|algorithm|parser|api|library|"
    r"package|cli|bot|game|regex|snippet|solution|implementation)s?\b", re.I)
# The tests are the thing to write ("write unit tests for the parser"): GENERATE_TESTS, not this.
_WRITES_TESTS_RE = re.compile(
    r"\b(?:generate|write|create|add)\s+(?:some\s+|more\s+|the\s+|a\s+few\s+)?"
    r"(?:behaviou?ral\s+|unit\s+|integration\s+)?tests?\b", re.I)


def asks_for_tested_code(text: str) -> bool:
    """Whether a request asks for code to be written and tested or verified (CODE_SOLVE)."""
    norm = normalise_voice_text(text)
    return bool(_TESTED_CODE_RE.search(norm) and _CODE_CONTEXT_RE.search(norm)
                and not _WRITES_TESTS_RE.search(norm) and not _looks_like_generation_complaint(norm))


# A pomodoro to start, with the length said and whether it is a break: "start a pomodoro", "start a 50
# minute pomodoro", "begin a pomodoro for 45 minutes", "start a 10-minute pomodoro break". The length
# was never read, so every session ran 25 minutes, and a request with one in it opened an app called
# "a 50 minute pomodoro".
_POMODORO_LENGTH = r"(?P<n{0}>\d{{1,3}})\s*-?\s*(?P<u{0}>minutes?|mins?|m|hours?|hrs?|h)\b"
_POMODORO_START = re.compile(
    r"(?:please\s+)?(?:(?:can|could|would|will)\s+you\s+(?:please\s+)?)?"
    r"(?:(?:start|begin|run|set|do|kick\s+off)\s+(?:me\s+|up\s+)?(?:(?:a|an|the|my|another|one|new)\s+)?"
    r"(?:" + _POMODORO_LENGTH.format(1) + r"(?:\s+long)?\s+)?(?:new\s+)?pomodoro"
    r"(?:\s+(?P<kind>break|work))?(?:\s+(?:timer|session))?"
    r"(?:\s+(?:for|of|lasting)\s+(?:a\s+)?" + _POMODORO_LENGTH.format(2) + r")?"
    r"|pomodoro\s+start)[.!]*", re.I)


def pomodoro_request(text: str) -> Optional[dict]:
    """What a request to start a pomodoro asks for, as POMODORO_START's args: {} for the technique's
    own length, "minutes" when a length is said, "type": "break" for a break. None when the text is
    not a request to start one."""
    m = _POMODORO_START.fullmatch(normalise_voice_text(text))
    if not m:
        return None
    args: dict = {}
    n, unit = (m.group("n1"), m.group("u1")) if m.group("n1") else (m.group("n2"), m.group("u2"))
    if n:
        args["minutes"] = int(n) * (60 if unit.lower().startswith("h") else 1)
    if (m.group("kind") or "").lower() == "break":
        args["type"] = "break"
    return args


def _looks_like_generation_complaint(norm: str) -> bool:
    if not norm:
        return False
    complaint_starts = (
        "you did not", "you didn't", "you just", "that script", "this script",
        "why did you", "why didn't you", "where is", "where did", "it did not",
        "it didn't", "your code", "your script",
    )
    complaint_phrases = (
        "did not generate", "didn't generate", "never ran", "not generated",
        "nothing to do with", "less in content", "no ide opened",
        "did not open", "didn't open", "dump it into chat", "not provide any path",
        "where is it",
    )
    return norm.startswith(complaint_starts) or any(p in norm for p in complaint_phrases)


def try_route(text: str) -> Optional[dict]:
    if _eli_phase10_blocks_media_intent(text):
        return None
    raw = str(text or "").strip()
    norm = normalise_voice_text(raw)
    if not norm:
        return None

    if pomodoro_request(norm) is not None:     # the router's (POMODORO_START with its length)
        return None

    # ── Shell command prepass ────────────────────────────────────────────────
    # Must fire BEFORE the OPEN_APP "run X" pattern so "run ls", "run ps",
    # "run git status" etc. route to SHELL_EXEC, not PulseAudio / some random app.
    _PORTABLE_SHELL_CMDS = frozenset({
        "ls", "cd", "pwd", "cat", "head", "tail", "grep", "find", "wc",
        "date", "df", "du", "free", "top", "ps", "kill", "chmod", "chown",
        "cp", "mv", "rm", "mkdir", "rmdir", "touch", "echo", "which", "whoami",
        "uname", "uptime", "hostname", "ip", "ifconfig", "ping", "curl", "wget",
        "tar", "zip", "unzip", "apt", "pip", "npm", "git", "docker", "systemctl",
        "python", "python3", "bash", "sh", "env", "export", "source", "less", "more",
        "htop", "nano", "vim", "vi", "ssh", "scp", "rsync", "nc", "netstat", "ss",
        "lsblk", "lsusb", "lspci", "dmesg", "journalctl", "lsof", "strace",
        "make", "cmake", "gcc", "g++", "cargo", "go", "java", "node", "ruby",
    })
    m_shell = re.fullmatch(r"(?:run|execute)\s+(\S+(?:\s+.+)?)", norm)
    if m_shell:
        parts = m_shell.group(1).strip().split()
        if parts and parts[0].lower() in _PORTABLE_SHELL_CMDS:
            # Extract the command from the original text, not the lowercased norm: shell commands
            # are case-sensitive (paths, -R vs -r). norm only detects that this is a shell command.
            _raw_collapsed = re.sub(r"\s+", " ", raw).strip()
            m_shell_raw = re.match(r"(?i)(?:run|execute)\s+(\S+(?:\s+.+)?)", _raw_collapsed)
            _cmd = (m_shell_raw.group(1).strip() if m_shell_raw
                    else m_shell.group(1).strip())
            return {
                "action": "SHELL_EXEC",
                "args": {"cmd": _cmd},
                "confidence": 0.96,
                "meta": {"matched_by": "portable_intent_contract.shell_exec"},
            }

    # Voice/STT diagnostics — defer to core_router (STT_DIAGNOSTICS), not OPEN_APP.
    if re.search(
        r"\b(voice|stt|speech|whisper|microphone|mic)\s+diagnostics?\b"
        r"|\bdiagnostics?\s+(voice|stt|speech|whisper|microphone|mic)\b"
        r"|\brun\s+voice\s+diagnostics?\b"
        r"|\bcheck\s+(the\s+)?(microphone|mic)\b",
        norm,
    ):
        return None

    # "please open the browser and search for KITE" never reached this matcher because of the leading
    # politeness marker, so nothing opened. Stripped for this match only, to keep the blast radius
    # small.
    _norm_cmd = re.sub(r"^(?:please|pls|kindly|(?:could|can|would|will)\s+you(?:\s+please)?)\s+",
                       "", norm, flags=re.I).strip() or norm
    m = re.fullmatch(r"(?:open|opens|launch|start|run)\s+(.+)", _norm_cmd)
    if m:
        target = _clean_target(m.group(1))
        # Deictic targets ("open it / that / this / here / there") mean "open what I'm looking at",
        # a gaze-cursor double-click, not an app launch. Let them fall through to the gaze router.
        if target.lower().strip() in {
            "it", "that", "this", "these", "those", "here", "there", "them",
        } or re.fullmatch(r"(?:that|this|the|it)\s+command", target.lower().strip()):
            pass
        elif (
            target.lower().strip() in {
                "home", "home folder", "home directory", "home dir", "my home",
                "my files", "files", "file manager", "file explorer", "explorer",
                "the home folder", "the home directory", "trash",
            }
            or re.search(r"\b(folder|directory)$", target.strip(), re.I)
            or target.strip().startswith(("/", "~"))
            # Any well-known user folder (downloads, documents, desktop, pictures...), resolved from
            # the one cross-platform table. The literal list only had "downloads", so "open
            # documents" offered to install a program called "documents".
            or _known_user_dir(target)
        ):
            # File-manager and "<x> folder" requests are not app launches; let them fall through to
            # fs.open_home (OPEN_FILE_SYSTEM) so "open home folder" opens the file browser.
            pass
        elif _looks_like_url_target(target):
            # "open github com" / "open github.com" is a web address, not an app —
            # route to the browser instead of the not-installed install dialogue.
            return {
                "action": "OPEN_URL",
                "args": {"url": _build_url(target)},
                "confidence": 0.97,
                "meta": {"matched_by": "portable_intent_contract.open_url"},
            }
        elif target.lower().strip() in WEBSITE_ALIASES:
            return {
                "action": "OPEN_URL",
                "args": {"url": WEBSITE_ALIASES[target.lower().strip()]},
                "confidence": 0.97,
                "meta": {"matched_by": "portable_intent_contract.open_named_site"},
            }
        elif web_open_target(target) is not None:
            _web = web_open_target(target)
            return {
                "action": _web[0],
                "args": _web[1],
                "confidence": 0.95,
                "meta": {"matched_by": "portable_intent_contract.open_in_web"},
            }
        elif _browser_open_target(target) is not None:
            _bq = _browser_open_target(target)
            return {
                "action": "OPEN_BROWSER",
                "args": ({"query": _bq} if _bq else {}),
                "confidence": 0.98,
                "meta": {"matched_by": "portable_intent_contract.open_browser"},
            }
        elif _eli_feature(target).startswith("OPEN_"):
            # "open system settings", "open media hub": ELI's own action for it, which needs no arguments
            return {"action": _eli_feature(target), "args": {}, "confidence": 0.97,
                    "meta": {"matched_by": "portable_intent_contract.eli_feature"}}
        elif _names_an_eli_feature(target):
            pass        # "start dictation", "start a new chat": ELI's own, for the router's rule
        elif _looks_like_app_target(target):
            return {
                "action": "OPEN_APP",
                "args": {"name": target, "target": target},
                "confidence": 0.995,
                "meta": {"matched_by": "portable_intent_contract.open_app"},
            }

    if re.fullmatch(r"(?:close|closed|exit|quit)\s+(?:current\s+|the\s+)?(?:browser\s+)?tab", norm):
        return {
            "action": "KEYBOARD",
            "args": {"key": "cmdorctrl+w"},
            "confidence": 0.995,
            "meta": {"matched_by": "portable_intent_contract.close_current_tab"},
        }

    m = re.fullmatch(r"(?:close|closed|exit|quit)\s+(.+)", norm)
    if m:
        target = _clean_target(m.group(1))
        if _looks_like_app_target(target):
            return {
                "action": "CLOSE_APP",
                "args": {"name": target, "target": target},
                "confidence": 0.995,
                "meta": {"matched_by": "portable_intent_contract.close_app"},
            }

    m = re.fullmatch(r"(?:kill|force close|force quit)\s+(.+)", norm)
    if m:
        target = _clean_target(m.group(1))
        if _looks_like_app_target(target):
            return {
                "action": "CLOSE_APP",
                "args": {"name": target, "target": target, "force": True},
                "confidence": 0.995,
                "meta": {"matched_by": "portable_intent_contract.force_close_app"},
            }

    m = re.fullmatch(r"(?:minimize|minimise|hide)\s+(.+)", norm)
    if m:
        target = window_target(m.group(1))["name"]
        if _looks_like_app_target(target):
            return {
                "action": "MINIMIZE_APP",
                "args": {"name": target, "target": target},
                "confidence": 0.995,
                "meta": {"matched_by": "portable_intent_contract.minimize_app"},
            }

    # The same for making a named window big. There was no rule for it: "maximise browser" went
    # to the model, which answered MAXIMISE_WINDOW with no name, and ELI maximised its own window.
    m = (re.fullmatch(r"(?:maximize|maximise|full\s?screen)\s+(.+)", norm)
         or re.fullmatch(r"make\s+(.+?)\s+(?:full\s?screen|maximi[sz]ed|as big as (?:possible|it goes))", norm))
    if m:
        target = window_target(m.group(1))["name"]
        if _looks_like_app_target(target):
            return {
                "action": "MAXIMISE_WINDOW",
                "args": {"name": target, "target": target},
                "confidence": 0.995,
                "meta": {"matched_by": "portable_intent_contract.maximise_app"},
            }

    m = re.fullmatch(r"(?:set\s+)?volume\s+(?:to\s+)?(\d{1,3})\s*%?", norm)
    if m:
        level = max(0, min(100, int(m.group(1))))
        return {
            "action": "VOLUME",
            "args": {"level": level, "percent": level, "mode": "absolute"},
            "confidence": 0.999,
            "meta": {"matched_by": "portable_intent_contract.volume_absolute"},
        }

    m = re.fullmatch(r"play\s+(.+?)\s+(?:on|using|with)\s+(.+)", norm)
    if m:
        query = _clean_target(m.group(1))
        try:
            raw_m = re.fullmatch(r"play\s+(.+?)[\s,]+(?:on|using|with)\s+(.+)", raw, re.I)
            if raw_m:
                query = _clean_target(raw_m.group(1))
        except Exception:
            pass
        target = _normalise_media_service(m.group(2))
        return {
            "action": "PLAY_MEDIA",
            "args": {"query": query, "target": target, "service": target},
            "confidence": 0.995,
            "meta": {"matched_by": "portable_intent_contract.play_query_on_target"},
        }

    # Desktop control — defer to core router (MOUSE_CONTROL / SCREEN_LOCATE).
    if re.search(
        r"\b(?:move|nudge|shift|scroll|click|tap|press)\b.*\b(?:mouse|cursor|pointer)\b"
        r"|\b(?:mouse|cursor|pointer)\b.*\b(?:move|nudge|shift|click|scroll)\b"
        r"|\bscroll\s+(?:up|down)\b"
        r"|\b(?:click|tap|press)\s+(?:the\s+)?\w+\s+button\b",
        norm,
    ):
        return None

    m = re.fullmatch(r"(.+?)\s+by\s+(.+)", norm)
    if m and len(norm.split()) >= 4:
        # Guard against conversational sentences where "by" is a preposition, not a "song by artist"
        # separator: the title before "by" must not contain common function/pronoun/verb words, and
        # text opening with a negation or conversational opener is blocked.
        _before_by = m.group(1).strip()
        _before_words = set(_before_by.lower().split())
        _sentence_signals = {
            "you", "will", "would", "could", "should", "can", "me", "my",
            "i", "we", "they", "he", "she", "it", "is", "are", "was",
            "were", "be", "been", "am", "no", "yes", "ok", "okay", "got",
            "get", "go", "did", "do", "does", "done", "please", "that",
            "this", "which", "what", "how", "run", "come", "take", "give",
            "your", "our", "their", "its", "first", "now", "then", "also",
            "just", "not", "never", "always", "but", "and", "or", "so",
        }
        # A genuine "song by artist" query is short and single-clause. Long utterances, or ones
        # spanning several sentences (interior . ! ?), are conversation with a stray "by".
        _too_long = len(norm.split()) > 9
        _multi_sentence = bool(re.search(r"[.!?]", raw.strip().rstrip(".!? ")))
        if (_before_words & _sentence_signals) or _too_long or _multi_sentence:
            pass  # "by" is a preposition in a sentence — not a media query
        elif image_request_prompt(raw) is not None:
            pass  # "draw an image of a boat by the harbour" is a picture to make, not a song
        else:
            query = _clean_target(raw)
            query = re.sub(r"(?i)^\s*play\s+", "", query).strip()
            target = "spotify"
            return {
                "action": "PLAY_MEDIA",
                "args": {"query": query, "target": target, "service": target},
                "confidence": 0.96,
                "meta": {"matched_by": "portable_intent_contract.implied_song_by_artist"},
            }

    wants_generation = re.search(r"\b(?:generate|write|create|build|make)\b", norm)
    wants_code = re.search(r"\b(?:script|code|program|module|tool|app)\b", norm)
    # A question is conversation, not an imperative generation command ("you do have the ability to
    # write your own code?"). Genuine "write a python script" commands are imperatives without a
    # '?'; a real request that slips through still reaches the LLM intent resolver.
    _is_question = "?" in raw
    # Reject if a negation word precedes the generation verb anywhere in the
    # same clause — "not generate a python script", "i did NOT ask you to write
    # a code" (note the words between the negation and the verb).
    _negated_generation = bool(wants_generation and re.search(
        r"\b(?:not|don'?t|didn'?t|doesn'?t|won'?t|never|no|stop|without|"
        r"cannot|can'?t|rather\s+than|instead\s+of)\b[^.?!]*?\b"
        r"(?:generate|write|create|build|make)\b", norm))
    # Reject when the generation verb is subordinate to another verb (it is
    # being talked ABOUT, not commanded) — "the ability to write code",
    # "i asked you to write", "trying to make a tool".
    _subordinate_generation = bool(wants_generation and re.search(
        r"\b(?:ability|able|want|wanted|need|needed|ask|asked|tell|told|"
        r"trying|try|going|supposed|meant|ought|refuse|refused|capable)\b"
        r"[^.?!]*?\bto\s+(?:generate|write|create|build|make)\b", norm))
    # "make sure/sense/it/certain/use/note/do" are conversational idioms, not
    # code-generation commands. Only flag as generation if a real imperative
    # verb (generate/write/create/build) is present, or "make" is not in an idiom.
    _make_idiom_only = bool(
        wants_generation
        and not re.search(r"\b(?:generate|write|create|build)\b", norm)
        and re.search(r"\bmake\s+(?:sure|sense|it|this|that|certain|use|note|do|up|mention)\b", norm)
    )
    # "code" used as a noun referring to existing code (noticed/seen/the/your/their
    # code changes/base/review) is not a generation target.
    _code_is_reference = bool(
        wants_code
        and re.search(r"\b(?:script|code|program)\b", norm)
        and re.search(r"\b(?:noticed|seen|the|your|their|my|our|its|this|that|"
                      r"existing|current|latest)\s+(?:own\s+)?(?:code|script|program)\b", norm)
    )
    if (wants_generation and wants_code
            and not _is_question
            and not _looks_like_generation_complaint(norm)
            and not _negated_generation
            and not _subordinate_generation
            and not _make_idiom_only
            and not _code_is_reference
            # code to be tested as well as written is the coding agent's (the router's CODE_SOLVE)
            and not asks_for_tested_code(raw)):
        language = infer_script_language(raw)
        return {
            "action": "GENERATE_SCRIPT",
            "args": {
                "description": raw,
                "prompt": raw,
                "language": language,
                "destination": "labs_sim_ide",
                "open_in_labs": True,
                "open_in_ide": True,
            },
            "confidence": 0.995,
            "meta": {"matched_by": "portable_intent_contract.generate_script"},
        }

    return None


def wrap_router_callable(fn):
    if not callable(fn) or getattr(fn, "_portable_intent_contract_wrapped", False):
        return fn

    def wrapped(*args, **kwargs):
        text = ""
        for item in args:
            if isinstance(item, str) and item.strip():
                text = item
                break
        if not text:
            for key in ("text", "message", "command", "prompt", "query", "utterance"):
                value = kwargs.get(key)
                if isinstance(value, str) and value.strip():
                    text = value
                    break

        route = try_route(text)
        if route is not None:
            return route
        return fn(*args, **kwargs)

    wrapped.__name__ = getattr(fn, "__name__", "wrapped")
    wrapped.__doc__ = getattr(fn, "__doc__", None)
    wrapped._portable_intent_contract_wrapped = True
    return wrapped
