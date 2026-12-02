"""Regression locks for AppImage/portable install failures (v2.3.94).

Failures observed on fresh Linux portable/AppImage installs (low-RAM laptops):
  - read-only writes under AppImage mount
  - DB at ~/.local/share/eli/ instead of ELI_v2
  - memories.value column missing on upgraded DBs
  - capability snapshot written into the bundle
"""
from __future__ import annotations

import importlib.util
import sqlite3
import sys
from pathlib import Path

import pytest


def test_frozen_data_and_config_dirs_use_eli_v2(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.delenv("ELI_DATA_DIR", raising=False)
    monkeypatch.delenv("ELI_CONFIG_DIR", raising=False)
    monkeypatch.delenv("ELI_PROJECT_ROOT", raising=False)
    # tests/conftest.py sets this process-wide, for the whole suite, so no test
    # run ever touches the real persona file (a past incident — see
    # persona_auto_path()'s own docstring). That override must win in every
    # OTHER test; this one specifically exercises what persona_auto_path()
    # computes with no override at all under a simulated frozen install, so
    # it has to clear the override to test the thing it's actually testing.
    monkeypatch.delenv("ELI_PERSONA_AUTO_PATH", raising=False)

    from eli.core import paths

    paths.data_dir.cache_clear()
    paths.config_dir.cache_clear()

    root = paths.project_root()
    assert root.name == "ELI_v2"
    assert paths.data_dir() == root / "artifacts"
    assert paths.config_dir() == root / "config"
    assert paths.persona_auto_path() == root / "config" / "persona.auto.txt"


def test_frozen_project_root_rejects_read_only_explicit_env(tmp_path, monkeypatch):
    import os

    read_only = tmp_path / "readonly_mount"
    read_only.mkdir()
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setenv("ELI_PROJECT_ROOT", str(read_only))
    monkeypatch.delenv("ELI_DATA_DIR", raising=False)       # the data folder an install gets by itself
    os.chmod(read_only, 0o555)

    from eli.core import paths

    paths.data_dir.cache_clear()

    resolved = paths.project_root()
    assert resolved.name == "ELI_v2"
    assert paths.data_dir().is_relative_to(resolved)


def test_capability_sync_state_dir_is_writable_when_frozen(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setenv("ELI_DATA_DIR", str(tmp_path / "artifacts"))

    from eli.core import paths
    from eli.runtime.capability_sync import CapabilitySync

    paths.data_dir.cache_clear()
    sync = CapabilitySync(repo_root=tmp_path / "bundle")
    state = sync._state_dir()
    assert state == tmp_path / "artifacts" / "runtime"
    state.mkdir(parents=True, exist_ok=True)
    probe = state / ".write_probe"
    probe.write_text("ok", encoding="utf-8")
    assert probe.read_text(encoding="utf-8") == "ok"


def test_memory_schema_adds_value_column_on_legacy_db(tmp_path):
    db = tmp_path / "user.sqlite3"
    conn = sqlite3.connect(str(db))
    conn.execute(
        """
        CREATE TABLE memories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts REAL,
            text TEXT,
            content TEXT
        )
        """
    )
    conn.commit()

    from eli.memory.memory import _ensure_memory_schema

    _ensure_memory_schema(conn)
    cols = {row[1] for row in conn.execute("PRAGMA table_info(memories)")}
    assert "value" in cols

    conn.execute(
        "INSERT INTO memories (ts, text, value) VALUES (?, ?, ?)",
        (1.0, "hello", "world"),
    )
    conn.commit()
    row = conn.execute("SELECT value FROM memories WHERE id=1").fetchone()
    assert row[0] == "world"
    conn.close()


def test_rthook_safe_copy_reads_from_readonly_source(tmp_path):
    import importlib.util

    src_root = tmp_path / "bundle"
    dst_root = tmp_path / "user"
    src_file = src_root / "tts_piper" / "piper" / "voice.onnx"
    src_file.parent.mkdir(parents=True)
    src_file.write_bytes(b"onnx-bytes")

    hook_path = Path(__file__).resolve().parents[1] / "packaging" / "pyinstaller" / "rthook_eli_frozen_paths.py"
    spec = importlib.util.spec_from_file_location("rthook_eli_frozen_paths", hook_path)
    hook = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(hook)

    hook._safe_copy_file(src_file, dst_root / "tts_piper" / "piper" / "voice.onnx")
    copied = dst_root / "tts_piper" / "piper" / "voice.onnx"
    assert copied.read_bytes() == b"onnx-bytes"


# A frozen build copies its eli/ source into the user's data folder and runs it from there. The copy
# was keyed on the version alone, so a second build under the same number (a dry run, a release
# rebuilt under its tag) found the first one's copy and ran the old code.
ROOT = Path(__file__).resolve().parents[1]


def _hook():
    spec = importlib.util.spec_from_file_location("rthook_eli_frozen_paths",
                                                  ROOT / "packaging" / "pyinstaller" / "rthook_eli_frozen_paths.py")
    hook = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(hook)
    return hook


def _bundle(path: Path, stamp: str, code: str) -> Path:
    (path / "eli" / "core").mkdir(parents=True, exist_ok=True)
    (path / "pyproject.toml").write_text('[project]\nversion = "9.9.9"\n', encoding="utf-8")
    (path / "build_stamp.txt").write_text(stamp + "\n", encoding="utf-8")
    (path / "eli" / "core" / "mod.py").write_text(code, encoding="utf-8")
    return path


def test_a_rebuild_under_the_same_version_replaces_the_copy(tmp_path):
    hook, user = _hook(), tmp_path / "user"
    hook._seed(_bundle(tmp_path / "first", "aaaa", "OLD = 1\n"), user)
    hook._seed(_bundle(tmp_path / "second", "bbbb", "NEW = 1\n"), user)
    assert (user / "eli" / "core" / "mod.py").read_text(encoding="utf-8") == "NEW = 1\n"


def test_the_same_build_does_not_copy_again(tmp_path):
    hook, user = _hook(), tmp_path / "user"
    bundle = _bundle(tmp_path / "b", "aaaa", "X = 1\n")
    hook._seed(bundle, user)
    (user / "eli" / "core" / "mod.py").write_text("PATCHED = 1\n", encoding="utf-8")   # self-improvement's edit
    hook._seed(bundle, user)
    assert (user / "eli" / "core" / "mod.py").read_text(encoding="utf-8") == "PATCHED = 1\n"


def test_the_build_records_its_source():
    spec = (ROOT / "ELI.spec").read_text(encoding="utf-8")
    assert "build_stamp.txt" in spec and '"rev-parse", "HEAD"' in spec


# ---- v2's folders are v2's alone ----------------------------------------------------------------

def test_installed_v2_uses_its_own_folders_not_generic_eli(tmp_path, monkeypatch):
    """An installed (not packaged, not a git checkout) v2 keeps everything under the same ELI_v2 root
    as the packaged app. It used to use ~/.local/share/eli, ~/.config/eli and ~/.cache/eli, which
    other ELI versions use too."""
    from eli.core import paths
    monkeypatch.setattr(sys, "frozen", False, raising=False)
    for k in ("ELI_DATA_DIR", "ELI_CONFIG_DIR", "ELI_CACHE_DIR", "ELI_PROJECT_ROOT"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "share"))
    monkeypatch.setattr(paths, "_is_dev_mode", lambda: False)
    for f in (paths.data_dir, paths.config_dir, paths.cache_dir):
        f.cache_clear()
    try:
        root = tmp_path / "share" / "ELI_v2"
        assert paths.data_dir() == root / "artifacts"
        assert paths.config_dir() == root / "config"
        assert paths.cache_dir() == root / "cache"
    finally:
        for f in (paths.data_dir, paths.config_dir, paths.cache_dir):
            f.cache_clear()


def test_adopt_legacy_file_copies_once_and_leaves_the_old_one(tmp_path, monkeypatch):
    from eli.core.paths import adopt_legacy_file
    monkeypatch.setenv("HOME", str(tmp_path))
    old = tmp_path / ".eli" / "labs_notebook.json"
    old.parent.mkdir()
    old.write_text('{"a": 1}', encoding="utf-8")
    own = tmp_path / "ELI_v2" / "artifacts" / "labs" / "labs_notebook.json"
    assert adopt_legacy_file(own, "~/.eli/labs_notebook.json") == own
    assert own.read_text(encoding="utf-8") == '{"a": 1}' and old.exists()
    own.write_text('{"a": 2}', encoding="utf-8")
    adopt_legacy_file(own, "~/.eli/labs_notebook.json")  # never copied over again
    assert own.read_text(encoding="utf-8") == '{"a": 2}'


def test_no_code_writes_to_generic_or_relative_eli_paths():
    """Every file v2 keeps is under its own folders (eli.core.paths). Generic home locations
    (~/.eli, ~/.eli_*, ~/.config/eli, ~/.cache/eli, ~/.local/share/eli) belong to no single version,
    a relative artifacts/... path lands in whatever folder ELI was started from, and an eli_... name
    in the temp folder is shared with every other ELI version running beside it."""
    import re
    root = Path(__file__).resolve().parents[1]
    bad = re.compile(
        r"Path\.home\(\)\s*/\s*[\"']\.eli\b|[\"']\.eli_[a-z_]+[\"']|"
        r"Path\.home\(\)\s*/\s*[\"']\.(?:config|cache)[\"']\s*/\s*[\"']eli[\"']|"
        r"[\"']\.(?:config|cache)/eli\b|share/eli[\"'/]|share[\"']\s*/\s*[\"']eli[\"']|"
        r"user_(?:data|config|cache)_dir\(\s*[\"']eli[\"']|"
        r"Path\(\s*[\"']artifacts(?:[\"'/])|"
        r"gettempdir\(\).*[\"']eli[_-]")  # a temp file is named with eli.core.paths.temp_path
    import ast
    found = []
    for base in ("eli", "api"):
        for f in (root / base).rglob("*.py"):
            if "tests" in f.parts:
                continue
            text = f.read_text(encoding="utf-8", errors="ignore")
            doc_lines = set()  # docstrings may describe an old path; only code counts
            try:
                for node in ast.walk(ast.parse(text)):
                    body = getattr(node, "body", None)
                    if isinstance(body, list) and body and isinstance(body[0], ast.Expr) \
                            and isinstance(getattr(body[0], "value", None), ast.Constant) \
                            and isinstance(body[0].value.value, str):
                        doc_lines.update(range(body[0].lineno, body[0].end_lineno + 1))
            except SyntaxError:
                pass
            for i, line in enumerate(text.splitlines(), 1):
                code = line.split("#", 1)[0]
                if i not in doc_lines and bad.search(code) and "adopt_legacy_file(" not in code:
                    found.append(f"{f.relative_to(root)}:{i}: {line.strip()[:100]}")
    assert not found, "generic or relative paths:\n" + "\n".join(found)


def test_the_mac_app_leaves_out_yaras_own_openssl():
    """The macOS app of v2.5.40 stopped at launch: yara-python's own libcrypto.3.dylib was bound to
    Python's _ssl through OpenCV's libssl ("Symbol not found: _CRYPTO_calloc"). The macOS build
    leaves yara out; the security scan then reports it as not installed."""
    spec = (ROOT / "ELI.spec").read_text(encoding="utf-8")
    darwin = spec.split('if sys.platform == "darwin":\n    # yara-python', 1)
    assert len(darwin) == 2 and 'excludes.append("yara")' in darwin[1].split("\n\n", 1)[0]
    assert spec.index('excludes.append("yara")') < spec.index("a = Analysis("), "added after the list is used"


def test_the_mac_app_gives_a_reason_for_every_protected_resource_its_code_reaches():
    """macOS refuses a protected resource whose reason is missing from the app's Info.plist, and ends
    the app at its first Bluetooth scan: the Mac app had no Bluetooth or local-network reason while
    ELI's code scans for Bluetooth devices (bleak) and finds devices on the home network."""
    import re
    root = Path(__file__).resolve().parents[1]
    code = "\n".join(p.read_text(encoding="utf-8", errors="replace") for p in (root / "eli").rglob("*.py"))
    spec = (root / "ELI.spec").read_text(encoding="utf-8")
    reached = {"NSBluetoothAlwaysUsageDescription": r"^\s*(?:from|import)\s+bleak\b",
               "NSLocalNetworkUsageDescription": r"^\s*(?:from|import)\s+(?:zeroconf|paho)\b"}
    for key, imported in reached.items():
        if re.search(imported, code, re.M):
            assert f'"{key}"' in spec, key
