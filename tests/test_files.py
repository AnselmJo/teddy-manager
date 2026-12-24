"""Eigene Dateien und Ordner: gleichzeitiges Erzeugen, Besitzer der Library, PIN-Sperre, Versionsvergleich."""
import os
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from fastapi import HTTPException

from app import categories, config, db, main, media, tc


def test_default_picture_made_by_two_at_once():
    path = os.path.join(config.IMG_DIR, "coin2-123456.webp")
    media.discard(path)
    with ThreadPoolExecutor(4) as ex:
        assert set(ex.map(lambda _: media.coin_image("#123456"), range(4))) == {"coin2-123456.webp"}
    assert os.path.getsize(path) > 1000
    assert not [f for f in os.listdir(config.IMG_DIR) if ".tmp" in f]


def test_folders_belong_to_the_library_owner(monkeypatch):
    """TeddyCloud mit PUID/PGID schreibt die TAF selbst in unseren Ordner."""
    owned = {}
    real = os.stat
    monkeypatch.setattr(media.os, "geteuid", lambda: 0)
    monkeypatch.setattr(media.os, "chown", lambda p, u, g: owned.__setitem__(p, (u, g)))
    monkeypatch.setattr(media.os, "stat", lambda p, *a, **k: SimpleNamespace(st_uid=1000, st_gid=1001, st_mode=real(p).st_mode)
                        if p == config.LIB_DIR else real(p, *a, **k))
    media.make_dir(config.BUILD_DIR)
    assert owned == {config.BUILD_DIR: (1000, 1001), config.TM_DIR: (1000, 1001)}
    owned.clear()
    media.make_dir(config.DATA_DIR)          # eigene Daten bleiben unberührt
    assert owned == {}


REQ = SimpleNamespace(url=SimpleNamespace(scheme="http"))


def test_pin_locks_after_five_wrong_tries():
    main.settings_pin(REQ, {"pin": "4711"})
    try:
        for _ in range(5):
            with pytest.raises(HTTPException) as e:
                main.auth(REQ, {"pin": "0000"})
            assert e.value.status_code == 403
        with pytest.raises(HTTPException) as e:      # jetzt hilft auch die richtige nicht sofort
            main.auth(REQ, {"pin": "4711"})
        assert e.value.status_code == 429
        main._pin_fails["until"] = 0
        assert main.auth(REQ, {"pin": "4711"}).status_code == 200 and main._pin_fails["n"] == 0
    finally:
        main.settings_pin(REQ, {"pin": ""})
        main._pin_fails.update(n=0, until=0.0)


@pytest.mark.parametrize("version,ok", [("v0.7.0", False), ("v0.7.1", True), ("v0.8.0", True), ("vX.X.X", True), (None, False)])
def test_version_check(monkeypatch, version, ok):
    monkeypatch.setitem(tc.STATE, "version", version)
    assert main._tc_at_least(0, 7, 1) is ok


def test_first_device_sets_the_language():
    """Ohne Vorgabe gilt die Browsersprache; auch die vorgeschlagenen Kategorien heißen dann so."""
    def settings():
        return TestClient(main.app, base_url="http://192.168.1.10:8090").get("/api/settings").json()
    before = [db.get_setting(k) for k in ("lang", "cats_seeded")]
    with db.tx() as c:
        c.execute("DELETE FROM categories")
    db.set_setting("lang", None)
    db.set_setting("cats_seeded", None)
    try:
        assert settings()["lang"] is None
        main.settings_lang({"lang": "en", "initial": True})
        main.settings_lang({"lang": "de", "initial": True})          # zweites Gerät ändert nichts mehr
        assert settings()["lang"] == "en"
        assert {c["name"] for c in categories.categories()} == {d[1] for d in categories.DEFAULTS}
        main.settings_lang({"lang": "de"})                           # ausdrücklich gewählt
        assert settings()["lang"] == "de"
    finally:
        with db.tx() as c:
            c.execute("DELETE FROM categories")
        for k, v in zip(("lang", "cats_seeded"), before):
            db.set_setting(k, v)
