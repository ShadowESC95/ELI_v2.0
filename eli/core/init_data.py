"""First-run data initialiser — build ELI's FULL database architecture up front.

Goal: a fresh install is *complete and runnable at full efficiency* with no manual
fix-up, while staying a true blank slate — **every table across every store exists,
but no personal memories/profile/history are written**. Running ELI then only adds
the user's own data on top.

This is deliberately idempotent (every creator uses ``CREATE TABLE IF NOT EXISTS``)
and side-effect-free: it constructs the schema owners and closes them; it never
inserts conversation turns, memories, habits, or profile facts. Safe to call from
the installer AND on every boot.

Stores covered (see eli/core/paths.py for locations):
  • user.sqlite3         — memory, conversations, habits, patterns, user_model,
                           observations, session_summaries, knowledge-graph, news,
                           runtime events, claims, emotion timeline, pins
  • system_index.sqlite3 — desktop apps / executables / recent files / user dirs
  • coding_memory.sqlite3 — code bug-fix memory
  • agent.sqlite3        — agent dispatch + metrics telemetry, ELI's own memory,
                           lessons, self-repair records
  • agenda, capability_state, orchestrator_audit, documents
                         — stores of their own; the job queue under jobs/

Usage:
    python -m eli.core.init_data            # build everything, print a report
    from eli.core.init_data import init_all_data
    init_all_data()
"""

from __future__ import annotations

from typing import List, Tuple


def seed_persona_overlay() -> str:
    """The persona overlay (persona.auto.txt) from its blank template when there is none, as every
    launch has it. Git ignores the live file, so a fresh clone has none until ELI first starts."""
    from eli.core.paths import persona_auto_path
    if persona_auto_path().exists():
        return "persona.auto.txt present"
    from eli.core.memory_reset import reset_persona_overlay
    reset_persona_overlay()
    return "persona.auto.txt seeded from template"


