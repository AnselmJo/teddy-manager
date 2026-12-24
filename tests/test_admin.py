"""Überwachung, Benachrichtigungen, Fehlerbericht, Übernahme und Live-Ereignisse."""
import json
import os
import shutil
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from app import boxlog, builder, compat, config, db, fast, main, media, setup, sources, tc, watch
from conftest import FIXTURES

UID = "E0040350AD0B0001"


@pytest.fixture()
def client():
    return TestClient(main.app, base_url="http://192.168.1.10:8090")


@pytest.fixture(autouse=True)
def clean():
    yield
    watch._since.clear()
    tc.STATE.update(ok=None, auth=False, error="", version=None)
    compat.STATE.update(version=None, ok=None, ts=0.0, problems=[])
    with db.tx() as c:
        c.execute("DELETE FROM notices")
    for k in ("metrics", "notify_url", "notify_type", "lang", "encoder"):
        db.set_setting(k, None)


def test_problem_is_reported_once_and_when_it_is_over(monkeypatch):
    sent, clock = [], [1000.0]
    monkeypatch.setattr(watch, "_send_quietly", lambda *a: sent.append(a))
    monkeypatch.setattr(watch, "problems", lambda: {"teddycloud": "weg"} if tc.STATE["ok"] is False else {})
    monkeypatch.setattr(watch.time, "time", lambda: clock[0])
    tc.STATE["ok"] = False
    for clock[0] in (1000, 1060, 1299):
        watch.tick()
    assert not sent                                     # kurzer Neustart ist keine Meldung wert
    for clock[0] in (1300, 1360, 5000):
        watch.tick()
    tc.STATE["ok"] = True
    for clock[0] in (5060, 5120):
        watch.tick()
    time.sleep(0.05)
    assert [(a[0], a[2]) for a in sent] == [("teddycloud", False), ("teddycloud", True)]
    assert [n["ok"] for n in watch.notices()] == [True, False]


def test_every_problem_has_a_text_in_the_app():
    with open(os.path.join(os.path.dirname(main.STATIC), "static", "i18n.js"), encoding="utf-8") as f:
        text = f.read()
    for kind in watch.KINDS:
        assert text.count(f"prob_{kind}: ") == 2, kind


def test_problems_find_space_and_stuck_worker(monkeypatch):
    monkeypatch.setattr(watch.shutil, "disk_usage", lambda p: shutil._ntuple_diskusage(10, 9, 1))
    assert "space" in watch.problems() and "worker" in watch.problems()     # im Test läuft kein Worker


def test_ntfy_and_webhook(monkeypatch):
    got = []

    def answer(req):
        got.append((str(req.url), json.loads(req.content)))
        return httpx.Response(200)
    monkeypatch.setattr(watch.security, "client", lambda t: httpx.Client(transport=httpx.MockTransport(answer)))
    db.set_setting("lang", "de")
    db.set_setting("notify_url", "https://ntfy.sh/mein-thema")
    assert watch.send("space", "1.2 GB")
    db.set_setting("notify_type", "webhook")
    db.set_setting("notify_url", "http://192.168.1.5:8123/api/webhook/x")
    assert watch.send("space", "", True)
    assert got[0][0] == "https://ntfy.sh/" and got[0][1]["topic"] == "mein-thema" and "Speicherplatz" in got[0][1]["message"]
    assert got[1][1]["resolved"] is True and got[1][1]["event"] == "space"


def test_notification_address_is_checked(client):
    for url, kind in (("http://127.0.0.1:2375/x", "webhook"), ("https://ntfy.sh/", "ntfy"), ("ftp://x/y", "webhook")):
        assert client.post("/api/notify", json={"url": url, "type": kind}).status_code == 400
    assert db.get_setting("notify_url") is None


def test_metrics_are_off_by_default_and_contain_no_names(client):
    assert client.get("/metrics").status_code == 404
    with db.tx() as c:
        c.execute("INSERT INTO tonies(uid,name,color,created) VALUES(?,?,'blau',0)", (UID, "Geheimer Name"))
    client.post("/api/metrics", json={"on": True})
    text = client.get("/metrics").text
    assert "teddy_manager_up 1" in text and "Geheim" not in text
    for line in text.splitlines():
        assert line.startswith("#") or len(line.rsplit(" ", 1)) == 2 and float(line.rsplit(" ", 1)[1]) is not None
    with db.tx() as c:
        c.execute("DELETE FROM tonies WHERE uid=?", (UID,))


