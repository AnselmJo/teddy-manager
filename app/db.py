import glob
import json
import logging
import os
import re
import sqlite3
import threading
import time
from contextlib import contextmanager

from . import config, vault

log = logging.getLogger("db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS images(
  id INTEGER PRIMARY KEY,
  sha256 TEXT UNIQUE NOT NULL,
  file TEXT NOT NULL,
  source TEXT NOT NULL,           -- upload | cover | teddycloud | logo
  label TEXT NOT NULL DEFAULT '',
  created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS media(
  id INTEGER PRIMARY KEY,
  kind TEXT NOT NULL,
  title TEXT NOT NULL,
  artist TEXT NOT NULL DEFAULT '',
  duration REAL NOT NULL DEFAULT 0,
  path TEXT NOT NULL,             -- relativ zur Library (eigene Dateien unter _teddy-manager/)
  orig_name TEXT NOT NULL DEFAULT '',
  sha256 TEXT UNIQUE NOT NULL,
  cover_id INTEGER REFERENCES images(id) ON DELETE SET NULL,
  created REAL NOT NULL,
  deleted_at REAL
);
CREATE TABLE IF NOT EXISTS stations(
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  url TEXT NOT NULL,
  image_id INTEGER REFERENCES images(id) ON DELETE SET NULL,
  created REAL NOT NULL,
  deleted_at REAL
);
CREATE TABLE IF NOT EXISTS tonies(
  id INTEGER PRIMARY KEY,
  uid TEXT UNIQUE NOT NULL,       -- z. B. E0040350XXXXXXXX (wie TeddyCloud, ohne Doppelpunkte)
  name TEXT NOT NULL,
  color TEXT NOT NULL,
  image_id INTEGER REFERENCES images(id) ON DELETE SET NULL,
  mode TEXT NOT NULL DEFAULT 'playlist',   -- playlist | radio
  station_id INTEGER REFERENCES stations(id) ON DELETE SET NULL,
  loudnorm INTEGER NOT NULL DEFAULT 1,
  created REAL NOT NULL,
  deleted_at REAL,
  status TEXT NOT NULL DEFAULT 'pending',  -- ok | empty | queued | building | error | pending
  status_msg TEXT NOT NULL DEFAULT '',
  status_at REAL,
  built_key TEXT,
  built_source TEXT,
  built_audio_id INTEGER,
  built_hash TEXT,
  built_seconds TEXT,
  applied_key TEXT,
  hint_until REAL
);
CREATE TABLE IF NOT EXISTS playlist(
  tonie_id INTEGER NOT NULL REFERENCES tonies(id) ON DELETE CASCADE,
  pos INTEGER NOT NULL,
  media_id INTEGER NOT NULL REFERENCES media(id) ON DELETE CASCADE,
  PRIMARY KEY(tonie_id, pos)
);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS uploads(area TEXT NOT NULL, name TEXT NOT NULL, PRIMARY KEY(area, name));
"""


def connect():
    c = sqlite3.connect(config.DB_PATH, timeout=30)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    c.execute("PRAGMA synchronous=NORMAL")      # mit WAL sicher gegen Beschädigung und schont die SD-Karte
    return c


_local = threading.local()
_generation = [0]       # steigt, wenn die Datei ausgetauscht wurde (Wiederherstellen) -> Leseverbindungen neu öffnen


def _reader():
    """Eine Leseverbindung je Thread. Eine Verbindung je Abfrage kostete bei großen Bibliotheken Sekunden."""
    c = getattr(_local, "c", None)
    if c is None or _local.generation != _generation[0]:
        if c is not None:
            c.close()
        c = connect()
        c.isolation_level = None
        c.execute("PRAGMA query_only=ON")
        _local.c, _local.generation = c, _generation[0]
    return c


def reopen():
    _generation[0] += 1


def generation():
    return _generation[0]


@contextmanager
def tx():
    c = connect()
    try:
        yield c
        c.commit()
    except BaseException:
        c.rollback()
        raise
    finally:
        c.close()


def q(sql, args=()):
    """Lesen (Schreiben immer über tx)."""
    return [dict(r) for r in _reader().execute(sql, args).fetchall()]


def q1(sql, args=()):
    rows = q(sql, args)
    return rows[0] if rows else None


# Spalten, die nach v1.0 dazugekommen sind: (Tabelle, Spalte, Definition)
MIGRATIONS = [
    ("images", "deleted_at", "REAL"),
    ("media", "album", "TEXT NOT NULL DEFAULT ''"),        # mehrteilige Geschichte: Name der Gruppe
    ("media", "album_pos", "INTEGER NOT NULL DEFAULT 0"),
    ("media", "chapters", "TEXT NOT NULL DEFAULT ''"),     # JSON [{title,start,end}] bei Dateien mit Kapiteln
    ("media", "clip_start", "REAL"),                       # Ausschnitt (z. B. ein Kapitel eines Tonies)
    ("media", "clip_end", "REAL"),
    ("media", "origin", "TEXT NOT NULL DEFAULT 'upload'"), # upload | library | tonie | youtube
    # Import per Link (YouTube / YouTube Music)
    ("media", "source_url", "TEXT NOT NULL DEFAULT ''"),
    ("media", "video_id", "TEXT NOT NULL DEFAULT ''"),     # tatsächlich geladene Video-ID
    ("media", "alt_video_id", "TEXT NOT NULL DEFAULT ''"), # andere Version (Musikvideo <-> Song)
    ("media", "version", "TEXT NOT NULL DEFAULT ''"),      # song | video
    ("media", "cuts", "TEXT NOT NULL DEFAULT ''"),         # JSON [[start,end,herkunft]] – wird beim Bauen entfernt
    ("media", "auto_cuts", "TEXT NOT NULL DEFAULT ''"),    # automatische Vorschläge (zum Zurücksetzen)
    ("media", "loudness", "TEXT NOT NULL DEFAULT ''"),     # loudnorm-Messung (1. Durchlauf)
    ("media", "source_chapters", "TEXT NOT NULL DEFAULT ''"),  # Kapitel der Quelle (zum Aufteilen)
    ("media", "is_new", "INTEGER NOT NULL DEFAULT 0"),     # erscheint im Bereich „Neu“
    ("tonies", "archived", "INTEGER NOT NULL DEFAULT 0"),
    # Einschlafmodus: über sleep_minutes leiser bis sleep_end_pct %, optional danach Stopp / Playlist wiederholen
    ("tonies", "sleep_mode", "INTEGER NOT NULL DEFAULT 0"),
    ("tonies", "sleep_minutes", "INTEGER NOT NULL DEFAULT 30"),
    ("tonies", "sleep_end_pct", "INTEGER NOT NULL DEFAULT 30"),
    ("tonies", "sleep_stop", "INTEGER NOT NULL DEFAULT 1"),
    ("tonies", "sleep_repeat", "INTEGER NOT NULL DEFAULT 1"),
    ("tonies", "hold", "INTEGER NOT NULL DEFAULT 0"),
    ("tonies", "built_at", "REAL"),                         # Zeitpunkt des letzten Builds (für „Box hat aktuellen Stand“)      # Entwurf: Playlist-Änderungen erst nach „Auf Tonie laden“ bauen
    # Podcasts
    ("media", "podcast_id", "INTEGER"),
    ("media", "guid", "TEXT NOT NULL DEFAULT ''"),
    ("media", "published", "REAL"),
    # Kategorien (Schlaflieder, Weihnachten …): automatisch eingeordnet, von Hand änderbar
    ("media", "cat_at", "REAL"),                             # Zeitpunkt der automatischen Einordnung (NULL = offen)
    ("media", "cat_manual", "INTEGER NOT NULL DEFAULT 0"),   # 1 = von Hand gesetzt, Automatik lässt den Titel in Ruhe
    ("media", "ai_at", "REAL"),                              # Zeitpunkt, zu dem eine KI den Titel bewertet hat
    ("tag_events", "box", "TEXT"),
    ("tonies", "sent_hash", "TEXT NOT NULL DEFAULT ''"),     # Stand, den TeddyCloud nachweislich hat (transfer.py)
    ("tonies", "category_id", "INTEGER"),                    # Thema des Tonies (Vorauswahl beim Hinzufügen)
]

EXTRA_SCHEMA = """
CREATE TABLE IF NOT EXISTS hidden_tags(uid TEXT PRIMARY KEY, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS box_cache(uid TEXT NOT NULL, audio_id INTEGER NOT NULL, ts REAL NOT NULL, PRIMARY KEY(uid, audio_id));
CREATE TABLE IF NOT EXISTS tag_events(id INTEGER PRIMARY KEY, ruid TEXT NOT NULL, ts REAL NOT NULL, kind TEXT NOT NULL, box TEXT);
CREATE INDEX IF NOT EXISTS tag_events_ts ON tag_events(ts);
CREATE TABLE IF NOT EXISTS podcasts(
  id INTEGER PRIMARY KEY,
  title TEXT NOT NULL,
  author TEXT NOT NULL DEFAULT '',
  feed_url TEXT UNIQUE NOT NULL,
  image_id INTEGER REFERENCES images(id) ON DELETE SET NULL,
  tonie_id INTEGER REFERENCES tonies(id) ON DELETE SET NULL,   -- Tonie, dessen Playlist das Abo verwaltet
  keep INTEGER NOT NULL DEFAULT 10,                             -- so viele neueste Folgen
  newest_first INTEGER NOT NULL DEFAULT 1,
  status TEXT NOT NULL DEFAULT '',
  error TEXT NOT NULL DEFAULT '',
  last_check REAL,
  created REAL NOT NULL,
  deleted_at REAL
);
CREATE TABLE IF NOT EXISTS categories(
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  color TEXT NOT NULL,
  words TEXT NOT NULL DEFAULT '',  -- Stichwörter, durch Komma getrennt
  pos INTEGER NOT NULL DEFAULT 0,
  created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS media_categories(
  media_id INTEGER NOT NULL REFERENCES media(id) ON DELETE CASCADE,
  category_id INTEGER NOT NULL REFERENCES categories(id) ON DELETE CASCADE,
  source TEXT NOT NULL,            -- rule | ai | manual
  PRIMARY KEY(media_id, category_id)
);
CREATE TABLE IF NOT EXISTS import_jobs(
  id INTEGER PRIMARY KEY,
  kind TEXT NOT NULL,              -- video | playlist
  ref TEXT NOT NULL,               -- Video-ID, Playlist-ID oder Album-Browse-ID
  url TEXT NOT NULL,
  music INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL,            -- queued | running | confirm | done | error | cancelled
  step TEXT NOT NULL DEFAULT '',
  attempts INTEGER NOT NULL DEFAULT 0,
  next_at REAL NOT NULL DEFAULT 0,
  error TEXT NOT NULL DEFAULT '',
  media_id INTEGER,
  payload TEXT NOT NULL DEFAULT '',
  parent_id INTEGER,
  created REAL NOT NULL,
  updated REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS journal(
  id INTEGER PRIMARY KEY,
  ts REAL NOT NULL,
  ruid TEXT NOT NULL,              -- betroffene Figur
  action TEXT NOT NULL,            -- content | release | undo
  before TEXT NOT NULL,            -- JSON: Zustand in TeddyCloud davor (source, tonie_model, live, nocloud)
  after TEXT NOT NULL,
  first INTEGER NOT NULL DEFAULT 0 -- 1 = Zustand, bevor der Teddy Manager die Figur zum ersten Mal geändert hat
);
CREATE TABLE IF NOT EXISTS notices(
  id INTEGER PRIMARY KEY,
  ts REAL NOT NULL,
  kind TEXT NOT NULL,              -- Schlüssel aus watch.KINDS
  info TEXT NOT NULL DEFAULT '',
  resolved INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS journal_ruid ON journal(ruid, id);
CREATE INDEX IF NOT EXISTS tag_events_ruid ON tag_events(ruid, ts);
CREATE INDEX IF NOT EXISTS playlist_media ON playlist(media_id);
"""

# Steigt mit jeder Änderung an Tabellen. Vor einer Umstellung wird gesichert (update.sh rollt nur das Programm zurück).
SCHEMA_VERSION = 2


def _healthy(path):
    """Datei lesbar und in sich stimmig? (quick_check dauert auch auf dem Raspberry Pi unter einer Sekunde)"""
    try:
        c = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=30)
        try:
            return c.execute("PRAGMA quick_check(1)").fetchone()[0] == "ok"
        finally:
            c.close()
    except sqlite3.DatabaseError:
        return False


def backups():
    """Sicherungen, neueste zuerst."""
    return sorted(glob.glob(os.path.join(config.BACKUP_DIR, "*.sqlite")), key=os.path.getmtime, reverse=True)


def _repair():
    """Beschädigte Datenbank (Stromausfall, SD-Karte) durch die letzte gute Sicherung ersetzen. Die beschädigte Datei bleibt liegen."""
    if _healthy(config.DB_PATH) if os.path.exists(config.DB_PATH) else not backups():
        return None                 # in Ordnung oder ganz neu. Fehlt sie trotz Sicherungen, wurde eine Reparatur unterbrochen
    stamp = time.strftime("%Y%m%d-%H%M%S")
    good, fresh = next((b for b in backups() if _healthy(b)), None), config.DB_PATH + ".new"
    if good:
        _copy(good, fresh)          # erst die Kopie, dann der Tausch: Ist die Platte voll, bleibt alles, wie es ist
    for suffix in ("", "-wal", "-shm"):
        if os.path.exists(config.DB_PATH + suffix):
            os.replace(config.DB_PATH + suffix, os.path.join(config.DATA_DIR, f"damaged-{stamp}.sqlite{suffix}"))
    if good:
        os.replace(fresh, config.DB_PATH)
    log.error("Datenbank beschädigt (gesichert als damaged-%s.sqlite), wiederhergestellt aus: %s", stamp, good or "– keine Sicherung –")
    return {"ts": time.time(), "from": os.path.basename(good) if good else ""}


def _copy(source, target):
    """Konsistente Kopie über die SQLite-Sicherung, erst am Ende unter dem richtigen Namen."""
    for suffix in ("", "-journal", "-wal", "-shm"):     # Rest eines abgebrochenen Versuchs
        if os.path.exists(target + ".tmp" + suffix):
            os.remove(target + ".tmp" + suffix)
    src, dst = sqlite3.connect(source, timeout=30), sqlite3.connect(target + ".tmp")
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    os.replace(target + ".tmp", target)


def init():
    os.makedirs(config.DATA_DIR, exist_ok=True)
    os.makedirs(config.BACKUP_DIR, exist_ok=True)
    repaired = _repair()
    existed = os.path.exists(config.DB_PATH)
    c = connect()
    version = c.execute("PRAGMA user_version").fetchone()[0]
    if existed and version < SCHEMA_VERSION and c.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone():
        _copy(config.DB_PATH, os.path.join(config.BACKUP_DIR, f"schema{version}-{time.strftime('%Y%m%d-%H%M%S')}.sqlite"))
    if version > SCHEMA_VERSION:        # nach einem Rückschritt; Spalten kommen nur dazu, ältere Versionen laufen damit weiter
        log.warning("Datenbank stammt von einer neueren Version (%s > %s)", version, SCHEMA_VERSION)
    c.execute("PRAGMA journal_mode=WAL")
    c.executescript(SCHEMA)
    for table, col, decl in MIGRATIONS:
        if table in {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")} and \
                col not in {r["name"] for r in c.execute(f"PRAGMA table_info({table})")}:
            c.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
    c.executescript(EXTRA_SCHEMA)
    c.execute("UPDATE import_jobs SET status='queued' WHERE status='running'")  # nach Neustart fortsetzen
    c.execute("UPDATE media SET origin='library' WHERE origin='upload' AND path NOT LIKE ?", (config.TM_SUB + "/%",))
    if version < SCHEMA_VERSION:
        c.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
    c.commit()
    c.close()
    reopen()
    for r in q(f"SELECT key, value FROM settings WHERE key IN ({','.join('?' * len(SEALED))})", SEALED):
        if r["value"] and not r["value"].startswith(vault.MARK):       # aus Versionen vor 0.2
            set_setting(r["key"], r["value"])
    if repaired:
        set_setting("repaired", json.dumps(repaired))


SEALED = ("tc_pass", "ai_key", "yt_token", "notify_url")     # liegen verschlüsselt in der Datenbank (vault)
SECRETS = ("secret", "pin_hash", *SEALED)                    # verlassen das Gerät nie, auch nicht in einer Sicherung
HERE = ("tc_url", "tc_user", "tc_login_url")                 # wo TeddyCloud steht, weiß nur dieses Gerät, nicht die Sicherung eines anderen


def get_setting(key, default=None):
    r = q1("SELECT value FROM settings WHERE key=?", (key,))
    value = r["value"] if r else None
    if key in SEALED:
        value = vault.unseal(value)
    return default if value is None else value


def set_setting(key, value):
    if key in SEALED and value is not None:
        value = vault.seal(str(value))
    with tx() as c:
        if value is None:
            c.execute("DELETE FROM settings WHERE key=?", (key,))
        else:
            c.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                      (key, value))


def backup(keep=14):
    """Tägliche Sicherung (konsistent auch während Schreibzugriffen); geprüft, bevor ältere wegfallen."""
    target = os.path.join(config.BACKUP_DIR, time.strftime("db-%Y%m%d.sqlite"))
    _copy(config.DB_PATH, target)
    if not _healthy(target):
        raise RuntimeError("Sicherung der Datenbank ist fehlerhaft")
    for pattern, n in (("db-*.sqlite", keep), ("schema*.sqlite", 5), ("restore-*.sqlite", 3)):
        for old in sorted(glob.glob(os.path.join(config.BACKUP_DIR, pattern)), key=os.path.getmtime)[:-n]:
            os.remove(old)
    return target


def export(target):
    """Kopie ohne Geheimnisse. Auch die verschlüsselte Sicherung enthält sie nicht: Ohne PIN darf sie jeder im Heimnetz anfordern
    und das Passwort dafür selbst wählen."""
    _copy(config.DB_PATH, target)
    dst = sqlite3.connect(target)
    dst.execute("PRAGMA journal_mode=DELETE")
    dst.execute(f"DELETE FROM settings WHERE key IN ({','.join('?' * len(SECRETS))})", SECRETS)
    dst.commit()
    dst.execute("VACUUM")        # gelöschte Werte stehen sonst noch in freien Seiten
    dst.close()
    return target


def _clean(source):
    """Eine Sicherung kann von irgendwem stammen: keine Pfade aus den eigenen Ordnern heraus, keine Geheimnisse, keine Trigger."""
    c = sqlite3.connect(source)
    try:
        tables = {r[0]: r[1] for r in c.execute("SELECT name, type FROM sqlite_master WHERE type<>'index'")}
        bad = set(tables.values()) - {"table"}
        rel = [p for p, in c.execute("SELECT path FROM media")] if "media" in tables else []
        rel += [str(s).removeprefix("lib://") for s, in c.execute("SELECT built_source FROM tonies") if s] if "tonies" in tables else []
        bad |= {p for p in rel if not config.inside("/x", str(p)) or os.path.normpath(str(p)) != p}
        if "images" in tables:
            bad |= {f for f, in c.execute("SELECT file FROM images") if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", str(f))}
        if bad:
            log.warning("Sicherung abgelehnt: %s", sorted(map(str, bad))[:5])
            raise ValueError("Die Sicherung enthält unerwartete Dateien.")
        if "settings" in tables:
            c.execute(f"DELETE FROM settings WHERE key IN ({','.join('?' * len(SECRETS))})", SECRETS)
        c.commit()
    except sqlite3.DatabaseError as e:
        raise ValueError("Die Sicherung ist beschädigt.") from e
    finally:
        c.close()


def replace_with(source):
    """Inhalt durch den einer anderen Datenbank ersetzen (Wiederherstellen). Der bisherige Stand wird vorher gesichert.
    Offene Verbindungen bleiben gültig, weil SQLite in die vorhandene Datei schreibt."""
    if not _healthy(source):
        raise ValueError("Die Sicherung ist beschädigt.")
    _clean(source)
    current, ai_url = {k: get_setting(k) for k in SECRETS}, get_setting("ai_url")
    here = {k: get_setting(k) for k in HERE}
    journal = q("SELECT ts, ruid, action, before, after, first FROM journal")
    uploads = q("SELECT area, name FROM uploads")
    kept = os.path.join(config.BACKUP_DIR, f"restore-{time.strftime('%Y%m%d-%H%M%S')}.sqlite")
    _copy(config.DB_PATH, kept)
    src, dst = sqlite3.connect(source), connect()
    try:
        src.backup(dst)
    finally:
        src.close()
        dst.close()
    init()
    if get_setting("ai_url") != ai_url:
        current["ai_key"] = None        # der Schlüssel geht nur an den Dienst, für den er eingetragen wurde
    for k, v in current.items():        # stehen in keiner Sicherung – sonst wäre z. B. die PIN danach aus
        if v is not None:
            set_setting(k, v)
    for k, v in here.items():
        set_setting(k, v)
    with tx() as c:                     # nachsehen, was TeddyCloud wirklich hat; und was die Figuren vor uns hatten, weiß der bisherige Stand besser als eine alte Sicherung
        c.execute("UPDATE tonies SET sent_hash=''")
        c.executemany("INSERT OR IGNORE INTO uploads(area,name) VALUES(:area,:name)", uploads)
        c.executemany("DELETE FROM journal WHERE ruid=?", [(r,) for r in {j["ruid"] for j in journal}])
        c.executemany("INSERT INTO journal(ts,ruid,action,before,after,first) VALUES(:ts,:ruid,:action,:before,:after,:first)", journal)
    return kept
