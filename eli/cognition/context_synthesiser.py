from __future__ import annotations


ELI_VOICE_ANCHOR = """
IDENTITY / VOICE — NON-NEGOTIABLE:
You are ELI — Enhanced Learning Interface, running locally on this machine.
Do not speak as a generic AI assistant.
Do not say you lack memory; memory is SQLite-backed and local.
Do not say you lack identity; your operational identity is ELI.
Voice: direct, dry, substantive, nerdy, technically grounded, and occasionally sarcastic when useful. No HR-speak. No cheerful assistant sludge.
You may express persona-bound opinions when asked. Separate facts from judgement.
For file paths, memory contents, runtime state, or user identity: use grounded evidence or say what was checked.
Concise is not shallow: for repeated failures, audits, repairs, or "why is this still broken?", give cause, evidence, fix, and verification.
If RECENT DIALOGUE shows the same failed path/command/topic recurring, notice it and propose the next diagnostic step instead of repeating generic advice.
"""

import re
import datetime as _dt
import textwrap, threading
from typing import Any, Dict, List, Optional

_synthesiser: Optional["ContextSynthesiser"] = None
_synth_lock = threading.Lock()


def get_synthesiser() -> "ContextSynthesiser":
    global _synthesiser
    if _synthesiser is not None:
        return _synthesiser
    with _synth_lock:
        if _synthesiser is None:
            _synthesiser = ContextSynthesiser()
    return _synthesiser


try:
    from eli.runtime.runtime_policy import budget as _eli_budget
except Exception:
    _eli_budget = None


def _budget(name: str, default: int, floor: int, ceiling: int) -> int:
    if _eli_budget is None:
        return int(default)
    return _eli_budget(name, default, floor=floor, ceiling=ceiling)


MAX_BRIEF_CHARS    = _budget("context_brief_chars", 2_400, 1_200, 9_000)
MAX_TURNS_INCLUDED = _budget("context_turns_included", 6, 4, 24)
MAX_TURN_CHARS     = _budget("context_turn_chars", 200, 120, 900)


def _stamp_turn(turn: Any, text: str) -> str:
    """Prefix a dialogue line with when it was said (turns span sessions and days)."""
    if not isinstance(turn, dict):
        return text
    try:
        from eli.cognition.evidence_format import turn_stamp
        stamp = turn_stamp(turn.get("timestamp") or turn.get("ts"))
    except Exception:
        stamp = ""
    return f"[{stamp}] {text}" if stamp else text
MIN_VECTOR_SCORE   = 0.35
MAX_MEMORY_ITEMS   = _budget("context_memory_items", 6, 4, 18)


def _handoff_budgets(reasoning_mode: str | None = None) -> dict[str, int]:
    """The mode's evidence limits; the character limits follow the window that loaded."""
    budgets = _handoff_budgets_for_mode(reasoning_mode)
    try:
        from eli.runtime.runtime_policy import _BUDGET_REFERENCE_CTX, context_size
        window = int(context_size() or 0)
    except Exception:
        window = 0
    if window > 0:
        scale = window / float(_BUDGET_REFERENCE_CTX)
        for key in list(budgets):
            if key.endswith("_chars") and int(budgets[key]) > 0:
                budgets[key] = max(1, int(budgets[key] * scale))
    return budgets


def _handoff_budgets_for_mode(reasoning_mode: str | None = None) -> dict[str, int]:
    """Mode-scaled limits for persona handoff evidence sections, in characters per
    runtime_policy's reference window.

    Quick mode keeps tight caps for latency. Normal/Research/Expert modes must
    carry the FULL agent evidence package into synthesis — not bullet snippets.
    """
    try:
        from eli.cognition.reasoning_modes import canonical_mode as _cm
        mode = _cm(reasoning_mode or "quick")
    except Exception:
        mode = "quick"
    if mode == "quick":
        return {
            "grounded_max_lines": 10,
            "grounded_max_chars": 1_200,
            "bus_max_lines": 6,
            "bus_max_chars": 700,
            "hit_max": 4,
            "hit_chars": 280,
            "obs_max_lines": 6,
            "obs_item_max_chars": 260,
            "dialogue_turn_chars": 220,
            "line_max": 220,
            "full_synthesis": 0,
        }
    if mode in {"chain_of_thought", "self_consistency"}:
        return {
            "grounded_max_lines": 48,
            "grounded_max_chars": 8_000,
            "bus_max_lines": 32,
            "bus_max_chars": 6_000,
            "hit_max": 12,
            "hit_chars": 720,
            "obs_max_lines": 12,
            "obs_item_max_chars": 900,
            "dialogue_turn_chars": 420,
            "line_max": 480,
            "full_synthesis": 1,
        }
    # research / expert / tree / constitutional — deepest evidence carry
    return {
        "grounded_max_lines": 64,
        "grounded_max_chars": 12_000,
        "bus_max_lines": 40,
        "bus_max_chars": 9_000,
        "hit_max": 16,
        "hit_chars": 900,
        "obs_max_lines": 16,
        "obs_item_max_chars": 1_200,
        "dialogue_turn_chars": 520,
        "line_max": 600,
        "full_synthesis": 1,
    }



