"""Local connectivity module — structure and graceful degradation (no cloud)."""
from __future__ import annotations

import pytest

from eli.runtime import local_connectivity as lc


def test_connectivity_status_shape():
    st = lc.connectivity_status()
    assert st["ok"] is True
    assert st["local_only"] is True
    assert "wifi" in st
    assert "audio" in st
    assert "bluetooth" in st


def test_wifi_scan_returns_dict():
    r = lc.wifi_scan()
    assert "ok" in r
    assert "networks" in r
    assert isinstance(r["networks"], list)


def test_list_audio_outputs_returns_dict():
    r = lc.list_audio_outputs()
    assert "ok" in r
    assert "sinks" in r
    assert isinstance(r["sinks"], list)


def test_wifi_connect_rejects_empty_ssid():
    r = lc.wifi_connect("")
    assert r["ok"] is False
    assert "ssid" in r["error"].lower()


def test_set_default_audio_rejects_empty():
    r = lc.set_default_audio("")
    assert r["ok"] is False


def test_aux_status_embedder_path():
    from eli.core.model_download import aux_asset_path, aux_status
    p = aux_asset_path("embedder")
    assert p.name == "nomic-embed-text-v1.5.Q4_K_M.gguf"
    assert "embeddings" in str(p)
    st = aux_status("embedder")
    assert st["key"] == "embedder"
    assert "size_gib_estimate" in st


def test_audio_alias_resolve_by_name(monkeypatch):
    monkeypatch.setattr(
        lc,
        "list_audio_outputs",
        lambda: {
            "ok": True,
            "sinks": [
                {"id": "sink-a", "name": "Built-in Audio", "alias": "Kitchen speaker",
                 "display_name": "Kitchen speaker", "device_number": 1,
                 "voice_names": ["kitchen speaker", "device 1"]},
                {"id": "sink-b", "name": "HDMI", "alias": "", "display_name": "HDMI",
                 "device_number": 2, "voice_names": ["hdmi", "device 2"]},
            ],
        },
    )
    hit = lc.resolve_audio_sink("kitchen speaker")
    assert hit and hit["id"] == "sink-a"
    hit2 = lc.resolve_audio_sink("device 2")
    assert hit2 and hit2["id"] == "sink-b"


def test_route_audio_by_name(monkeypatch):
    monkeypatch.setattr(
        lc,
        "resolve_audio_sink",
        lambda q: {"id": "sink-a", "alias": "Sitting room", "display_name": "Sitting room"},
    )
    monkeypatch.setattr(lc, "set_default_audio", lambda s: {"ok": True, "sink": s})
    r = lc.route_audio_by_name("sitting room")
    assert r["ok"] is True and r["display_name"] == "Sitting room"


def test_is_handsfree_sink_detects_hsp():
    assert lc.is_handsfree_sink("bluez_output.XX.headset-head-unit", "HOCO W46")
    assert not lc.is_handsfree_sink("bluez_output.XX_1", "HOCO W46")
    assert lc.is_handsfree_sink("bluez_sink.aa_bb", "Handsfree")


def test_find_bt_a2dp_sink_prefers_music_profile(monkeypatch):
    def fake_sh(args, timeout=25.0):
        if args[:3] == ["pactl", "list", "short"]:
            if "sinks" in args:
                return 0, (
                    "1\tbluez_output.AA_BB_CC_DD_EE_FF.headset-head-unit\tmod\ts16le\n"
                    "2\tbluez_output.AA_BB_CC_DD_EE_FF.1\tmod\ts16le\n"
                )
            return 0, "0\tbluez_card.AA_BB_CC_DD_EE_FF\tmodule-bluez5-device.c\n"
        if args[:3] == ["pactl", "list", "sinks"]:
            return 0, (
                "Name: bluez_output.AA_BB_CC_DD_EE_FF.headset-head-unit\n"
                "Description: HOCO Handsfree\n"
                "Name: bluez_output.AA_BB_CC_DD_EE_FF.1\n"
                "Description: HOCO W46\n"
            )
        return 0, ""
    monkeypatch.setattr(lc, "_sh", fake_sh)
    sid = lc.find_bt_a2dp_sink("AA:BB:CC:DD:EE:FF", "HOCO")
    assert sid == "bluez_output.AA_BB_CC_DD_EE_FF.1"


# ── Windows and macOS: "use X for audio" ──────────────────────────────────────
@pytest.fixture
def windows_outputs(monkeypatch):
    import types
    from eli.utils import platform_compat as pc
    monkeypatch.setattr(lc, "sys", types.SimpleNamespace(platform="win32"))
    monkeypatch.setattr(lc.shutil, "which", lambda name: None)
    monkeypatch.setattr(pc, "windows_output_devices", lambda: [
        {"endpoint": "{0.0.0.00000000}.{a}", "name": "Speakers (USB DAC)", "is_default": False},
        {"endpoint": "{0.0.0.00000000}.{b}", "name": "Headphones (Studio)", "is_default": True}], raising=False)


