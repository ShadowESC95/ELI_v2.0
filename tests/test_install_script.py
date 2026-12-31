"""Install script regressions — catch fresh-clone failures before users hit them."""
from __future__ import annotations

import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]


def test_install_sh_does_not_use_set_e_unsafe_wheel_lookup():
    text = (Path(__file__).resolve().parents[1] / "install.sh").read_text(encoding="utf-8")
    assert "WHEEL=$(ls" not in text, (
        "install.sh must not use WHEEL=$(ls ...) under set -e — ls fails when no wheel exists and aborts the installer"
    )
    assert '_ELI_TARGET=".[full]"' in text and 'install -e "$_ELI_TARGET"' in text


def _wheel_lookup_line() -> str:
    text = (Path(__file__).resolve().parents[1] / "install.sh").read_text(encoding="utf-8")
    lines = [line for line in text.splitlines() if line.startswith("WHEEL=") and "$(" in line]
    assert len(lines) == 1, lines
    return lines[0]


@pytest.mark.skipif(sys.platform == "win32" or not shutil.which("bash"), reason="runs the installer's own shell line")
def test_a_clone_with_no_built_wheel_gets_past_the_wheel_lookup(tmp_path):
    """The guard above looks for one spelling; the line was rewritten with quotes and every
    clone install ended there, exit 2, no message. Run the line itself under set -euo pipefail."""
    script = "set -euo pipefail\nSCRIPT_DIR=%s\n%s\necho \"wheel=[$WHEEL]\"\n"
    empty = subprocess.run(["bash", "-c", script % (shlex.quote(str(tmp_path)), _wheel_lookup_line())],
                           capture_output=True, text=True)
    assert empty.returncode == 0, "the installer would stop here on a fresh clone"
    assert empty.stdout.strip() == "wheel=[]"

    dist = tmp_path / "dist"
    dist.mkdir()
    name = _wheel_lookup_line().split("/dist/", 1)[1].split("*", 1)[0]      # the wheel's name stem
    for version in ("2.9.0", "2.10.0"):
        (dist / f"{name}{version}-py3-none-any.whl").write_text("")
    found = subprocess.run(["bash", "-c", script % (shlex.quote(str(tmp_path)), _wheel_lookup_line())],
                           capture_output=True, text=True)
    assert found.stdout.strip().endswith("2.10.0-py3-none-any.whl]"), found.stdout     # newest, not first


# ── shipped shell scripts must run on the bash every Mac has (3.2) ─────────
_SHELL_SHEBANG = re.compile(r"#!\s*(\S*/)?(env\s+(-\S+\s+)*)?(ba)?sh(\s|$)")


def _is_shell_script(path: Path) -> bool:
    """A *.sh file, or any file whose first line runs it with bash or sh (bin/elix, bin/elix.real)."""
    if path.suffix == ".sh":
        return True
    try:
        with path.open("rb") as fh:
            first = fh.readline(200).decode("utf-8", "replace")
    except OSError:
        return False
    return bool(_SHELL_SHEBANG.match(first))


def _shell_scripts() -> list:
    root = Path(__file__).resolve().parents[1]
    try:
        listed = subprocess.run(["git", "-C", str(root), "ls-files", "-z"],
                                capture_output=True, text=True, timeout=30)
        names = [n for n in listed.stdout.split("\0") if n] if listed.returncode == 0 else []
    except (OSError, subprocess.SubprocessError):
        names = []
    files = ([root / n for n in names] if names else
             sorted(p for p in root.rglob("*") if not (_PS1_SKIP_DIRS & set(p.relative_to(root).parts))))
    return [p for p in files if p.is_file() and _is_shell_script(p)]


def test_the_shell_script_scan_takes_in_scripts_named_without_sh():
    names = {p.relative_to(Path(__file__).resolve().parents[1]).as_posix() for p in _shell_scripts()}
    assert {"install.sh", "bin/elix", "bin/elix.real"} <= names, sorted(names)[:20]
    assert _SHELL_SHEBANG.match("#!/usr/bin/env bash\n") and _SHELL_SHEBANG.match("#!/bin/sh\n")
    assert not _SHELL_SHEBANG.match("#!/usr/bin/env python3\n")


def _sh_code():
    """(file, line number, line) for every code line of every shipped shell script."""
    root = Path(__file__).resolve().parents[1]
    files = _shell_scripts()
    assert files, "no shell scripts found"
    for path in files:
        for number, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if not line.lstrip().startswith("#"):
                yield path.relative_to(root).as_posix(), number, line