def init_all_data(verbose: bool = False) -> List[Tuple[str, bool, str]]:
    """Create every store + table with no personal data. Returns per-store results
    as (name, ok, detail). Never raises — a store that can't init is reported, not
    fatal, so the installer/boot continues."""
    results: List[Tuple[str, bool, str]] = []

    try:
        from eli.utils.platform_compat import musl_libc_hint
        hint = musl_libc_hint()
        if hint:
            results.append(("platform_hint", True, hint))
    except Exception:
        pass

    def _step(name: str, fn) -> None:
        try:
            detail = fn() or ""
            results.append((name, True, str(detail)))
        except Exception as e:  # pragma: no cover - defensive
            results.append((name, False, f"{type(e).__name__}: {e}"))

    def _built(conn, *makers) -> None:
        """Run each table maker on `conn`, then commit and close it."""
        try:
            for make in makers:
                make(conn)
            conn.commit()
        finally:
            conn.close()

    # 0) Data directories (idempotent mkdir via platformdirs/paths).
    def _paths():
        from eli.core.paths import get_paths
        get_paths()
        return "data/config/cache/models dirs ready"
    _step("paths", _paths)

    # 0b) Repair stores left unwritable by an earlier root/sudo run BEFORE any
    #     store opens one. Several stores share user.sqlite3, so leaving this to
    #     whichever connects first would make recovery order-dependent.
    def _repair():
        from pathlib import Path
        from eli.core.paths import db_dir
        from eli.memory.memory import repair_unwritable_db
        fixed = [f"{p.name}: {what}" for p in sorted(Path(db_dir()).glob("*.sqlite3"))
                 if (what := repair_unwritable_db(p))]
        return "; ".join(fixed) if fixed else "all stores writable"
    _step("writability", _repair)

    # 0c) Blank DB templates: schema-only SQLite files shipped in git and frozen bundles
    # (config/templates/db/). When artifacts/db/ is empty, copy them before live schema init so every
    # install type follows install.sh's path. Never any personal rows (seed_template_dbs.py clears them).
    def _seed_templates():
        import shutil
        from pathlib import Path
        import sys as _sys
        from eli.core.paths import db_dir, project_root

        dest = Path(db_dir())
        dest.mkdir(parents=True, exist_ok=True)
        if any(dest.glob("*.sqlite3")):
            return "existing db files present — skipped template copy"

        candidates: list[Path] = []
        if getattr(_sys, "frozen", False):
            meipass = getattr(_sys, "_MEIPASS", None)
            if meipass:
                candidates.append(Path(meipass) / "config" / "templates" / "db")
        candidates.append(project_root() / "config" / "templates" / "db")

        for template_dir in candidates:
            if not template_dir.is_dir():
                continue
            sources = sorted(template_dir.glob("*.sqlite3"))
            if not sources:
                continue
            copied = 0
            for src in sources:
                shutil.copy2(src, dest / src.name)
                copied += 1
            return f"seeded {copied} blank template DB(s) from {template_dir}"
        return "no template dir found — schema will be built live"
    _step("db.templates", _seed_templates)

    # 1) user.sqlite3 — core memory schema (memories, conversations, habits, ...).
    def _memory():
        from eli.memory import get_memory
        get_memory()
        return "memory schema"
    _step("user.memory", _memory)

    # 2) user.sqlite3 — profile/User-Model schema (user_patterns, user_model,
    #    observations, session_summaries). Tables only; no profile rows written.
    def _profile():
        from eli.runtime.profile_extractor import ensure_profile_tables
        ensure_profile_tables()
        return "user_patterns, user_model, observations, session_summaries"
    _step("user.profile", _profile)

    # 3) user.sqlite3 — knowledge-graph schema (kg_entities/*, kg_relations).
    def _kg():
        from eli.memory.knowledge_graph import KnowledgeGraph
        KnowledgeGraph()
        return "kg_entities, kg_relations"
    _step("user.knowledge_graph", _kg)

    # 4) system_index.sqlite3 (apps, executables, recent files, dirs) is filled on a fresh install
    # so "open <app>" works out of the box. Regenerable environment data, not personal memory.
    # Scanned only when empty, which also heals a schema-only index.
    def _sysindex():
        from eli.memory.system_index import SystemIndex
        idx = SystemIndex()  # ensures schema
        try:
            _n = int(idx.conn.execute("SELECT COUNT(*) FROM executables").fetchone()[0] or 0)
        except Exception:
            _n = -1
        if _n == 0:
            try:
                idx.refresh()
                return "desktop_apps, executables, recent_files, user_dirs (scanned)"
            except Exception as _e:
                return f"schema ready; inventory scan deferred ({type(_e).__name__})"
        return "desktop_apps, executables, recent_files, user_dirs"
    _step("system_index", _sysindex)

    # 5) coding_memory.sqlite3 — code bug-fix memory.
    def _coding():
        from eli.coding.bug_memory import BugMemory
        BugMemory()
        return "coding_bug_fixes"
    _step("coding_memory", _coding)

    # 6) agent.sqlite3 — agent dispatch + metrics telemetry, ELI's own memory (a Memory store like the
    #    user's: the memory schema, the profile tables its upkeep reads and the events it records), its
    #    lessons and its self-repair records.
    def _agent():
        import sqlite3
        from eli.cognition.agent_bus import ensure_agent_tables
        from eli.core.paths import agent_db_path
        from eli.memory import get_agent_memory
        from eli.runtime import evidence_ledger, lessons
        from eli.runtime.profile_extractor import ensure_profile_tables
        from eli.runtime.self_improvement import _ensure_failure_tables
        ensure_agent_tables()
        get_agent_memory()
        ensure_profile_tables(agent_db_path())
        _built(evidence_ledger._connect(agent_db_path()))
        _built(lessons._connect())
        _built(sqlite3.connect(str(agent_db_path()), timeout=30), _ensure_failure_tables)
        return "agent_dispatches, agent_metrics, memory schema, profile, runtime_events, lessons, self-repair"
    _step("agent", _agent)

    # 7) user.sqlite3 news cache schema (news_articles + FTS) and reflections. Constructing
    # NewsFetcher only ensures the schema and does no fetching, so a fresh install has the table up
    # front.
    def _news():
        from eli.tools.news.news_fetcher import NewsFetcher
        NewsFetcher()  # __init__ → _ensure_db(): news_articles, news_fts, triggers
        from eli.tools.news import news_synthesis as _ns
        _ns._conn().close()  # creates news_reflections
        return "news_articles, news_fts, news_reflections"
    _step("user.news", _news)

    # 8) user.sqlite3 — runtime-events evidence ledger (telemetry signatures used by
    #    autonomy/goal-genesis). Schema only; no events written.
    def _events():
        from eli.runtime.evidence_ledger import _connect
        _built(_connect())
        return "runtime_events"
    _step("user.runtime_events", _events)

    # 9) user.sqlite3 — the tables the modules that write them would otherwise make on first use, so a
    #    fresh install and the shipped templates hold every table (tools/seed_template_dbs.py --check
    #    finds one the code makes that the first run does not).
    def _user_owned():
        import sqlite3
        from eli.cognition import emotion_timeline
        from eli.cognition.working_memory import WorkingMemory
        from eli.core.paths import user_db_path
        from eli.memory import claims
        _built(sqlite3.connect(str(user_db_path()), timeout=30),
               emotion_timeline._ensure, claims.ensure_schema, WorkingMemory._ensure_table)
        return "emotion_events, memory_claims, working_memory_pins"
    _step("user.owned", _user_owned)

    # 10) The stores of their own: ELI's calendar, capability state, the orchestrator's audit ledger,
    #     the document index and the job queue.
    def _own_stores():
        from eli.memory.document_index import DocumentIndex
        from eli.planning import jobqueue
        from eli.runtime import agenda, capability_state, orchestrator_audit_ledger
        for conn in (agenda._connect(), capability_state._connect(), orchestrator_audit_ledger._connect(),
                     jobqueue._db()):
            _built(conn)
        DocumentIndex()
        return "agenda, capability_state, orchestrator_audit, documents, jobs"
    _step("own_stores", _own_stores)

    # 11) persona.auto.txt — runtime overlay seeded from template when absent.
    _step("persona.overlay", seed_persona_overlay)

    if verbose:
        for name, ok, detail in results:
            mark = "OK " if ok else "ERR"
            print(f"  [{mark}] {name:24s} {detail}")
    return results


