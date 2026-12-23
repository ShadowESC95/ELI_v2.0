"""
eli/cognition/working_memory.py
======================================
Session-level Working Memory for ELI.

An "active dossier" for the current engagement — facts, decisions, and context
that need to survive context-window trimming but are too transient to warrant
permanent storage.

Architecture
-----------
WorkingMemory sits between the AgentBus and the system-prompt builder.
It holds a small, ordered set of "pinned facts" — items flagged as
important enough to appear in every remaining turn of the session.

Pinning triggers (auto):
  - Memory with importance >= 0.75 retrieved on current turn
  - User explicitly uses "remember", "note that", "keep in mind"
  - High-confidence structured facts (identity, preference, name)
  - KG entities extracted this session

Pinning triggers (manual):
  - External code calls wm.pin(text, source)

Eviction:
  - LRU by last-referenced turn (keeps the buffer small)
  - Hard cap: MAX_PINS items
  - Items older than MAX_AGE_TURNS turns without a hit are dropped

Context injection:
  - wm.context_block() → compact string for system prompt injection
  - wm.to_memory_store() → writes pinned facts to SQLite on session end
"""

from __future__ import annotations

import re
import time
from collections import OrderedDict
from typing import Any, Dict, List, Optional


MAX_PINS = 20          # hard cap on pinned items
MAX_AGE_TURNS = 40     # evict if not referenced for this many turns
MAX_AGE_SECONDS = 86400.0 * 3  # wall-clock backstop -- see _evict_stale
IMPORTANCE_THRESHOLD = 0.65  # auto-pin memories above this score
_RECALL_PIN_TURNS = 1  # a recalled pin is shown on the turn it came back and the next
_RECALL_PIN_SHOWN = 5

# Executor command echoes ("SET_USER_NAME: Got it. I'll call you SCREENSHOT.") are ALL-CAPS token +
# colon. They are tool output, not user facts, and pinning them made the model call the user
# SCREENSHOT. Real facts are mixed-case, so no legitimate pin is rejected.
_ACTION_ECHO_RE = re.compile(r"^\s*[A-Z][A-Z0-9_]{3,}\s*:")


def _is_junk_pin(text: str) -> bool:
    return bool(_ACTION_ECHO_RE.match(text or ""))


def _age_label(age_seconds: float) -> str:
    """Human age suffix, e.g. '(pinned 2d ago)'. Empty for anything under 4h
    -- a fact pinned minutes ago needs no age annotation cluttering the
    prompt; the model already has this turn's own timeline for that."""
    hours = age_seconds / 3600.0
    if hours < 4:
        return ""
    if hours < 48:
        return f"(pinned {hours:.0f}h ago)"
    return f"(pinned {hours / 24:.0f}d ago)"


class _PinnedFact:
    __slots__ = ("text", "source", "pinned_at_turn", "last_hit_turn",
                 "hit_count", "importance", "ts", "last_hit_ts")

    def __init__(self, text: str, source: str, turn: int,
                 importance: float = 0.5, ts: Optional[float] = None):
        self.text = text
        self.source = source
        self.pinned_at_turn = turn
        self.last_hit_turn = turn
        self.hit_count = 1
        self.importance = importance
        # When this fact was first pinned (wall-clock, immutable). restore() used to reset it to
        # now, discarding the real age of every cross-session fact. It reads back the persisted
        # `saved_at`; it now backs the age display.
        self.ts = float(ts) if ts is not None else time.time()
        # Wall-clock of the last reference, next to last_hit_turn (a turn count), so staleness can
        # be judged by elapsed time too. A restored fact starts "last touched" at restore time.
        self.last_hit_ts = time.time()

    def touch(self, turn: int) -> None:
        self.last_hit_turn = turn
        self.last_hit_ts = time.time()
        self.hit_count += 1


