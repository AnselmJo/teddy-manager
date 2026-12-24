"""Gespeicherte Geheimnisse, Sicherungen mit Passwort und das Zertifikat fürs Heimnetz."""
import io
import os
import ssl
import tarfile
import time

import pytest

from app import backup, config, db, tls, vault


def test_secrets_are_not_readable_in_the_database():
    db.set_setting("tc_pass", "streng-geheim")
    raw = db.q1("SELECT value FROM settings WHERE key='tc_pass'")["value"]
    assert "geheim" not in raw and db.get_setting("tc_pass") == "streng-geheim"
    assert os.stat(vault.KEY_PATH).st_mode & 0o077 == 0
    db.set_setting("tc_pass", None)


def test_old_plain_secrets_are_encrypted_on_start():
    with db.tx() as c:
        c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('ai_key','klartext')")
    db.init()
    assert db.q1("SELECT value FROM settings WHERE key='ai_key'")["value"].startswith(vault.MARK)
    assert db.get_setting("ai_key") == "klartext"
    db.set_setting("ai_key", None)


def test_lost_key_means_empty_not_broken(monkeypatch, tmp_path):
    db.set_setting("tc_pass", "x")
    monkeypatch.setattr(vault, "KEY_PATH", str(tmp_path / "other.key"))
    assert db.get_setting("tc_pass") is None and db.get_setting("tc_pass", "") == ""
    monkeypatch.undo()
    db.set_setting("tc_pass", None)


@pytest.mark.parametrize("size", [0, 1, vault.CHUNK - 1, vault.CHUNK, vault.CHUNK + 1, 3 * vault.CHUNK])
def test_encrypted_file_round_trip(tmp_path, size):
    data, p = os.urandom(size), tmp_path / "x"
    p.write_bytes(b"".join(vault.encrypt([data[i:i + 70000] for i in range(0, size, 70000)], "passwort")))
    assert b"".join(vault.decrypt(str(p), "passwort")) == data


def test_changed_or_shortened_files_are_refused(tmp_path):
    p = tmp_path / "x"
    good = b"".join(vault.encrypt([os.urandom(3 * vault.CHUNK)], "passwort"))
    head, block = len(vault.MAGIC) + 16, vault.CHUNK + 16
    swapped = good[:head] + good[head + block:head + 2 * block] + good[head:head + block] + good[head + 2 * block:]
    for bad in (good[:-1], good[:head + block], good[:5000] + b"x" + good[5001:], swapped):
        p.write_bytes(bad)
        with pytest.raises(vault.WrongPassword):
            list(vault.decrypt(str(p), "passwort"))
    p.write_bytes(good)
    with pytest.raises(vault.WrongPassword):
        list(vault.decrypt(str(p), "Passwort"))


@pytest.fixture()
def filled(monkeypatch):
    monkeypatch.setattr(backup.builder.worker, "mark_all", lambda *a, **k: None)
    path = f"{config.TM_SUB}/media/lieder/umzug.opus"
    os.makedirs(os.path.dirname(config.media_abs(path)), exist_ok=True)
    with open(config.media_abs(path), "wb") as f:
        f.write(b"ton" * 1000)
    with open(os.path.join(config.IMG_DIR, "umzug.jpg"), "wb") as f:
        f.write(b"bild")
    with db.tx() as c:
        c.execute("INSERT INTO images(sha256,file,source,created) VALUES('umzug','umzug.jpg','upload',0)")
        c.execute("INSERT INTO media(kind,title,artist,duration,path,orig_name,sha256,created) VALUES('lied','Umzug','',1,?,'x','umzug',0)", (path,))
        c.execute("INSERT INTO tonies(uid,name,color,created) VALUES('E004035000BAC001','Umzugstonie','blau',0)")
    db.set_setting("tc_pass", "geheim")
    yield path
    with db.tx() as c:
        for t in ("images", "media"):
            c.execute(f"DELETE FROM {t} WHERE sha256='umzug'")
        c.execute("DELETE FROM tonies WHERE uid='E004035000BAC001'")
    for k in ("tc_pass", "pin_hash"):
        db.set_setting(k, None)


