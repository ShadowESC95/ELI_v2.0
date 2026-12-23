#!/usr/bin/env python3
"""Build schema-only SQLite templates for fresh installs (no personal data).

Writes config/templates/db/*.sqlite3 — copied by install.sh when artifacts/db
is empty. Uses a temp ELI_DATA_DIR + ELI_DB_DIR so every store lands in staging.

--check holds the templates to a fresh first run (eli.core.init_data.init_all_data): a store it builds with
no template, a template of a store it no longer builds, a table or column missing from a template, and a
table the code creates (a CREATE TABLE in eli/) that the first run does not build, so a store whose tables
were made only on first use could not ship without them again.
"""
from __future__ import annotations

import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

TEMPLATES = ROOT / "config" / "templates" / "db"
# The code whose tables are made after the first run, and why; every other CREATE TABLE in eli/ is built by it.
MADE_LATER = {
    "eli/tools/image_engine/image_engine/memory.py": "the history of made pictures, made with the first one",
    "eli/gui/eli_pro_audio_gui_v2_0.py": "the window's own store, used only when ELI's memory package cannot be imported",
}
_CREATES = re.compile(r"CREATE\s+(?:VIRTUAL\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?[\"`\[]?(\w+)[\"`\]]?\s*(?:\(|USING\b)",
                      re.I)


def _normalise_journal_mode(p: Path) -> None:
    """Check the WAL back into the main file and ship the template in DELETE mode.

    A template is a seed that gets copied between machines, filesystems and (via
    sudo installs) uid boundaries. WAL mode drags ``-wal``/``-shm`` sidecars along
    for the ride, and a sidecar the running user cannot write makes SQLite report
    "attempt to write a readonly database" on the first write — with the database
    file and its directory both perfectly writable. DELETE mode carries no
    sidecars; ELI switches the store to WAL itself on first open.
    """
    import sqlite3
    conn = sqlite3.connect(str(p))
    try:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
        conn.execute("PRAGMA journal_mode=DELETE;")
        conn.commit()
    finally:
        conn.close()
    for suffix in ("-wal", "-shm"):
        Path(str(p) + suffix).unlink(missing_ok=True)


def _table_set(db_path: Path) -> set[str]:
    import sqlite3
    with sqlite3.connect(db_path) as conn:
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
        ).fetchall()
    return {str(r[0]) for r in rows}


def _columns(db_path: Path) -> dict[str, set[str]]:
    import sqlite3
    with sqlite3.connect(db_path) as conn:
        return {t: {r[1] for r in conn.execute(f'PRAGMA table_info("{t}")')} for t in _table_set(db_path)}


def _first_run(prefix: str) -> tuple[Path, list]:
    """A fresh first run in a staging folder of its own: (its data folder, the steps' results)."""
    staging = Path(tempfile.mkdtemp(prefix=prefix))
    for var, sub in (("ELI_DATA_DIR", "data"), ("ELI_CONFIG_DIR", "config"), ("ELI_CACHE_DIR", "cache")):
        (staging / sub).mkdir(parents=True, exist_ok=True)
        os.environ[var] = str(staging / sub)
    os.environ["ELI_DB_DIR"] = str(staging / "data" / "db")
    os.environ["ELI_PERSONA_AUTO_PATH"] = str(staging / "config" / "persona.auto.txt")
    for var in ("ELI_USER_DB", "ELI_MEMORY_DB", "ELI_AGENT_DB"):
        os.environ.pop(var, None)

    from eli.core.init_data import init_all_data

    return staging, init_all_data(verbose=prefix.startswith("eli_db_seed"))


def tables_not_built(data: Path) -> dict[str, list[str]]:
    """The tables the code creates that the first run in `data` did not build: {table: [files]}."""
    built: set[str] = set()
    for f in data.rglob("*"):
        if f.is_file() and f.suffix in (".sqlite3", ".sqlite", ".db"):
            built |= _table_set(f)
    missing: dict[str, list[str]] = {}
    for py in sorted((ROOT / "eli").rglob("*.py")):
        rel = py.relative_to(ROOT).as_posix()
        if rel in MADE_LATER:
            continue
        for name in set(_CREATES.findall(py.read_text(encoding="utf-8", errors="replace"))) - built:
            missing.setdefault(name, []).append(rel)
    return missing


def _check_templates_current() -> int:
    """Compare git templates against a fresh init_all_data staging build."""
    staging, results = _first_run("eli_db_check_")
    db_dir = staging / "data" / "db"
    out = TEMPLATES
    ok = True
    for name, step_ok, detail in results:
        if not step_ok:
            print(f"[ERR] first-run step {name} failed: {detail}", file=sys.stderr)
            ok = False
    for table, files in sorted(tables_not_built(staging / "data").items()):
        print(f"[ERR] {table} ({', '.join(files)}) is not built by the first run", file=sys.stderr)
        ok = False
    for stale in sorted({p.name for p in out.glob("*.sqlite3")} - {p.name for p in db_dir.glob("*.sqlite3")}):
        print(f"[ERR] template {stale} is of a store the first run does not build", file=sys.stderr)
        ok = False
    for live in sorted(db_dir.glob("*.sqlite3")):
        template = out / live.name
        if not template.exists():
            print(f"[ERR] missing git template: {template.name}", file=sys.stderr)
            ok = False
            continue
        live_tables = _table_set(live)
        template_tables = _table_set(template)
        missing = sorted(live_tables - template_tables)
        if missing:
            print(
                f"[ERR] {template.name} missing tables vs live init: {', '.join(missing)}",
                file=sys.stderr,
            )
            ok = False
        live_cols, template_cols = _columns(live), _columns(template)
        for table, cols in sorted(live_cols.items()):
            gap = sorted(cols - template_cols.get(table, set()))
            if table in template_cols and gap:
                print(f"[ERR] {template.name}.{table} missing columns vs live init: {', '.join(gap)}", file=sys.stderr)
                ok = False
    shutil.rmtree(staging, ignore_errors=True)
    if ok:
        print("[OK] git template DBs match live init_all_data schema")
    return 0 if ok else 1


def main() -> int:
    if "--check" in sys.argv:
        return _check_templates_current()
    staging, results = _first_run("eli_db_seed_")
    db_dir = staging / "data" / "db"
    out = TEMPLATES
    out.mkdir(parents=True, exist_ok=True)

    from eli.core import memory_reset as mr

    failed = [n for n, ok, _ in results if not ok]
    if failed:
        print(f"[WARN] init steps deferred: {', '.join(failed)}")

    for stale in sorted(set(out.glob("*.sqlite3")) - {out / p.name for p in db_dir.glob("*.sqlite3")}):
        stale.unlink()
        print(f"  [OK] removed {stale.name}: the first run no longer builds it")
    copied = 0
    for p in sorted(db_dir.glob("*.sqlite3")):
        mr.clear_db(p)
        _normalise_journal_mode(p)
        dest = out / p.name
        shutil.copy2(p, dest)
        dest.chmod(0o644)  # copy2 preserves mode; a seed must never ship read-only
        copied += 1
        print(f"  [OK] {dest.name} ({dest.stat().st_size} bytes)")

    shutil.rmtree(staging, ignore_errors=True)
    print(f"[OK] {copied} template DB(s) in {out}")
    return 0 if copied else 1


if __name__ == "__main__":
    raise SystemExit(main())
