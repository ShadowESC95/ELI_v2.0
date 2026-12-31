"""Helpers for detecting an existing ELI web server and firewall guidance."""
from __future__ import annotations

import json
import logging
import os
import socket
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, Optional

log = logging.getLogger("eli.runtime.server_util")


def port_in_use(port: int, host: str = "127.0.0.1", timeout: float = 0.35) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _http_json(url: str, headers: Optional[Dict[str, str]] = None, timeout: float = 1.2) -> Optional[Dict[str, Any]]:
    req = urllib.request.Request(url, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw) if raw.strip() else {}
    except (urllib.error.URLError, urllib.error.HTTPError, json.JSONDecodeError, TimeoutError, OSError):
        return None


def effective_api_port() -> int:
    """The port the ELI web/API server should listen on.

    Precedence: an explicit ELI_API_PORT env (set by --port / launcher) wins; otherwise
    the user's persisted `api_port` setting; otherwise the 8081 default. This is the single
    source every launch path consults, so changing the setting moves the server everywhere
    (useful when 8081 is already taken by another service on the LAN)."""
    env = os.environ.get("ELI_API_PORT")
    if env:
        try:
            return int(env)
        except (TypeError, ValueError):
            pass
    try:
        from eli.core import config
        v = config.get("api_port")
        if v:
            return int(v)
    except Exception:
        pass
    return 8081


def server_executable(exe: Path | str) -> Optional[Path]:
    """The packaged app's console server beside its executable `exe` (ELI.spec's second executable,
    named for the first with "-Server"), when the bundle has one."""
    exe = Path(exe)
    sibling = exe.with_name(f"{exe.stem.removesuffix('-Server')}-Server{exe.suffix}")
    return sibling if sibling.is_file() else None


def server_programs() -> list:
    """The programs that may be the one listening for ELI's server, as a firewall names a program:
    the packaged app's executables (the window serves in its own process, or starts its server
    executable beside it), and the packaged macOS app's bundle, which macOS's firewall lists; from
    source, the Python that runs ELI (its real file: a virtual environment's python is a link).
    The macOS hint named "python3" for every install, the packaged app included."""
    import sys
    exe = Path(sys.executable)
    if not getattr(sys, "frozen", False):
        return [os.path.realpath(exe)]
    programs = [str(exe)]
    sibling = server_executable(exe)
    if sibling is not None and sibling != exe:
        programs.append(str(sibling))
    if sys.platform == "darwin":
        bundle = next((p for p in exe.parents if p.suffix == ".app"), None)
        if bundle is not None:
            programs.insert(0, str(bundle))
    return programs


# What this server is, in its /api answer.
PRODUCT = "eli_v2"


def free_port_after(port: int) -> int:
    """The first free port after `port`, for when another program holds ELI's; 0 when none is."""
    for candidate in range(int(port) + 1, 65536):
        if not port_in_use(candidate):
            return candidate
    return 0


def probe_eli_server(port: Optional[int] = None) -> Dict[str, Any]:
    """Best-effort probe of whatever is listening on the ELI API port."""
    port = int(port or effective_api_port())
    out: Dict[str, Any] = {
        "port": port,
        "in_use": False,
        "eli_running": False,
        "health_ok": False,
        "local_url": None,
        "lan_url": None,
        "voice_url": None,
        "token": None,
        "detail": "",
    }
    if not port_in_use(port):
        return out
    out["in_use"] = True

    health = _http_json(f"http://127.0.0.1:{port}/health")
    api = _http_json(f"http://127.0.0.1:{port}/api")
    # Only an ELI v2 server is this ELI. ELI v3 answers on the same port with the same health
    # check; taking one for the other left each talking to the wrong ELI.
    out["product"] = str((api or {}).get("product") or "")
    if out["product"] == PRODUCT:
        out["eli_running"] = True
        out["health_ok"] = health is not None

    token = os.environ.get("ELI_API_TOKEN", "").strip()
    if not token:
        try:
            from api.api_token import get_stable_token
            token = get_stable_token()
        except Exception:
            token = ""

    headers = {"Authorization": f"Bearer {token}"} if token else None
    connect = _http_json(f"http://127.0.0.1:{port}/v1/connect", headers=headers) if token else None
    if connect and connect.get("ok"):
        out["local_url"] = f"http://127.0.0.1:{port}/#token={token}" if token else f"http://127.0.0.1:{port}/"
        out["lan_url"] = connect.get("url") or out["local_url"]
        out["voice_url"] = connect.get("voice_url")
        out["token"] = token
    else:
        out["local_url"] = f"http://127.0.0.1:{port}/"
        if token:
            out["lan_url"] = out["local_url"] + f"#token={token}"
            out["token"] = token

    if out["eli_running"]:
        out["detail"] = "ELI web server is already running on this computer."
    else:
        out["detail"] = f"Port {port} is already in use by another program."
    return out