def test_shell_scripts_expand_arrays_the_way_the_bash_on_a_mac_accepts():
    """macOS ships bash 3.2, which under `set -u` reads "${ARR[@]}" of an empty array as an unset
    variable. install.sh stopped at its first pip call on every Mac ("_PIP_LINKS[@]: unbound
    variable") and the launcher stopped when started with no arguments. ${ARR[@]+"${ARR[@]}"}
    is the same expansion, accepted empty; ${ARR[*]-} likewise inside a string."""
    plain = re.compile(r'(?<!\+)"\$\{[A-Za-z_][A-Za-z0-9_]*\[@\]\}"|\$\{[A-Za-z_][A-Za-z0-9_]*\[\*\]\}')
    bad = [f"{name}:{number}" for name, number, line in _sh_code() if plain.search(line)]
    assert not bad, f"array expansions bash 3.2 rejects when the array is empty: {bad}"
    assert plain.search('pip install "${LINKS[@]}" x') and plain.search('echo "all: ${LINKS[*]}"')
    assert not plain.search('pip install ${LINKS[@]+"${LINKS[@]}"} x') and not plain.search('"${LINKS[*]-}"')


def test_shell_scripts_use_nothing_newer_than_the_bash_on_a_mac():
    newer = re.compile(r"\b(mapfile|readarray|coproc)\b|\b(declare|local|typeset)\s+-[a-zA-Z]*A\b"
                       r"|\$\{[A-Za-z_][A-Za-z0-9_]*(,,|\^\^)|\|&|&>>|;;&")
    bad = [f"{name}:{number}" for name, number, line in _sh_code() if newer.search(line)]
    assert not bad, f"bash 4 constructs in shipped shell scripts: {bad}"


def test_install_ps1_uses_editable_dot_full_not_scriptdir_subscript():
    text = (Path(__file__).resolve().parents[1] / "install.ps1").read_text(encoding="utf-8")
    assert '$ScriptDir[full]' not in text, "PowerShell treats $ScriptDir[full] as indexing, not pip extras syntax"
    assert '.[$EliExtras]' in text and '$EliExtras = "full"' in text


# ── shipped PowerShell must survive Windows PowerShell 5.1 ─────────────────
# Directories that are not the shipped tree: virtualenvs, build output, and
# the per-session git worktrees under .claude/ that other agents work in.
_PS1_SKIP_DIRS = {".venv", "venv", "build", "dist", ".git", ".claude",
                  "node_modules", "__pycache__"}


def _ps1_files():
    # by the path inside the tree: a checkout that is itself under .claude/ (a worktree) found none
    root = Path(__file__).resolve().parents[1]
    files = sorted(p for p in root.rglob("*.ps1")
                   if not (_PS1_SKIP_DIRS & set(p.relative_to(root).parts)))
    assert files, "no PowerShell scripts found"
    return files


def test_shipped_ps1_is_pure_ascii():
    """PS5.1 reads a BOM-less file as the system ANSI codepage, which turns a
    UTF-8 em-dash into a smart quote that closes the enclosing string and
    breaks the script at parse time."""
    bad = {}
    for p in _ps1_files():
        raw = p.read_bytes()
        body = raw[3:] if raw.startswith(b"\xef\xbb\xbf") else raw
        offenders = sorted({b for b in body if b > 0x7E or (b < 0x09 and b != 0x00)})
        if offenders:
            bad[p.name] = [hex(b) for b in offenders[:8]]
    assert not bad, f"non-ASCII bytes in shipped PowerShell: {bad}"


def test_shipped_ps1_has_utf8_bom():
    missing = [p.name for p in _ps1_files() if not p.read_bytes().startswith(b"\xef\xbb\xbf")]
    assert not missing, f"PowerShell files missing the UTF-8 BOM: {missing}"


def test_shipped_ps1_uses_crlf_throughout():
    mixed = {}
    for p in _ps1_files():
        raw = p.read_bytes()
        # Counted outside the f-string on purpose: a backslash inside an
        # f-string expression is a SyntaxError before Python 3.12 (PEP 701),
        # and this project still supports 3.10.
        lf, crlf = raw.count(b"\n"), raw.count(b"\r\n")
        if lf != crlf:
            mixed[p.name] = f"{lf} LF vs {crlf} CRLF"
    assert not mixed, f"PowerShell files with mixed line endings: {mixed}"


