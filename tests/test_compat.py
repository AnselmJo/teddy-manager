"""Neue TeddyCloud-Versionen: erkennen, prüfen, im Zweifel nichts ändern – und jede Änderung zurücknehmen können."""
import json

import httpx
import pytest

from app import builder, compat, db, journal, tc


@pytest.fixture()
def cloud(monkeypatch):
    """Kleine TeddyCloud im Speicher: tags = {ruid: {source, tonie_model, live, nocloud}}"""
    state = {"version": "v0.7.1", "tags": {}, "answers": {}, "ignore": False}

    def request(method, path, *, params=None, data=None, **kw):
        if path in state["answers"]:
            return state["answers"][path]
        if path.endswith("internal.version.id"):
            return httpx.Response(200, text=state["version"])
        if path.startswith("/content/json/set/"):
            if not state["ignore"]:
                state["tags"].setdefault(path.rsplit("/", 1)[1], {}).update(data)
            return httpx.Response(200, text="OK")
        if path == "/api/getTagInfo":
            t = state["tags"].get(params["ruid"])
            if t is None:
                return httpx.Response(404)
            return httpx.Response(200, json={"tagInfo": {"source": t.get("source", ""), "live": t.get("live") == "true",
                                                         "nocloud": t.get("nocloud") == "true",
                                                         "tonieInfo": {"model": t.get("tonie_model", "")}}})
        return httpx.Response(200, json={"/api/getTagIndex": {"tags": []}, "/api/getBoxes": {"boxes": []},
                                         "/api/fileIndexV2": {"files": []}}.get(path, {}))
    monkeypatch.setattr(tc, "request", request)
    tc.STATE.update(ok=True, auth=False, version="v0.7.1")
    compat.STATE.update(version=None, ok=None, ts=0.0, problems=[])
    with db.tx() as c:
        c.execute("DELETE FROM journal")
    yield state
    tc.STATE.update(ok=None, version=None)
    compat.STATE.update(version=None, ok=None, ts=0.0, problems=[])
    for k in ("tc_seen", "encoder", "encoder_failed"):
        db.set_setting(k, None)


def test_new_version_is_checked_and_reported(cloud, monkeypatch):
    seen = []
    monkeypatch.setattr(compat, "_listeners", [lambda *a: seen.append(a)])
    compat.watch()
    assert compat.STATE["ok"] and not seen                      # erster Kontakt ist kein Update
    tc.STATE["version"] = "v0.9.0"
    compat.watch()
    compat.watch()
    assert seen == [("v0.7.1", "v0.9.0", [])]


@pytest.mark.parametrize("answer", [httpx.Response(200, text="<!doctype html>"), httpx.Response(200, json={"data": []}),
                                    httpx.Response(200, json={"tags": {"a": 1}}), httpx.Response(200, json=[1])])
def test_unexpected_answers_stop_all_changes(cloud, answer):
    cloud["answers"]["/api/getTagIndex"] = answer
    compat.watch()
    assert compat.STATE["ok"] is False
    with pytest.raises(tc.TCError):
        compat.guard()
    cloud["answers"].clear()                                    # TeddyCloud repariert -> es geht von selbst weiter
    compat.STATE["ts"] = 0
    compat.watch()
    compat.guard()


def test_changes_are_logged_and_the_first_state_is_kept(cloud):
    ruid = "aa" * 8
    cloud["tags"][ruid] = {"source": "lib://alt.taf", "tonie_model": "10-1", "nocloud": "false"}
    tc.content_set(ruid, source="http://radio", tonie_model="tm-X", live=True)
    tc.content_set(ruid, source="http://radio2", tonie_model="tm-X", live=True)
    tc.content_set(ruid, source="http://radio2", tonie_model="tm-X", live=True)
    assert len(journal.entries()) == 2                          # die dritte hat nichts geändert
    assert journal.original(ruid)["source"] == "lib://alt.taf"


def test_change_that_does_not_arrive_is_an_error(cloud):
    cloud["tags"]["bb" * 8] = {"source": ""}
    cloud["ignore"] = True
    with pytest.raises(tc.Unexpected):
        tc.content_set("bb" * 8, source="http://radio")


def test_deleting_restores_what_was_there_before(cloud, monkeypatch):
    ruid = "cc" * 8
    journal.add(ruid, "content", {"source": "http://old", "tonie_model": "10-1", "live": True, "nocloud": False}, {})
    assert builder.before_us(ruid)["source"] == "http://old"
    for gone in ("lib://weg.taf", f"lib://{builder.config.TM_SUB}/build/x.taf", ""):
        with db.tx() as c:
            c.execute("DELETE FROM journal")
        journal.add(ruid, "content", {"source": gone, "tonie_model": "", "live": False, "nocloud": False}, {})
        assert builder.before_us(ruid) == {"source": "", "tonie_model": ""}


@pytest.mark.parametrize("why, tries", [(None, 2), (httpx.RemoteProtocolError("abgestürzt"), 1)])
def test_own_encoder_steps_in(cloud, monkeypatch, why, tries):
    done = []

    def broken(*a, **k):
        done.append("teddycloud")
        raise tc.TCError("geht nicht") from why
    monkeypatch.setattr(tc, "encode", broken)
    monkeypatch.setitem(compat.transfer.STATE, "library", True)
    monkeypatch.setattr(compat.taf, "encode", lambda *a: done.append("own"))
    for _ in range(3):
        compat.encode(["a"], "b", 1, lambda: True)
    assert done == ["teddycloud", "own"] * tries + ["own"] * (3 - tries)    # nach zwei Fehlern oder einem Absturz nicht noch einmal
    tc.STATE["version"] = "v0.7.2"
    assert compat.encoder() == "teddycloud"                             # neue Version, neuer Versuch


def test_broken_files_do_not_blame_teddycloud(cloud, monkeypatch):
    monkeypatch.setattr(tc, "encode", lambda *a, **k: (_ for _ in ()).throw(tc.TCError("x")))
    monkeypatch.setattr(compat.taf, "encode", lambda *a: (_ for _ in ()).throw(compat.taf.TafError("kaputt")))
    with pytest.raises(compat.taf.TafError):
        compat.encode(["a"], "b", 1, lambda: True)
    assert db.get_setting("encoder_failed") is None


def test_worker_survives_everything(monkeypatch):
    w = builder.Worker()
    monkeypatch.setattr(w, "step", lambda *a: (_ for _ in ()).throw(RuntimeError("Platte voll")))
    w.start()
    w.due[4711] = (0, False)
    with w.cv:
        w.cv.notify()
    for _ in range(100):
        if w.due.get(4711, (0,))[0] > 0:
            break
        __import__("time").sleep(0.02)
    assert w.is_alive() and w.due[4711][0] > 0 and w.current is None
    assert json.dumps(compat.status())
