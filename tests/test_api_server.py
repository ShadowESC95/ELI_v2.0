"""Web-server (api/server.py) test suite.

The FastAPI server + dashboard PWA had zero automated coverage; this exercises the
security-critical auth/RBAC layer deeply (pure-function branches + live gate via
TestClient), the static/PWA routes, the read endpoints, and the engine-backed
execute/chat paths with the engine mocked so no GGUF model is loaded.

Auth model under test (see api/server.py):
  * TestClient's socket peer is "testclient" → NON-loopback, so the token gate is
    genuinely exercised (a same-machine loopback caller would bypass it).
  * Single-operator mode (RBAC off) is forced in a fixture so auth is deterministic
    regardless of any user store on the box.
"""
from __future__ import annotations

import time
from pathlib import Path

import pytest

# The suite loads the real libraries, so the server imports in-process and runs in the suite's
# sandbox. Where fastapi is not installed the module skips.
try:
    from fastapi.testclient import TestClient
    import api.server as srv
    from api.server import app
    _WEB_OK = True
except Exception as _e:
    pytest.skip(f"web server not importable in-process ({type(_e).__name__}: {_e})",
                allow_module_level=True)


# --------------------------------------------------------------------------- #
# Fixtures
# --------------------------------------------------------------------------- #
@pytest.fixture(autouse=True)
def _single_operator(monkeypatch):
    """Force single-operator (RBAC off) so token/tokenless auth is deterministic."""
    import eli.runtime.api_users as api_users
    monkeypatch.setattr(api_users, "rbac_enabled", lambda: False, raising=False)


@pytest.fixture
def tokenless_client(monkeypatch):
    """Owner/tokenless mode: no ELI_API_TOKEN, tokenless bind opted in → every
    request authenticates as the operator/admin."""
    monkeypatch.setenv("ELI_API_ALLOW_TOKENLESS", "1")
    monkeypatch.delenv("ELI_API_TOKEN", raising=False)
    return TestClient(app, base_url="http://localhost")


@pytest.fixture
def secured():
    """LAN mode: a token is configured, tokenless is OFF → non-loopback callers
    (TestClient) must present the bearer token. Returns (client, token)."""
    token = "s3cr3t-test-token-abc123"

    def _factory(monkeypatch):
        monkeypatch.delenv("ELI_API_ALLOW_TOKENLESS", raising=False)
        monkeypatch.setenv("ELI_API_TOKEN", token)
        return TestClient(app, base_url="http://localhost"), token

    return _factory


# --------------------------------------------------------------------------- #
# Pure auth helpers — every branch
# --------------------------------------------------------------------------- #
def test_bearer_parsing():
    assert srv._bearer("Bearer abc123") == "abc123"
    assert srv._bearer("bearer  spaced ") == "spaced"
    assert srv._bearer("Basic abc") == ""
    assert srv._bearer("") == ""
    assert srv._bearer(None) == ""


def test_rank_hierarchy():
    assert srv._rank("admin") > srv._rank("member") > srv._rank("viewer")
    assert srv._rank("nonsense") == 0          # unknown role → least privilege
    assert srv._rank("") == 0
    assert srv._rank(None) == 0


class _FakeReq:
    def __init__(self, host):
        self.client = type("C", (), {"host": host})() if host is not None else None


def test_is_loopback_client():
    assert srv._is_loopback_client(_FakeReq("127.0.0.1")) is True
    assert srv._is_loopback_client(_FakeReq("::1")) is True
    assert srv._is_loopback_client(_FakeReq("localhost")) is True
    assert srv._is_loopback_client(_FakeReq("10.0.0.5")) is False
    assert srv._is_loopback_client(_FakeReq("192.168.1.20")) is False
    assert srv._is_loopback_client(_FakeReq(None)) is False


def test_tokenless_allowed_env(monkeypatch):
    for val in ("1", "true", "YES", "on"):
        monkeypatch.setenv("ELI_API_ALLOW_TOKENLESS", val)
        assert srv._tokenless_allowed() is True
    monkeypatch.setenv("ELI_API_ALLOW_TOKENLESS", "0")
    assert srv._tokenless_allowed() is False
    monkeypatch.delenv("ELI_API_ALLOW_TOKENLESS", raising=False)
    assert srv._tokenless_allowed() is False