# ── a print never ends a run ───────────────────────────────────────────────
@pytest.mark.parametrize("stream_encoding", ["cp1252", "cp1252:surrogateescape"])
def test_printing_never_stops_the_program_on_a_stream_that_is_not_unicode(stream_encoding):
    """On Windows any redirected or piped output uses the legacy code page, which has no arrow:
    the installer's shortcut step printed one and died with UnicodeEncodeError whenever its
    output was being read (the graphical installer, a build job). Importing ELI makes the
    streams write "?" for what they cannot show. Windows' own default for such a stream is
    surrogateescape, which raised all the same: a GUI check failed on its first emoji there."""
    root = Path(__file__).resolve().parents[1]
    code = "import eli; print('ready \u2192 \u2713 \U0001F680'); import sys; print('still here', file=sys.stderr)"
    env = dict(__import__("os").environ, PYTHONIOENCODING=stream_encoding, PYTHONPATH=str(root))
    env.pop("PYTHONUTF8", None)
    ran = subprocess.run([sys.executable, "-c", code], capture_output=True, env=env, cwd=str(root))
    assert ran.returncode == 0, ran.stderr.decode("cp1252", "replace")
    assert ran.stdout.decode("cp1252").strip() == "ready ? ? ?"
    without = subprocess.run([sys.executable, "-c", code.replace("import eli; ", "")],
                             capture_output=True, env=env, cwd=str(root))
    assert without.returncode != 0, "the check proves nothing if this stream took the arrow anyway"


def test_the_windows_installer_reports_its_own_result_not_its_last_optional_step_s():
    code = _ps1_code().rstrip()
    assert code.endswith("exit 0"), "a completed install ended with the shortcut step's exit code"
    after_shortcuts = code.split("install_desktop_apps.ps1\"", 1)[1]
    assert after_shortcuts.lstrip().startswith("if ($LASTEXITCODE -ne 0)"), "a failed shortcut step is said, not passed on"


def test_on_windows_pip_is_run_as_a_module_never_as_pip_exe():
    """pip.exe cannot replace itself while it runs, and says so with an error. "Upgrading pip"
    was the installer's first step: it ended there on every Windows Python that came with a pip
    older than the newest one."""
    code = _ps1_code()
    assert "pip.exe" not in code and "$Pip " not in code
    assert "& $PythonVenv -m pip @Arguments" in code


# Windows PowerShell 5.1 turns each line a program writes to a redirected stderr (2>$null, 2>&1,
# *>$null) into an error record, and under $ErrorActionPreference = "Stop" the first one ends the
# script though the program succeeded. One function relaxes the preference for its own call and is
# the only place a program's streams are redirected while "Stop" is in force.
_NATIVE_HELPER = ("eli_native.ps1", "Invoke-Native")
_STREAM_REDIRECT = re.compile(r"(?<![\w$])[2*]>(?:>|&1)?")
_STOP = re.compile(r"""^\s*\$ErrorActionPreference\s*=\s*["']Stop["']""", re.M | re.I)
_DOT_SOURCED = re.compile(r"""^\s*\.\s+.*?([\w.-]+\.ps1)\b""", re.M)


def _ps1_statements(path):
    """(line number, code) for each line of a PowerShell file, without comments, here-strings and
    single-quoted strings: a redirect written in a message or a comment is not one."""
    ends = None
    for number, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        if ends:
            if not line.startswith(ends) and ends != "#>":
                continue
            if ends == "#>":
                if "#>" not in line:
                    continue
                line = line.split("#>", 1)[1]
            else:
                line = line[len(ends):]
            ends = None
        code = re.sub(r"'(?:[^']|'')*'", "''", line)
        if "<#" in code:
            code, ends = code.split("<#", 1)[0], "#>"
        code = re.split(r"(?:^|\s)#", code, maxsplit=1)[0]
        if code.rstrip().endswith(("@'", '@"')):
            ends = code.rstrip()[-1] + "@"
        if code.strip():
            yield number, code


