"""CLAIM: the headline structural facts hold — the 14-agent bus, 5 reasoning
modes, 12 main GUI tabs, every shipped SQLite store, and the load-bearing callables the
blueprints describe (netguard, evidence-planner, report-pipeline, autonomy ticks,
grounding gate, etc.) all actually exist and are wired.
"""
from __future__ import annotations

import ast
import importlib
import io
import re
import subprocess
import tokenize
from pathlib import Path

import pytest

from . import _helpers as H

# ── 14 bus agents ────────────────────────────────────────────────────────────
_EXPECTED_AGENTS = [
    "memory", "knowledge_graph", "system", "habit", "self_improvement",
    "proactive", "frontier", "plugin", "capability", "voice", "orchestrator",
    "file_code", "introspection", "reflection", "critic",
]


@pytest.mark.parametrize("name", _EXPECTED_AGENTS, ids=_EXPECTED_AGENTS)
def test_bus_agent_registered(name):
    from eli.cognition.agent_bus import _ALL_AGENTS
    names = {getattr(a, "name", "") for a in _ALL_AGENTS}
    assert name in names, f"bus agent '{name}' not registered"


def test_bus_has_at_least_15_agents():
    from eli.cognition.agent_bus import _ALL_AGENTS
    assert len(_ALL_AGENTS) >= 15


# ── 5 reasoning modes ────────────────────────────────────────────────────────
_MODES = {
    "quick": "Quick", "chain_of_thought": "Normal", "self_consistency": "Advanced",
    "tree_of_thoughts": "Research", "constitutional_ai": "Expert",
}


@pytest.mark.parametrize("key,display", list(_MODES.items()), ids=list(_MODES))
def test_reasoning_mode_display(key, display):
    from eli.cognition.reasoning_modes import mode_display
    assert mode_display(key) == display


# ── 12 main GUI tabs (static source check — no Qt needed) ────────────────────
_TAB_CREATORS = [
    "create_chat_tab", "create_proactive_tab",
    "create_quick_actions_tab", "create_screen_control_tab", "create_files_tab",
    "create_labs_tab", "create_coding_tab", "create_tasks_tab",
    "create_report_builder_tab", "create_experimental_tab",
    "create_eli_world_tab", "create_settings_tab",
]
_GUI_SRC = (H.REPO / "eli" / "gui" / "eli_pro_audio_gui_v2_0.py").read_text(encoding="utf-8")


@pytest.mark.parametrize("creator", _TAB_CREATORS, ids=_TAB_CREATORS)
def test_main_tab_creator_defined_and_called(creator):
    assert f"def {creator}(" in _GUI_SRC, f"{creator} not defined"
    assert f"self.{creator}()" in _GUI_SRC, f"{creator} not called in init"


# ── every SQLite store a download ships ─────────────────────────────────────
_DBS = sorted(p.name for p in (H.REPO / "config" / "templates" / "db").glob("*.sqlite3"))


@pytest.mark.parametrize("db", _DBS, ids=_DBS)
def test_sqlite_store_present(db):
    """In the database folder in force (paths.db_dir()), which the claims bootstrap seeds: the test
    session's sandbox here, not the checkout's own artifacts/db."""
    from pathlib import Path
    from eli.core.paths import db_dir
    assert (Path(db_dir()) / db).exists(), f"{db} missing from {db_dir()}"


def test_the_bootstrap_seeds_each_missing_store_whatever_else_is_in_the_folder(tmp_path, monkeypatch):
    """It seeded the templates only into an empty folder, so one stray .sqlite3 there left all four
    stores unseeded, and the bootstrap failure errored every claims test."""
    import importlib.util

    from eli.core import init_data, paths

    spec = importlib.util.spec_from_file_location("bootstrap_claims", H.REPO / "tools" / "bootstrap_claims_artifacts.py")
    bootstrap = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bootstrap)
    monkeypatch.setenv("ELI_DATA_DIR", str(tmp_path))
    paths.data_dir.cache_clear()
    monkeypatch.setattr(init_data, "init_all_data", lambda *a, **k: None)   # the seeding is the subject
    (tmp_path / "db").mkdir()
    (tmp_path / "db" / "scratch.sqlite3").write_bytes(b"")
    try:
        assert bootstrap._ensure_db_stores() is True
        assert {p.name for p in (tmp_path / "db").glob("*.sqlite3")} >= set(_DBS)
    finally:
        paths.data_dir.cache_clear()


