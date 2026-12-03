"""System volume: Linux's fallback chain, and Windows' default output device through pycaw
(faked as the pinned release shapes it, so it runs on every OS)."""
from __future__ import annotations

import pytest


def test_linux_set_volume_tries_wpctl_first(monkeypatch):
    from eli.utils import platform_compat as pc
    calls = []

    def fake_run(argv, **kwargs):
        calls.append(argv)
        class R:
            returncode = 0
        return R()

    monkeypatch.setattr(pc, "LINUX", True)
    monkeypatch.setattr(pc, "ANDROID", False)
    monkeypatch.setattr(pc.shutil, "which", lambda name: name == "wpctl")
    monkeypatch.setattr(pc.subprocess, "run", fake_run)
    assert pc.set_volume(50) is True
    assert calls[0][0] == "wpctl"


def test_linux_set_volume_falls_back_to_amixer(monkeypatch):
    from eli.utils import platform_compat as pc
    calls = []

    def fake_run(argv, **kwargs):
        calls.append(argv)
        class R:
            returncode = 0
        return R()

    monkeypatch.setattr(pc, "LINUX", True)
    monkeypatch.setattr(pc, "ANDROID", False)
    monkeypatch.setattr(pc.shutil, "which", lambda name: name == "amixer")
    monkeypatch.setattr(pc.subprocess, "run", fake_run)
    assert pc.set_volume(40) is True
    assert calls[0][0] == "amixer"


def test_a_level_above_full_is_read_as_it_is(monkeypatch):
    """wpctl gives a factor (1.0 is 100%); "Volume: 1.05" was taken for a percentage and read as 1%."""
    from eli.utils import platform_compat as pc
    monkeypatch.setattr(pc.shutil, "which", lambda c: "/usr/bin/wpctl" if c == "wpctl" else None)
    for said, level in (("Volume: 0.65", 65), ("Volume: 1.05", 105), ("Volume: 0.40 [MUTED]", 40)):
        monkeypatch.setattr(pc.subprocess, "check_output", lambda *a, _said=said, **k: _said)
        assert pc._linux_get_volume() == level


# ── Windows: the default output device through pycaw ────────────────────────
class _Endpoint:
    """IAudioEndpointVolume as Windows answers it: a 0.0-1.0 level and a mute flag."""

    def __init__(self, level):
        self.level, self.muted = level, 0

    def GetMasterVolumeLevelScalar(self):
        return self.level

    def SetMasterVolumeLevelScalar(self, level, context):
        self.level = level

    def SetMute(self, muted, context):
        self.muted = muted


def _as_windows(monkeypatch, get_speakers, *, installed=True):
    """pycaw and comtypes stood in for, no Windows behind them; `get_speakers` is GetSpeakers."""
    import sys
    import types
    from eli.utils import platform_compat as pc
    for flag, on in (("WINDOWS", True), ("LINUX", False), ("MACOS", False), ("ANDROID", False)):
        monkeypatch.setattr(pc, flag, on)
    monkeypatch.setattr(pc, "windows_press_keys", lambda *a, **k: False)
    comtypes = types.ModuleType("comtypes")
    comtypes.CLSCTX_ALL = object()
    comtypes.CoInitialize = lambda: None
    pycaw = types.ModuleType("pycaw.pycaw")
    pycaw.IAudioEndpointVolume = type("IAudioEndpointVolume", (), {"_iid_": object()})
    pycaw.AudioUtilities = types.SimpleNamespace(GetSpeakers=get_speakers)
    monkeypatch.setitem(sys.modules, "comtypes", comtypes)
    monkeypatch.setitem(sys.modules, "pycaw", types.ModuleType("pycaw"))
    monkeypatch.setitem(sys.modules, "pycaw.pycaw", pycaw if installed else None)
    return pc, pycaw


def test_windows_volume_reaches_the_device_pinned_pycaw_hands_back(monkeypatch):
    """The pinned pycaw's GetSpeakers() is an AudioDevice with an EndpointVolume and no Activate: ELI
    called Activate, the AttributeError was swallowed, and the volume was never read, set or muted
    (the wake word's duck lowered nothing)."""
    endpoint = _Endpoint(0.42)

    class AudioDevice:
        @property
        def EndpointVolume(self):
            return endpoint

    pc, _ = _as_windows(monkeypatch, AudioDevice)
    assert pc.get_volume() == 42
    assert pc.set_volume(30) is True and endpoint.level == 0.30
    assert pc.set_muted(True) is True and endpoint.muted == 1
    assert pc.volume_problem() == {"reason": "", "install": None}


def test_windows_volume_still_reaches_the_device_older_pycaw_hands_back(monkeypatch):
    endpoint = _Endpoint(0.5)
    activated = []

    class IMMDevice:
        def Activate(self, iid, context, params):
            activated.append(iid)
            return type("Unknown", (), {"QueryInterface": lambda self, iface: endpoint})()

    pc, pycaw = _as_windows(monkeypatch, IMMDevice)
    assert pc.get_volume() == 50
    assert activated == [pycaw.IAudioEndpointVolume._iid_]


def test_a_windows_volume_failure_says_what_failed(monkeypatch):
    """Every failure said "Install pycaw/comtypes", to people who had them installed."""
    from eli.integrations.mpris import playerctl_backend as pb
    monkeypatch.setattr(pb, "_has", lambda tool: False)

    def no_device():
        raise OSError("Element not found")

    _as_windows(monkeypatch, no_device)
    for res in (pb.get_volume(), pb.set_volume(20), pb.mute(True)):
        assert res["ok"] is False
        assert "could not be opened" in res["error"] and "Element not found" in res["error"]
        assert "install" not in res["error"].lower() and not res.get("install_hint")

    _as_windows(monkeypatch, no_device, installed=False)
    res = pb.set_volume(20)
    assert "not installed" in res["error"] and res["install_hint"] == "pip install pycaw comtypes"
