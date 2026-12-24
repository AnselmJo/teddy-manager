"""Sicherung herunterladen und wiederherstellen: Datenbank, Bilder und auf Wunsch die eigenen Aufnahmen und Lieder.

Eine Sicherung ist ein tar-Archiv, mit Passwort verschlüsselt (vault). Die gebauten Tonies fehlen absichtlich – sie entstehen nach
dem Wiederherstellen von selbst neu.
"""
import json
import logging
import os
import re
import shutil
import sqlite3
import tarfile
import tempfile
import time

from . import builder, config, db, media, vault

log = logging.getLogger("backup")
CHUNK = 1 << 20
IMAGE = re.compile(r"images/[A-Za-z0-9][A-Za-z0-9._-]{0,120}")
MEDIA = re.compile(r"media/(?:[^/\\\x00-\x1f]{1,200}/){0,6}[^/\\\x00-\x1f]{1,200}")


def _files(with_media):
    """(Name im Archiv, Pfad)"""
    for r in db.q("SELECT file FROM images WHERE deleted_at IS NULL"):
        yield "images/" + r["file"], os.path.join(config.IMG_DIR, r["file"])
    if with_media:
        for r in db.q("SELECT DISTINCT path FROM media WHERE deleted_at IS NULL"):
            if config.media_owned(r["path"]):
                yield "media/" + r["path"][len(config.TM_SUB) + 1:], config.media_abs(r["path"])


def size():
    """Ungefähre Größe in Byte, ohne und mit Liedern."""
    small = os.path.getsize(config.DB_PATH) + sum(os.path.getsize(p) for _, p in _files(False) if os.path.isfile(p))
    songs = {p for n, p in _files(True) if n.startswith("media/")}
    return small, small + sum(os.path.getsize(p) for p in songs if os.path.isfile(p))


def _entry(name, length):
    ti = tarfile.TarInfo(name)
    ti.size, ti.mtime, ti.mode = length, int(time.time()), 0o600
    return ti.tobuf(tarfile.PAX_FORMAT)


def _pack(database, version, with_media):
    meta = json.dumps({"app": "teddy-manager", "version": version, "schema": db.SCHEMA_VERSION, "created": time.time(),
                       "folder": config.TM_SUB, "media": with_media}).encode()
    yield _entry("manifest.json", len(meta)) + meta + bytes(-len(meta) % 512)
    for name, path in [("db.sqlite", database), *_files(with_media)]:
        try:
            f = open(path, "rb")
        except OSError as e:
            log.warning("Fehlt in der Sicherung: %s (%s)", name, e)
            continue
        with f:
            length = left = os.fstat(f.fileno()).st_size
            yield _entry(name, length)
            while left:
                data = f.read(min(CHUNK, left)) or bytes(min(CHUNK, left))
                left -= len(data)
                yield data
            yield bytes(-length % 512)
    yield bytes(1024)


def create(version, password, with_media=False):
    """-> Bytes-Strom. PIN, Passwörter und Schlüssel sind nie enthalten (db.export)."""
    fd, tmp = tempfile.mkstemp(suffix=".sqlite", dir=config.DATA_DIR)
    os.close(fd)
    try:
        db.export(tmp)
        stream = _pack(tmp, version, with_media)
        yield from (vault.encrypt(stream, password) if password else stream)
    finally:
        media.discard(tmp)


class _Reader:
    """Datei-ähnlich über einen Strom von Blöcken (für tarfile im Strom-Modus)."""
    def __init__(self, chunks):
        self.chunks, self.buf = iter(chunks), b""

    def read(self, n):
        while len(self.buf) < n:
            c = next(self.chunks, None)
            if c is None:
                break
            self.buf += c
        out, self.buf = self.buf[:n], self.buf[n:]
        return out


def _raw(path):
    with open(path, "rb") as f:
        yield from iter(lambda: f.read(CHUNK), b"")


