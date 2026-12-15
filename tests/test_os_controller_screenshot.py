"""Screenshots through the Linux desktop's portal: asked and heard on one D-Bus connection, and the
picture the portal saved is told by what is new in Pictures, not by its date.

On GNOME every capture through the portal waited 90 s and failed: the request went out through one
`gdbus call` process and the answer was listened for by a separate `gdbus monitor`, which never
receives a signal addressed to another connection. The portal had taken the picture and left it in
~/Pictures. A stand-in session bus plays the portal here; nothing reaches this machine's desktop.
"""
from __future__ import annotations

import asyncio
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("dbus_fast")
from dbus_fast import MessageType, Variant  # noqa: E402

import eli.perception.os_controller as osc  # noqa: E402

pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="the Linux desktop's portal")


def _png(path: Path) -> None:
    from PIL import Image
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (4, 4), "black").save(path)


class _Portal:
    """A session bus with the desktop portal on it, as far as a Screenshot request goes."""

    unique_name = ":1.42"

    def __init__(self, *, picture: Path | None, answer: bool = True, dated_back: float = 0.0):
        self.picture, self.answer = picture, answer
        self.dated_back = dated_back          # seconds the folder's clock dates the picture before now
        self.handlers, self.rules, self.asked = [], [], []
        self.disconnected = False

    def add_message_handler(self, handler):
        self.handlers.append(handler)

    def disconnect(self):
        self.disconnected = True

    async def call(self, msg):
        if msg.member == "AddMatch":
            self.rules.append(msg.body[0])
            return SimpleNamespace(message_type=MessageType.METHOD_RETURN, body=[], error_name=None)
        assert (msg.interface, msg.member) == ("org.freedesktop.portal.Screenshot", "Screenshot")
        token = msg.body[1]["handle_token"].value
        self.asked.append(msg.body[1]["interactive"].value)
        handle = f"/org/freedesktop/portal/desktop/request/1_42/{token}"
        if self.picture is not None:
            _png(self.picture)
            if self.dated_back:
                os.utime(self.picture, (time.time() - self.dated_back,) * 2)
        if self.answer:
            signal = SimpleNamespace(message_type=MessageType.SIGNAL, interface="org.freedesktop.portal.Request",
                                     member="Response", path=handle,
                                     body=[0, {"uri": Variant("s", self.picture.as_uri())}])
            someone_else = SimpleNamespace(message_type=MessageType.SIGNAL, interface="org.freedesktop.portal.Request",
                                           member="Response", path=handle.replace("1_42", "1_7"),
                                           body=[1, {}])
            loop = asyncio.get_running_loop()
            loop.call_soon(lambda: [h(someone_else) for h in list(self.handlers)])
            loop.call_soon(lambda: [h(signal) for h in list(self.handlers)])
        return SimpleNamespace(message_type=MessageType.METHOD_RETURN, body=[handle], error_name=None)


@pytest.fixture
def desktop(tmp_path, monkeypatch):
    """GNOME on Wayland with no capture program installed; ELI's own captures in tmp_path."""
    pictures = tmp_path / "Pictures"
    pictures.mkdir()
    for name, value in (("LINUX", True), ("WINDOWS", False), ("MACOS", False), ("IS_WAYLAND", True),
                        ("IS_X11", False), ("SESSION_TYPE", "wayland"), ("DESKTOP", "ubuntu:gnome")):
        monkeypatch.setattr(osc, name, value)
    monkeypatch.setattr(osc, "_check_tool", lambda _tool: False)
    monkeypatch.setattr(osc.shutil, "which", lambda _tool: None)
    monkeypatch.setattr(osc.platform, "user_pictures_dir", lambda: pictures)
    monkeypatch.setattr(osc.platform, "user_dirs", lambda: {"pictures": str(pictures)})
    screens = tmp_path / "screens"

    def _own_path(prefix="Screenshot", *, keep=True):
        screens.mkdir(exist_ok=True)
        return str(screens / f"{prefix}_{time.monotonic_ns()}.png")
    monkeypatch.setattr(osc, "_screenshot_path", _own_path)
    return SimpleNamespace(pictures=pictures, screens=screens)


def _bus(monkeypatch, portal: _Portal) -> None:
    async def _connect():
        return portal
    monkeypatch.setattr(osc, "_session_bus", _connect)