def test_api_token_env_live(monkeypatch):
    monkeypatch.setenv("ELI_API_TOKEN", "  padded-token  ")
    assert srv._api_token() == "padded-token"
    monkeypatch.delenv("ELI_API_TOKEN", raising=False)
    assert srv._api_token() == ""


def test_resolve_principal_tokenless_owner(monkeypatch):
    monkeypatch.delenv("ELI_API_TOKEN", raising=False)
    monkeypatch.setenv("ELI_API_ALLOW_TOKENLESS", "1")
    p = srv._resolve_principal("", loopback=False)
    assert p is not None and p.role == "admin"


def test_resolve_principal_correct_token(monkeypatch):
    monkeypatch.delenv("ELI_API_ALLOW_TOKENLESS", raising=False)
    monkeypatch.setenv("ELI_API_TOKEN", "right")
    assert srv._resolve_principal("Bearer right", loopback=False).role == "admin"


def test_resolve_principal_wrong_token_fails_closed(monkeypatch):
    monkeypatch.delenv("ELI_API_ALLOW_TOKENLESS", raising=False)
    monkeypatch.setenv("ELI_API_TOKEN", "right")
    assert srv._resolve_principal("Bearer wrong", loopback=False) is None
    # ...but a same-machine (loopback) caller with no token is still the owner.
    assert srv._resolve_principal("", loopback=True).role == "admin"


def test_resolve_principal_no_config_no_tokenless_denies(monkeypatch):
    monkeypatch.delenv("ELI_API_TOKEN", raising=False)
    monkeypatch.delenv("ELI_API_ALLOW_TOKENLESS", raising=False)
    # No token configured, not tokenless, not loopback → fail closed.
    assert srv._resolve_principal("", loopback=False) is None


def test_loopback_admin_opt_out(monkeypatch):
    """ELI_LOOPBACK_ADMIN=0 — hardened shared-host / reverse-proxy deployments."""
    monkeypatch.delenv("ELI_API_TOKEN", raising=False)
    monkeypatch.delenv("ELI_API_ALLOW_TOKENLESS", raising=False)
    monkeypatch.setenv("ELI_LOOPBACK_ADMIN", "0")
    assert srv._resolve_principal("", loopback=True) is None
    monkeypatch.setenv("ELI_API_TOKEN", "secret")
    assert srv._resolve_principal("Bearer secret", loopback=True).role == "admin"


# --------------------------------------------------------------------------- #
# Static / PWA routes (no auth)
# --------------------------------------------------------------------------- #
def test_health_is_tokenless(monkeypatch):
    # Health must answer even in fully-secured LAN mode (used by the PWA self-heal).
    monkeypatch.delenv("ELI_API_ALLOW_TOKENLESS", raising=False)
    monkeypatch.setenv("ELI_API_TOKEN", "x")
    r = TestClient(app, base_url="http://localhost").get("/health")
    assert r.status_code == 200 and r.json()["status"] == "healthy"


def test_root_serves_html(tokenless_client):
    r = tokenless_client.get("/")
    assert r.status_code == 200 and "text/html" in r.headers["content-type"]


def test_manifest_and_service_worker(tokenless_client):
    m = tokenless_client.get("/manifest.webmanifest")
    assert m.status_code == 200 and "name" in m.json()
    sw = tokenless_client.get("/sw.js")
    assert sw.status_code == 200 and "javascript" in sw.headers["content-type"]


def test_api_descriptor(tokenless_client):
    r = tokenless_client.get("/api")
    assert r.status_code == 200 and isinstance(r.json(), dict)


# --------------------------------------------------------------------------- #
# Auth gating through the real dependency graph
# --------------------------------------------------------------------------- #
def test_protected_endpoint_401_without_token(secured, monkeypatch):
    client, _ = secured(monkeypatch)
    assert client.get("/v1/capabilities").status_code == 401