def store_blocker() -> str | None:
    """Return an actionable message when the database directory is unusable.

    ``eli.memory`` repairs the recoverable cases in place (a read-only mode bit,
    root-owned ``-wal``/``-shm`` sidecars from a ``sudo`` install). What it cannot
    repair is a database DIRECTORY the current user has no write access to —
    typically the whole install tree left owned by root. That used to surface as a
    bare ``sqlite3.OperationalError`` traceback from deep inside a GUI module
    import, which tells the user nothing about the cause or the fix.

    Returns None when everything is writable, which is the normal case.
    """
    import logging
    from pathlib import Path
    _log = logging.getLogger("eli.init_data")
    try:
        from eli.core.paths import db_dir
        d = Path(db_dir())
    except Exception:
        return None
    try:
        d.mkdir(parents=True, exist_ok=True)
        probe = d / ".write_probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return None
    except Exception:
        _log.debug("db dir %s failed the write probe", d, exc_info=True)
    owner = ""
    try:
        import pwd
        owner = f" (currently owned by '{pwd.getpwuid(d.stat().st_uid).pw_name}')"
    except Exception:
        _log.debug("could not resolve owner of %s", d, exc_info=True)
    return (
        f"ELI cannot write to its database folder:\n  {d}{owner}\n\n"
        f"This usually means ELI was installed or launched once with 'sudo', which\n"
        f"left the files owned by root. Fix it by taking ownership back:\n\n"
        f"  sudo chown -R \"$USER\" \"{d.parent}\"\n\n"
        f"Then start ELI normally (without sudo)."
    )


_BOOTSTRAPPED = False


def bootstrap_once(verbose: bool = False) -> None:
    """Idempotent, run-at-most-once-per-process initialiser for the app entry
    points. The installer calls ``init_data`` directly, but a launch that did NOT
    go through ``install.sh`` (a copied tree, the prebuilt portable bundle, or a
    bare ``eli`` console-script run) would otherwise never build the full schema
    or populate the machine inventory. Calling this at boot makes "complete and
    runnable on first launch" true regardless of how ELI was started, and
    self-heals an install whose index was left schema-only. Never raises."""
    global _BOOTSTRAPPED
    if _BOOTSTRAPPED:
        return
    _BOOTSTRAPPED = True
    try:
        init_all_data(verbose=verbose)
    except Exception:  # pragma: no cover - boot must never fail on this
        import logging
        logging.getLogger("eli.init_data").debug("bootstrap_once failed", exc_info=True)


def main() -> int:
    print("[..] Initialising ELI's full database architecture (blank slate)...")
    results = init_all_data(verbose=True)
    failed = [r for r in results if not r[1]]
    if failed:
        print(f"[WARN] {len(failed)} store(s) deferred to first launch: "
              + ", ".join(n for n, _, _ in failed))
        return 0  # non-fatal: stores self-build lazily on first use
    print(f"[OK] All {len(results)} architecture steps ready — no personal data written.")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