def _redirects_under_stop():
    files = _ps1_files()
    stop = {p for p in files if _STOP.search(p.read_text(encoding="utf-8-sig"))}
    # a file dot-sourced by one of them runs under its preference
    sourced = {name for p in stop for name in _DOT_SOURCED.findall(p.read_text(encoding="utf-8-sig"))}
    stop |= {p for p in files if p.name in sourced}
    found = []
    for path in sorted(stop):
        helper_body = False
        for number, code in _ps1_statements(path):
            if path.name == _NATIVE_HELPER[0] and re.match(rf"function\s+{_NATIVE_HELPER[1]}\b", code):
                helper_body = True
            elif helper_body and code.rstrip() == "}":
                helper_body = False
            elif not helper_body and _STREAM_REDIRECT.search(code):
                found.append(f"{path.name}:{number}: {code.strip()}")
    return stop, found


def test_no_powershell_probe_redirects_a_program_s_stderr_while_stop_is_in_force():
    """install.ps1 dropped stderr with 2>$null on `import eli`, the Qt check, nvidia-smi and winget, and
    eli_serve.ps1 on its Python and voice checks: on Windows PowerShell 5.1 a warning printed there
    stopped the script. They go through Invoke-Native, which relaxes the preference for its call."""
    for bad in ('& $Py -c "import sys" 2>$null | Out-Null', "winget install --id $id --silent 2>$null",
                "& nvidia-smi --query-gpu=name 2>&1", "& $PythonVenv -c $Code *> $null", "x 2>>log.txt"):
        assert _STREAM_REDIRECT.search(bad), bad
    for fine in ("& $Py -m pip install x | Out-Null", "$n -ge 2", "Get-Item x -ErrorAction SilentlyContinue",
                 "@(& $Py $EnvHelper versions)[0]"):
        assert not _STREAM_REDIRECT.search(fine), fine
    stop, found = _redirects_under_stop()
    assert {"install.ps1", "eli_serve.ps1"} <= {p.name for p in stop}
    assert not found, f"a program's stderr redirected while Stop is in force, outside {_NATIVE_HELPER[1]}: {found}"

    helper = next(p for p in _ps1_files() if p.name == _NATIVE_HELPER[0])
    body = helper.read_text(encoding="utf-8-sig")
    body = body[body.index(f"function {_NATIVE_HELPER[1]}"):]
    body = body[:body.index("\n}")]
    assert body.index('$ErrorActionPreference = "Continue"') < body.index("2>&1"), "the helper does not relax Stop"
    assert "$LASTEXITCODE" in body and "catch" in body
    for script in ("install.ps1", "eli_serve.ps1"):
        text = next(p for p in _ps1_files() if p.name == script).read_text(encoding="utf-8-sig")
        assert re.search(r'^\. \(Join-Path \$\w+ "scripts\\eli_native\.ps1"\)', text, re.M), f"{script} does not load the helper"


def test_no_powershell_script_escapes_a_quote_with_a_backslash():
    """PowerShell has no backslash escape: \\" ends a double-quoted string. The capability step
    handed Python half a line of code and failed on every Windows install, unseen, because the
    shipped manifest was used in its place."""
    bad = []
    for path in _ps1_files():
        for number, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
            if not line.lstrip().startswith("#") and re.search(r'-c\s+".*\\"', line):
                bad.append(f"{path.name}:{number}")
    assert not bad, bad


def test_both_installers_install_eli_within_the_lock_and_fall_back_the_same_way():
    """The newest of everything was installed first and the lock replaced it: every fresh
    install kept the newest Qt's add-on packages beside the locked Qt. And on Windows a lock
    that could not be met ended the installer, where install.sh went on to the ranges."""
    sh = (Path(__file__).resolve().parents[1] / "install.sh").read_text(encoding="utf-8")
    locked = '_LOCKED=(-c "$SCRIPT_DIR/requirements.lock.txt")'
    assert sh.index(locked) < sh.index('_pip install -e "$_ELI_TARGET"') < sh.index("--ignore-installed")
    # a Mac's file names ranges, and an Intel Mac was given packages with no build for one
    assert any('_LOCKED[@]' in l and "-r " in l for l in sh.splitlines() if "--ignore-installed" in l)
    ps = _ps1_code()
    assert '$Locked = @("-c", $RequirementsFile)' in ps and "@EliTarget @Locked" in ps
    assert ps.index("@EliTarget @Locked") < ps.index("-r $RequirementsFile --quiet")
    for installer in (sh, ps):
        assert "install-each" in installer and "one at a time" in installer


# ── the Windows GPU path ───────────────────────────────────────────────────
def _ps1_text() -> str:
    return (Path(__file__).resolve().parents[1] / "install.ps1").read_text(encoding="utf-8-sig")