def test_report_hides_private_data(monkeypatch):
    with db.tx() as c:
        c.execute("INSERT INTO tonies(uid,name,color,created) VALUES(?,?,'blau',0)", (UID, "Lottas Tonie"))
    os.makedirs(config.DATA_DIR, exist_ok=True)
    with open(config.LOG_PATH, "a", encoding="utf-8") as f:
        f.write(f"INFO Gebaut: Lottas Tonie ({UID}) von 192.168.178.20, https://feeds.example.org/geheim?token=abc, ich@example.org "
                f"{tc.uid_to_ruid(UID)}\n"
                f"INFO -> 0001-lottas-tonie.taf {config.TM_SUB}/build/0001-gina-geloescht.taf Box AABBCCDDEEFF fe80::1ff:fe23:4567:890a kiste.fritz.box\n"
                "WARNING Anfrage abgelehnt (host pi.familie-mueller.de): /  2026-12-24 15:24:50,337 anmeldename\n")
    db.set_setting("tc_user", "anmeldename")
    text = watch.report([{"key": "teddycloud", "ok": True, "info": ""}])
    for private in ("Lottas", UID, "192.168.178.20", "example.org", "token", tc.uid_to_ruid(UID), "lottas", "gina", "AABBCCDDEEFF", "fe80", "kiste", "mueller", "anmeldename"):
        assert private not in text, private
    db.set_setting("tc_user", None)
    assert "E004…0001" in text and "15:24:50,337" in text and f"{config.TM_SUB}/build/…" in text
    with db.tx() as c:
        c.execute("DELETE FROM tonies WHERE uid=?", (UID,))


# ---------------------------------------------------------------- vorhandene Figuren

@pytest.fixture()
def existing(monkeypatch):
    shutil.copy(os.path.join(FIXTURES, "three-chapters.taf"), os.path.join(config.LIB_DIR, "Meine Geschichte.taf"))
    tags = [{"uid": UID, "ruid": tc.uid_to_ruid(UID), "source": "lib://Meine Geschichte.taf", "tonieInfo": {"model": "", "series": ""}},
            {"uid": "E0040350AD0B0002", "ruid": tc.uid_to_ruid("E0040350AD0B0002"), "source": "http://radio.example/live", "tonieInfo": {"series": "Kinderradio"}},
            {"uid": "E0040350AD0B0003", "source": "lib://by/original.taf", "tonieInfo": {}},
            {"uid": "E0040350AD0B0004", "source": "", "tonieInfo": None},
            {"uid": "E0040350AD0B0005", "source": "lib://../../etc/passwd", "tonieInfo": {}}, {"uid": 5}]
    monkeypatch.setattr(tc, "tag_index", lambda: list(tags))
    monkeypatch.setitem(sources.transfer.STATE, "library", True)
    marked = []
    monkeypatch.setattr(builder.worker, "mark", lambda tid, *a, **k: marked.append(tid))
    yield marked
    with db.tx() as c:
        c.execute("DELETE FROM tonies WHERE uid LIKE 'E0040350AD0B%'")
        c.execute("DELETE FROM media WHERE path='Meine Geschichte.taf'")
        c.execute("DELETE FROM stations WHERE url='http://radio.example/live'")
    os.remove(os.path.join(config.LIB_DIR, "Meine Geschichte.taf"))


def test_adopt_keeps_the_existing_file(client, existing):
    found = client.get("/api/adopt").json()["figures"]
    assert [(f["name"], f["radio"]) for f in found] == [("Meine Geschichte", False), ("Kinderradio", True)]
    r = client.post("/api/adopt", json={"figures": [{"uid": f["uid"]} for f in found]}).json()
    assert len(r["adopted"]) == 2 and not r["failed"] and existing == r["adopted"]
    t = db.q1("SELECT * FROM tonies WHERE uid=?", (UID,))
    assert t["built_source"] == "lib://Meine Geschichte.taf" and builder.desired(t)["key"] == t["built_key"]    # kein Neubau
    assert client.get(f"/api/tonies/{t['id']}").json()["chapters"] == 3
    assert db.q1("SELECT mode FROM tonies WHERE uid='E0040350AD0B0002'")["mode"] == "radio"
    assert client.get("/api/adopt").json()["figures"] == []