def firewall_hint() -> Dict[str, Any]:
    try:
        from api.server import _firewall_hint
        return _firewall_hint()
    except Exception:
        log.debug("the firewall hint is unavailable", exc_info=True)
        return {"tool": "firewall", "commands": [], "subnet": "", "programs": server_programs(), "note": ""}


def resolve_lan_ip() -> str:
    """Best-effort private LAN IP a phone on the same Wi-Fi can reach.

    Prefers 192.168/10 over loopback, docker bridges, and APIPA. Uses the UDP
    getsockname trick so Windows (which has no ``hostname -I``) still works.
    """
    import platform
    import socket
    import subprocess

    cands: list[str] = []
    try:
        cands.append(socket.gethostbyname(socket.gethostname()))
    except Exception:
        log.debug("suppressed exception", exc_info=True)
    try:
        # Route-based: no packets sent; works on Windows/Linux/macOS.
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80))
            cands.append(s.getsockname()[0])
        finally:
            s.close()
    except Exception:
        log.debug("suppressed exception", exc_info=True)
    try:
        out = subprocess.run(["hostname", "-I"], capture_output=True, text=True, timeout=2)
        cands += (out.stdout or "").split()
    except Exception:
        log.debug("suppressed exception", exc_info=True)
    if platform.system().lower() == "darwin":
        try:
            for ifc in ("en0", "en1"):
                out = subprocess.run(
                    ["ipconfig", "getifaddr", ifc],
                    capture_output=True, text=True, timeout=2,
                )
                if out.stdout.strip():
                    cands.append(out.stdout.strip())
        except Exception:
            log.debug("suppressed exception", exc_info=True)
    if platform.system().lower() == "windows":
        try:
            out = subprocess.run(
                ["powershell", "-NoProfile", "-Command",
                 "(Get-NetIPAddress -AddressFamily IPv4 | "
                 "Where-Object { $_.IPAddress -notlike '127.*' -and $_.PrefixOrigin -ne 'WellKnown' } "
                 "| Select-Object -ExpandProperty IPAddress)"],
                capture_output=True, text=True, timeout=4,
            )
            cands += [ln.strip() for ln in (out.stdout or "").splitlines() if ln.strip()]
        except Exception:
            log.debug("suppressed exception", exc_info=True)

    # Hypervisor/container virtual-bridge subnets -- unreachable from a phone
    # but share the 192.168.x.x range with a real LAN IP, so they used to tie
    # with it and win purely on candidate-list order.
    _VIRTUAL_BRIDGE_PREFIXES = (
        "192.168.122.",  # libvirt/KVM default NAT bridge
        "192.168.56.",   # VirtualBox host-only default
        "192.168.99.",   # legacy docker-machine default
    )

    def _score(ip: str) -> int:
        if not ip or ip.startswith("127.") or ":" in ip or ip.startswith("169.254."):
            return -1
        if ip.startswith(_VIRTUAL_BRIDGE_PREFIXES):
            return 0
        if ip.startswith("192.168."):
            return 4
        if ip.startswith("10."):
            return 3
        if ip.startswith("172.17.") or ip.startswith("172.18."):
            return 1
        if ip.startswith("172."):
            return 2
        return 2

    best = max(cands, key=_score, default="")
    return best if best and _score(best) > 0 else "<this-computer-ip>"


def start_https_sidecar(host: str = "0.0.0.0", https_port: Optional[int] = None):
    """Run HTTPS alongside HTTP (phone mic).

    Returns ``(port, uvicorn.Server)`` on success, or ``(None, None)`` on failure.
    Callers must keep the Server handle so Stop can set ``should_exit``.
    """
    import threading

    try:
        import uvicorn
        from api.server import _ensure_lan_cert, app as _app
    except Exception:
        return None, None
    try:
        crt, key = _ensure_lan_cert()
        port = int(https_port or os.environ.get("ELI_API_HTTPS_PORT", "8443"))
        os.environ["ELI_API_HTTPS_PORT"] = str(port)
        srv = uvicorn.Server(uvicorn.Config(
            _app, host=host, port=port, log_level="warning",
            ssl_certfile=crt, ssl_keyfile=key, loop="asyncio"))
        threading.Thread(target=srv.run, daemon=True).start()
        return port, srv
    except Exception:
        os.environ.pop("ELI_API_HTTPS_PORT", None)
        return None, None


def qr_png_bytes(url: str) -> bytes:
    """Raw PNG bytes for a connect QR. Use with QPixmap.loadFromData() in the Qt GUI —
    QLabel rich-text does NOT render `data:` URI <img> tags, so the data-URI form below
    silently shows nothing there. This bytes form is the reliable path for the desktop app."""
    import io
    import segno
    buf = io.BytesIO()
    segno.make(url, error="m").save(buf, kind="png", scale=6, border=4,
                                    dark="#06141f", light="#eafcff")
    return buf.getvalue()


def qr_png_data_uri(url: str) -> str:
    """PNG data-URI for embedding a connect QR (web / HTML contexts only, NOT Qt QLabel)."""
    import base64
    return "data:image/png;base64," + base64.b64encode(qr_png_bytes(url)).decode("ascii")