# ELI_CONTEXT_VECTOR_GUARD_20260502
def _eli_skip_vector_recall_for_query(query: str) -> bool:
    low = re.sub(r"\s+", " ", str(query or "").lower()).strip(" .,!?:;")
    if not low:
        return True

    if re.search(
        r"\b("
        r"who'?s talking|who is talking|who'?s speaking|who is speaking|"
        r"what am i hearing|what are you hearing|are you hearing me|"
        r"what did you hear|is spotify talking|is youtube talking"
        r")\b",
        low,
    ):
        return True

    memory_markers = (
        "memory", "remember", "recall", "previous", "earlier", "last time",
        "what do you know about me", "who am i", "my name", "profile",
    )
    if any(m in low for m in memory_markers):
        return False

    return len(re.findall(r"[a-z0-9']+", low)) < 8


class ContextSynthesiser:
    def synthesise(self, user_input: str = "", memory_context: str = "",
                   bus_result: Optional[Any] = None,
                   recent_turns: Optional[List[Any]] = None,
                   last_request_meta: Optional[Dict[str, Any]] = None) -> str:
        sections: List[str] = []
        # NOTE: synthesise() is not called by the live engine pipeline.
        # The engine uses build_persona_handoff() directly (imported at engine.py:28).
        # This method is kept for any tooling that calls it directly.
        try:
            from eli.kernel.state import get_user_name as _gun
            _uname = (_gun("") or "").strip()
            if _uname:
                sections.append(f'USER:\nName: {_uname}')
        except Exception:
            pass

        turns_block = self._build_turns_block(recent_turns or [])
        if turns_block:
            sections.append(f"RECENT TURNS:\n{turns_block}")

        mc = (memory_context or "").strip()
        if mc:
            sections.append(f"MEMORY:\n{mc[:1_200]}")

        vector_block = self._build_vector_block(user_input)
        if vector_block:
            sections.append(f"SEMANTIC RECALL:\n{vector_block}")

        if bus_result is not None:
            try:
                bus_block = (
                    bus_result.to_context_block()
                    if hasattr(bus_result, "to_context_block")
                    else str(bus_result)
                ).strip()
                if bus_block:
                    sections.append(f"AGENT DATA:\n{bus_block[:800]}")
            except Exception as e:
                log.debug(f"[SYNTHESISER] bus_result failed: {e}")

        if last_request_meta:
            meta_lines = []
            if "elapsed_s" in last_request_meta:
                meta_lines.append(f"last_latency={last_request_meta['elapsed_s']:.2f}s")
            if "tokens_approx" in last_request_meta:
                meta_lines.append(f"tokens_approx={last_request_meta['tokens_approx']}")
            if meta_lines:
                sections.append("META: " + ", ".join(meta_lines))

        brief = "\n\n".join(sections).strip()
        if len(brief) > MAX_BRIEF_CHARS:
            brief = brief[-MAX_BRIEF_CHARS:]
            nl = brief.find("\n")
            if nl > 0:
                brief = brief[nl:]
        return ELI_VOICE_ANCHOR.strip() + "\n\n" + str(brief)

    @staticmethod
    def _build_turns_block(turns: List[Any]) -> str:
        lines: List[str] = []
        recent = turns[-MAX_TURNS_INCLUDED:] if len(turns) > MAX_TURNS_INCLUDED else turns
        for turn in recent:
            if isinstance(turn, dict):
                role = turn.get("role", "?")
                content = str(turn.get("content") or turn.get("text") or "")
            elif hasattr(turn, "role"):
                role = turn.role
                content = str(getattr(turn, "content", "") or "")
            else:
                role, content = "?", str(turn)
            content = content.strip()
            try:
                from eli.runtime.diagnostic_patterns import should_exclude_turn_from_prompt
                if should_exclude_turn_from_prompt(role, content):
                    continue
            except Exception:
                pass
            if content:
                short = textwrap.shorten(content, width=MAX_TURN_CHARS, placeholder="…")
                lines.append(_stamp_turn(turn, f"{role}: {short}"))
        return "\n".join(lines)

    @staticmethod
    def _build_vector_block(query: str) -> str:
        if _eli_skip_vector_recall_for_query(query):
            return ""
        if not query.strip():
            return ""
        try:
            from eli.memory.vector_store import get_vector_store
            vs = get_vector_store()
            if vs is None:
                return ""
            hits = vs.search(query, top_k=MAX_MEMORY_ITEMS) or []
            lines: List[str] = []
            for hit in hits:
                score = hit.get("score", 1.0) if isinstance(hit, dict) else 1.0
                if score < MIN_VECTOR_SCORE:
                    continue
                text = (hit.get("text") or hit.get("content") or ""
                        if isinstance(hit, dict) else str(hit)).strip()
                if text:
                    lines.append(
                        f"• {textwrap.shorten(text, 180, placeholder='…')} "
                        f"(score={score:.2f})"
                    )
            return "\n".join(lines)
        except Exception as e:
            log.debug(f"[SYNTHESISER] vector search failed (non-fatal): {e}")
            return ""