def test_adopt_brings_back_tonies_after_a_lost_database(client, existing, monkeypatch):
    rel = f"{config.TM_SUB}/build/0001-alt.taf"
    os.makedirs(config.BUILD_DIR, exist_ok=True)
    shutil.copy(os.path.join(FIXTURES, "three-chapters.taf"), os.path.join(config.LIB_DIR, rel))
    monkeypatch.setattr(tc, "tag_index", lambda: [{"uid": UID, "ruid": tc.uid_to_ruid(UID), "source": f"lib://{rel}",
                                                   "tonieInfo": {"model": "tm-x", "series": "Custom-Tonie", "episode": "Schlafenszeit"}}])
    with db.tx() as c:
        c.execute("DELETE FROM media WHERE sha256 IN (SELECT sha256 FROM media WHERE path='Meine Geschichte.taf')")
    r = client.post("/api/adopt", json={"figures": [{"uid": UID}]}).json()
    t = db.q1("SELECT * FROM tonies WHERE id=?", (r["adopted"][0],))
    m = db.q1("SELECT m.* FROM media m JOIN playlist p ON p.media_id=m.id WHERE p.tonie_id=?", (t["id"],))
    assert t["name"] == "Schlafenszeit" and t["built_source"] == f"lib://{rel}"
    assert "/build/" not in m["path"] and os.path.exists(config.media_abs(m["path"]))      # überlebt den nächsten Bau
    with db.tx() as c:
        c.execute("DELETE FROM media WHERE id=?", (m["id"],))


# ---------------------------------------------------------------- Live-Ereignisse

@pytest.mark.parametrize("data,ruid", [({"ruid": "0100000050034 0e0".replace(" ", ""), "box": "x"}, "01000000500340e0"), ("E004035000000001", "01000000500304e0"),
                                       ("01000000500304E0", "01000000500304e0"), ("", None), ({"x": 1}, None), ("zz", None)])
def test_event_formats(data, ruid):
    assert boxlog._ruid(data) == ruid


def test_live_events_only_when_safe(monkeypatch):
    for status, text, ok in ((404, "Not found", True), (200, "{}", True), (404, "<!doctype html>", False), (404, "", False), (500, "x", False)):
        monkeypatch.setattr(tc, "request", lambda *a, **k: httpx.Response(status, text=text))
        assert tc.has_json_store() is ok


# ---------------------------------------------------------------- Zwischenspeicher

def test_lists_refresh_after_every_change(client):
    def names():
        return [t["name"] for t in client.get("/api/tonies").json()["tonies"]]
    before = names()
    with db.tx() as c:
        c.execute("INSERT INTO tonies(uid,name,color,created) VALUES(?,?,'blau',0)", (UID, "Neu"))
    assert "Neu" in names() and names() != before
    r = client.get("/api/tonies")
    assert client.get("/api/tonies", headers={"If-None-Match": r.headers["etag"]}).status_code == 304
    with db.tx() as c:
        c.execute("UPDATE tonies SET name='Anders' WHERE uid=?", (UID,))
    r2 = client.get("/api/tonies", headers={"If-None-Match": r.headers["etag"]})
    assert r2.status_code == 200 and "Anders" in names()
    with db.tx() as c:
        c.execute("DELETE FROM tonies WHERE uid=?", (UID,))
    assert names() == before


def test_audio_is_never_compressed(client):
    r = client.get("/static/app.js?v=1", headers={"Accept-Encoding": "gzip"})
    assert r.headers["content-encoding"] == "gzip" and "immutable" in r.headers["cache-control"]
    page = client.get("/")
    assert "__V__" not in page.text and f"app.js?v={main.ASSETS}" in page.text and "immutable" not in page.headers["cache-control"]
    os.makedirs(config.IMG_DIR, exist_ok=True)
    with open(os.path.join(config.IMG_DIR, "z.jpg"), "wb") as f:
        f.write(bytes(5000))
    assert "content-encoding" not in client.get("/img/z.jpg", headers={"Accept-Encoding": "gzip"}).headers
    assert fast.MAX_AGE <= 10


def test_setup_and_media_helpers(monkeypatch):
    assert media.taf_ok(os.path.join(FIXTURES, "three-chapters.taf"))
    assert not media.taf_ok(__file__) and not media.taf_ok("/gibt/es/nicht")
    assert sources.COLORS and setup.CHECKS