def test_backup_and_restore(filled, tmp_path):
    p = tmp_path / "b.tmb"
    p.write_bytes(b"".join(backup.create("0.2.0", "passwort", with_media=True)))
    assert b"Umzug" not in p.read_bytes() and b"geheim" not in p.read_bytes()
    with db.tx() as c:
        c.execute("DELETE FROM tonies")
        c.execute("DELETE FROM media WHERE sha256='umzug'")
    db.set_setting("tc_pass", "anders")
    for f in (config.media_abs(filled), os.path.join(config.IMG_DIR, "umzug.jpg")):
        os.remove(f)
    with pytest.raises(vault.WrongPassword):
        backup.restore(str(p), "falsch")
    assert not db.q("SELECT * FROM tonies")                 # falsches Passwort ändert nichts
    r = backup.restore(str(p), "passwort")
    assert r["tonies"] == 1 and db.q1("SELECT name FROM tonies")["name"] == "Umzugstonie"
    assert open(config.media_abs(filled), "rb").read() == b"ton" * 1000 and os.path.exists(os.path.join(config.IMG_DIR, "umzug.jpg"))
    assert db.get_setting("tc_pass") == "anders"            # Zugangsdaten bleiben die dieses Geräts


def test_backup_has_no_secrets_and_restoring_keeps_the_pin(filled, tmp_path):
    p = tmp_path / "b.tar"
    p.write_bytes(b"".join(backup.create("0.2.0", "")))
    assert b"geheim" not in p.read_bytes()
    with tarfile.open(p) as t:
        assert "db.sqlite" in t.getnames() and not any(n.startswith("media/") for n in t.getnames())
    db.set_setting("pin_hash", "abc")
    backup.restore(str(p))
    assert db.get_setting("pin_hash") == "abc" and db.get_setting("tc_pass") == "geheim"


def test_old_export_can_still_be_restored(filled, tmp_path):
    p = tmp_path / "alt.sqlite"
    db.export(str(p))
    assert backup.restore(str(p))["tonies"] >= 1


def _tar(tmp_path, *entries, schema=1):
    import json
    p = tmp_path / "evil.tar"
    with tarfile.open(p, "w") as t:
        for name, data in (("manifest.json", json.dumps({"app": "teddy-manager", "schema": schema}).encode()), *entries):
            ti = tarfile.TarInfo(name)
            if data is None:
                ti.type, ti.linkname = tarfile.SYMTYPE, "/etc/passwd"
                t.addfile(ti)
            else:
                ti.size = len(data)
                t.addfile(ti, io.BytesIO(data))
    return str(p)


@pytest.mark.parametrize("entry", [("../x", b"1"), ("images/../../x", b"1"), ("/etc/x", b"1"), ("images/x", None), ("media/a/../../x", b"1"),
                                   ("andere.txt", b"1"), ("db.sqlite", b"kein sqlite")])
def test_crafted_archives_are_refused(tmp_path, entry):
    before = db.q("SELECT COUNT(*) n FROM tonies")
    with pytest.raises(ValueError):
        backup.restore(_tar(tmp_path, entry))
    assert db.q("SELECT COUNT(*) n FROM tonies") == before


def test_newer_backup_and_foreign_files_are_refused(tmp_path):
    with pytest.raises(ValueError, match="neueren Version"):
        backup.restore(_tar(tmp_path, schema=999))
    p = tmp_path / "bild.jpg"
    p.write_bytes(os.urandom(5000))
    with pytest.raises(ValueError):
        backup.restore(str(p))