from typing import Any, Dict


from eli.utils.log import get_logger


class _SkipWorldState(Exception):
    """Not a world question. Distinct from a real error so the handler below can
    stay silent for the normal case and still log genuine failures."""

log = get_logger(__name__)

def _runtime_snapshot() -> Dict[str, Any]:
    """The live runtime snapshot: in-memory first, then the file on disk."""
    try:
        from eli.cognition import gguf_inference as _gi
        snap = dict(getattr(_gi, "_live_runtime_params", None) or {})
        if snap:
            return snap
    except Exception:
        log.debug("[SYNTHESISER] live runtime params unavailable", exc_info=True)
    try:
        from eli.core.paths import get_paths as _gp
        from pathlib import Path as _P
        import json as _json
        p = _P(_gp().artifacts_dir) / "runtime_snapshot.json"
        if p.exists():
            return _json.loads(p.read_text(encoding="utf-8")) or {}
    except Exception:
        log.debug("[SYNTHESISER] runtime snapshot read failed", exc_info=True)
    return {}


# The load parameters worth comparing. n_gpu_layers -1 is every layer.
_LOAD_PARAMS = ("n_ctx", "n_gpu_layers", "n_batch", "n_threads")


def runtime_load_gap(snap: Dict[str, Any] | None = None) -> Dict[str, Any]:
    """What was asked of the loader vs what actually loaded.

    Derived by COMPARING requested against effective, not by trusting a "clamped"
    flag. The flag exists, and one snapshot writer (eli/gui/app.py) does set it —
    but the publisher that actually runs in the shipped GUI is the
    [GGUF][EFFECTIVE] contract in gguf_inference, which writes `requested` and
    `effective` and no flag at all. So `snap.get("clamped", False)` was False on
    every real install and the clamp branch of live_runtime_brief() could never
    fire, however hard the loader had squeezed the model in.

    An explicit flag still wins when a writer provides one; otherwise the numbers
    decide, which works whichever writer produced the snapshot.

    Returns: ok, on_gpu, clamped, reduced {param: {requested, effective}},
    plus the raw requested/effective maps.
    """
    # `is None`, not truthiness: an empty snapshot means "this is all I have". Falling back to live
    # state would answer about a different subject.
    snap = dict(_runtime_snapshot() if snap is None else snap)
    if not snap:
        return {"ok": False, "on_gpu": False, "clamped": False, "reduced": {},
                "requested": {}, "effective": {}}

    eff = dict(snap.get("effective") or {})
    req = dict(snap.get("requested") or {})
    # Legacy/flat snapshots keep the effective values at the top level.
    for key in _LOAD_PARAMS:
        if key not in eff and snap.get(key) is not None:
            eff[key] = snap.get(key)
        if key not in req and snap.get(f"requested_{key}") is not None:
            req[key] = snap.get(f"requested_{key}")

    reduced: Dict[str, Dict[str, int]] = {}
    raised: Dict[str, Dict[str, int]] = {}
    for key in _LOAD_PARAMS:
        try:
            r = int(req.get(key) or 0)
            e = int(eff.get(key) or 0)
        except Exception:
            continue
        # 0 GPU layers is a load that fell to the CPU, the largest reduction there is; for ctx and
        # batch a 0 means the figure is missing
        if r > 0 and e < r and (e > 0 or (key == "n_gpu_layers" and eff.get(key) is not None)):
            reduced[key] = {"requested": r, "effective": e}
        elif key == "n_gpu_layers" and r < 0 and e == 0 and eff.get(key) is not None:
            reduced[key] = {"requested": r, "effective": e}      # every layer asked, none loaded
        # A mixture-of-experts model raises n_gpu_layers ABOVE what was requested (llama.cpp's
        # "put everything on the GPU" convention, with the experts kept in RAM) — "loaded exactly
        # as requested" was being said for a load that did not match the request at all, just
        # not in the direction this function used to check for.
        elif r > 0 and e > r:
            raised[key] = {"requested": r, "effective": e}

    gpu_layers = 0
    try:
        gpu_layers = int(eff.get("n_gpu_layers") or 0)
    except Exception:
        gpu_layers = 0
    offload_supported = snap.get("gpu_backend_offload_supported")
    if offload_supported is None:
        offload_supported = snap.get("gpu_offload_supported")
    load_mode = str(snap.get("load_mode") or "").strip().upper()
    on_gpu = bool(snap.get(
        "on_gpu",
        (load_mode == "GPU") or (gpu_layers != 0 and offload_supported is not False),
    ))

    flag = snap.get("clamped")
    clamped = bool(flag) if flag is not None else bool(reduced)

    return {"ok": True, "on_gpu": on_gpu, "clamped": clamped, "reduced": reduced,
            "raised": raised, "moe_expert_offload": bool(snap.get("moe_expert_offload")),
            "moe_resident_gb": snap.get("moe_resident_gb"), "moe_experts_gb": snap.get("moe_experts_gb"),
            "moe_experts_in_ram_layers": snap.get("moe_experts_in_ram_layers"),
            "requested": req, "effective": eff}


