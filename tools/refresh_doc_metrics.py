#!/usr/bin/env python3
"""Refresh the line counts the living docs quote for eli/, and the script reference's list of its modules.

Run from the repo root after a release: python tools/refresh_doc_metrics.py
Updates eli/ totals, and the sizes and file counts written beside a package's or a file's name.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKIP_DIRS = {"models", "node_modules", "build", "clearbuild"}


def _loc_stats() -> dict:
    py_files = list((ROOT / "eli").rglob("*.py"))
    loc = 0
    for f in py_files:
        try:
            loc += sum(1 for _ in open(f, encoding="utf-8", errors="replace"))
        except OSError:
            pass
    return {"loc": loc, "py_files": len(py_files)}


_TOTAL_LINES = re.compile(r"(?<![\d,])\d{3},\d{3}(?=(?:\*\*)? (?:LOC|lines))")
_TOTAL_FILES = re.compile(r"(?<![\d,])\d{3}(?=(?:\*\*)? (?:Python files|modules|files)\b)")
_ROW = re.compile(r"^(\| `)([\w/.]+\.py)(` \| )([\d,]+)( \|)", re.M)
_LIVING = {"architecture.md", "architecture_ascii.md", "project_overview.md", "what_eli_is.md",
           "what_eli_can_do.md", "ARCHITECTURE_MAP.md", "README.md", "operations.md", "learning.md",
           "runtime_planning_world.md", "gui.md", "memory.md", "perception.md"}
_NOT_ELI_TOTAL = re.compile(r"v3|sibling|Tracked Python|tests?/|swallow", re.I)


def _refresh_totals(text: str, loc: dict) -> str:
    """Totals for eli/ by pattern, so they can't go stale waiting on last release's literal."""
    out = []
    for line in text.split("\n"):
        if not _NOT_ELI_TOTAL.search(line) and re.search(r"`eli/?`|eli/|Python|LOC", line):
            line = _TOTAL_LINES.sub(f"{loc['loc']:,}", line)
            line = _TOTAL_FILES.sub(str(loc["py_files"]), line)
        out.append(line)
    return "\n".join(out)


def _lines_of(name: str):
    """The line count of the one file a doc names (a path from the repository root or from eli/, or a file
    name only one file under eli/ has), else None."""
    cands = [c for c in (ROOT / name, ROOT / "eli" / name) if c.is_file()][:1] if "/" in name \
        else list((ROOT / "eli").rglob(name))
    if len(cands) != 1 or not cands[0].is_file():
        return None
    with open(cands[0], encoding="utf-8", errors="replace") as fh:
        return sum(1 for _ in fh)


def _written_like(n: int, written: str) -> str:
    """n as the figure it replaces was written: 5.3k, 5,774 or 5774."""
    if written.endswith("k"):
        return f"{n / 1000:.1f}k"
    return f"{n:,}" if "," in written else str(n)


_PACKAGE_TITLE = re.compile(r"^(#{1,2} .*?)`(\w+)/`(.*)$")


def _refresh_file_rows(text: str, package: str = "") -> str:
    """'| `path.py` | 4301 |' rows carry the file's real line count, a name two packages have read as the one of the package
    the title above is about, or `package`; that title's own sizes follow the package."""
    out, inside = [], package
    for line in text.split("\n"):
        if line.startswith(("# ", "## ")):
            title = _PACKAGE_TITLE.match(line)
            inside = f"{title[2]}/" if title else package
            if title and "`, `" not in line and (got := _package(title[2])):
                line = re.sub(r"\d+\.\dk(?= lines)", f"{got[0] / 1000:.1f}k", re.sub(r"\d+(?= files)", str(got[1]), line))
            elif line == "## package root":
                inside = "./"
        elif (m := _ROW.match(line)):
            n = _lines_of(inside + m[2]) if inside else None
            n = _lines_of(m[2]) if n is None else n
            line = line if n is None else m[1] + m[2] + m[3] + _written_like(n, m[4]) + m[5] + line[m.end():]
        out.append(line)
    return "\n".join(out)


_NAMED = re.compile(r"(`(?P<path>[\w/]+\.py)`\s*(?:\|\s*\*\*|\())(?P<n>\d{1,3}(?:,\d{3})+|\d+\.\dk|\d{4,})(?=[\s)*,:])")


def _refresh_named_sizes(text: str) -> str:
    def _named(m: "re.Match[str]") -> str:
        n = _lines_of(m.group("path"))
        return m.group(0) if n is None else m.group(1) + _written_like(n, m.group("n"))
    return _NAMED.sub(_named, text)


def _tracked(folder: str) -> list:
    return [p for p in (ROOT / folder).rglob("*.py") if "__pycache__" not in p.parts]


def _package(name: str):
    """(lines, files) of the package eli/<name>/, or None."""
    files = _tracked(f"eli/{name}") if (ROOT / "eli" / name).is_dir() else []
    return (sum(len(p.read_text(encoding="utf-8", errors="replace").splitlines()) for p in files), len(files)) if files else None


_PKG_ROW = re.compile(r"^(\| `(?=eli/|\w+/)(?:eli/)?(\w+)/?` \| )([\d,.k]+)( \| )([\d,.k]+)( \|)", re.M)
_FILE_SIZE = re.compile(r"(\b[\w]+\.py +)(\d+\.\dk)\b")
_LISTED = re.compile(r"^ ?([\d,]+)(  (eli/\S+\.py))$", re.M)
_TESTS = re.compile(r"\b\d{3}(?=(?:\*\*)? (?:\*\*)?(?:test files|pytest files|files of tests))")