def test_protected_endpoint_200_with_token(secured, monkeypatch):
    client, token = secured(monkeypatch)
    r = client.get("/v1/capabilities", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200


def test_protected_endpoint_401_with_wrong_token(secured, monkeypatch):
    client, _ = secured(monkeypatch)
    r = client.get("/v1/capabilities", headers={"Authorization": "Bearer nope"})
    assert r.status_code == 401


# --------------------------------------------------------------------------- #
# Read endpoints (tokenless owner)
# --------------------------------------------------------------------------- #
def test_whoami(tokenless_client):
    r = tokenless_client.get("/v1/me")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True and body["role"] == "admin"


def test_capabilities_lists_actions(tokenless_client):
    r = tokenless_client.get("/v1/capabilities")
    assert r.status_code == 200


def test_models_endpoint(tokenless_client):
    r = tokenless_client.get("/v1/models/installed")
    assert r.status_code == 200


def test_net_status(tokenless_client):
    r = tokenless_client.get("/v1/net")
    assert r.status_code == 200
    assert "enabled" in r.json() or "online" in r.json() or isinstance(r.json(), dict)


def test_net_egress_tail(tokenless_client):
    r = tokenless_client.get("/v1/net/egress")
    assert r.status_code == 200


def test_system_vitals(tokenless_client):
    r = tokenless_client.get("/v1/system")
    assert r.status_code == 200 and isinstance(r.json(), dict)


# --------------------------------------------------------------------------- #
# Engine-backed paths — engine + executor mocked, no model loaded
# --------------------------------------------------------------------------- #
def test_execute_action_mocked(tokenless_client, monkeypatch):
    import eli.execution.executor_enhanced as ex
    monkeypatch.setattr(
        ex, "execute", lambda action, args=None: {"ok": True, "content": "did it"}
    )
    r = tokenless_client.post("/v1/execute", json={"action": "SCREENSHOT", "args": {}})
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True and body["result"]["content"] == "did it"


def test_execute_reports_failure(tokenless_client, monkeypatch):
    import eli.execution.executor_enhanced as ex
    monkeypatch.setattr(ex, "execute", lambda action, args=None: {"ok": False, "error": "nope"})
    r = tokenless_client.post("/v1/execute", json={"action": "OPEN_APP", "args": {"name": "x"}})
    assert r.status_code == 200 and r.json()["ok"] is False


def test_chat_mocked_engine(tokenless_client, monkeypatch):
    class _FakeEngine:
        def process(self, message, source="", stream=False, **kw):
            return {"response": f"echo: {message}", "content": f"echo: {message}"}

    monkeypatch.setattr(srv, "get_engine", lambda: _FakeEngine())
    r = tokenless_client.post("/v1/chat", json={"message": "hello there", "user_id": "u1"})
    assert r.status_code == 200
    assert "echo: hello there" in r.json()["response"]


def test_chat_requires_auth(secured, monkeypatch):
    client, _ = secured(monkeypatch)
    # /v1/chat is token-gated; no token → 401 before the engine is ever touched.
    assert client.post("/v1/chat", json={"message": "hi"}).status_code == 401


# --------------------------------------------------------------------------- #
# Read-endpoint contract: every GET surface degrades gracefully — it returns a
# structured JSON body (200), never an unhandled 500, even when its subsystem is
# unavailable. That "never crash the dashboard" guarantee matters for an audited
# service, so it's asserted per endpoint (which also executes each handler).
# --------------------------------------------------------------------------- #
_READ_ENDPOINTS = [
    "/v1/system", "/v1/net", "/v1/net/egress", "/v1/audit", "/v1/settings",
    "/v1/ui/prefs", "/v1/cognition/orchestration", "/v1/autonomy/goals", "/v1/tasks",
    "/v1/home/state", "/v1/home/automations", "/v1/home/scenes", "/v1/home/sun",
    "/v1/home/suggestions", "/v1/devices", "/v1/devices/rooms", "/v1/devices/drivers",
    "/v1/media", "/v1/research/corpora",
    "/v1/connect",
]
# Note: /v1/research/documents and /v1/research/activity require a `corpus_id` query
# param (a bare GET correctly returns 422), so they're not in the no-arg read set.


@pytest.mark.parametrize("path", _READ_ENDPOINTS)
def test_read_endpoint_returns_structured_json(tokenless_client, path):
    r = tokenless_client.get(path)
    assert r.status_code == 200, f"{path} -> {r.status_code}"
    body = r.json()
    assert isinstance(body, dict), f"{path} did not return a JSON object"


@pytest.mark.parametrize("path", _READ_ENDPOINTS)
def test_read_endpoint_is_token_gated(secured, monkeypatch, path):
    # Every dashboard read requires auth in secured (LAN) mode, /v1/ui/prefs included:
    # it loads the caller's own layout, so it needs to know who the caller is.
    client, _ = secured(monkeypatch)
    assert client.get(path).status_code == 401, f"{path} served unauthenticated"


# --------------------------------------------------------------------------- #
# Mutating endpoints must reject unauthenticated callers (fail-closed).
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("method,path,body", [
    ("post", "/v1/tasks", {"request": "x", "kind": "reflection", "when_spec": "tonight"}),
    ("post", "/v1/devices/control", {"device_id": "x", "command": "on"}),
    ("post", "/v1/ui/prefs", {"prefs": {}}),
    ("post", "/v1/settings", {"values": {}}),
    ("post", "/v1/net", {"enabled": False}),
])
def test_mutating_endpoint_fails_closed(secured, monkeypatch, method, path, body):
    client, _ = secured(monkeypatch)
    r = getattr(client, method)(path, json=body)
    assert r.status_code == 401, f"{method.upper()} {path} served unauthenticated ({r.status_code})"


def test_status_endpoint_shape(tokenless_client):
    r = tokenless_client.get("/v1/status/default")
    assert r.status_code == 200
    body = r.json()
    assert {"status", "version", "model", "uptime", "user_id"} <= set(body)


def test_net_egress_respects_limit(tokenless_client):
    r = tokenless_client.get("/v1/net/egress?limit=3")
    assert r.status_code == 200 and r.json().get("ok") is True


def test_list_models_endpoint(tokenless_client):
    r = tokenless_client.get("/v1/models/installed")
    assert r.status_code == 200
    d = r.json()
    assert d["ok"] is True and isinstance(d["models"], list)
    assert all({"path", "name", "size_gb"} <= set(m) for m in d["models"])


def test_switch_model_rejects_unknown_path(tokenless_client):
    # Unknown path is rejected WITHOUT reloading anything (a dropdown can't strand it).
    r = tokenless_client.post("/v1/model", json={"path": "models/nope-not-real.gguf"})
    assert r.status_code == 200
    d = r.json()
    assert d["ok"] is False and d["error"] == "unknown_model"


def test_switch_model_empty_path_rejected(tokenless_client):
    r = tokenless_client.post("/v1/model", json={"path": ""})
    assert r.status_code == 200 and r.json()["ok"] is False


def test_settings_get_shape(tokenless_client):
    r = tokenless_client.get("/v1/settings")
    assert r.status_code == 200
    d = r.json()
    assert d["ok"] is True and isinstance(d.get("schema"), list) and d["schema"]
    assert "values" in d


def test_a_setting_the_endpoint_does_not_write_is_refused_with_the_reason(tokenless_client):
    """POST /v1/settings dropped a key outside its curated list (a GPU-layer count among them) and a
    value of the wrong type without a word, and answered ok with nothing applied."""
    r = tokenless_client.post("/v1/settings", json={"settings": {
        "n_gpu_layers": 20, "top_k": "many", "auto_save": True}})
    d = r.json()
    assert d["applied"] == {"auto_save": True}
    assert set(d["refused"]) == {"n_gpu_layers", "top_k"}
    assert "GET /v1/settings" in d["refused"]["n_gpu_layers"] and "int" in d["refused"]["top_k"]
    assert d["ok"] is False and "n_gpu_layers" in d["error"]
    assert tokenless_client.post("/v1/settings", json={"settings": {"auto_save": True}}).json()["ok"] is True


def test_home_mesh_config_partial_update_preserves_other_fields(tokenless_client, monkeypatch):
    """POST /v1/home/mesh/config with only ONE field must not wipe the others.
    A full model_dump() splatted every default (node_name="", …) over the saved
    config — editing just the role blanked the node name. exclude_unset fixes it."""
    from eli.runtime import home_mesh
    home_mesh.save_config({**home_mesh.load_config(), "role": "off",
                           "node_name": "My Hub", "primary_url": "http://hub:9137"})
    try:
        r = tokenless_client.post("/v1/home/mesh/config", json={"role": "primary"})
        assert r.status_code == 200 and r.json().get("ok")
        cfg = home_mesh.load_config()
        assert cfg["role"] == "primary"
        assert cfg["node_name"] == "My Hub", "node_name must survive a role-only update"
        assert cfg["primary_url"] == "http://hub:9137", "primary_url must survive too"
    finally:
        home_mesh.save_config({**home_mesh.load_config(), "role": "off",
                               "node_name": "Eli · Home", "primary_url": ""})


def test_a_request_naming_another_site_gets_no_tokenless_grant(monkeypatch):
    """A page that points its own domain at 127.0.0.1 (DNS rebinding) reaches the server from
    loopback; the name it used, the Host header, is the page's domain, and that is not this machine."""
    monkeypatch.setenv("ELI_API_ALLOW_TOKENLESS", "1")
    monkeypatch.delenv("ELI_API_TOKEN", raising=False)
    monkeypatch.delenv("ELI_API_ALLOWED_HOSTS", raising=False)
    assert TestClient(app, base_url="http://localhost").get("/v1/system").status_code == 200
    assert TestClient(app, base_url="http://127.0.0.1:8081").get("/v1/system").status_code == 200
    assert TestClient(app, base_url="http://rebind.example:8081").get("/v1/system").status_code == 401
    monkeypatch.setenv("ELI_API_ALLOWED_HOSTS", "eli.home.example")
    assert TestClient(app, base_url="http://eli.home.example").get("/v1/system").status_code == 200


def test_a_token_still_works_by_any_name(monkeypatch):
    monkeypatch.delenv("ELI_API_ALLOW_TOKENLESS", raising=False)
    monkeypatch.setenv("ELI_API_TOKEN", "tok-xyz-123")
    c = TestClient(app, base_url="http://proxy.example")
    assert c.get("/v1/system").status_code == 401
    assert c.get("/v1/system", headers={"Authorization": "Bearer tok-xyz-123"}).status_code == 200


# --------------------------------------------------------------------------- #
# Token rotation from another process (the desktop app rotates; this server runs
# as its own process, as the frozen Windows build and a terminal launch do).
# --------------------------------------------------------------------------- #
@pytest.fixture
def saved_token_dir(monkeypatch, tmp_path):
    import eli.core.paths as paths
    monkeypatch.setattr(paths, "config_dir", lambda: tmp_path)
    monkeypatch.delenv("ELI_API_ALLOW_TOKENLESS", raising=False)
    monkeypatch.setenv("ELI_API_TOKEN_FOLLOWS_FILE", "0")   # restored after the test
    return tmp_path


def _status(client, token):
    return client.get("/v1/system", headers={"Authorization": f"Bearer {token}"}).status_code


def test_a_token_rotated_elsewhere_reaches_a_server_serving_the_saved_token(
        saved_token_dir, monkeypatch):
    from api import api_token
    monkeypatch.delenv("ELI_API_TOKEN", raising=False)
    old = api_token.get_stable_token()
    monkeypatch.setenv("ELI_API_TOKEN", old)        # what this process was started with
    assert api_token.serve_persisted(old) is True
    client = TestClient(app, base_url="http://localhost")
    assert _status(client, old) == 200

    api_token._write_file_token("token-rotated-by-the-desktop-app")   # another process
    assert _status(client, old) == 401, "the retired token still worked"
    assert _status(client, "token-rotated-by-the-desktop-app") == 200


def test_an_explicit_token_is_kept_when_the_saved_one_changes(saved_token_dir, monkeypatch):
    from api import api_token
    monkeypatch.delenv("ELI_API_TOKEN", raising=False)
    api_token.get_stable_token()
    monkeypatch.setenv("ELI_API_TOKEN", "explicit-operator-token")
    assert api_token.serve_persisted("explicit-operator-token") is False
    api_token._write_file_token("token-rotated-by-the-desktop-app")
    client = TestClient(app, base_url="http://localhost")
    assert _status(client, "explicit-operator-token") == 200
    assert _status(client, "token-rotated-by-the-desktop-app") == 401


def test_an_unknown_role_is_refused_not_turned_into_member(tmp_path, monkeypatch):
    from eli.runtime import api_users
    monkeypatch.setenv("ELI_API_USERS_FILE", str(tmp_path / "users.json"))
    res = api_users.add_user("reader", "viewr")
    assert res["ok"] is False and "viewer" in res["error"]
    assert api_users.list_users() == []
    assert api_users.add_user("reader", "Viewer")["role"] == "viewer"


def test_the_firewall_hint_names_the_program_that_runs_this_server(monkeypatch):
    """Run for real on each OS CI runs (cross-platform-smoke): the hint names this Python."""
    import os
    import sys
    monkeypatch.setenv("ELI_API_PORT", "18081")
    monkeypatch.setattr(srv, "_lan_subnet", lambda: "10.20.30.0/24")
    hint = srv._firewall_hint()
    real = os.path.realpath(sys.executable)
    assert hint["programs"] == [real]
    assert real in hint["note"]
    if sys.platform == "darwin":
        assert all(real in cmd for cmd in hint["commands"]) and hint["commands"]
    elif sys.platform == "win32" or sys.platform.startswith("linux"):
        assert any("18081" in cmd for cmd in hint["commands"])


def _packaged(monkeypatch, tmp_path, platform_name: str, executable: Path) -> None:
    import platform
    import sys
    executable.parent.mkdir(parents=True, exist_ok=True)
    executable.write_bytes(b"")
    from eli.runtime.server_util import server_executable
    executable.with_name(f"{executable.stem}-Server{executable.suffix}").write_bytes(b"")
    assert server_executable(executable) is not None
    monkeypatch.setenv("ELI_API_PORT", "18081")
    monkeypatch.setattr(srv, "_lan_subnet", lambda: "10.20.30.0/24")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(executable))
    monkeypatch.setattr(sys, "platform", {"Darwin": "darwin", "Windows": "win32"}[platform_name])
    monkeypatch.setattr(platform, "system", lambda: platform_name)


def test_the_packaged_mac_apps_firewall_hint_names_the_app_not_python(monkeypatch, tmp_path):
    app = tmp_path / "Applications" / "ELI.app"
    window = app / "Contents" / "MacOS" / "ELI"
    _packaged(monkeypatch, tmp_path, "Darwin", window)
    hint = srv._firewall_hint()
    assert hint["programs"] == [str(app), str(window), str(window.with_name("ELI-Server"))]
    assert str(app) in hint["note"]
    assert [cmd.count("socketfilterfw") for cmd in hint["commands"]] == [2, 2]
    assert str(window) in hint["commands"][0] and str(window.with_name("ELI-Server")) in hint["commands"][1]
    assert "python" not in " ".join(hint["commands"] + [hint["note"]])


def test_the_packaged_windows_apps_firewall_hint_names_its_programs(monkeypatch, tmp_path):
    window = tmp_path / "Programs" / "ELI" / "ELI.exe"
    _packaged(monkeypatch, tmp_path, "Windows", window)
    hint = srv._firewall_hint()
    assert hint["programs"] == [str(window), str(window.with_name("ELI-Server.exe"))]
    assert str(window) in hint["note"] and "ELI-Server.exe" in hint["note"]
    assert "localport=18081" in hint["commands"][0]
