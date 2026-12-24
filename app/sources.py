"""Inhalte, die schon in TeddyClouds Library liegen: TAFs lesen, in die Bibliothek übernehmen und vorhandene Figuren
samt Inhalt in den Teddy Manager holen."""
import json
import logging
import os
import shutil
import time

from . import builder, config, db, media, security, tc, toniesjson, transfer

log = logging.getLogger("sources")
_cache = {}


def tag_titles():
    """lib-Pfad -> tonieInfo der Tags, die darauf zeigen (Titel für Inhalte, die tonies.json nicht kennt)."""
    try:
        return {t["source"][6:]: t.get("tonieInfo") or {} for t in tc.tag_index() if (t.get("source") or "").startswith("lib://")}
    except tc.TCError:
        return {}


def source_info(rel, tag_info=None):
    p = os.path.normpath(os.path.join(config.LIB_DIR, rel))
    if not p.startswith(os.path.normpath(config.LIB_DIR) + os.sep):
        raise ValueError("Datei?")
    st = os.stat(p)
    hit = _cache.get(rel)
    if hit and hit[0] == st.st_mtime:
        return hit[1]
    ti = media.taf_info(p)
    item = toniesjson.by_audio(ti["audio_id"]) or {}
    if not item and tag_info and tag_info.get("series"):
        item = {"series": tag_info.get("series"), "episodes": tag_info.get("episode") or tag_info.get("series"),
                "tracks": tag_info.get("tracks") or [], "pic": tag_info.get("picture")}
    names = item.get("tracks") or []
    chapters = [{"title": names[i] if i < len(names) else "", "start": s, "end": e}
                for i, (s, e) in enumerate(ti["chapters"])]
    info = {"path": rel, "audio_id": ti["audio_id"], "duration": ti["duration"], "chapters": chapters,
            "title": item.get("episodes") or item.get("title") or os.path.splitext(os.path.basename(rel))[0],
            "series": item.get("series") or "", "pic": item.get("pic") or None,
            "origin": "tonie" if rel.startswith("by/") else "library", "sha256": media.sha256_file(p)}
    _cache[rel] = (st.st_mtime, info)
    return info


def cover_from(url, label):
    if not url or not toniesjson.known_pic(url):
        return None
    try:
        return media.store_image(security.fetch(url, 15, limit=10_000_000), "teddycloud", label[:120])
    except Exception as e:
        log.info("Cover %s nicht geladen (offline?): %s", url, e)
        return None


def insert_media(c, **f):
    f.setdefault("created", time.time())
    return c.execute(f"INSERT INTO media({','.join(f)}) VALUES({','.join('?' * len(f))})", tuple(f.values())).lastrowid


def import_whole(rel, kind="geschichte", info=None):
    """TAF als einen Eintrag mit Kapiteln übernehmen, ohne Kopie: Die Bibliothek verweist auf die Datei. -> media.id"""
    info = info or source_info(rel, tag_titles().get(rel))
    old = db.q1("SELECT id FROM media WHERE sha256=? AND deleted_at IS NULL", (info["sha256"],))
    if old:
        return old["id"], False
    cover = cover_from(info["pic"], info["title"])
    with db.tx() as c:
        c.execute("DELETE FROM media WHERE sha256=?", (info["sha256"],))
        return insert_media(c, kind=kind, title=info["title"][:200], artist=info["series"][:200], duration=info["duration"], path=rel,
                            orig_name=os.path.basename(rel), sha256=info["sha256"], cover_id=cover, origin=info["origin"],
                            chapters=json.dumps(info["chapters"]) if len(info["chapters"]) > 1 else ""), True


# ---------------------------------------------------------------- Vorhandene Figuren übernehmen

COLORS = list(config.COLORS)
OWN_BUILD = config.TM_SUB + "/build/"     # von einem früheren Teddy Manager, dessen Datenbank fehlt


def candidates():
    """Figuren mit eigenem Inhalt, die jemand in TeddyCloud eingerichtet hat und die hier noch fehlen."""
    ours = {r["uid"] for r in db.q("SELECT uid FROM tonies WHERE deleted_at IS NULL OR applied_key<>'deleted'")}     # auch, was gerade erst gelöscht wird
    out = []
    for tag in tc.tag_index():
        uid, source = str(tag.get("uid") or "").replace(":", "").upper(), tag.get("source") or ""
        info = tag.get("tonieInfo") or {}
        if not uid.startswith("E0") or len(uid) != 16 or uid in ours or toniesjson.category(info.get("model")) == "original":
            continue
        rel = source[6:] if source.startswith("lib://") else None
        if rel and (rel.startswith("by/") or rel.startswith(config.TM_SUB + "/") and not rel.startswith(OWN_BUILD)):
            continue
        is_file = bool(rel) and rel.lower().endswith(".taf") and (media.is_taf(os.path.join(config.LIB_DIR, rel)) if transfer.shared() else bool(tag.get("valid")))
        if not is_file and not source.startswith(("http://", "https://")):
            continue
        name = info.get("episode") or info.get("series") or (os.path.splitext(os.path.basename(rel))[0] if rel else "Radio")
        out.append({"uid": uid, "ruid": tag.get("ruid"), "name": str(name)[:60], "source": source, "radio": not is_file,
                    "audio": str(tag.get("audioUrl") or "").replace("&skip_header=true", "").replace("?skip_header=true", "?"),
                    "picture": info.get("picture") if str(info.get("picture") or "").startswith("http") else None})
    return out