def _unpack(path, password, folder):
    """Nur erwartete Namen, nur echte Dateien. -> manifest"""
    chunks = vault.decrypt(path, password) if vault.is_encrypted(path) else _raw(path)
    manifest = None
    try:
        with tarfile.open(fileobj=_Reader(chunks), mode="r|") as tar:
            for ti in tar:
                parts = ti.name.split("/")
                if not ti.isreg() or ti.issparse() or ".." in parts or "." in parts:
                    raise ValueError("Die Sicherung enthält unerwartete Dateien.")
                if ti.name == "manifest.json":
                    manifest = json.loads(tar.extractfile(ti).read(100_000))
                    if manifest.get("app") != "teddy-manager":
                        raise ValueError("Keine Sicherung des Teddy Managers.")
                    if manifest["schema"] > db.SCHEMA_VERSION:
                        raise ValueError("Die Sicherung stammt von einer neueren Version. Bitte zuerst den Teddy Manager aktualisieren.")
                elif manifest and (ti.name == "db.sqlite" or IMAGE.fullmatch(ti.name) or MEDIA.fullmatch(ti.name)):
                    target = os.path.join(folder, *parts)
                    os.makedirs(os.path.dirname(target), exist_ok=True)
                    with open(target, "wb") as out:
                        shutil.copyfileobj(tar.extractfile(ti), out, CHUNK)
                else:
                    raise ValueError("Die Sicherung enthält unerwartete Dateien.")
    except tarfile.TarError as e:
        raise ValueError("Keine Sicherung des Teddy Managers.") from e
    if not manifest or not os.path.isfile(os.path.join(folder, "db.sqlite")):
        raise ValueError("Keine Sicherung des Teddy Managers.")
    return manifest


def _old_export(path, folder):
    """Sicherungen bis 0.1.x waren nur die Datenbank."""
    with open(path, "rb") as f:
        if f.read(15) != b"SQLite format 3":
            return None
    shutil.copyfile(path, os.path.join(folder, "db.sqlite"))
    c = sqlite3.connect(os.path.join(folder, "db.sqlite"))
    try:
        tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    except sqlite3.DatabaseError:
        tables = set()
    finally:
        c.close()
    if not {"tonies", "media", "playlist"} <= tables:
        raise ValueError("Keine Sicherung des Teddy Managers.")
    return {"folder": config.TM_SUB, "media": False}


def restore(path, password=""):
    """-> {tonies, media, missing}: missing = Titel, deren Datei nicht (mehr) da ist."""
    with tempfile.TemporaryDirectory(dir=config.TM_DIR) as folder:      # gleiche Platte wie das Ziel: verschieben statt kopieren
        manifest = _old_export(path, folder) or _unpack(path, password, folder)
        kept = db.replace_with(os.path.join(folder, "db.sqlite"))
        for sub, target in (("images", config.IMG_DIR), ("media", config.TM_DIR)):
            for root, _, names in os.walk(os.path.join(folder, sub)):
                for name in names:
                    rel = os.path.relpath(os.path.join(root, name), os.path.join(folder, sub))
                    dst = os.path.join(target, rel)
                    if not os.path.exists(dst):
                        media.make_dir(os.path.dirname(dst))
                        shutil.move(os.path.join(root, name), dst)
                        os.chmod(dst, 0o644)
    old = str(manifest.get("folder") or config.TM_SUB)
    if old != config.TM_SUB:            # anderer Ordnername auf dem alten Gerät
        with db.tx() as c:
            c.execute("UPDATE media SET path=? || substr(path, ?) WHERE path LIKE ? ESCAPE '!'",
                      (config.TM_SUB, len(old) + 1, old.replace("!", "!!").replace("%", "!%").replace("_", "!_") + "/%"))
    missing = [m["title"] for m in db.q("SELECT title, path FROM media WHERE deleted_at IS NULL")
               if not os.path.exists(config.media_abs(m["path"]))]
    log.info("Sicherung wiederhergestellt (vorheriger Stand: %s), %d Dateien fehlen", os.path.basename(kept), len(missing))
    builder.worker.mark_all(2, force=True)
    return {"tonies": db.q1("SELECT COUNT(*) n FROM tonies WHERE deleted_at IS NULL")["n"],
            "media": db.q1("SELECT COUNT(*) n FROM media WHERE deleted_at IS NULL")["n"], "missing": len(missing), "titles": missing[:20]}
