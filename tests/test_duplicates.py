"""Doppelte Lieder: erkennen, zusammenführen, „kein Duplikat“ merken."""
import time

import pytest

from app import db, duplicates


@pytest.fixture()
def clean():
    with db.tx() as c:
        c.execute("DELETE FROM playlist")
        c.execute("DELETE FROM media")
    db.set_setting("dup_ignored", None)


def add(title, artist="", dur=120, video=None):
    with db.tx() as c:
        return c.execute("INSERT INTO media(kind,title,artist,duration,path,sha256,created,video_id) VALUES('lied',?,?,?,?,?,?,?)",
                         (title, artist, dur, f"x/{title}{time.time()}.mp3", f"{title}-{time.time()}-{dur}", time.time(), video or "")).lastrowid


def test_find(clean):
    a = add("Das rote Pferd", "Simone Sommerland", 103)
    b = add("Das rote Pferd (Offizielles Musikvideo)", "Simone Sommerland, Karsten Glück", 105)
    c = add("Simone Sommerland - Das rote Pferd", "Simone Sommerland", 104)
    add("Das rote Pferd", "Simone Sommerland", 240)            # andere Länge → andere Fassung
    add("Das rote Pferd", "Markus Becker", 103)                # anderer Interpret
    v1, v2 = add("Lied A", video="abc"), add("Ganz anderer Titel", video="abc")
    groups = sorted(sorted(g) for g in duplicates.find())
    assert groups == [sorted([a, b, c]), sorted([v1, v2])]
    duplicates.ignore([v2, v1])
    assert sorted(sorted(g) for g in duplicates.find()) == [sorted([a, b, c])]


def test_merge(clean):
    a, b, x = add("Hey", dur=100), add("Hey", dur=101), add("Anderes")
    with db.tx() as c:
        c.execute("INSERT INTO tonies(id,uid,name,color,created) VALUES(901,'E0TEST01','T1','rot',0)")
        c.execute("INSERT INTO tonies(id,uid,name,color,created) VALUES(902,'E0TEST02','T2','rot',0)")
        c.executemany("INSERT INTO playlist VALUES(?,?,?)", [(901, 0, b), (901, 1, x), (902, 0, a), (902, 1, b)])
    touched = duplicates.merge(a, [b], time.time())
    assert sorted(touched) == [901, 902]
    pl = {(r["tonie_id"], r["pos"]): r["media_id"] for r in db.q("SELECT * FROM playlist")}
    assert pl == {(901, 0): a, (901, 1): x, (902, 0): a}        # T2 hatte beide → nur einmal
    assert db.q1("SELECT deleted_at FROM media WHERE id=?", (b,))["deleted_at"]
    with db.tx() as c:
        c.execute("DELETE FROM tonies WHERE id IN (901,902)")
