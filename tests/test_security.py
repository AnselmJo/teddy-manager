"""Was fremde Webseiten, fremde Dateien und fremde Adressen hier nicht dürfen."""
import io
import os
import shutil
import sqlite3
import subprocess

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import categories, config, db, helper, main, media, podcasts, security, youtube

HOST = "192.168.1.10:8090"


@pytest.fixture
def client():
    return TestClient(main.app, base_url=f"http://{HOST}", follow_redirects=False)      # ohne "with": keine Hintergrunddienste


@pytest.fixture
def pin(client):
    assert client.post("/api/settings/pin", json={"pin": "4711"}).status_code == 200
    client.cookies.clear()
    yield
    db.set_setting("pin_hash", None)


@pytest.mark.parametrize("host,ok", [
    ("192.168.1.10:8090", True), ("[fd00::1]:8090", True), ("localhost:8090", True), ("heimserver:8090", True),
    ("Heimserver.local", True), ("pi.fritz.box:8090", True), ("pi.tail1234.ts.net", True),
    ("evil.example:8090", False), ("192.168.1.10.evil.example", False), ("local.evil.example", False), ("", False)])
def test_host(client, host, ok):
    assert client.get("/api/stations", headers={"host": host}).status_code == (200 if ok else 403)


def test_unknown_host_explains_itself(client, monkeypatch):
    r = client.get("/", headers={"host": "teddy.example.com"})
    assert r.status_code == 403 and "ALLOWED_HOSTS: teddy.example.com" in r.text
    assert "<script>" not in client.get("/", headers={"host": "a<script>.example"}).text
    monkeypatch.setattr(security, "ALLOWED", ["*.example.com"])
    assert client.get("/", headers={"host": "teddy.example.com"}).status_code == 200
    monkeypatch.setattr(security, "ALLOWED", [])
    monkeypatch.setattr(config, "PUBLIC_URL", "https://teddy.example.com")
    assert client.get("/", headers={"host": "teddy.example.com"}).status_code == 200


@pytest.mark.parametrize("headers,ok", [
    ({}, True),                                                              # HTTP Shortcuts, curl
    ({"origin": f"http://{HOST}"}, True),                                    # eigene Oberfläche per http
    ({"origin": f"https://{HOST}", "sec-fetch-site": "same-origin"}, True),
    ({"origin": "null", "sec-fetch-site": "none"}, True),                    # Teilen-Menü des Handys
    ({"origin": "https://teddy.lan", "x-forwarded-host": "teddy.lan"}, True),
    ({"origin": "http://evil.example"}, False), ({"origin": "null"}, False),
    ({"origin": "http://192.168.1.10:8443", "sec-fetch-site": "same-site"}, False),
    ({"sec-fetch-site": "cross-site"}, False)])
def test_other_websites_cannot_change_anything(client, headers, ok):
    r = client.post("/api/settings/kids", json={"on": False}, headers=headers)
    assert r.status_code == (200 if ok else 403)


def test_update_installs_only_known_packages(client, monkeypatch):
    started = []
    monkeypatch.setattr(youtube, "update", lambda **kw: started.append(kw))
    assert client.post("/api/import/update", json={"spec": ["evil"]}).status_code == 400      # Import aus
    monkeypatch.setattr(youtube, "enabled", lambda: True)
    assert client.post("/api/import/update", json={"spec": ["evil"]}).status_code == 200
    assert started == [{"reason": "manuell"}]


def test_pin_protects_sharing(client, pin):
    r = client.post("/share", files={"files": ("a.mp3", b"x", "audio/mpeg")})
    assert r.status_code == 303 and r.headers["location"] == "/"
    assert client.get("/api/backup").status_code == 401
    assert client.get("/api/stations", headers={"cookie": "tm_auth=\u00e4".encode("latin-1")}).status_code == 401


def test_cookie_is_secure_on_https():
    c = TestClient(main.app, base_url=f"https://{HOST}")
    try:
        assert "secure" in c.post("/api/settings/pin", json={"pin": "4711"}).headers["set-cookie"].lower()
    finally:
        db.set_setting("pin_hash", None)


def test_backup_has_no_secrets(tmp_path):
    for k in db.SECRETS:
        db.set_setting(k, f"geheim-{k}")
    try:
        path = db.export(str(tmp_path / "b.sqlite"))
        with open(path, "rb") as f:
            assert b"geheim-" not in f.read()
        assert sqlite3.connect(path).execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert db.get_setting("tc_pass") == "geheim-tc_pass"
    finally:
        for k in db.SECRETS:
            db.set_setting(k, None)


def test_ai_key_stays_with_its_address(client):
    ai = lambda **b: client.post("/api/categories/ai", json={"model": "m", **b}).status_code      # noqa: E731
    try:
        assert ai(url="https://api.example/v1", key="k1") == 200
        assert ai(url="https://api.example/v2") == 200
        assert ai(url="https://evil.example/v1") == 400 and categories.ai_config()["url"] == "https://api.example/v2"
        assert ai(url="https://other.example/v1", key="k2") == 200
    finally:
        for k in ("ai_url", "ai_model", "ai_key"):
            db.set_setting(k, None)