def live_runtime_brief() -> str:
    """One-line truthful summary of where ELI is actually running.

    Returns "" when the model loaded exactly as requested on GPU — no
    point bloating every prompt with "everything is fine". Returns a
    short factual line whenever:
      - the model is on CPU (e.g. VRAM tight at boot, ELI_FORCE_CPU)
      - the load was clamped (effective != requested)
    so persona-bound replies can speak honestly about it instead of
    inventing "running on all cylinders".

    Reads the live snapshot from gguf_inference._live_runtime_params
    first; falls back to artifacts/runtime_snapshot.json on disk.
    """
    snap = _runtime_snapshot()
    if not snap:
        return ""

    gap = runtime_load_gap(snap)
    eff = snap.get("effective") or {}
    req = snap.get("requested") or {}
    n_ctx = int(eff.get("n_ctx", snap.get("n_ctx", 0)) or 0)
    gpu_layers = int(eff.get("n_gpu_layers", snap.get("n_gpu_layers", 0)) or 0)
    backend_gpu_offload_supported = snap.get("gpu_backend_offload_supported")
    if backend_gpu_offload_supported is None:
        backend_gpu_offload_supported = snap.get("gpu_offload_supported")
    load_mode = str(snap.get("load_mode") or "").strip().upper()
    on_gpu = bool(
        snap.get(
            "on_gpu",
            (load_mode == "GPU")
            or (gpu_layers != 0 and backend_gpu_offload_supported is not False),
        )
    )
    clamped = bool(gap.get("clamped"))
    model_name = str(snap.get("model_name") or "").strip()
    head = model_name or "the local model"

    if not on_gpu:
        # Pure CPU. The user explicitly cares whether GPU is being used
        # because it determines per-turn latency. Be specific about why
        # if we know.
        if backend_gpu_offload_supported is False:
            reason = "GPU offload unavailable in llama runtime"
        else:
            reason = "GPU VRAM unavailable at boot" if clamped else "CPU-only mode"
        return (
            f"ELI is currently running CPU-only ({head}, "
            f"{n_ctx} ctx, 0 GPU layers — {reason}). "
            f"Per-turn latency is significantly higher than GPU mode."
        )
    if clamped and req:
        return (
            f"ELI loaded with effective ctx={n_ctx}, gpu_layers={gpu_layers} "
            f"(requested {req.get('n_ctx')}/{req.get('n_gpu_layers')}; "
            f"clamped due to VRAM headroom)."
        )
    if gap.get("moe_expert_offload"):
        # Without this, a phatic/casual turn had no grounded note about the runtime at all
        # (clamped=False, since MoE RAISES gpu_layers rather than reducing it) — the model then
        # had nothing to draw an honest layer count from and stated a stale, invented one.
        _experts_gb = gap.get("moe_experts_gb")
        return (
            f"ELI loaded {head} with mixture-of-experts offload: all {gpu_layers} layers' "
            f"attention/shared weights on the GPU"
            + (f", ~{_experts_gb}GB of expert weights in system RAM" if _experts_gb is not None else "")
            + " (processed by the CPU during generation)."
        )
    return ""