def _refresh_packages(text: str) -> str:
    """The size and file count written beside a package's or a module's name, in tables, trees and lists."""
    def _row(m: "re.Match[str]") -> str:
        got = _package(m[2])
        if not got:
            return m[0]
        a, b = (got[1], got[0]) if m[3].isdigit() else got      # files first, or lines first
        return m[1] + _written_like(a, m[3]) + m[4] + _written_like(b, m[5]) + m[6]

    def _line(line: str) -> str:
        named = re.findall(r"(?<![\w/])(?:`eli/)?(\w+)/(?=`, | +|` — )", line)
        for name in dict.fromkeys(named):
            got = _package(name)
            if got:
                line = re.sub(rf"((?<![\w/])(?:`eli/)?{name}/(?:`, |` — | +))\d+\.\dk\b", lambda m: m[1] + f"{got[0] / 1000:.1f}k", line)
                if len(named) == 1:
                    line = re.sub(r"\b\d+(?= files\b)", str(got[1]), line)
        return _FILE_SIZE.sub(lambda m: m[1] + (_written_like(n, m[2]) if (n := _lines_of(m[1].strip())) else m[2]), line)

    text = "\n".join(map(_line, _PKG_ROW.sub(_row, text).split("\n")))
    text = _LISTED.sub(lambda m: f"{_lines_of(m[3]):>6,}{m[2]}" if _lines_of(m[3]) else m[0], text)
    return _TESTS.sub(str(len(list((ROOT / "tests").rglob("test_*.py")))), text)


_MODULE_LIST = re.compile(r"(?<=\n## 8\. `eli/` Package Map\n).*?(?=\n---\n)", re.S)


def _purpose(path: Path) -> str:
    """The first sentence of a module's docstring, else what it defines."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    said = " ".join(re.sub(r"[─=]{3,}|^eli[\w./]+\.py\b", " ", (ast.get_docstring(tree) or "").strip()).strip().split("\n\n")[0].split())
    if said and not re.fullmatch(r"[\w./]+", said):
        return re.split(r"(?<=[^.]\.)\s+(?=[A-Z`])", said)[0]
    names = [n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and not n.name.startswith("_")]
    return ", ".join(f"`{n}`" for n in names[:4]) + (", …" if len(names) > 4 else "") or "Package marker." if path.name == "__init__.py" or names else "Settings and tables."


def _module_list() -> str:
    folders: dict = {}
    for path in sorted((ROOT / "eli").rglob("*.py")):
        inside = path.relative_to(ROOT / "eli")
        folders.setdefault(inside.parts[0] if len(inside.parts) > 1 else "", []).append((inside.as_posix(), _purpose(path)))
    total = sum(map(len, folders.values()))
    out = [f"\nThe `eli/` package: **{total} Python modules** in **{len([f for f in folders if f])} packages**, each with what its file says it is for."]
    for folder, modules in folders.items():
        out.append(f"\n### `{folder}/` ({len(modules)})\n" if folder else "\n### `eli/` itself\n")
        out += [f"- `{name}`: {purpose}" for name, purpose in modules]
    return "\n".join(out) + "\n"


_TABLE = re.compile(r"(?<=\n)(## `(?P<package>\w+)/`\n\| Module \| Lines \| Role \|\n\|[-:|]+\n)(?P<rows>(?:\|.*\n)+)")
_ROW_NAME = re.compile(r"\| `([\w/]+\.py)`")


def _fill_module_tables(text: str) -> str:
    """A package's table in the catalogue names every module the catalogue does not already: one with no row gets one from what
    its file says it is for, and the row of one that is gone goes."""
    def _table(m: "re.Match[str]") -> str:
        package = ROOT / "eli" / m["package"]
        rows = [r for r in m["rows"].splitlines() if not (n := _ROW_NAME.match(r)) or (package / n[1]).exists()]
        for path in sorted(package.rglob("*.py")):
            name = path.relative_to(package).as_posix()
            if path.name != "__init__.py" and not re.search(rf"`(?:{m['package']}/|eli/{m['package']}/)?{re.escape(name)}`", text):
                rows.append(f"| `{name}` | {len(path.read_text(encoding='utf-8').splitlines())} | {_purpose(path).replace('|', '/')} |")
        return m[1] + "\n".join(rows) + "\n"
    return _TABLE.sub(_table, text)


def refresh_file(path: Path) -> bool:
    parts = path.resolve().relative_to(ROOT).parts[:-1] if path.resolve().is_relative_to(ROOT) else ()
    if any(d.startswith(".") or d in SKIP_DIRS for d in parts):
        return False
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return False
    orig = text
    if path.suffix == ".md":
        if path.name == "ELI_SCRIPT_REFERENCE.md":
            text = _MODULE_LIST.sub(lambda _: _module_list(), text)
        if path.name == "capability_catalogue.md":
            text = _fill_module_tables(text)
        if path.name in _LIVING:
            text = _refresh_packages(_refresh_named_sizes(_refresh_totals(text, _loc_stats())))
        if "SILENT_EXCEPTION" not in path.name and path.name in _LIVING | {"capability_catalogue.md"}:
            text = _refresh_file_rows(text, f"{path.stem}/" if (ROOT / "eli" / path.stem).is_dir() else "")
    if text != orig:
        path.write_text(text, encoding="utf-8")
        return True
    return False


def main() -> int:
    changed = [path.relative_to(ROOT) for path in sorted(ROOT.glob("**/*.md")) if refresh_file(path)]
    print(f"eli/: {_loc_stats()}")
    print(f"Updated {len(changed)} files:")
    for p in changed:
        print(f"  - {p}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