def keep(rel):
    """Gebaute TAF zu den eigenen Medien legen (als zweiter Name derselben Datei, wenn das Dateisystem es kann). -> neuer Pfad"""
    folder = os.path.join(config.MEDIA_DIR, "geschichten")
    media.make_dir(folder)
    new = os.path.join(folder, os.path.basename(rel))
    if not os.path.exists(new):
        try:
            os.link(os.path.join(config.LIB_DIR, rel), new)
        except OSError:
            shutil.copy2(os.path.join(config.LIB_DIR, rel), new)
    return os.path.relpath(new, config.LIB_DIR)


def fetch(item):
    """Ohne geteilten Ordner: Datei von TeddyCloud holen. Sie kommt als unser gebauter Tonie zurück, Byte für Byte gleich –
    die Box muss also nichts neu laden. -> (Pfad unter den eigenen Medien, neue Quelle)"""
    folder = os.path.join(config.MEDIA_DIR, "geschichten")
    media.make_dir(folder)
    media.make_dir(config.BUILD_DIR)
    name = f"{item['uid'][-4:].lower()}-{media.slugify(item['name'], 40)}.taf"
    path = media.unique_path(folder, name[:-4], ".taf")
    try:
        tc.download(item["audio"], path)
        if not media.taf_ok(path):
            raise ValueError("Die Datei ist unvollständig angekommen.")
    except Exception:
        media.discard(path)
        raise
    built = os.path.join(config.BUILD_DIR, name)
    media.discard(built)
    try:
        os.link(path, built)
    except OSError:
        shutil.copy2(path, built)
    return os.path.relpath(path, config.LIB_DIR), builder.OWN + name


def adopt(item, name=None, color=None):
    """Figur übernehmen. Der Inhalt bleibt, wie er ist: Neu gebaut wird erst, wenn ihn jemand ändert."""
    uid = item["uid"]
    color = color or COLORS[int(uid[-2:], 16) % len(COLORS)]
    name = (name or item["name"]).strip()[:60] or "Tonie"
    station = mid = info = None
    if item["radio"]:
        old = db.q1("SELECT id FROM stations WHERE url=? AND deleted_at IS NULL", (item["source"],))
        with db.tx() as c:
            station = old["id"] if old else c.execute("INSERT INTO stations(name,url,created) VALUES(?,?,?)", (name, item["source"], time.time())).lastrowid
    else:
        rel = item["source"][6:]
        title = tag_titles().get(rel)
        if not transfer.shared():
            rel, item["source"] = fetch(item)
        elif rel.startswith(OWN_BUILD):       # gebaute Dateien ersetzt der nächste Bau, der Titel braucht eine eigene
            rel = keep(rel)
        info = source_info(rel, title)
        mid, _ = import_whole(rel, info=info)
    with db.tx() as c:
        c.execute("DELETE FROM tonies WHERE uid=? AND deleted_at IS NOT NULL", (uid,))
        tid = c.execute("INSERT INTO tonies(uid,name,color,created,mode,station_id) VALUES(?,?,?,?,?,?)",
                        (uid, name, color, time.time(), "radio" if item["radio"] else "playlist", station)).lastrowid
        if mid:
            c.execute("INSERT INTO playlist(tonie_id,pos,media_id) VALUES(?,0,?)", (tid, mid))
            c.execute("UPDATE tonies SET image_id=(SELECT cover_id FROM media WHERE id=?) WHERE id=?", (mid, tid))
    if mid:                             # vorhandene TAF gilt als „gebaut“
        raw = media.taf_info(os.path.join(config.LIB_DIR, rel))
        with db.tx() as c:
            c.execute("UPDATE tonies SET built_key=?, built_source=?, built_audio_id=?, built_hash=?, built_seconds=? WHERE id=?",
                      (builder.desired(db.q1("SELECT * FROM tonies WHERE id=?", (tid,)))["key"], item["source"], raw["audio_id"], raw["sha1"].upper(),
                       json.dumps([round(s) for s, _ in raw["chapters"]]), tid))
    log.info("Übernommen: %s (%s)", name, uid)
    builder.worker.mark(tid, 0)
    return tid