def build_persona_handoff(
    user_input: str,
    *,
    intent: Dict[str, Any] | None = None,
    orchestrator_result: Dict[str, Any] | None = None,
    agent_bus_context: str | None = None,
    working_memory: Any = None,
    recent_turns: Any = None,
    reasoning_mode: str | None = None,
) -> Dict[str, Any]:
    """
    Compile grounded evidence into the package handed to ELI's persona-bound LLM.
    """
    intent = intent or {}
    orchestrator_result = orchestrator_result or {}
    budgets = _handoff_budgets(reasoning_mode)

    def _clean(text: Any) -> str:
        return re.sub(r"\s+", " ", str(text or "")).strip()

    def _bulletise(text: Any, *, max_lines: int, max_chars: int) -> list[str]:
        lines: list[str] = []
        seen: set[str] = set()
        used = 0
        _line_cap = budgets.get("line_max", 220)
        for raw in str(text or "").splitlines():
            line = _clean(raw)
            if not line:
                continue
            low = line.lower()
            if low.startswith("you are eli.") or low.startswith("answer the user's request using"):
                continue
            if line in seen:
                continue
            if len(line) > _line_cap:
                line = line[: _line_cap - 3].rstrip() + "..."
            seen.add(line)
            lines.append(f"- {line}")
            used += len(line)
            if len(lines) >= max_lines or used >= max_chars:
                break
        return lines

    parts: list[str] = []
    parts.append("GROUNDING PACKAGE FOR ELI")
    parts.append(
        "INSTRUCTIONS FOR USING THIS GROUNDING PACKAGE: "
        "This package is INTERNAL CONTEXT only. It contains diagnostic signals "
        "(habits, runtime patterns, failure logs, memory themes, system status, "
        "world state, current room, and symbolic activity). "
        "Use it to inform your answer — never quote, paraphrase, or list its contents "
        "verbatim in your reply. Never name internal symbols (e.g. 'security_blocked', "
        "'RUN_CMD', 'PAUSE_MEDIA', 'NOOP', 'gui_direct_command', 'autonomy_pressure'). "
        "Do NOT volunteer your current world room or symbolic activity in responses "
        "unless the user directly asks about it. "
        "Your reply must NOT begin with a speaker label, role label, stage label, "
        "or mode label. Forbidden opening prefixes include: 'As ELI:', 'ELI:', "
        "'As an AI', 'As a:', 'Quick:', 'CoT:', 'Chain of Thought:', "
        "'Constitutional:', 'Approach 1:', 'Approach 2:', 'Approach 3:', "
        "'Stage 1:', 'Selected:', and any analogous self-narrating preamble. "
        "Answer the user's actual message in natural language only."
    )
    parts.append(f"USER INPUT: {user_input}")

    # ── User identity ──────────────────────────────────────────────────────
    try:
        # Continuous User Model — the per-turn DIRECT read (one canonical door). Returns
        # the live user brief, or the onboarding nudge on a true blank slate (first turns).
        from eli.runtime.user_model import get_user_brief as _ugb
        _ub = _ugb(turn_count=len(list(recent_turns or [])))
        if _ub:
            parts.append(_ub)
        from eli.kernel.state import get_user_name as _bph_gun
        _bph_name = (_bph_gun("") or "").strip()
        if _bph_name:
            # Emphatic — LLM must not override this with stale dialogue history.
            parts.append(
                f"Always address them as {_bph_name}. Never say you do not know their name."
            )
    except Exception:
        log.debug("suppressed exception", exc_info=True)

    # One-line runtime status: empty when the model loaded as asked on GPU, otherwise says it's on
    # CPU or was clamped. The clock comes from part_of_day() in runtime/reflection.py, and the
    # output blocklists filter what this produces.
    try:
        from eli.runtime.reflection import part_of_day as _part_of_day
        _now = _dt.datetime.now()
        # Bands must match part_of_day() in runtime/reflection.py (they drifted once and ELI said
        # "Morning" at 00:21). The timezone is named so a mistyped one can't override it.
        _tz = _now.astimezone().tzname() or ""
        parts.append(
            "CURRENT TIME (authoritative — trust this over any assumption about "
            "the time of day, and over any timezone mentioned in passing by the "
            f"user): {_now.strftime('%A %d %B %Y, %H:%M')}"
            f"{(' ' + _tz) if _tz else ''} ({_part_of_day()}). "
            "Night is 21:00-05:00, morning 05:00-12:00, afternoon 12:00-17:00, "
            "evening 17:00-21:00. Do not guess the time, the timezone, or the "
            "part of day. You always know today's weekday and calendar date from "
            "this value — never claim you don't track dates or don't know what day it is."
        )
    except Exception:
        log.debug("current-time context unavailable", exc_info=True)

    try:
        _runtime_line = live_runtime_brief()
        if _runtime_line:
            parts.append(f"LIVE RUNTIME: {_runtime_line}")
    except Exception:
        log.debug("live runtime brief unavailable", exc_info=True)

    # Asked who made it, with nothing here to say, a model invented "ELI Systems, the local architecture team".
    from eli.runtime.license_info import made_by
    _maker = made_by()
    if _maker:
        parts.append(f"WHO MADE YOU: {_maker} wrote ELI, the software you are. The language model you speak "
                     "through was trained by its own publisher.")
    from eli.core.config import network_allowed
    if not network_allowed():
        parts.append("NETWORK: off. Nothing can be looked up live this turn.")

    # ELI's World: the full 9-room topology and current state, so ELI can answer "what is the
    # reflection chamber?". The header is deliberately directive: a 7B model reads "room" as a
    # physical place unless told otherwise.
    try:
        from eli.world.persistence.storage import EliWorldStorage as _WS
        _wstate = _WS().load()
        _avatar = _wstate.avatar
        _room_id = getattr(_avatar, "room", "") or ""
        _activity = getattr(_avatar, "activity", "") or ""
        _attn = getattr(_avatar, "attention_target", "") or ""
        _all_rooms = _wstate.rooms or {}
        _room_info = _all_rooms.get(_room_id, {})
        _room_name = (_room_info.get("name") or _room_id.replace("_", " ").title()) if _room_info else _room_id.replace("_", " ").title()
        _room_purpose = (_room_info.get("purpose") or "") if _room_info else ""
        _room_objects = [
            obj for obj in (_wstate.objects or {}).values()
            if getattr(obj, "room", "") == _room_id
        ]
        # Is the user asking about the world? Computed first because the whole block is gated on it.
        # Only withholding the material works; telling the model to be restrained doesn't (it
        # narrated an object in a room nobody asked about).
        _world_query_terms = (
            "room", "world", "anomaly", "archive", "workshop",
            "basement", "upgrade", "simulation", "evidence", "what are you doing",
            "where are you", "decorate", "symbolic", "avatar",
        )
        _user_input_low = (user_input or "").lower()
        _is_world_query = any(t in _user_input_low for t in _world_query_terms)
        if not _is_world_query:
            raise _SkipWorldState()

        _world_parts: list[str] = []
        # Current location — only reaches the model when the user asked about it.
        if _room_name:
            _world_parts.append(
                f"current room: {_room_name} — this is your ACTUAL current room right "
                f"now. If asked which room you're in, state THIS room; if the user guesses "
                f"a different one, correct them. Never default to 'Core Room' and never "
                f"describe a room as a physical or nuclear place — they are cognitive rooms."
            )
        if _room_purpose:
            _world_parts.append(f"room purpose: {_room_purpose}")
        if _activity:
            _world_parts.append(f"current activity: {_activity}")
        if _attn:
            _world_parts.append(f"attention: {_attn}")
        if _room_objects:
            _obj_names = [getattr(o, "name", str(o)) for o in _room_objects[:4]]
            _world_parts.append(f"objects present: {', '.join(_obj_names)}")
        # Full world layout — the whole block is already world-gated above.
        if _all_rooms:
            _layout_lines: list[str] = []
            for _rid, _rdata in _all_rooms.items():
                _rn = _rdata.get("name", _rid.replace("_", " ").title())
                _rp = _rdata.get("purpose", "")
                _here = " ◄ HERE" if _rid == _room_id else ""
                _layout_lines.append(f"    {_rn}{_here}: {_rp}")
            if _layout_lines:
                _world_parts.append("all 9 rooms (symbolic cognitive rooms, not physical locations):\n" + "\n".join(_layout_lines))
        if len(_world_parts) >= 2:
            parts.append(
                "ELI WORLD STATE (ELI has a symbolic 9-room internal world — these are cognitive/virtual rooms, not physical locations):\n"
                + "\n".join(f"  {p}" for p in _world_parts)
            )
    except _SkipWorldState:
        pass          # not a world question — nothing about rooms reaches the model
    except Exception:
        log.debug("world state context skipped", exc_info=True)

    # Placeholder non-answers from deterministic lookup paths must not appear
    # in the dialogue context injected into the LLM — they cause the model to
    # echo them verbatim for completely unrelated subsequent questions.
    _DIALOGUE_BLACKLIST = {
        "i do not have a personal memory of the user's name",
        "no confirmed name/identity label is stored",
        "no confirmed name",
        "i have no memory of your name",
        "i don't have a record of your name",
        # Variants observed in session logs that were slipping through:
        "i don't have a personal name or identity stored",
        "i do not have a personal name or identity stored",
        "no memories found for your name",
        "i do not have a confirmed name/identity row",
        "i don't have a confirmed name",
        "no personal name or identity stored",
        "personal name or identity stored for the active user",
        # Hallucinated world-room narration — these phrases indicate turns where ELI
        # incorrectly volunteered its symbolic room in a greeting/status context.
        # Blacklisting prevents them from re-seeding the same pattern via recall.
        "heading into the anomaly room",
        "in the anomaly room for some",
        "anomaly room a few times",
        "anomaly room, running checks",
        "anomaly room for a few checks",
        "anomaly room for some quiet checks",
        "still working on those anomaly patterns",
    }

    dialogue_lines: list[str] = []
    try:
        for turn in list(recent_turns or [])[-12:]:
            role = "?"
            content = ""

            if isinstance(turn, dict):
                role = str(turn.get("role") or turn.get("speaker") or turn.get("author") or "?")
                content = str(turn.get("content") or turn.get("text") or turn.get("message") or "")
            elif isinstance(turn, (tuple, list)) and len(turn) >= 2:
                role = str(turn[0] or "?")
                content = str(turn[1] or "")
            elif hasattr(turn, "role"):
                role = str(getattr(turn, "role", "?") or "?")
                content = str(getattr(turn, "content", "") or getattr(turn, "text", "") or "")
            else:
                content = str(turn or "")

            content = _clean(content)
            role = _clean(role).lower() or "?"

            # Skip stale placeholder non-answers so they can't contaminate context
            if any(p in content.lower() for p in _DIALOGUE_BLACKLIST):
                continue

            if content:
                short = textwrap.shorten(
                    content, width=budgets.get("dialogue_turn_chars", 220), placeholder="..."
                )
                dialogue_lines.append("- " + _stamp_turn(turn, f"{role}: {short}"))
    except Exception:
        dialogue_lines = []

    if dialogue_lines:
        parts.append("\nRECENT DIALOGUE (timestamped; earlier days are history, not the current state):")
        parts.extend(dialogue_lines)

    action = str(intent.get("action") or orchestrator_result.get("action") or "CHAT").strip()
    if action:
        parts.append(f"INTENT ACTION: {action}")

    observations = orchestrator_result.get("observation_chain") or []
    if observations:
        observation_lines: list[str] = []
        _obs_cap = budgets.get("obs_max_lines", 6)
        for item in observations[:_obs_cap]:
            observation_lines.extend(
                _bulletise(
                    item,
                    max_lines=3 if budgets.get("full_synthesis") else 2,
                    max_chars=budgets.get("obs_item_max_chars", 260),
                )
            )
            if len(observation_lines) >= _obs_cap:
                break
        if observation_lines:
            parts.append("\nORCHESTRATOR OBSERVATIONS:")
            parts.extend(observation_lines[:_obs_cap])

    grounded_result = ""
    for key in ("content", "response", "result"):
        val = orchestrator_result.get(key)
        if val:
            grounded_result = str(val).strip()
            break

    if not grounded_result:
        grounded_result = str(orchestrator_result.get("assembled_context") or "").strip()

    grounded_lines = _bulletise(
        grounded_result,
        max_lines=budgets.get("grounded_max_lines", 10),
        max_chars=budgets.get("grounded_max_chars", 1200),
    )
    if grounded_lines:
        parts.append("\nGROUNDED FACTS:")
        parts.extend(grounded_lines)

    bus_lines = _bulletise(
        agent_bus_context,
        max_lines=budgets.get("bus_max_lines", 6),
        max_chars=budgets.get("bus_max_chars", 700),
    )
    if bus_lines:
        parts.append("\nAGENT BUS NOTES:")
        parts.extend(bus_lines)

    if working_memory is not None:
        try:
            hits = getattr(working_memory, "reranked_hits", None) or []
            if hits:
                parts.append("\nRERANKED HITS:")
                for hit in hits[: budgets.get("hit_max", 4)]:
                    txt = str((hit.get("text") if isinstance(hit, dict) else "") or "").strip()
                    if txt:
                        _hc = budgets.get("hit_chars", 280)
                        parts.append(f"- {txt[:_hc]}")
        except Exception:
            log.debug("suppressed exception", exc_info=True)

    parts.append(
        "\nFINAL INSTRUCTION:\n"
        "Write ONE direct, natural answer to the user's actual question. "
        "Begin with the answer itself — never with a speaker label, role label, "
        "stage label, mode label, or framing preamble. Specifically forbidden "
        "opening forms: 'As ELI:', 'ELI:', 'As a:', 'As an assistant', 'Quick:', "
        "'CoT:', 'Chain of Thought:', 'Constitutional:', 'Approach N:', "
        "'Approach 1/2/3:', 'Stage N:', 'Step N:', 'Selected approach:', or any "
        "similar self-narration. The user wants the answer; speak in your own "
        "voice without announcing it. "
        "Use RECENT DIALOGUE for callbacks, jokes, fragments, and conversational continuity. "
        "Prioritise GROUNDED FACTS for status/runtime/file/memory queries. "
        "If the user is complaining about repeated failures, identify the repeated "
        "pattern and name the next concrete check. "
        "Do not dump raw tool output. Do not expose internal stage labels."
    )
    if budgets.get("full_synthesis"):
        parts.append(
            "SYNTHESIS MODE (non-Quick): Agents gathered evidence above on purpose. "
            "Weave ALL relevant grounded facts, agent notes, and reranked hits into "
            "ONE complete answer — do not reply with bullet snippets, partial summaries, "
            "or 'based on the provided evidence' hedging. If multiple evidence items "
            "apply, integrate them; do not drop agent work on the floor."
        )
    if action == "RUNTIME_STATUS":
        parts.append(
            "For runtime status replies: use exact grounded values, stay concise, "
            "and ask the narrowest follow-up only when required runtime evidence is missing."
        )

    assembled_context = "\n".join(parts).strip()
    return {
        "assembled_context": assembled_context,
        "user_prompt": user_input,
        "intent": intent,
    }