def _ps1_code() -> str:
    """install.ps1 with whole-line comments removed.

    Structural checks must read code, not the comments explaining which flag
    used to be wrong -- those legitimately name the old broken value.
    """
    return "\n".join(line for line in _ps1_text().splitlines()
                      if not line.strip().startswith("#"))


def test_declining_the_model_prompt_on_windows_skips_only_the_chat_model():
    """Answering "n" set -NoModel, and -NoModel also skips the embedder memory and recall need;
    install.sh's answer skips the chat model alone."""
    code = _ps1_code()
    prompt = code[code.index("Choose model(s) to download now?"):]
    answer = prompt[:prompt.index("\n    }")]
    assert "$NoModel" not in answer, "the model prompt's answer still turns on -NoModel"
    assert "$ChooseModel = -not ($m -match '^[Nn]')" in answer
    embedder = code[code.index("eli.core.model_download --aux") - 300:code.index("eli.core.model_download --aux")]
    assert "if (-not $NoModel)" in embedder and "ChooseModel" not in embedder


# ── the CUDA wheel index is stale; installers must not silently take it ────
def _sh_text() -> str:
    return (Path(__file__).resolve().parents[1] / "install.sh").read_text(encoding="utf-8")


def test_no_installer_advises_a_python_version_for_ready_made_engine_builds():
    """\"PYTHON=python3.12 installs faster\" and \"use Python 3.11\": no Python has a ready-made
    llama-cpp-python new enough for current GGUFs, and which Python installs fastest is measured."""
    sh, ps = _sh_text(), _ps1_code()
    assert "PYTHON=python3." not in sh
    assert "sys.version_info[:2] <= (3, 12)" not in sh
    assert "use Python 3." not in ps


def test_ddgs_replaces_the_deprecated_package_name():
    """duckduckgo-search was renamed; the old name installs a shim that warns on
    every search and will stop being published. pyproject's web extra is what the
    release bundles, and it still had the old name."""
    root = Path(__file__).resolve().parents[1]
    for name in ("requirements.txt", "requirements-full.txt",
                 "requirements-macos.txt", "requirements-windows.txt", "pyproject.toml"):
        p = root / name
        if not p.exists():
            continue
        text = p.read_text(encoding="utf-8")
        assert "duckduckgo-search>=" not in text, f"{name} still pins the renamed package"
        if "ddgs" in text:
            assert "ddgs>=" in text


def test_yt_dlp_is_declared():
    """Undeclared, so a fresh install had no direct YouTube playback on any OS."""
    root = Path(__file__).resolve().parents[1]
    text = (root / "requirements.txt").read_text(encoding="utf-8")
    assert "yt-dlp" in text, "yt-dlp is still undeclared; playback would be browser-only"


# Invented flag sets: one CPU with AVX2, one with AVX but no AVX2 / FMA / F16C / BMI2, one with neither.
_CPU_AVX2 = ("fpu tsc msr pae cx8 apic sep cmov clflush mmx fxsr sse sse2 syscall nx lm pni pclmulqdq ssse3 fma "
             "cx16 sse4_1 sse4_2 movbe popcnt aes xsave avx f16c lahf_lm abm bmi1 avx2 bmi2")
_CPU_AVX = ("fpu tsc msr pae cx8 apic sep cmov clflush mmx fxsr sse sse2 syscall nx lm pni pclmulqdq ssse3 "
            "cx16 sse4_1 sse4_2 popcnt aes xsave avx lahf_lm")
_CPU_SSSE3 = "fpu tsc msr pae cx8 apic sep cmov clflush mmx fxsr sse sse2 syscall nx lm pni ssse3 cx16 lahf_lm"


def _cpuinfo(*cores: str) -> str:
    return "".join(f"processor\t: {n}\nmodel name\t: Example CPU\nflags\t\t: {flags}\n\n" for n, flags in enumerate(cores))


def test_install_sh_emits_gui_progress_markers():
    text = (Path(__file__).resolve().parents[1] / "install.sh").read_text(encoding="utf-8")
    assert "eli_progress()" in text
    assert "[ELI-PROGRESS]" in text
    assert 'eli_progress finish 100' in text


