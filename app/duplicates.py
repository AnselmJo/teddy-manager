"""Doppelte Lieder finden und zusammenführen.

Doppelt = gleiches YouTube-Video oder gleicher Titel (bereinigt) und passender Interpret bei ähnlicher Länge.
Zusammenführen: Das behaltene Lied ersetzt die anderen in allen Tonies, die anderen kommen in den Papierkorb
(wiederherstellbar). Dateien anderer Programme werden dabei nie gelöscht.
"""
import json
import re

from . import db

NOISE = re.compile(r"\((?:[^)]*)\)|\[(?:[^\]]*)\]|\b(official|offizielles?|music|musik|video|lyrics?|audio|hd|4k|remaster(ed)?)\b"
                   r"|\b(feat|ft)\.?\s.*$", re.I)


def norm(s):
    s = (s or "").lower().replace("ß", "ss")
    s = NOISE.sub(" ", s)
    s = re.sub(r"^\s*\d{1,3}\s*[-._)]\s*", "", s)          # „01 - Titel“
    return re.sub(r"[^a-z0-9äöü]+", "", s)


def norm_artist(s):
    first = re.split(r",|&|\bfeat\.?|\bft\.?|\bund\b|\band\b|/", (s or "").lower())[0]
    return norm(first)


def _title_key(m):
    title, artist = m["title"] or "", m["artist"] or ""
    if artist and " - " in title:                            # „Interpret - Titel“ im Titel
        a, b = title.split(" - ", 1)
        if norm_artist(a) == norm_artist(artist):
            title = b
    return norm(title)


def _close(a, b):
    da, dbb = a["duration"] or 0, b["duration"] or 0
    if not da or not dbb:
        return True
    return abs(da - dbb) <= max(5, 0.04 * max(da, dbb))


def _ignored():
    try:
        return {tuple(x) for x in json.loads(db.get_setting("dup_ignored") or "[]")}
    except ValueError:
        return set()


def find():
    """Gruppen von Media-IDs (je Gruppe mindestens zwei), stabil sortiert."""
    rows = db.q("""SELECT id, title, artist, duration, video_id, alt_video_id FROM media
                   WHERE deleted_at IS NULL AND kind!='podcast' AND clip_start IS NULL ORDER BY id""")
    parent = {m["id"]: m["id"] for m in rows}

    def root(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def join(a, b):
        parent[root(a)] = root(b)

    by_video, by_title = {}, {}
    for m in rows:
        for v in {m["video_id"], m["alt_video_id"]} - {None, ""}:
            if v in by_video:
                join(m["id"], by_video[v])
            else:
                by_video[v] = m["id"]
        key = _title_key(m)
        if len(key) < 3:
            continue
        for other in by_title.get(key, []):
            a1, a2 = norm_artist(m["artist"]), norm_artist(other["artist"])
            if (a1 == a2 or not a1 or not a2) and _close(m, other):
                join(m["id"], other["id"])
        by_title.setdefault(key, []).append(m)

    groups = {}
    for m in rows:
        groups.setdefault(root(m["id"]), []).append(m["id"])
    ignored = _ignored()
    return [g for g in groups.values() if len(g) > 1 and tuple(sorted(g)) not in ignored]


def ignore(ids):
    ig = _ignored()
    ig.add(tuple(sorted(int(i) for i in ids)))
    db.set_setting("dup_ignored", json.dumps(sorted(ig)))


def merge(keep, remove, now):
    """Ersetzt `remove` in allen Playlists durch `keep` und legt `remove` in den Papierkorb. Gibt betroffene Tonies zurück."""
    remove = [int(i) for i in remove if int(i) != int(keep)]
    if not remove:
        return []
    marks = ",".join("?" * len(remove))
    touched = [r["tonie_id"] for r in db.q(f"SELECT DISTINCT tonie_id FROM playlist WHERE media_id IN ({marks})", tuple(remove))]
    with db.tx() as c:
        for tid in touched:
            ids = [r[0] for r in c.execute("SELECT media_id FROM playlist WHERE tonie_id=? ORDER BY pos", (tid,))]
            has_keep, new = keep in ids, []
            for mid in ids:
                if mid in remove:
                    if has_keep:
                        continue                   # behaltenes Lied ist schon im Tonie → nicht doppelt
                    mid, has_keep = keep, True
                new.append(mid)
            c.execute("DELETE FROM playlist WHERE tonie_id=?", (tid,))
            c.executemany("INSERT INTO playlist(tonie_id,pos,media_id) VALUES(?,?,?)", [(tid, i, m) for i, m in enumerate(new)])
        c.executemany("UPDATE media SET deleted_at=? WHERE id=?", [(now, i) for i in remove])
    return touched
