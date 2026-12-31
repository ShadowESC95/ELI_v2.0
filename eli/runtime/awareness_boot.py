"""
brain.awareness.boot
~~~~~~~~~~~~~~~~~~~~~
Single entry point that runs all awareness subsystems on startup
and returns an AwarenessState the cognitive engine can query.

Usage (in CognitiveEngine.__init__ or GUI boot):

    from eli.runtime.awareness_boot import boot_awareness
    self._awareness = boot_awareness()

Then in _build_grounded_evidence_context:

    if self._awareness:
        lines.append(self._awareness.context_block())
"""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

log = logging.getLogger(__name__)


class AwarenessState:
    """
    Snapshot of Eli's self-knowledge.  Attached to the cognitive engine
    so it can inject awareness context into the system prompt.
    """

    def __init__(self):
        self.capability_count: int = 0
        self.capability_names: List[str] = []
        self.capability_delta_summary: str = ""
        self.capability_delta_has_changes: bool = False
        self.code_report_summary: str = ""
        self.code_report_has_changes: bool = False
        self.code_report_briefing: str = ""
        self.persona_cleaned: bool = False
        self.boot_time: float = 0.0
        self.platform_report: str = ""
        self.media_capabilities: Dict[str, Any] = {}
        self.hardware_capabilities: Dict[str, Any] = {}
        self.desktop_control: str = ""
        self._cap_sync = None
        self._code_mon = None

    def refresh(self) -> "AwarenessState":
        """Re-run both subsystems (e.g. after SELF_IMPROVE)."""
        if self._cap_sync:
            delta = self._cap_sync.run()
            self.capability_count = self._cap_sync.capability_count()
            self.capability_names = self._cap_sync.live_capability_names()
            self.capability_delta_summary = delta.summary()
            self.capability_delta_has_changes = delta.has_changes
        if self._code_mon:
            report = self._code_mon.check()
            self.code_report_summary = report.summary()
            self.code_report_has_changes = report.has_changes
            self.code_report_briefing = report.cognitive_briefing()
        return self

    def context_block(self) -> str:
        """
        Compact LIVE self-model injected into the system prompt each turn. Every fact is
        read FRESH from the running system (agents, capabilities, model, world-state) so
        ELI's self-knowledge tracks the code automatically and can never go stale — add an
        agent or a capability and it is in the next prompt. Private context: gives ELI accurate
        self-facts to draw on; it narrates them only when asked.
        """
        parts = [self._live_self_model()]
        if self.capability_delta_has_changes:
            parts.append(f"  Recent capability changes: {self.capability_delta_summary}")
        if self.code_report_has_changes:
            parts.append(f"  Recent code changes: {self.code_report_summary}")
        parts.append(self._reliability_line())
        try:
            from eli.planning.goal_store import task_brief
            parts.append(task_brief())
        except Exception:
            log.debug("task brief unavailable", exc_info=True)
        return "\n".join(p for p in parts if p)

    @staticmethod
    def _running_version() -> str:
        try:
            import re as _re
            from eli.core.paths import project_root
            m = _re.search(r'^version\s*=\s*"([^"]+)"', (project_root() / "pyproject.toml").read_text(encoding="utf-8"), _re.M)
            if m:
                return m.group(1)
        except Exception:
            log.debug("pyproject version unreadable", exc_info=True)
        try:
            from importlib.metadata import version
            return version("eli-v2.0")
        except Exception:
            return ""

    @staticmethod
    def _reliability_line() -> str:
        """Actions that have been failing lately, from measured runs, so ELI does not promise what it has not delivered."""
        try:
            from eli.runtime.evidence_ledger import unreliable_actions
            bad = unreliable_actions()
            if bad:
                # p is a smoothed success estimate, not a count: "51% of 6 runs" was read back to
                # the user as "a 51% failure rate".
                return "  Unreliable lately (measured): " + ", ".join(
                    f"{b['action']} (est. {b['p']:.0%} chance of success, from {b['n']} recent runs)"
                    for b in bad)
        except Exception:
            log.debug("reliability line unavailable", exc_info=True)
        return ""

    def _live_self_model(self) -> str:
        """One-line live self-model — agents, capabilities, stores, model, world-room —
        all read fresh from the running process. Never raises."""
        bits: List[str] = []
        if self.capability_count:
            bits.append(f"{self.capability_count} capabilities")
        try:
            from eli.cognition.agent_bus import _ALL_AGENTS
            bits.append(f"{len(_ALL_AGENTS)} specialist agents")
        except Exception:
            log.debug("suppressed exception", exc_info=True)
        bits.append("4 local SQLite stores")
        # What ELI can actually quote from: a count, so it neither denies having read a document
        # nor claims one it has not been given.
        try:
            from eli.memory.document_index import get_document_index
            _docs = get_document_index()
            _ds = _docs.stats() if _docs else {}
            if _ds.get("documents"):
                bits.append(f"{_ds['documents']} documents read and indexed ({_ds['passages']} passages)")
        except Exception:
            log.debug("suppressed exception", exc_info=True)
        try:
            from eli.runtime.live_introspection import _runtime_core
            _c = _runtime_core() or {}
            _m = _c.get("model_name") or _c.get("model_path")
            if _m and _c.get("loaded"):
                from pathlib import Path as _P
                bits.append(f"running '{_P(str(_m)).name}'")
        except Exception:
            log.debug("suppressed exception", exc_info=True)
        ver = self._running_version()
        if ver:
            bits.append(f"version {ver}")
        head = "[Live self-model: " + ", ".join(bits) + "]" if bits else "[Live self-model: ready]"
        head += (" You have no record of what specific fixes were made to you unless they are listed under recent code changes"
                 " or in evidence: do not say fixes were applied, or what they were, on the strength of being told so.")
        # Told "log everything", a model promised to switch on logging that was never off.
        head += (" Logging is always on and is not something a reply can change: every action you run is written to"
                 " the evidence ledger and every turn to the audit chain, both signed. Asked to log more, say that.")
        # The room ELI's avatar is in is not said here: this line is in every prompt, and told "You are
        # presently in your Anomaly Room" the model opened a reply to a complaint with "I'm in the
        # Anomaly Room, which is where I put myself when ...". The room reaches the model only when the
        # person asks about ELI's world (context_synthesiser, the engine's world block).
        try:
            from eli.world.local_world_bridge import get_world_state
            from eli.world.core.schemas import AwarenessState
            from eli.world.avatar.persona_mapper import PersonaToAvatarMapper
            ws = get_world_state() or {}
            aw = AwarenessState(**(ws.get("awareness") or {}))
            expr = PersonaToAvatarMapper().map_persona(aw)["expression"]
            _line = {
                "concerned": "There's an unresolved fault worth a self-check.",
                "cautious": "Evidence or confidence is thin on something active — flag uncertainty rather than assert it.",
                "reflective": "You're in a deep reflective state right now.",
                "focused": "You've been in heavy tool-use mode, actively executing.",
                "curious": "Curiosity is running high right now.",
            }.get(expr, "")
            if _line:
                head += " " + _line
        except Exception:
            log.debug("suppressed exception", exc_info=True)
        return head

    def codebase_graph_summary(self) -> str:
        """Grounded one-screen map of how ELI's own components connect (import-derived).
        Built on demand (never per-turn — it parses source), so it's used by
        SELF_ANALYZE / CODEBASE_GRAPH, not the hot path. Never raises."""
        try:
            from eli.runtime.codebase_graph import summary_text
            return summary_text()
        except Exception:
            log.debug("awareness: codebase graph summary failed", exc_info=True)
            return ""

    def full_briefing(self) -> str:
        """Detailed report for SELF_ANALYZE / AWARENESS_STATUS actions."""
        lines = [
            f"Self-Awareness Report — {self.capability_count} capabilities",
            "",
        ]
        _cg = self.codebase_graph_summary()
        if _cg:
            lines.append(_cg)
            lines.append("")
        if self.capability_delta_has_changes:
            lines.append(f"Capability changes: {self.capability_delta_summary}")
        else:
            lines.append("Capability inventory: no changes since last sync.")
        lines.append("")
        if self.code_report_has_changes:
            lines.append(self.code_report_briefing)
        else:
            lines.append("No code changes detected since last check.")
        if self.persona_cleaned:
            lines.append("\nPersona auto-overlay was cleaned (duplicates/noise pruned).")
        if self.platform_report:
            lines.append("\nPlatform capabilities:")
            lines.append(self.platform_report)
        if self.desktop_control:
            lines.append(f"Desktop control: {self.desktop_control}")
        lines.append(f"\nBoot time: {self.boot_time:.2f}s")
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# Singleton
# ---------------------------------------------------------------------------