def test_install_backend_parses_progress_lines():
    from eli.setup.install_backend import parse_install_line
    p = parse_install_line("[ELI-PROGRESS] phase=venv pct=12 msg=Virtual environment ready")
    assert p is not None
    assert p.phase == "venv"
    assert p.percent == 12
    assert "Virtual" in p.message
    hint = parse_install_line("[..] Installing PyTorch (CUDA 12.1)...")
    assert hint is not None
    assert hint.phase == "torch"


def test_install_messages_have_all_phases():
    from eli.setup.install_messages import INSTALL_MESSAGES, messages_for_phase
    for phase in ("welcome", "system", "venv", "torch", "llama", "eli", "finish", "android"):
        assert phase in INSTALL_MESSAGES
        assert messages_for_phase(phase)


def test_install_backend_routes_android_profile(monkeypatch, tmp_path):
    from eli.setup import install_backend as ib
    script = tmp_path / "scripts" / "install_android.sh"
    script.parent.mkdir(parents=True)
    script.write_text("#!/bin/bash\n", encoding="utf-8")
    monkeypatch.setattr(ib, "project_root", lambda: tmp_path)
    monkeypatch.setattr(
        "eli.setup.platform_profile.is_android_headless",
        lambda: True,
    )
    assert ib.install_script_path() == script
    assert ib.build_install_command()[0] == "bash"


def test_appimage_syncs_when_bundled_version_changes():
    text = (Path(__file__).resolve().parents[1]
            / "packaging" / "linux" / "build-appimage.sh").read_text(encoding="utf-8")
    apprun = text[text.index("cat > \"$APPDIR/AppRun\" <<'APPRUN_EOF'"):]
    assert "_bundle_version" in apprun
    assert "_installed_version" in apprun
    assert 'printf \'%s\\n\' "$_BUNDLE_VER" >"$MARKER"' in apprun
    assert "touch \"$MARKER\"" not in apprun, "marker must store version, not just exist"


def test_both_installers_leave_the_hardware_pytorch_and_the_engine_to_the_one_helper():
    """Each had its own card detection, build settings and PyTorch indexes, and each went wrong in its own way: an AMD
    card was not seen on Windows, a broken NVIDIA driver was a card on Linux, and ARM was handed x86 settings."""
    sh, ps = "\n".join(line for line in _sh_text().splitlines() if not line.lstrip().startswith("#")), _ps1_code()
    for text, call in ((sh, 'eli_env.py" %s "$SCRIPT_DIR"'), (ps, "$EnvHelper %s $ScriptDir")):
        assert call % "torch" in text and call % "llama" in text and "hardware" in text
        assert not re.search(r"nvidia-smi|GGML_|CMAKE_ARGS|pytorch\.org|abetlen|llama_backend_init|-march=", text)
    assert "--cpu-only" in sh and '"--cpu-only"' in ps


@pytest.mark.parametrize("asked,given", [("1", True), ("0", False), ("", False)])
def test_the_setup_window_passes_on_a_choice_of_the_processor_alone(tmp_path, monkeypatch, asked, given):
    from eli.setup.platform_profile import InstallProfile, install_script_for_profile
    for name in ("install.sh", "install.ps1"):
        (tmp_path / name).write_text("")
    monkeypatch.setenv("ELI_INSTALL_CPU_ONLY", asked)
    _script, argv = install_script_for_profile(tmp_path, InstallProfile.DESKTOP)
    assert any(o in argv for o in ("--cpu-only", "-CpuOnly")) is given
    assert any(o in argv for o in ("--auto-model", "-AutoModel"))


def test_without_the_engine_eli_is_installed_with_every_extra_but_llm():
    """[full] includes the llm extra, which asks for exactly ELI's llama-cpp-python: with that build
    missing pip finds no such version and installs nothing of the set. Both installers then ask
    eli_env.py for the rest of [full]."""
    ps, sh = _ps1_code(), _sh_text()
    assert "$Rest = & $Python $EnvHelper extras $ScriptDir --without llm" in ps
    assert ps.index("$Rest = & $Python $EnvHelper extras") < ps.index("@EliTarget @Locked")
    assert 'eli_env.py" extras "$SCRIPT_DIR" --without llm' in sh
    assert sh.index('if [ "$LLAMA_OK" -eq 0 ]; then') \
        < sh.index('eli_env.py" extras "$SCRIPT_DIR" --without llm') < sh.index('_pip install -e "$_ELI_TARGET"')