def test_damaged_database_is_replaced_by_the_last_good_backup(filled):
    db.backup()
    db.reopen()
    with open(config.DB_PATH, "r+b") as f:
        f.seek(0)
        f.write(os.urandom(8192))
    for s in ("-wal", "-shm"):
        if os.path.exists(config.DB_PATH + s):
            os.remove(config.DB_PATH + s)
    db.init()
    assert db.q1("SELECT name FROM tonies WHERE uid='E004035000BAC001'") and "db-" in db.get_setting("repaired")
    db.set_setting("repaired", None)
    assert any(n.startswith("damaged-") for n in os.listdir(config.DATA_DIR))


# ---------------------------------------------------------------- Zertifikat

@pytest.fixture()
def certs(monkeypatch, tmp_path):
    monkeypatch.setattr(tls, "DIR", str(tmp_path / "tls"))
    monkeypatch.setattr(tls, "CA", str(tmp_path / "tls" / "ca.pem"))
    monkeypatch.setattr(tls, "CERT", str(tmp_path / "tls" / "server.pem"))
    monkeypatch.setitem(tls._context, "ctx", None)


def handshake(name, server, tmp_path):
    ca = tmp_path / "root.pem"
    ca.write_text(ssl.DER_cert_to_PEM_cert(tls.ca_der()))
    client = ssl.create_default_context(cafile=str(ca))
    a, b, c, d = ssl.MemoryBIO(), ssl.MemoryBIO(), ssl.MemoryBIO(), ssl.MemoryBIO()
    cl, sv = client.wrap_bio(a, b, server_hostname=name), server.wrap_bio(c, d, server_side=True)
    for _ in range(4):
        for side, out, into in ((cl, b, c), (sv, d, a)):
            try:
                side.do_handshake()
            except ssl.SSLWantReadError:
                pass
            into.write(out.read())
    return cl.getpeercert()


def test_phone_that_trusts_the_root_can_connect(certs, tmp_path):
    server = tls.context()
    assert not tls.covers("192.168.1.20")
    assert tls.ensure("192.168.1.20:8090") and tls.covers("192.168.1.20")
    assert handshake("192.168.1.20", server, tmp_path)          # ohne Neustart gültig
    with pytest.raises(ssl.SSLCertVerificationError):
        handshake("192.168.1.99", server, tmp_path)
    assert not tls.ensure("192.168.1.20")                       # nichts Neues -> kein neues Zertifikat


def test_root_is_limited_to_the_home_network(certs):
    tls.ensure("raspberrypi")
    ca, _ = tls._load(tls.CA)
    assert tls._covered(ca, "raspberrypi") and tls._covered(ca, "teddy.fritz.box") and tls._covered(ca, "fd00::5")
    for host in ("example.com", "8.8.8.8", "2001:db8::1", "evil-raspberrypi.com"):
        assert not tls._covered(ca, host)
        tls.ensure(host)
        assert not tls.covers(host)
    assert os.stat(tls.CA).st_mode & 0o077 == 0


def test_certificate_is_renewed_in_time(certs, monkeypatch):
    tls.ensure("10.0.0.5")
    first = tls.status()["until"]
    real = tls._now
    monkeypatch.setattr(tls, "_now", lambda: real() + tls.dt.timedelta(days=380))
    tls.refresh()
    assert tls.status()["until"] > first and tls.covers("10.0.0.5")
    assert first - time.time() < 398 * 86400


def test_ios_profile(certs):
    import plistlib
    tls.ensure()
    p = plistlib.loads(tls.ios_profile())
    assert p["PayloadContent"][0]["PayloadContent"] == tls.ca_der()


@pytest.mark.parametrize("password", ["", "passwort"])
def test_no_backup_contains_secrets(filled, tmp_path, password):
    db.set_setting("pin_hash", "geheimer-hash")
    p = tmp_path / "b"
    p.write_bytes(b"".join(backup.create("0.2.0", password)))
    plain = b"".join(vault.decrypt(str(p), password)) if password else p.read_bytes()
    assert b"SQLite format 3" in plain and b"Umzug" in plain
    for secret in (b"geheim", b"geheimer-hash", vault.MARK.encode(), db.get_setting("secret", "-kein-").encode()):
        assert secret not in plain