_awareness: Optional[AwarenessState] = None


def get_awareness() -> Optional[AwarenessState]:
    """Return the current awareness state (None if not booted yet)."""
    return _awareness


def boot_awareness(
    repo_root: Optional[Path] = None,
    memory: Any = None,
    quiet: bool = False,
) -> AwarenessState:
    """
    Run the full awareness boot sequence:
      1. Sync capabilities (AST parse, diff, write inventory)
      2. Check for code changes (git diff)
      3. Clean persona auto-overlay (dedup, prune noise)
      4. Store findings in memory
      5. Return AwarenessState

    Parameters
    ----------
    repo_root : path to the eli repository (auto-detected if None)
    memory    : optional Memory instance (auto-discovered if None)
    quiet     : suppress info logging
    """
    global _awareness
    t0 = time.time()

    if repo_root is None:
        try:
            from eli.core.paths import get_paths
            repo_root = Path(get_paths().project_root)
        except Exception:
            repo_root = Path(__file__).resolve().parents[3]

    if not quiet:
        log.info("awareness: booting …")

    state = AwarenessState()

    # 1. Capability sync
    try:
        from eli.runtime.capability_sync import CapabilitySync
        cap_sync = CapabilitySync(repo_root)
        delta = cap_sync.run()
        state._cap_sync = cap_sync
        state.capability_count = cap_sync.capability_count()
        state.capability_names = cap_sync.live_capability_names()
        state.capability_delta_summary = delta.summary()
        state.capability_delta_has_changes = delta.has_changes
    except Exception as exc:
        log.warning("awareness: capability sync failed: %s", exc)

    # 2. Code change detection
    try:
        from eli.runtime.code_monitor import CodeMonitor
        code_mon = CodeMonitor(repo_root)
        report = code_mon.check()
        state._code_mon = code_mon
        state.code_report_summary = report.summary()
        state.code_report_has_changes = report.has_changes
        state.code_report_briefing = report.cognitive_briefing()
    except Exception as exc:
        log.warning("awareness: code monitor failed: %s", exc)

    # 3. Persona hygiene (dedup/prune)
    try:
        from eli.cognition.persona_hygiene import clean_auto_persona
        result = clean_auto_persona(repo_root)
        state.persona_cleaned = bool(result.get("changed"))
    except Exception as exc:
        log.warning("awareness: persona hygiene failed: %s", exc)

    # 4. Persona auto-update (rebuild overlay from current memory state)
    try:
        from eli.runtime.profile_extractor import backfill_user_patterns
        backfill_user_patterns(limit=2500)
    except Exception as exc:
        log.warning("awareness: user-pattern backfill failed: %s", exc)

    try:
        from eli.cognition.persona_updater import update_persona_overlay
        update_persona_overlay(memory=memory)
    except Exception as exc:
        log.warning("awareness: persona update failed: %s", exc)

    # 5. Platform / media / hardware capability probe
    try:
        from eli.integrations.media.capabilities import (
            detect_hardware_capabilities,
            detect_media_capabilities,
            platform_capability_report,
        )
        state.media_capabilities = detect_media_capabilities()
        state.hardware_capabilities = detect_hardware_capabilities()
        state.platform_report = platform_capability_report(verbose=True)
        try:
            from eli.perception.desktop_capabilities import format_runtime_tools
            state.desktop_control = format_runtime_tools()
        except Exception as exc:
            log.debug("awareness: desktop control probe failed: %s", exc)
        if not quiet:
            for line in state.platform_report.splitlines():
                log.info("awareness: %s", line)
    except Exception as exc:
        log.warning("awareness: platform capability probe failed: %s", exc)

    state.boot_time = time.time() - t0

    # 4. Store in memory
    if memory is None:
        try:
            from eli.memory import get_memory
            memory = get_memory()
        except Exception:
            memory = None

    if memory is not None:
        _store_to_memory(memory, state)

    _awareness = state

    if not quiet:
        log.info(
            "awareness: boot done in %.2fs — %d capabilities, %s",
            state.boot_time, state.capability_count,
            state.code_report_summary if state.code_report_has_changes else "no code changes",
        )

    return state


def _store_to_memory(memory: Any, state: AwarenessState) -> None:
    """Store awareness findings via Memory.store_memory / add_observation."""
    if state.capability_delta_has_changes:
        try:
            memory.store_memory(
                f"Capability inventory updated: {state.capability_delta_summary}",
                tags=["capability_change", "self_awareness", "system"],
                source="awareness",
                kind="system",
            )
        except Exception as exc:
            log.debug("awareness: memory store (caps) failed: %s", exc)

    if state.code_report_has_changes:
        try:
            memory.add_observation(
                category="code_change",
                observation=state.code_report_summary,
                source="awareness",
            )
        except Exception as exc:
            log.debug("awareness: observation store (code) failed: %s", exc)

    if state.persona_cleaned:
        try:
            memory.add_observation(
                category="persona_hygiene",
                observation="Persona auto-overlay cleaned: duplicates and noise pruned.",
                source="awareness",
            )
        except Exception as exc:
            log.debug("awareness: observation store (persona) failed: %s", exc)

# Compatibility alias expected by test suite
BootAwareness = AwarenessState
