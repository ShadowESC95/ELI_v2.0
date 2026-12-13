"""Shared turn retrieval — single owner for semantic + conversation recall.

Both ``AgentBus`` (``BusMemoryAgent``) and ``AgentOrchestrator`` call here so
memory is not searched twice with divergent budgets on the same turn.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from eli.utils.log import get_logger

log = get_logger(__name__)


@dataclass
class TurnRetrievalResult:
    semantic_hits: List[Dict[str, Any]] = field(default_factory=list)
    conv_hits: List[Dict[str, Any]] = field(default_factory=list)
    recent_turns: List[Dict[str, Any]] = field(default_factory=list)
    summaries: List[Dict[str, Any]] = field(default_factory=list)
    contradictions: List[Dict[str, Any]] = field(default_factory=list)
    elapsed_ms: float = 0.0
    cache_key: str = ""
    window_stats: Dict[str, Any] = field(default_factory=dict)
    searched: Dict[str, Any] = field(default_factory=dict)
    # With a time window: every action ELI ran in it, from the evidence ledger.
    actions: List[Dict[str, Any]] = field(default_factory=list)

# Per-process turn cache: key → (monotonic_ts, result)
_TURN_CACHE: Dict[str, tuple[float, TurnRetrievalResult]] = {}
_CACHE_TTL_S = 8.0


def _cache_get(key: str) -> Optional[TurnRetrievalResult]:
    slot = _TURN_CACHE.get(key)
    if slot is None:
        return None
    ts, entry = slot
    if (time.monotonic() - ts) > _CACHE_TTL_S:
        _TURN_CACHE.pop(key, None)
        return None
    return entry


def invalidate_turn_cache(session_id: str = "") -> None:
    if not session_id:
        _TURN_CACHE.clear()
        return
    prefix = f"{session_id}:"
    for k in list(_TURN_CACHE):
        if k.startswith(prefix):
            _TURN_CACHE.pop(k, None)


_THIN_EVIDENCE = 3
# A period question reads every turn and action in the period; the period log picks what fits
# when it is rendered. 72 user turns covered half of one busy day.
_WINDOW_ROWS = 400


def _is_owner(user_id: str) -> bool:
    """Executions recorded without a user (everything before they carried one, and the desktop
    app's own) are the owner's; another API user must not be shown them."""
    if not user_id:
        return True
    try:
        from eli.kernel.state import get_active_user_id
        return str(user_id) == str(get_active_user_id())
    except Exception:
        return True


def _tunable(key: str, fallback: int) -> int:
    """Tier-scaled tunable (these were a fixed 4)."""
    try:
        from eli.core.cognition_tunables import snapshot as _cog_snapshot
        return max(0, int(_cog_snapshot().get(key, fallback)))
    except Exception:
        return fallback
_EXACT_TOKEN = re.compile(r"[A-Za-z]{2,}-\d{2,}[A-Za-z0-9-]*|\b\d{4,}\b|\"([^\"]{3,60})\"")


def _exact_token_hits(mem: Any, query: str, have: List[Dict[str, Any]], verified_only: bool) -> List[Dict[str, Any]]:
    """Codes, numbers and quoted phrases are looked up as written, so an embedding that blurs them cannot lose them."""
    seen = {h.get("id") for h in have if h.get("id")}
    out: List[Dict[str, Any]] = []
    for m in list(_EXACT_TOKEN.finditer(query or ""))[:3]:
        token = m.group(1) or m.group(0)
        try:
            for h in mem.recall_memory(token, limit=_tunable("cog.mem_exact_token_recall", 6),
                                       verified_only=verified_only) or []:
                if h.get("id") not in seen and token.lower() in str(h.get("text") or h.get("content") or "").lower():
                    seen.add(h.get("id"))
                    out.append(h)
        except Exception:
            log.debug("exact token lookup failed", exc_info=True)
    return out


def _archive_hits(mem: Any, query: str) -> List[Dict[str, Any]]:
    """Faded rows are out of normal recall, not gone: search them only when live evidence is thin, and label them."""
    try:
        return [{"id": f"archive:{r['id']}", "text": r["text"], "content": r["text"], "source": "archive", "kind": "archived",
                 "score": 0.5, "importance": 0.4, "timestamp": r.get("archived_at"), "origin": r.get("origin"),
                 "verification_status": "verified"}
                for r in mem.search_archive(query, limit=_tunable("cog.mem_archive_recall", 8))]
    except Exception:
        log.debug("archive search failed", exc_info=True)
        return []


def _claim_hits(mem: Any, query: str, window: Optional[tuple]) -> List[Dict[str, Any]]:
    """Dated claims as evidence: what held during the period asked about, else the standing claims the question touches."""
    try:
        from eli.memory import claims as _claims
        if window:
            rows = mem.claims_during(window[0], window[1])
        else:
            # Words that say what the question is about. Every question shares "you" and "what" with some
            # stored preference that quotes the user, and the first eight of those crowded out the claim
            # asked for ("what am I currently watching" got eight preferences and no show).
            from eli.memory.unified_retrieval import _STOP
            words = {w for w in re.findall(r"[a-z]{3,}", (query or "").lower())} - _STOP
            broad = bool(re.search(r"\b(?:about me|know about|remember about|my (?:job|work|home|pet))\b",
                                   (query or "").lower()))

            def _fit(c):
                in_relation = len(words & set(re.findall(r"[a-z]{3,}", str(c["relation"]).replace("_", " ").lower())))
                in_value = len(words & set(re.findall(r"[a-z]{3,}", str(c["value"]).lower())))
                return 2 * in_relation + in_value

            rows = [c for c in (mem.claims_current() + mem.claims_disputed()) if broad or _fit(c)]
            rows.sort(key=lambda c: (_fit(c), float(c.get("valid_from") or c.get("recorded_at") or 0)), reverse=True)
        return [{"id": f"claim:{c['id']}", "text": _claims.describe(c), "content": _claims.describe(c),
                 "source": "claims", "kind": "claim", "score": 0.9, "importance": 0.8,
                 "timestamp": c["recorded_at"], "event_ts": c["valid_from"] or c["recorded_at"],
                 "origin": "user_said", "verification_status": "verified"} for c in rows[:8]]
    except Exception:
        log.debug("claim evidence unavailable", exc_info=True)
        return []


def retrieve_for_turn(
    mem: Any,
    query: str,
    *,
    user_id: str = "",
    session_id: str = "",
    semantic_limit: int = 12,
    conv_limit: int = 8,
    recent_limit: int = 12,
    summary_limit: int = 4,
    hop2_limit: int = 6,
    merge_cap: int = 24,
    enable_hop2: bool = True,
    rerank: bool = True,
    use_cache: bool = True,
    verified_only: bool = True,
    window: Optional[tuple] = None,
) -> TurnRetrievalResult:
    """Retrieve, optionally deepen, rerank, and dedupe memory evidence for one turn."""
    t0 = time.perf_counter()
    q = (query or "").strip()
    # Every limit is part of the key: the deepening loop repeats the same query with larger limits,
    # and must not be handed the shallower result it just had.
    cache_key = (f"{session_id}:{user_id}:{q.lower()[:240]}:{window}:"
                 f"{semantic_limit}:{conv_limit}:{recent_limit}:{summary_limit}:{hop2_limit}:{merge_cap}:{verified_only}")
    if use_cache:
        cached = _cache_get(cache_key)
        if cached is not None:
            return cached

    raw_hits: List[Dict[str, Any]] = []
    try:
        raw_hits = list(
            mem.recall_memory(q, limit=int(semantic_limit), verified_only=verified_only) or []
        )
    except Exception as exc:
        log.debug(f"[RETRIEVAL] recall_memory failed: {exc}")

    conv_hits: List[Dict[str, Any]] = []
    try:
        if window:
            # what the user said inside the period asked about, oldest first (all of the owner's turns)
            conv_hits = list(mem.get_recent_conversation(
                limit=max(int(conv_limit) * 3, _WINDOW_ROWS), since=window[0], until=window[1],
                role="user") or [])
        else:
            conv_hits = list(mem.search_conversations(q, user_id=user_id, limit=int(conv_limit)) or [])
    except Exception:
        log.debug("suppressed exception", exc_info=True)

    recent: List[Dict[str, Any]] = []
    try:
        from eli.cognition.context_budget import is_recall_question
        from eli.cognition.evidence_format import this_conversation
        recent = list(mem.get_recent_conversation(limit=int(recent_limit), user_id=user_id) or [])
        # A question about the past ("what did we talk about earlier?") keeps earlier sessions'
        # turns. Anything else gets this conversation only, not the last argument.
        if not is_recall_question(q):
            recent = this_conversation(recent)
    except Exception:
        log.debug("suppressed exception", exc_info=True)

    summaries: List[Dict[str, Any]] = []
    try:
        summaries = list(mem.get_session_summaries(user_id=user_id, limit=int(summary_limit)) or [])
    except Exception:
        log.debug("suppressed exception", exc_info=True)

    if enable_hop2 and 0 < len(raw_hits) < 5:
        try:
            from eli.cognition.agent_bus import _memory_seed_terms
            _seed = (raw_hits[0].get("text") or raw_hits[0].get("content") or "")
            _terms = _memory_seed_terms(_seed, k=5)
            if _terms:
                _seen_ids = {h.get("id") for h in raw_hits if h.get("id")}
                _seen_txt = {(h.get("text") or h.get("content") or "")[:80] for h in raw_hits}
                _hop2 = mem.recall_memory(
                    " ".join(_terms), limit=int(hop2_limit), verified_only=verified_only,
                ) or []
                for _h in _hop2:
                    _hid = _h.get("id")
                    _ht = (_h.get("text") or _h.get("content") or "")[:80]
                    if (_hid and _hid in _seen_ids) or _ht in _seen_txt:
                        continue
                    raw_hits.append(_h)
                    _seen_ids.add(_hid)
                    _seen_txt.add(_ht)
                    if len(raw_hits) >= int(merge_cap):
                        break
        except Exception:
            log.debug("suppressed exception", exc_info=True)

    window_stats: Dict[str, Any] = {}
    actions: List[Dict[str, Any]] = []
    if window:
        from eli.cognition.evidence_format import row_time
        candidates = len(raw_hits)
        added = 0
        try:
            seen = {h.get("id") for h in raw_hits if h.get("id")}
            timed = [h for h in mem.memories_between(window[0], window[1], limit=max(int(merge_cap), 24),
                                                     verified_only=verified_only) if h["id"] not in seen]
            raw_hits += timed
            added = len(timed)
        except Exception:
            log.debug("suppressed exception", exc_info=True)
        _before_window = list(raw_hits)
        raw_hits = [h for h in raw_hits if window[0] <= (row_time(h) or 0) < window[1]]
        outside = 0
        if not raw_hits and _before_window:
            # Nothing on the days asked about. Keep the closest matches, dated and marked,
            # so the answer can be "nothing then; the nearest is Fri 02 Oct" instead of an
            # empty context the model fills in (live: it invented the dates).
            raw_hits = [dict(h, outside_window=True) for h in _before_window[:6]]
            outside = len(raw_hits)
        if window and not conv_hits:
            try:
                conv_hits = [dict(t, outside_window=True) for t in
                             (mem.search_conversations(q, user_id=user_id, limit=int(conv_limit)) or [])]
            except Exception:
                log.debug("suppressed exception", exc_info=True)
        # What ELI did in the period, as the executor reported it. ELI's own prose replies stay
        # out of recall (a made-up reply would become history); these are measured results.
        try:
            from eli.runtime.evidence_ledger import actions_between
            actions = actions_between(window[0], window[1], limit=_WINDOW_ROWS, user_id=user_id,
                                      include_unattributed=_is_owner(user_id),
                                      db_path=getattr(mem, "db_path", None))
        except Exception:
            log.debug("action log unavailable", exc_info=True)
        window_stats = {"since": window[0], "until": window[1], "candidates": candidates,
                        "added_by_time": added, "in_window": len(raw_hits) - outside,
                        "outside_window": outside, "turns": len(conv_hits),
                        "actions": len(actions)}
        log.debug("[RETRIEVAL] time window %s..%s: %d in window (%d of %d semantic candidates + %d found by time), "
                  "%d turns, %d actions",
                  time.strftime("%Y-%m-%d %H:%M", time.localtime(window[0])),
                  time.strftime("%Y-%m-%d %H:%M", time.localtime(window[1])),
                  len(raw_hits), len(raw_hits) - added, candidates, added, len(conv_hits), len(actions))

    claim_hits = _claim_hits(mem, q, window)
    exact_hits = _exact_token_hits(mem, q, raw_hits, verified_only)
    raw_hits += claim_hits + exact_hits
    searched: Dict[str, Any] = {
        "semantic": len(raw_hits) - len(claim_hits) - len(exact_hits), "exact": len(exact_hits),
        "claims": len(claim_hits), "window": bool(window)}
    if len(raw_hits) - len(claim_hits) < _THIN_EVIDENCE:
        archived = _archive_hits(mem, q)
        raw_hits += archived
        searched["archive"] = len(archived)
    else:
        searched["archive"] = None

    contradictions: List[Dict[str, Any]] = []
    if rerank and raw_hits:
        try:
            from eli.cognition.reranker import rerank_candidates
            raw_hits = rerank_candidates(q, raw_hits, limit=len(raw_hits))
        except Exception:
            log.debug("suppressed exception", exc_info=True)
    try:
        from eli.cognition.agent_bus import _detect_contradictions
        contradictions = _detect_contradictions(raw_hits)
    except Exception:
        contradictions = []

    elapsed = (time.perf_counter() - t0) * 1000
    # On the turn's audit row: how long its memory took to search (eli/cognition/self_claims.describe_turn).
    try:
        from eli.kernel.request_context import turn_facts_var
        _facts = turn_facts_var.get()
        if _facts is not None:
            _facts["retrieval_ms"] = float(_facts.get("retrieval_ms") or 0.0) + elapsed
    except ImportError:
        log.debug("retrieval time not noted on the turn", exc_info=True)
    result = TurnRetrievalResult(
        semantic_hits=raw_hits,
        conv_hits=conv_hits,
        recent_turns=recent,
        summaries=summaries,
        contradictions=contradictions,
        elapsed_ms=elapsed,
        cache_key=cache_key,
        window_stats=window_stats,
        searched=searched,
        actions=actions,
    )
    if use_cache and q:
        _TURN_CACHE[cache_key] = (time.monotonic(), result)
    return result