class WorkingMemory:
    """
    Session-scoped working memory.  One instance per CognitiveEngine session.

    Usage
    -----
        wm = WorkingMemory()
                try:
                    from eli.kernel.state import get_user_name as _eli_get_user_name
                    _eli_name = (_eli_get_user_name() or "").strip()
                    if _eli_name:
                        wm.pin(f"User's name is {_eli_name}", source="identity")
                except Exception:
                    pass
        wm.absorb_memory_hits(memory_hits, current_turn=5)
        system += wm.context_block()
    """

    def __init__(self):
        self._facts: OrderedDict[str, _PinnedFact] = OrderedDict()
        self._turn: int = 0

    # ── Public API ────────────────────────────────────────────────────────────

    def advance_turn(self) -> None:
        """Call once per request before processing."""
        self._turn += 1
        self._evict_stale()

    def pin(self, text: str, source: str = "auto",
            importance: float = 0.5, ts: Optional[float] = None) -> bool:
        """
        Pin a fact.  Returns True if newly added, False if already present
        (which still refreshes the hit counter).
        """
        # Never pin tool-output echoes (e.g. "SET_USER_NAME: ... I'll call you
        # SCREENSHOT.") — they masquerade as high-importance facts and corrupt
        # the persona brief on every subsequent turn.
        if _is_junk_pin(text):
            return False

        key = self._key(text)
        if key in self._facts:
            self._facts[key].touch(self._turn)
            self._facts[key].importance = max(
                self._facts[key].importance, importance)
            return False

        # Enforce cap: evict lowest-importance oldest fact first
        if len(self._facts) >= MAX_PINS:
            self._evict_one()

        self._facts[key] = _PinnedFact(text, source, self._turn, importance, ts=ts)
        return True

    def absorb_memory_hits(
        self, hits: List[Dict[str, Any]], current_turn: Optional[int] = None
    ) -> int:
        """
        Auto-pin high-importance memories from a recall batch.
        Returns the number of newly pinned facts.
        """
        if current_turn is not None:
            self._turn = current_turn
        pinned = 0
        for hit in hits or []:
            imp = float(hit.get("importance", 0.5))
            text = (hit.get("text") or hit.get("content") or "").strip()
            if not text:
                continue
            if imp >= IMPORTANCE_THRESHOLD:
                # keep the memory's own date, not "now"
                _hit_ts = hit.get("event_ts") or hit.get("ts") or hit.get("timestamp")
                try:
                    _hit_ts = float(_hit_ts) if _hit_ts else None
                except (TypeError, ValueError):
                    _hit_ts = None
                if self.pin(text, source="memory_recall", importance=imp, ts=_hit_ts):
                    pinned += 1
        return pinned

    def absorb_user_message(self, user_input: str) -> None:
        """
        Scan user message for explicit pin triggers and extract
        the fact to be pinned.
        """
        low = (user_input or "").lower().strip()
        # Detect: "remember that X", "note that X", "keep in mind X", etc.
        _triggers = (
            r"(?:please\s+)?remember\s+(?:that\s+)?(.+)",
            r"(?:please\s+)?note\s+that\s+(.+)",
            r"keep\s+in\s+mind\s+(?:that\s+)?(.+)",
            r"don'?t\s+forget\s+(?:that\s+)?(.+)",
            r"make\s+a\s+note\s+(?:that\s+)?(.+)",
            r"store\s+this[:\s]+(.+)",
            r"save\s+this[:\s]+(.+)",
        )
        for pat in _triggers:
            m = re.search(pat, low, re.IGNORECASE)
            if m:
                fact = m.group(1).strip().rstrip(".!?,")
                if len(fact) >= 8:
                    self.pin(fact, source="user_explicit", importance=0.95)
                return  # only process first trigger per message

        # A name only through the shared extractor: the old "my name is (.+)" pinned
        # "User identity: my name is not fucking listed", and "i'm X" pinned moods.
        try:
            from eli.runtime.identity_validation import extract_explicit_identity_facts
            _facts = extract_explicit_identity_facts(user_input)
            _nm = _facts.get("preferred_name") or _facts.get("name") or _facts.get("nickname")
            if _nm:
                self.pin(f"User's name is {_nm}", source="identity_extract", importance=0.85)
        except Exception:
            pass
        _identity = (
            r"i\s+work\s+(?:at|for|as)\s+(.+?)(?:\s+and|\.|,|$)",
            r"i\s+prefer\s+(.+?)(?:\s+and|\.|,|$)",
            r"i\s+like\s+(.+?)(?:\s+and|\.|,|$)",
        )
        for pat in _identity:
            m = re.search(pat, low, re.IGNORECASE)
            if m:
                raw = m.group(1).strip().rstrip(".!?,")
                if len(raw) >= 2:
                    full = f"User identity: {m.group(0).strip()}"
                    self.pin(full, source="identity_extract", importance=0.85)

        # Session/device/plan corrections — pin immediately so ELI does not
        # confuse this machine with prior sessions (laptop vs PC, travel, etc.).
        if re.search(
            r"\b(on (the|my) (pc|laptop|phone|machine)|not the laptop|beside me|"
            r"talking to you on|i live in|he lives in|driving from|collect him|"
            r"bring him back|mixed up|not listening|you got.*wrong)\b",
            low,
        ):
            snippet = str(user_input or "").strip()
            if len(snippet) > 280:
                snippet = snippet[:277].rstrip() + "..."
            if len(snippet) >= 12:
                self.pin(snippet, source="session_context", importance=0.93)

    def context_block(self) -> str:
        """
        Return a compact string block for injection into the system prompt.
        Empty string if nothing is pinned.
        """
        if not self._facts:
            return ""
        now = time.time()
        lines = ["WORKING MEMORY (pinned facts for this session):"]
        # A recalled memory is pinned when a search returns it and stays relevant while searches
        # keep returning it. Shown every turn regardless, a session filled the block with weeks-old
        # quotes ("stayed up far too late last night") whatever was being asked.
        _recalled = [f for f in self._facts.values() if f.source == "memory_recall"
                     and self._turn - f.last_hit_turn <= _RECALL_PIN_TURNS]
        _recalled = sorted(_recalled, key=lambda f: (f.last_hit_turn, f.importance),
                           reverse=True)[:_RECALL_PIN_SHOWN]
        shown = [f for f in self._facts.values() if f.source != "memory_recall"] + _recalled
        if not shown:
            return ""
        for fact in sorted(shown, key=lambda f: f.importance, reverse=True):
            src = f"({fact.source})" if fact.source != "auto" else ""
            age = _age_label(now - fact.ts)
            if fact.source == "memory_recall":
                # ts is when it was said; "pinned 19d ago" let "last night" in it read as last night
                try:
                    from eli.cognition.evidence_format import turn_stamp
                    said = turn_stamp(fact.ts, now)
                    age = f"(said {said})" if said else age
                except Exception:
                    pass
            suffix = " ".join(p for p in (src, age) if p)
            lines.append(f"  • {fact.text} {suffix}".rstrip())
        return "\n".join(lines)

    def flush_to_memory(self, memory_store: Any) -> int:
        """
        Persist high-importance pinned facts to permanent memory on session end.
        Returns number of facts persisted.
        """
        saved = 0
        for fact in self._facts.values():
            # recalled pins are already stored; re-saving them re-dated old statements and duplicated them
            if fact.source == "memory_recall":
                continue
            if fact.importance >= 0.8 and fact.hit_count >= 2:
                try:
                    memory_store.store_memory(
                        fact.text,
                        tags=["working_memory", fact.source, "session_pin"],
                        source="working_memory",
                        kind="fact",
                        importance=fact.importance,
                    )
                    saved += 1
                except Exception:
                    pass
        return saved

    @staticmethod
    def _ensure_table(conn: Any) -> None:
        """working_memory_pins, as persist() writes it and the first run builds it."""
        conn.execute("""
            CREATE TABLE IF NOT EXISTS working_memory_pins (
                key TEXT PRIMARY KEY,
                text TEXT NOT NULL,
                source TEXT DEFAULT 'auto',
                importance REAL DEFAULT 0.5,
                hit_count INTEGER DEFAULT 1,
                saved_at REAL
            )
        """)
        if "last_hit" not in {r[1] for r in conn.execute("PRAGMA table_info(working_memory_pins)")}:
            conn.execute("ALTER TABLE working_memory_pins ADD COLUMN last_hit REAL")

    def persist(self, db_path: str) -> None:
        """Persist high-importance pinned facts to SQLite for cross-session recovery."""
        import sqlite3
        try:
            conn = sqlite3.connect(str(db_path))
            self._ensure_table(conn)
            conn.execute("DELETE FROM working_memory_pins")
            for key, fact in self._facts.items():
                # A recalled memory is already in long-term memory and comes back when it is
                # relevant. Carried over as a pin it showed up in every prompt of every later
                # session, 59 days on ("stayed up far too late last night").
                if fact.source == "memory_recall":
                    continue
                if fact.importance >= 0.65:
                    # saved_at stores the fact's original pin time (fact.ts), not the flush time, so
                    # a restored fact isn't made to look as old as its last persist() call.
                    conn.execute(
                        "INSERT OR REPLACE INTO working_memory_pins "
                        "(key, text, source, importance, hit_count, saved_at, last_hit) "
                        "VALUES (?,?,?,?,?,?,?)",
                        (key, fact.text, fact.source, fact.importance, fact.hit_count, fact.ts,
                         fact.last_hit_ts),
                    )
            conn.commit()
            conn.close()
        except Exception:
            pass

    def restore(self, db_path: str) -> int:
        """Load pinned facts from SQLite into this session. Returns count loaded."""
        import sqlite3
        loaded = 0
        try:
            conn = sqlite3.connect(str(db_path))
            try:
                cols = {r[1] for r in conn.execute("PRAGMA table_info(working_memory_pins)")}
                last_hit = "last_hit" if "last_hit" in cols else "saved_at"
                rows = conn.execute(
                    "SELECT key, text, source, importance, hit_count, saved_at, " + last_hit + " "
                    "FROM working_memory_pins WHERE COALESCE(source, '') != 'memory_recall' "
                    "ORDER BY importance DESC LIMIT ?",
                    (MAX_PINS,),
                ).fetchall()
            except Exception:
                conn.close()
                return 0
            conn.close()
            for row in rows:
                key, text, source, importance, hit_count, saved_at, last_hit_ts = row
                if text and text.strip():
                    # saved_at is this fact's real original pin time, written
                    # by persist() -- preserve it instead of reporting every
                    # restored fact as freshly pinned "now".
                    fact = _PinnedFact(text, source or "auto", self._turn,
                                       float(importance or 0.5), ts=saved_at)
                    fact.hit_count = int(hit_count or 1)
                    # When it was last used, not "now": a restore used to make every pin look
                    # freshly reaffirmed, so nothing carried over ever aged out.
                    if last_hit_ts:
                        fact.last_hit_ts = float(last_hit_ts)
                    self._facts[key or self._key(text)] = fact
                    loaded += 1
            self._evict_stale()
            loaded = min(loaded, len(self._facts))
        except Exception:
            pass
        return loaded

    def summary(self) -> Dict[str, Any]:
        now = time.time()
        return {
            "turn": self._turn,
            "pinned_count": len(self._facts),
            "facts": [
                {"text": f.text[:80], "importance": f.importance,
                 "source": f.source, "hits": f.hit_count,
                 "pinned_at": f.ts, "age_seconds": round(now - f.ts, 1)}
                for f in sorted(self._facts.values(),
                                key=lambda x: x.importance, reverse=True)
            ],
        }

    # ── Internal ──────────────────────────────────────────────────────────────

    @staticmethod
    def _key(text: str) -> str:
        """Normalise text to a dedup key."""
        return re.sub(r"\s+", " ", (text or "").lower().strip())[:120]

    def _evict_stale(self) -> None:
        """Remove facts not referenced in the last MAX_AGE_TURNS turns, OR
        not referenced in MAX_AGE_SECONDS of wall-clock time (by last_hit_ts,
        NOT ts -- a fact reaffirmed daily must not age out just because it
        was first pinned a while ago).

        Turn count alone under-evicts a session that's left open but chatted
        with rarely: a user who sends one message every few days would need
        MAX_AGE_TURNS separate DAYS before a stale pin from the first message
        ever aged out, since the turn counter barely moves. The wall-clock
        check catches that case; the turn check still catches a BUSY session
        where MAX_AGE_TURNS passes quickly but little real time has."""
        now = time.time()
        stale = [
            k for k, f in self._facts.items()
            if (self._turn - f.last_hit_turn) > MAX_AGE_TURNS
            or (now - f.last_hit_ts) > MAX_AGE_SECONDS
        ]
        for k in stale:
            del self._facts[k]

    def _evict_one(self) -> None:
        """Evict the lowest-salience (importance × recency) fact."""
        if not self._facts:
            return
        worst = min(
            self._facts.keys(),
            key=lambda k: (
                self._facts[k].importance * 0.6
                + (self._turn - self._facts[k].last_hit_turn) * -0.01
            ),
        )
        del self._facts[worst]
