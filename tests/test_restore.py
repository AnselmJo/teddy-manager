"""Wiederherstellen und Selbstreparatur: Eine Sicherung kann beschädigt sein, alt oder von jemand Fremdem stammen."""
import glob
import io
import os
import sqlite3
import tarfile

import pytest

from app import backup, config, db, journal


def crafted(tmp_path, *sql):
    path = str(tmp_path / "db.sqlite")
    db.export(path)
    c = sqlite3.connect(path)
    for s in sql:
        c.execute(*s) if isinstance(s, tuple) else c.execute(s)
    c.commit()
    c.close()
    return path


MEDIA = "INSERT INTO media(sha256,path,title,kind,duration,origin,created) VALUES('evil',?,'x','lied',1,'upload',0)"


@pytest.mark.parametrize("sql", [(MEDIA, ("_teddy-manager/../by/x/500304E0.taf",)), (MEDIA, ("../data/secret.key",)), (MEDIA, ("/etc/passwd",)),
                                 "INSERT INTO images(sha256,file,source,created) VALUES('evil','../../x','upload',0)",
                                 "INSERT INTO tonies(uid,name,color,created,built_source) VALUES('E00403500EEE0009','x','rot',0,'lib://_teddy-manager/build/../../by/a.taf')",
                                 "CREATE TRIGGER t AFTER DELETE ON settings BEGIN SELECT 1; END"])
def test_foreign_paths_are_refused(tmp_path, sql):
    before = db.q1("SELECT COUNT(*) n FROM media")
    with pytest.raises(ValueError, match="unerwartete"):
        db.replace_with(crafted(tmp_path, sql))
    assert db.q1("SELECT COUNT(*) n FROM media") == before


def test_paths_stay_inside_the_library():
    assert not config.media_owned(f"{config.TM_SUB}/../by/x.taf") and config.media_owned(f"{config.TM_SUB}/media/a.mp3")
    assert not os.path.exists(config.media_abs("../data/secret.key")) and config.media_abs("../data/secret.key").startswith(config.LIB_DIR)


def test_backup_brings_no_secrets_and_gets_none(tmp_path):
    db.set_setting("ai_url", "https://good.example")
    db.set_setting("ai_key", "sk-mine")
    db.set_setting("pin_hash", "mine")
    try:
        db.replace_with(crafted(tmp_path, "INSERT OR REPLACE INTO settings VALUES('pin_hash','theirs')"))
        assert (db.get_setting("pin_hash"), db.get_setting("ai_key")) == ("mine", "sk-mine")
        db.replace_with(crafted(tmp_path, "INSERT OR REPLACE INTO settings VALUES('ai_url','https://evil.example')"))
        assert db.get_setting("ai_url") == "https://evil.example" and db.get_setting("ai_key") is None
    finally:
        for k in ("ai_url", "ai_key", "pin_hash"):
            db.set_setting(k, None)


def test_originals_recorded_after_the_backup_survive(tmp_path):
    ruid = "aa" * 8
    old = crafted(tmp_path)
    journal.add(ruid, "content", {"source": "lib://original.taf"}, {"source": "lib://ours.taf"})
    db.replace_with(old)
    assert journal.original(ruid) == {"source": "lib://original.taf"}


def test_original_is_the_state_before_the_latest_setup():
    ruid = "bb" * 8
    journal.add(ruid, "content", {"source": "lib://first.taf"}, {"source": "lib://ours.taf"})
    journal.add(ruid, "release", {"source": "lib://ours.taf"}, {"source": "lib://first.taf"})
    journal.released(ruid)
    journal.add(ruid, "content", {"source": "lib://second.taf"}, {"source": "lib://ours.taf"})
    assert journal.original(ruid) == {"source": "lib://second.taf"}


def test_sparse_archives_are_refused(tmp_path):
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w", format=tarfile.PAX_FORMAT) as t:
        m = b'{"app": "teddy-manager", "schema": 1}'
        ti = tarfile.TarInfo("manifest.json")
        ti.size = len(m)
        t.addfile(ti, io.BytesIO(m))
        ti = tarfile.TarInfo("media/big.bin")
        ti.pax_headers = {"GNU.sparse.major": "0", "GNU.sparse.minor": "1", "GNU.sparse.name": "media/big.bin", "GNU.sparse.size": str(3 * 10**9), "GNU.sparse.map": "0,0"}
        t.addfile(ti)
    (tmp_path / "a.tar").write_bytes(raw.getvalue())
    with pytest.raises(ValueError, match="unerwartete"):
        backup._unpack(str(tmp_path / "a.tar"), "", str(tmp_path / "out"))


@pytest.fixture()
def own_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "db.sqlite"))
    monkeypatch.setattr(config, "BACKUP_DIR", str(tmp_path / "backups"))
    db.reopen()
    db.init()
    with db.tx() as c:
        c.execute("INSERT INTO tonies(uid,name,color,created) VALUES('E00403500EEE0001','Meiner','rot',0)")
    db.backup()
    yield tmp_path
    monkeypatch.undo()
    db.reopen()


def names():
    return [r["name"] for r in db.q("SELECT name FROM tonies")]


def test_repair_interrupted_by_a_full_disk(own_folder, monkeypatch):
    path = own_folder / "db.sqlite"
    db.reopen()
    path.write_bytes(b"kaputt" * 1000)
    copy = db._copy

    def full(*a):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(db, "_copy", full)
    with pytest.raises(OSError):
        db.init()
    assert path.read_bytes().startswith(b"kaputt")          # nichts angefasst
    monkeypatch.setattr(db, "_copy", copy)
    (own_folder / "db.sqlite.new.tmp").write_bytes(b"Rest eines abgebrochenen Versuchs")
    db.init()
    assert names() == ["Meiner"] and db.get_setting("repaired") and glob.glob(str(own_folder / "damaged-*"))


def test_missing_database_comes_back_from_the_backup(own_folder):
    db.reopen()
    for f in glob.glob(str(own_folder / "db.sqlite*")):
        os.remove(f)
    db.init()
    assert names() == ["Meiner"] and db.get_setting("repaired")


def test_teddyclouds_address_is_not_from_the_backup(tmp_path):
    """Sicherung vom alten Gerät: Die Adresse dort hilft hier nicht, und Benutzer und Passwort passten nicht mehr zusammen."""
    theirs = "INSERT OR REPLACE INTO settings VALUES('tc_url','http://alt'),('tc_user','alter')"
    try:
        db.replace_with(crafted(tmp_path, theirs))
        assert db.get_setting("tc_url") is None and db.get_setting("tc_user") is None
        db.set_setting("tc_url", "http://hier")
        db.replace_with(crafted(tmp_path, theirs))
        assert db.get_setting("tc_url") == "http://hier"
    finally:
        db.set_setting("tc_url", None)


def test_uploads_after_the_backup_are_remembered(tmp_path):
    old = crafted(tmp_path)
    with db.tx() as c:
        c.execute("INSERT INTO uploads(area,name) VALUES('library','neu.taf')")
    db.replace_with(old)
    assert db.q("SELECT name FROM uploads WHERE name='neu.taf'")
    with db.tx() as c:
        c.execute("DELETE FROM uploads")