def test_windows_marks_its_default_output_and_never_claims_a_switch_it_cannot_make(windows_outputs, monkeypatch):
    """"Use the speakers for audio" returned ok with nothing done, and ELI said the speakers were set
    as the output; the list marked its first endpoint the default, which could be a microphone."""
    listed = lc.list_audio_outputs()
    assert listed["default"] == "Headphones (Studio)"
    assert [s["is_default"] for s in listed["sinks"]] == [False, True]
    r = lc.set_default_audio("speakers")
    assert r["ok"] is False and r["cannot_switch"]
    assert "Speakers (USB DAC)" in r["error"] and "Settings" in r["error"]
    assert lc.set_default_audio("headphones")["ok"] is True       # already the default: nothing to switch

    import eli.runtime.device_server as ds
    from eli.execution.executor_enhanced import execute
    monkeypatch.setattr(ds, "bluetooth_control_by_name", lambda *a, **k: pytest.fail("not a Bluetooth matter"))
    said = execute("SMART_HOME", {"device": "speakers", "command": "use_for_audio", "bt": True})
    assert said["ok"] is False and "can't switch" in said["content"] and "set as the output" not in said["content"]


def test_macos_without_switchaudiosource_says_where_to_switch(monkeypatch):
    import types
    monkeypatch.setattr(lc, "sys", types.SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(lc.shutil, "which", lambda name: None)
    r = lc.set_default_audio("desk speakers")
    assert r["ok"] is False and r["cannot_switch"] and "System Settings" in r["error"]




# ── Windows: joining a network with a password ───────────────────────────────
_WLAN = {"w": "http://www.microsoft.com/networking/WLAN/profile/v1"}


@pytest.fixture
def windows_netsh(monkeypatch):
    """Windows with netsh, answered by `said` (the add, then the connect); every profile file netsh is
    handed is read as it is handed over. Nothing reaches this computer's Wi-Fi."""
    import os
    import types
    monkeypatch.setattr(lc, "sys", types.SimpleNamespace(platform="win32"))
    monkeypatch.setattr(lc.shutil, "which", lambda name: "netsh.exe" if name == "netsh" else None)
    ran, profiles = [], []
    said = {"add": (0, "Profile is added on interface Wi-Fi."),
            "connect": (0, "Connection request was completed successfully.")}

    def fake_sh(args, timeout=25.0, env=None):
        ran.append(list(args))
        if args[:4] == ["netsh", "wlan", "add", "profile"]:
            path = next(a.split("=", 1)[1] for a in args if a.startswith("filename="))
            with open(path, encoding="utf-8") as f:
                profiles.append((path, f.read()))
            return said["add"]
        return said["connect"]

    monkeypatch.setattr(lc, "_sh", fake_sh)
    return types.SimpleNamespace(ran=ran, profiles=profiles, said=said, gone=lambda p: not os.path.exists(p))


def test_windows_joins_a_network_with_a_password_from_a_profile_file(windows_netsh):
    """netsh adds a profile only from a file: `add profile name=... key=clear keyMaterial=...` was
    refused, so on Windows no network with a password could be joined."""
    import xml.etree.ElementTree as ET
    ssid = "Café & Co <5G>"
    r = lc.wifi_connect(ssid, "correct horse battery")
    assert r["ok"] is True
    (path, xml), = windows_netsh.profiles
    assert windows_netsh.ran[0] == ["netsh", "wlan", "add", "profile", f"filename={path}", "user=current"]
    assert windows_netsh.gone(path), "the file holding the password was left behind"
    root = ET.fromstring(xml.encode("utf-8"))
    assert root.find("w:SSIDConfig/w:SSID/w:name", _WLAN).text == ssid
    assert bytes.fromhex(root.find("w:SSIDConfig/w:SSID/w:hex", _WLAN).text).decode("utf-8") == ssid
    assert root.find(".//w:authentication", _WLAN).text == "WPA2PSK"
    assert root.find(".//w:encryption", _WLAN).text == "AES"
    assert root.find(".//w:keyType", _WLAN).text == "passPhrase"
    assert root.find(".//w:keyMaterial", _WLAN).text == "correct horse battery"
    assert windows_netsh.ran[1] == ["netsh", "wlan", "connect", f"name={ssid}", f"ssid={ssid}"]
    assert not any("correct horse" in a for args in windows_netsh.ran for a in args)


def test_windows_says_when_the_profile_or_the_connection_failed(windows_netsh):
    windows_netsh.said["add"] = (1, "The network profile is not valid.")
    r = lc.wifi_connect("Harbour Guest", "short")
    assert r["ok"] is False and "not valid" in r["error"]
    assert len(windows_netsh.ran) == 1, "it connected without the profile it asked for"
    windows_netsh.said["add"] = (0, "")
    windows_netsh.said["connect"] = (1, "There is no wireless interface on the system.")
    r = lc.wifi_connect("Harbour Guest", "a long enough phrase")
    assert r["ok"] is False and "no wireless interface" in r["error"]