def test_the_portals_answer_is_heard_on_the_connection_that_asked(desktop, monkeypatch):
    portal = _Portal(picture=desktop.pictures / "Screenshot.png")
    _bus(monkeypatch, portal)
    started = time.monotonic()
    out = osc.take_screenshot("full", keep=False)
    assert out["ok"] is True, out.get("error")
    assert time.monotonic() - started < 5, "the answer was not heard: the capture waited"
    assert Path(out["path"]).parent == desktop.screens and Path(out["path"]).is_file()
    assert not (desktop.pictures / "Screenshot.png").exists(), "ELI's own screen read was left in Pictures"
    assert any("/request/1_42/" in rule for rule in portal.rules), "no match on this connection's request path"
    assert portal.asked == [False] and portal.disconnected


def test_a_portal_that_never_answers_fails_within_its_wait(desktop, monkeypatch):
    _bus(monkeypatch, _Portal(picture=None, answer=False))
    monkeypatch.setattr(osc, "PORTAL_WAIT_S", 0.3)
    started = time.monotonic()
    assert osc.take_screenshot("full", keep=False)["ok"] is False
    assert time.monotonic() - started < 5


def test_a_picture_the_portal_saves_without_an_answer_is_collected(desktop, monkeypatch):
    _bus(monkeypatch, _Portal(picture=desktop.pictures / "Screenshot-1.png", answer=False))
    monkeypatch.setattr(osc, "PORTAL_WAIT_S", 0.3)
    out = osc.take_screenshot("full", keep=False)
    assert out["ok"] is True and Path(out["path"]).parent == desktop.screens, out
    assert list(desktop.pictures.iterdir()) == [], "a full-screen picture was left in Pictures"


def test_a_picture_its_folder_dates_before_the_request_is_still_the_portals(desktop, monkeypatch):
    """A folder dates a new file by its own clock: FAT to two seconds, a network share by the server's,
    Linux to its last clock tick, so the portal's picture can be dated before the request."""
    _bus(monkeypatch, _Portal(picture=desktop.pictures / "Screenshot-1.png", answer=False, dated_back=2.0))
    monkeypatch.setattr(osc, "PORTAL_WAIT_S", 0.3)
    out = osc.take_screenshot("full", keep=False)
    assert out["ok"] is True and Path(out["path"]).parent == desktop.screens, out
    assert list(desktop.pictures.iterdir()) == [], "a full-screen picture was left in Pictures"


def test_a_portal_named_picture_already_there_is_not_taken(desktop, monkeypatch):
    """One the portal saved for an earlier request (or for another program) is the user's, whatever
    date the folder gives it."""
    earlier = desktop.pictures / "Screenshot.png"
    _png(earlier)
    os.utime(earlier, (time.time() + 5, time.time() + 5))
    _bus(monkeypatch, _Portal(picture=None, answer=False))
    monkeypatch.setattr(osc, "PORTAL_WAIT_S", 0.3)
    assert osc.take_screenshot("full", keep=False)["ok"] is False
    assert earlier.exists()


def test_a_screenshot_the_user_took_themselves_is_not_taken(desktop, monkeypatch):
    mine = desktop.pictures / "Screenshot From 2026-01-01 10-00-00.png"
    _png(mine)
    os.utime(mine, (time.time() + 5, time.time() + 5))
    _bus(monkeypatch, _Portal(picture=None, answer=False))
    monkeypatch.setattr(osc, "PORTAL_WAIT_S", 0.3)
    assert osc.take_screenshot("full", keep=False)["ok"] is False
    assert mine.exists()


def test_without_a_dbus_library_the_picture_gdbus_asked_for_is_taken_from_pictures(desktop, monkeypatch):
    """`gdbus call` returns once the request is made; its answer goes to a process that has left, so the
    picture is the one that turns up in Pictures."""
    monkeypatch.setitem(sys.modules, "dbus_fast", None)
    monkeypatch.setattr(osc.shutil, "which", lambda tool: "/usr/bin/gdbus" if tool == "gdbus" else None)
    monkeypatch.setattr(osc, "PORTAL_WAIT_S", 5.0)
    asked = []

    def _gdbus(cmd, **_kw):
        asked.append(cmd)
        _png(desktop.pictures / "Screenshot.png")
        return SimpleNamespace(returncode=0, stdout="(objectpath '/x',)", stderr="")
    monkeypatch.setattr(osc.subprocess, "run", _gdbus)
    out = osc.take_screenshot("full", keep=False)
    assert out["ok"] is True and Path(out["path"]).parent == desktop.screens, out
    assert asked and asked[0][0] == "/usr/bin/gdbus" and "org.freedesktop.portal.Screenshot.Screenshot" in asked[0]
    assert list(desktop.pictures.iterdir()) == []
