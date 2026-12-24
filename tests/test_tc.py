"""TeddyCloud-Client: Wiederholung bei Netzwerkfehlern, Anmeldung bei 401, Zustand."""
import httpx
import pytest

from app import config, db, tc


@pytest.fixture()
def fake(monkeypatch):
    calls = []
    behaviour = {"fail": 0, "auth": False, "token": None}

    def handler(req):
        calls.append((req.method, req.url.path))
        if behaviour["fail"]:
            behaviour["fail"] -= 1
            raise httpx.ConnectError("down", request=req)
        if req.url.path == "/api/auth/login":
            ok = req.content and b'"tm"' in req.content
            if ok:
                behaviour["token"] = "abc"
                return httpx.Response(200, json={"ok": True}, headers={"Set-Cookie": "teddycloud_session=abc; Path=/"})
            return httpx.Response(401, json={"error": "bad"})
        if behaviour["auth"] and "teddycloud_session=abc" not in req.headers.get("cookie", ""):
            return httpx.Response(401, json={"error": "unauthorized"})
        return httpx.Response(200, text="v0.7.1")

    monkeypatch.setattr(tc, "RETRIES", (0, 0, 0))
    tc._reset_client()
    tc._shared["client"] = httpx.Client(base_url=config.TC_URL, transport=httpx.MockTransport(handler))
    yield behaviour, calls
    tc._reset_client()
    db.set_setting("tc_user", None)
    db.set_setting("tc_pass", None)
    tc.STATE.update(ok=None, auth=False, error="")


def test_retry_then_ok(fake):
    behaviour, calls = fake
    behaviour["fail"] = 2
    tc.STATE["ok"] = True
    assert tc.version() == "v0.7.1"
    assert len(calls) == 3 and tc.STATE["ok"] is True


def test_down_marks_state(fake):
    behaviour, _ = fake
    behaviour["fail"] = 10
    with pytest.raises(tc.TCError):
        tc.version()
    assert tc.STATE["ok"] is False and "nicht erreichbar" in tc.STATE["error"]


def test_login_on_401(fake):
    behaviour, calls = fake
    behaviour["auth"] = True
    with pytest.raises(tc.AuthRequired):
        tc.version()          # keine Zugangsdaten hinterlegt
    assert tc.STATE["auth"] is True
    db.set_setting("tc_user", "tm")
    db.set_setting("tc_pass", "geheim")
    tc._shared["client"].cookies.clear()
    assert tc.version() == "v0.7.1"
    assert ("POST", "/api/auth/login") in calls and tc.STATE["auth"] is False
    assert "teddycloud_session=abc" in tc.auth_headers()["Cookie"]


def test_post_not_retried_after_send(fake, monkeypatch):
    def handler(req):
        raise httpx.ReadTimeout("slow", request=req)
    tc._shared["client"] = httpx.Client(base_url=config.TC_URL, transport=httpx.MockTransport(handler))
    n = {"c": 0}
    orig = tc._client().request

    def counting(*a, **k):
        n["c"] += 1
        return orig(*a, **k)
    monkeypatch.setattr(tc._shared["client"], "request", counting)
    with pytest.raises(tc.TCError):
        tc.encode(["a.mp3"], "x.taf", timeout=1)
    assert n["c"] == 1


def test_version_gate(monkeypatch):
    from app import main
    monkeypatch.setitem(tc.STATE, "version", "v0.7.0")
    assert not main._tc_at_least(0, 7, 1)
    monkeypatch.setitem(tc.STATE, "version", "v0.7.1")
    assert main._tc_at_least(0, 7, 1)
    monkeypatch.setitem(tc.STATE, "version", "v0.8.0-rc1")
    assert main._tc_at_least(0, 7, 1)
    monkeypatch.setitem(tc.STATE, "version", None)
    assert not main._tc_at_least(0, 7, 1)


def test_unknown_tag_is_empty_and_errors_have_no_html(monkeypatch):
    page = "<!doctype html>\n<html><body><h2>Error</h2></body></html>"
    codes = {"code": 404}
    monkeypatch.setattr(tc, "request", lambda *a, **k: httpx.Response(codes["code"], text=page))
    assert tc.tag_info("e0040350ffff0001") == {}
    codes["code"] = 500
    for call in (lambda: tc.tag_info("e0040350ffff0001"), tc.reload_tonies):
        with pytest.raises(tc.TCError) as e:
            call()
        assert "HTTP 500" in str(e.value) and "<" not in str(e.value)