def test_uploaded_page_is_never_served_as_one(client, tmp_path):
    f = tmp_path / "x.mp3"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "sine=duration=1", str(f)], check=True)
    r = client.post("/api/media", files={"files": ("böse.html", f.read_bytes(), "audio/mpeg")}).json()["results"][0]
    assert r["status"] == "neu"
    r = client.get(r["media"]["original"])
    assert r.headers["content-type"] == "application/octet-stream" and r.headers["x-content-type-options"] == "nosniff"
    assert "script-src" not in r.headers["content-security-policy"] and "default-src 'self'" in r.headers["content-security-policy"]


@pytest.mark.parametrize("content", ["#EXTM3U\n#EXT-X-TARGETDURATION:1\n#EXTINF:1,\n{0}\n#EXT-X-ENDLIST\n", "ffconcat version 1.0\nfile {1}\n"])
def test_playlist_cannot_pull_in_other_files(tmp_path, content):
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "sine=duration=1", str(tmp_path / "secret.mp3")], check=True)
    f = tmp_path / "liste.mp3"
    f.write_text(content.format(tmp_path / "secret.mp3", "secret.mp3"))
    with pytest.raises(Exception):
        media.read_metadata(str(f), "liste.mp3")


@pytest.mark.parametrize("path", ["/etc/x.taf", "../x.taf", "a/../../x.taf", "link/x.taf"])
def test_import_stays_in_the_library(client, tmp_path, path):
    (tmp_path / "x.taf").write_bytes(b"x")
    link = os.path.join(config.LIB_DIR, "link")
    if not os.path.lexists(link):
        os.symlink(tmp_path, link)
    try:
        assert client.post("/api/sources/import", json={"path": path}).status_code == 400
        assert client.post("/api/sources/import", json={"path": str(tmp_path / "x.taf")}).status_code == 400
    finally:
        os.remove(link)


@pytest.mark.parametrize("url", ["file:///etc/passwd", "concat:/etc/passwd", "http://127.0.0.1:8000/api/backup", "http://localhost/x",
                                 "http://[::1]/", "http://169.254.169.254/latest", "http://0.0.0.0/", "http://[::ffff:127.0.0.1]/", "x"])
def test_blocked_addresses(client, url):
    with pytest.raises(security.Blocked):
        security.fetch(url)
    r = client.post("/api/stations/check", json={"url": url}).json()
    assert r == {"ok": False, "message": "Adresse nicht erlaubt."}
    with pytest.raises(security.Blocked):
        podcasts.parse_feed(url)


def test_log_service_is_no_target(monkeypatch):
    monkeypatch.setattr(config, "TC_LOG_URL", "http://10.9.8.7:2375/containers/teddycloud/logs")
    with pytest.raises(security.Blocked):
        security.check_url("http://10.9.8.7:2375/containers/json")
    security.check_url("http://192.168.1.20/radio.mp3")      # Geräte im Heimnetz bleiben erlaubt


def test_log_service_gives_out_logs_only():
    ok = "/containers/teddycloud/logs"
    assert helper.docker_path(ok + "?since=5&follow=1&tail=x") == ok + "?stdout=1&stderr=1&timestamps=1&since=5"
    for bad in ("/containers/json", "/containers/teddycloud/json", "/containers/other/logs", "/containers/teddycloud/../other/logs",
                "/containers/teddycloud%2F..%2Fother/logs", ok + "?since=5%26x=1", ok + "/", "/"):
        assert helper.docker_path(bad) is None, bad


def test_pictures():
    def img(fmt, size, mode="RGB"):
        b = io.BytesIO()
        Image.new(mode, size, 1).save(b, fmt)
        return b.getvalue()
    assert media.store_image(img("JPEG", (9000, 7000)), "upload")      # Handyfoto mit 63 MP
    assert media.store_image(img("AVIF", (64, 64)), "upload")
    with pytest.raises(ValueError):
        media.store_image(img("PNG", (9000, 7000), "L"), "upload")
    with pytest.raises(OSError):
        media.store_image(img("TIFF", (64, 64)), "upload")


def test_size_limits(client):
    assert client.post("/api/settings/kids", content=b"{}", headers={"content-length": "40000000"}).status_code == 413
    assert client.post("/api/media", content=b"", headers={"content-length": "5000000000"}).status_code == 413
    assert client.post("/api/auth", content=iter([b"{}"])).status_code == 411          # ohne Größenangabe


def test_backup_may_be_as_large_as_there_is_room(client, monkeypatch):
    usage = shutil.disk_usage(".")
    monkeypatch.setattr(main.shutil, "disk_usage", lambda p: usage._replace(free=100_000_000_000))
    assert client.post("/api/restore", content=b"", headers={"content-length": "20000000000"}).status_code != 413
    assert client.post("/api/restore", content=b"", headers={"content-length": "50000000000"}).status_code == 413