# ── load-bearing callables the blueprints describe ───────────────────────────
_CALLABLES = [
    ("eli.core.config", "network_allowed"),
    ("eli.runtime.evidence_planner", "plan_channels"),
    ("eli.runtime.evidence_planner", "gather"),
    ("eli.runtime.evidence_planner", "plan_and_gather"),
    ("eli.runtime.report_pipeline", "generate_document"),
    ("eli.runtime.report_pipeline", "enabled"),
    ("eli.runtime.grounding_escalation", "escalate"),
    ("eli.runtime.code_examiner", "examine"),
    ("eli.runtime.code_examiner", "resolve_targets"),
    ("eli.runtime.scheduled_tasks", "restore_scheduled_tasks"),
    ("eli.runtime.scheduled_tasks", "schedule_request"),
    ("eli.runtime.background_deepening", "schedule"),
    ("eli.runtime.state_providers", "capture_all"),
    ("eli.runtime.active_project", "get_active"),
    ("eli.planning.autonomy_controller", "safe_tick"),
    ("eli.planning.autonomy_controller", "safe_goal_tick"),
    ("eli.planning.autonomy_controller", "safe_scheduler_tick"),
    ("eli.planning.habits", "detect_habits"),
    ("eli.cognition.agent_bus", "get_bus"),
    ("eli.cognition.reasoning_modes", "canonical_mode"),
    ("eli.core.dag", "build_dag"),
    ("eli.core.model_tier", "detect_tier"),
    ("eli.tools.registry.capabilities_doc", "generate_capabilities_doc"),
    ("eli.tools.registry.capability_updater", "update_capability_manifest"),
    ("eli.memory.memory", "get_memory"),
]


@pytest.mark.parametrize("module,attr", _CALLABLES, ids=[f"{m}.{a}" for m, a in _CALLABLES])
def test_callable_exists(module, attr):
    mod = importlib.import_module(module)
    fn = getattr(mod, attr, None)
    assert callable(fn), f"{module}.{attr} is missing or not callable"


# ── a few behavioural claims ─────────────────────────────────────────────────
def test_netguard_offline_is_fail_closed():
    # The offline-by-default claim: when network is not allowed, WEB_SEARCH no-ops.
    import eli.core.config as C
    orig = C.network_allowed
    try:
        C.network_allowed = lambda: False
        from eli.execution.executor_enhanced import _execute_impl
        r = _execute_impl("WEB_SEARCH", {"query": "x"})
        assert r.get("offline") or not r.get("web_grounded"), "web search ran while offline"
    finally:
        C.network_allowed = orig


def test_evidence_planner_channels_are_known():
    from eli.runtime.evidence_planner import KNOWN_CHANNELS
    assert set(KNOWN_CHANNELS) == {"code", "web", "memory", "runtime"}


def test_report_pipeline_default_enabled():
    from eli.runtime.report_pipeline import enabled
    assert enabled() is True

_SPOKEN_OF_AS_A_PERSON = re.compile(r"\b(?:he|him|his|himself)\b", re.I)
_QUOTED = re.compile(r"\"[^\"]*\"|“[^”]*”|`[^`]*`|(?<!\w)'[^']*'(?!\w)", re.S)


def _prose(path: Path):
    """What a document says, or the comments and docstrings of a Python file, without what is quoted in it."""
    text = path.read_text(encoding="utf-8", errors="replace")
    if not _SPOKEN_OF_AS_A_PERSON.search(text):
        return
    if path.suffix != ".py":
        yield _QUOTED.sub("", text)
        return
    for token in tokenize.generate_tokens(io.StringIO(text).readline):
        if token.type == tokenize.COMMENT:
            yield _QUOTED.sub("", token.string)
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            yield _QUOTED.sub("", ast.get_docstring(node, clean=False) or "")


def test_eli_is_software_and_never_he():
    """ELI is "it" and a user is "they": no document, comment or docstring says "he", "him" or "his" of either."""
    names = subprocess.run(["git", "ls-files", "-z", "--", "*.md", "*.py"], cwd=H.REPO, capture_output=True,
                           text=True, check=True).stdout.split("\0")
    ours = [p for p in (H.REPO / n for n in names if n) if p.is_file()
            and not p.is_relative_to(H.REPO / "models") and not p.is_relative_to(H.REPO / "blueprints" / "records")]
    said = {str(p.relative_to(H.REPO)): found.group() for p in ours for prose in _prose(p)
            if (found := _SPOKEN_OF_AS_A_PERSON.search(prose))}
    assert ours and not said, said
