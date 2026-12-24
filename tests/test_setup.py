"""Einrichtungsprüfung und schnelle Antworten, wenn TeddyCloud weg ist."""
import os
import time

import pytest

from app import config, selftest, setup, tc, transfer


@pytest.fixture
def cloud(monkeypatch):
    """TeddyCloud, die (nur) den echten Ordner sieht."""
    monkeypatch.setitem(tc.STATE, "ok", True)
    monkeypatch.setitem(tc.STATE, "version", "v0.7.1")
    monkeypatch.setattr(tc, "ping", lambda: True)
    monkeypatch.setattr(tc, "tonies_json", lambda: b"[]")
    monkeypatch.setattr(tc, "file_index", lambda p, area="library": [{"name": n, "size": 1, "isDir": os.path.isdir(os.path.join(config.LIB_DIR + p, n))} for n in os.listdir(config.LIB_DIR + p)])
    monkeypatch.setitem(transfer.STATE, "library", None)
    monkeypatch.setattr(selftest, "encode_ok", lambda: True)
    monkeypatch.setattr(setup, "_pictures", lambda: (True, ""))
    monkeypatch.setattr(setup, "CHECKS", tuple((k, setup._pictures if k == "pictures" else f, n) for k, f, n in setup.CHECKS))


def result():
    return {c["key"]: c["ok"] for c in setup.check()}


def test_all_good(cloud):
    r = result()
    assert r["teddycloud"] and r["library"] and r["encode"] and r["pictures"]
    assert transfer.STATE["library"] is True


def test_folder_that_is_not_shared(cloud, monkeypatch):
    """Kein Fehler: Dann wird hochgeladen."""
    monkeypatch.setattr(tc, "file_index", lambda p, area="library": [{"name": "etwas anderes.taf", "size": 1}])
    assert {c["key"]: c["info"] for c in setup.check()}["library"] == "upload" and transfer.STATE["library"] is False

    def missing(*a):
        raise tc.TCError("HTTP 404")
    monkeypatch.setattr(tc, "file_index", missing)
    assert result()["library"] is False                     # Die Bibliothek selbst gibt es immer


def test_teddycloud_away(cloud, monkeypatch):
    monkeypatch.setitem(tc.STATE, "ok", False)
    monkeypatch.setitem(tc.STATE, "error", "weg")
    r = setup.check()
    assert r[0] == {"key": "teddycloud", "ok": False, "info": "weg"} and [c["ok"] for c in r[1:4]] == [None] * 3


def test_no_waiting_when_known_to_be_away(monkeypatch):
    monkeypatch.setattr(config, "TC_URL", "http://127.0.0.1:9")
    tc._reset_client()
    try:
        monkeypatch.setitem(tc.STATE, "ok", False)
        start = time.time()
        with pytest.raises(tc.TCError):
            tc.tag_index()
        assert time.time() - start < 0.4       # ein Versuch, keine Pausen
    finally:
        tc._reset_client()