def _install_routes():
    """Every script that installs ELI from source, or tells someone how: the installers, the
    portable package's and the .deb's (which run install.sh), Android's, the safe install."""
    found = [_ROOT / n for n in ("install.sh", "install.ps1", "install.bat", "build_packages.sh")]
    for folder, patterns in (("scripts", ("*.sh", "*.ps1", "*.bat")), ("packaging", ("**/*.sh", "**/*.ps1"))):
        for pattern in patterns:
            found += sorted((_ROOT / folder).glob(pattern))
    return [p for p in found if p.is_file()]


def test_no_install_route_asks_pip_for_another_llama_cpp_python():
    """The source installers installed "llama-cpp-python>=0.3.30" from PyPI (and from upstream's
    prebuilt wheel indexes): upstream's newest release, whose bindings the pin corrects, for which no
    GPU pack exists. Only packaging/llama_source.py's build is installed now, by eli_env.py llama."""
    wrong = []
    for path in _install_routes():
        for number, line in enumerate(path.read_text(encoding="utf-8-sig", errors="replace").splitlines(), 1):
            code = line.split(" #", 1)[0] if not line.lstrip().startswith("#") else ""
            if re.search(r"\bpip\b", code) and re.search(r"llama[-_]cpp[-_]python(?!-)", code, re.I) \
                    and "llama_source.py" not in code:
                wrong.append(f"{path.relative_to(_ROOT).as_posix()}:{number}: {line.strip()}")
            if "abetlen.github.io" in code or "llama-cpp-python>=" in line or "LLAMA_MIN" in code:
                wrong.append(f"{path.relative_to(_ROOT).as_posix()}:{number}: {line.strip()}")
    assert not wrong, "a route to a llama-cpp-python that is not ELI's own build:\n  " + "\n  ".join(wrong)
    for name in ("install.sh", "install.ps1", "scripts/install_android.sh", "scripts/safe_install_linux.sh"):
        text = (_ROOT / name).read_text(encoding="utf-8-sig")
        assert re.search(r"eli_env\.py\"? llama |\$EnvHelper llama ", text), f"{name} never installs the engine"


def test_the_requirements_leave_the_engine_to_its_own_step():
    """requirements.txt pinned 0.3.20 and the others asked for >=0.3.30; install.sh installs
    requirements.txt and requirements-macos.txt with --ignore-installed, which replaced the engine
    with PyPI's. (pyproject's llm extra: tests/test_llama_runtime_pin.py.)"""
    import importlib.util
    spec = importlib.util.spec_from_file_location("eli_env_for_install", _ROOT / "scripts" / "eli_env.py")
    env = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(env)
    for path in sorted(_ROOT.glob("requirements*.txt")):
        named = [r for r in env.requirement_lines(str(path)) if re.match(r"llama[-_]cpp[-_]python\b", r, re.I)]
        assert not named, f"{path.name} asks pip for {named}"
        assert "llama-cpp-python>=" not in path.read_text(encoding="utf-8")


@pytest.mark.skipif(not shutil.which("git") or not (_ROOT / ".git").exists(), reason="reads the git tree the packages are made from")
def test_the_source_packages_carry_what_the_engine_is_built_from():
    """The linux-portable tarball (and the .deb and source AppImage made from it) and the Windows
    portable zips are `git archive`s of the tree, less what their pathspecs leave out."""
    needed = {"packaging/llama_source.py", "packaging/llama_cpp_constraints.txt", "scripts/eli_env.py",
              "packaging/pyinstaller/eli_gpu_pack.py", "eli/core/card_check.py", "eli/core/hardware_profile.py",
              "eli/core/llama_cpu_compat.py"}
    for script in ("scripts/package_desktop_app.sh", "build_packages.sh"):
        lines = [line for line in (_ROOT / script).read_text(encoding="utf-8").splitlines() if "git archive" in line]
        assert lines, f"{script} no longer makes its package with git archive: check what it carries"
        for line in lines:
            specs = re.findall(r"'(:![^']*)'", line)
            listed = subprocess.run(["git", "-C", str(_ROOT), "ls-files", "--", *(specs or ["."])],
                                    capture_output=True, text=True, check=True).stdout.split()
            assert needed <= set(listed), f"{script}: {sorted(needed - set(listed))}"
    attrs = subprocess.run(["git", "-C", str(_ROOT), "check-attr", "export-ignore", "--", *sorted(needed)],
                           capture_output=True, text=True, check=True).stdout
    assert ": export-ignore: set" not in attrs, attrs
