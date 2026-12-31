"""Portable packages must ship offline GUI bootstrap requirements."""
from __future__ import annotations

from pathlib import Path


def test_portable_bootstrap_requirements_exist():
    root = Path(__file__).resolve().parents[1]
    req = root / "requirements-portable-bootstrap.txt"
    assert req.is_file()
    text = req.read_text(encoding="utf-8").lower()
    assert "pyside6" in text


def test_eli_setup_insists_on_venv_before_gui():
    root = Path(__file__).resolve().parents[1]
    script = (root / "scripts" / "eli_setup.sh").read_text(encoding="utf-8")
    assert "_ensure_ready_for_gui" in script
    assert "_install_complete" in script
    assert "real_qt_available" in script
    assert "install.sh" in script
    assert 'pip install --user' not in script


def test_qt_compat_distinguishes_stubs_from_real_bindings():
    from eli.gui import qt_compat

    assert hasattr(qt_compat, "real_qt_available")
    assert callable(qt_compat.real_qt_available)


def test_windows_install_bootstraps_gui_in_venv():
    root = Path(__file__).resolve().parents[1]
    ps1 = (root / "install.ps1").read_text(encoding="utf-8")
    assert "requirements-portable-bootstrap.txt" in ps1
    assert "real_qt_available" in ps1
    assert 'pip install --user' not in ps1.lower()


def test_windows_setup_bat_uses_venv_python():
    root = Path(__file__).resolve().parents[1]
    bat = (root / "build_packages.sh").read_text(encoding="utf-8")
    assert '.venv\\Scripts\\python.exe" -m eli.setup' in bat
    assert "install.ps1" in bat


def test_the_portable_readme_names_the_commands_and_setup_that_exist():
    """README_INSTALL.txt said the command was ~/.local/bin/eli and the Windows installer
    ELI_v2-*-Setup.exe: setup installs eli-v2 and eli2, and the release's Setup is ELI-Setup-<v>.exe."""
    import re
    script = Path("scripts/package_desktop_app.sh").read_text(encoding="utf-8")
    readme = script.split('cat > "$STAGING/README_INSTALL.txt" <<README_EOF', 1)[1].split("README_EOF", 1)[0]
    iss = Path("packaging/windows/installer.iss").read_text(encoding="utf-8")
    setup_name = re.search(r"OutputBaseFilename=(\S+)\{#MyAppVersion\}", iss).group(1)
    assert f"{setup_name}*.exe" in readme
    fix = Path("scripts/fix_eli_shell_env.sh").read_text(encoding="utf-8")
    commands = re.findall(r'install_eli_command\.sh" --force --name (\S+)', fix)
    assert commands and all(f"~/.local/bin/{c}" in readme for c in commands), commands
    assert not re.search(r"~/\.local/bin/eli(?![-\w])", readme), "names a command setup does not install"
