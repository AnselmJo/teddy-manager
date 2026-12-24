"""„Zuletzt aufgelegt“ ohne Zugriff auf Docker, Tonies-Cloud, nächtliches Update, QR-Code, Aufnahmen."""
import shutil
import subprocess
import time

import pytest
from fastapi.testclient import TestClient

from app import admin, boxlog, config, db, main, media, tc

BOX = "aabbccddeeff"
RUID = "e00403500c0ffee1"


@pytest.fixture()
def boxes(monkeypatch):
    """Einstellungen je Box, wie TeddyCloud sie herausgibt."""
    state = {BOX: {"internal.last_ruid": "f" * 16, "internal.last_ruid_time": "0"}, "112233445566": {"internal.last_ruid": "f" * 16, "internal.last_ruid_time": "0"}}
    monkeypatch.setattr(tc, "boxes", lambda: [{"ID": b, "boxName": "Box " + b[:2]} for b in state])
    monkeypatch.setattr(tc, "box_setting", lambda b, k: state[b][k])
    monkeypatch.setattr(boxlog, "_asked", {"names": {}, "ts": 0.0, "last": {}, "ok": False})
    monkeypatch.setattr(config, "TC_LOG_URL", "")
    with db.tx() as c:
        c.execute("DELETE FROM tag_events")
    yield state
    with db.tx() as c:
        c.execute("DELETE FROM tag_events")


def rows():
    return [(r["ruid"], r["box"]) for r in db.q("SELECT * FROM tag_events ORDER BY ts")]


def test_every_box_is_asked(boxes):
    boxlog.ask()
    assert rows() == [] and boxlog.enabled() and boxlog.status()["ok"]
    at = int(time.time()) - 300
    boxes[BOX].update({"internal.last_ruid": RUID, "internal.last_ruid_time": str(at)})
    boxlog.ask()
    boxlog.ask()
    assert rows() == [(RUID, BOX)] and db.q1("SELECT ts FROM tag_events")["ts"] == at
    boxlog._asked["last"].clear()           # nach einem Neustart des Teddy Managers
    boxlog.ask()
    assert len(rows()) == 1
    assert boxlog.box_name(BOX) == "Box aa" and boxlog.box_name(None) is None


@pytest.mark.parametrize("answer", ["", "<!doctype html>", "nicht hex", "f" * 16])
def test_odd_answers_are_ignored(boxes, answer):
    boxes[BOX]["internal.last_ruid"] = answer
    boxlog.ask()
    assert rows() == []


def test_log_and_question_are_one_event(boxes):
    now = time.time()
    boxlog.store([(now - 5, RUID, "claim")])
    boxes[BOX].update({"internal.last_ruid": RUID, "internal.last_ruid_time": str(int(now - 4))})
    boxlog.ask()
    assert rows() == [(RUID, BOX)]          # das Log kennt die Box nicht, sie wird ergänzt


def test_favourites(boxes):
    now = time.time()
    with db.tx() as c:
        c.executemany("INSERT INTO tag_events(ruid, ts, kind) VALUES(?,?,'claim')",
                      [("a" * 16, now - i * 100) for i in range(3)] + [("b" * 16, now - i * 90) for i in range(5)] + [("c" * 16, now), ("d" * 16, now - 40 * 86400)])
    assert boxlog.favourites() == [("b" * 16, 5), ("a" * 16, 3)]


def test_box_state_needs_the_log(boxes):
    assert boxlog.box_state({"mode": "playlist", "built_audio_id": 1, "uid": "E00403500C0FFEE1", "built_at": 0, "hint_until": 0}) is None


def test_tonies_cloud(monkeypatch):
    """Ein Wert, den TeddyCloud wieder verwirft, wird noch einmal gesetzt."""
    now, sent = ["false"], []

    def call(method, path, **kw):
        if "/set/" in path:
            sent.append(kw["content"])
            now[0] = "false" if len(sent) == 1 else kw["content"].decode()
        return type("R", (), {"text": now[0]})
    monkeypatch.setattr(tc, "_call", call)
    monkeypatch.setattr(tc.time, "sleep", lambda s: None)
    monkeypatch.setitem(main.compat.STATE, "ok", True)
    c = TestClient(main.app, client=("127.0.0.1", 1), base_url="http://localhost")
    assert c.post("/api/teddycloud/cloud", json={"on": True}).json() == {"on": True} and len(sent) == 2
    assert c.get("/api/teddycloud/cloud").json() == {"on": True}
    assert c.post("/api/teddycloud/cloud", json={"on": "ja"}).status_code == 400
    monkeypatch.setitem(main.compat.STATE, "ok", False)
    assert c.post("/api/teddycloud/cloud", json={"on": False}).status_code == 502 and now == ["true"]       # unbekannte TeddyCloud: Finger weg


def test_nightly_update(monkeypatch):
    started = []
    new = {"newer": True, "latest": "9.9.9"}
    monkeypatch.setattr(main, "update_check", lambda: new)
    monkeypatch.setattr(admin, "update_status", lambda: {"possible": True})
    monkeypatch.setattr(admin, "update_start", lambda: started.append(new["latest"]))
    night = time.struct_time((2026, 12, 24, 4, 30, 0, 3, 358, 0))
    monkeypatch.setattr(main.time, "localtime", lambda *a: night)
    main.auto_update()
    assert started == []                    # aus, solange niemand es einschaltet
    c = TestClient(main.app, client=("127.0.0.1", 1), base_url="http://localhost")
    assert c.post("/api/settings/auto-update", json={"on": True}).json() == {"on": True}
    main.auto_update()
    main.auto_update()
    assert started == ["9.9.9"]             # eine Version, die nicht läuft, wird nicht jede Nacht probiert
    new["latest"] = "9.9.10"
    monkeypatch.setattr(main.time, "localtime", lambda *a: time.struct_time((2026, 12, 24, 12, 0, 0, 3, 358, 0)))
    main.auto_update()
    assert len(started) == 1                # nur nachts
    for key in ("auto_update", "auto_update_tried"):
        db.set_setting(key, None)


def test_qr_code_of_this_address():
    c = TestClient(main.app, client=("127.0.0.1", 1), base_url="http://192.168.1.10:8090")
    r = c.get("/qr.svg", params={"url": "http://192.168.1.10:8090"})
    assert r.status_code == 200 and r.headers["content-type"] == "image/svg+xml" and "<svg" in r.text
    assert c.get("/qr.svg", params={"url": "https://teddy.local"}).text != r.text
    for url in ("", "https://evil.example", "javascript:alert(1)", "http://192.168.1.10/pfad"):
        assert c.get("/qr.svg", params={"url": url}).status_code == 400


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="braucht ffmpeg")
def test_recording_without_length(tmp_path):
    """So schreibt der Browser: fortlaufend, die Länge steht nirgends."""
    raw = subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=3", "-c:a", "libopus", "-f", "webm", "-live", "1", "pipe:1"],
                         capture_output=True, check=True).stdout
    p = tmp_path / "aufnahme"
    p.write_bytes(raw)
    assert not float(media.probe(str(p))["format"].get("duration") or 0)
    assert abs(media.read_metadata(str(p), "Fremd.webm")["duration"] - 3) < 0.2 and p.read_bytes() == raw      # Fremdes bleibt unverändert
    assert abs(media.read_metadata(str(p), "Oma.webm", ours=True)["duration"] - 3) < 0.2
    assert abs(float(media.probe(str(p))["format"]["duration"]) - 3) < 0.2 and [f.name for f in tmp_path.iterdir()] == ["aufnahme"]
