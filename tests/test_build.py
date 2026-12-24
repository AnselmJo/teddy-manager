"""Einschlafmodus und Schnittbereiche – reine Logik, ohne ffmpeg/TeddyCloud."""
import json
import os
import shutil
import threading

import pytest
from conftest import FIXTURES

from app import builder, config, db, main


def media_row(sha, duration, cuts=()):
    return {"sha256": sha, "title": sha, "duration": duration, "chapters": "", "clip_start": None, "clip_end": None,
            "cuts": json.dumps([list(c) for c in cuts])}


def units(*durations):
    return builder.units_for([media_row(f"m{i}", d) for i, d in enumerate(durations)])


def tonie(**kw):
    t = {"sleep_minutes": 10, "sleep_end_pct": 20, "sleep_stop": 1, "sleep_repeat": 1}
    t.update(kw)
    return t


def test_sleep_repeats_and_stops_at_duration():
    out = builder.apply_sleep(units(240, 180), tonie())          # 7 min Playlist, 10 min Einschlafzeit
    assert abs(sum(u["duration"] for u in out) - 600) < 0.01
    assert [u["media"]["sha256"] for u in out] == ["m0", "m1", "m0"]
    assert out[-1]["gain"]["trim"] == 180 and out[-1]["gain"]["fade"]
    offsets = [u["gain"]["o"] for u in out]
    assert offsets == [0, 240, 420]
    assert all(u["gain"]["d"] == 600 and u["gain"]["e"] == 0.2 for u in out)


def test_sleep_without_repeat_keeps_playlist_short():
    out = builder.apply_sleep(units(120), tonie(sleep_repeat=0))
    assert len(out) == 1 and out[0]["gain"]["trim"] is None


def test_sleep_without_stop_plays_everything():
    out = builder.apply_sleep(units(400, 400), tonie(sleep_stop=0))
    assert len(out) == 2 and sum(u["duration"] for u in out) == 800
    assert not any(u["gain"]["fade"] for u in out)


def test_sleep_respects_chapter_limit():
    out = builder.apply_sleep(units(5), tonie(sleep_minutes=60))
    assert len(out) <= config.MAX_TRACKS


def test_cuts_are_merged_and_subtracted():
    m = media_row("x", 100, cuts=[(0, 5, "sb:intro"), (3, 8, "silence"), (90, 100, "manual")])
    assert builder.merged_cuts(m) == [(0.0, 8.0), (90.0, 100.0)]
    u = builder.units_for([m])[0]
    assert u["cuts"] == [[0.0, 8.0], [90.0, 100.0]] and abs(u["duration"] - 82) < 1e-6


def test_clip_only_counts_cuts_inside():
    m = media_row("x", 600, cuts=[(10, 20, "manual"), (310, 320, "manual")])
    m.update(clip_start=300.0, clip_end=400.0)
    u = builder.units_for([m])[0]
    assert u["cuts"] == [[310.0, 320.0]] and abs(u["duration"] - 90) < 1e-6


def test_change_while_building_is_not_reported_as_finished():
    """Wer während eines Baus „Auf Tonie laden“ tippt, sieht den Tonie sofort wieder in der Warteschlange."""
    with db.tx() as c:
        tid = c.execute("INSERT INTO tonies(uid,name,color,created) VALUES('E00403500BBB0001','x','blau',0)").lastrowid
    w = builder.Worker.__new__(builder.Worker)
    w.cv, w.due, w.current = threading.Condition(), {}, tid

    def status():
        return db.q1("SELECT status FROM tonies WHERE id=?", (tid,))["status"]
    w.mark(tid, 0)
    w.done(tid, "ok")
    assert status() == "queued" and w.current is None
    w.due.clear()
    w.current = tid
    w.done(tid, "ok")
    assert status() == "ok"
    w.mark(tid, 0)
    assert status() == "queued"
    with db.tx() as c:
        c.execute("DELETE FROM tonies WHERE id=?", (tid,))


@pytest.fixture()
def split_video():
    with db.tx() as c:
        tid = c.execute("INSERT INTO tonies(uid,name,color,created) VALUES('E00403500BBB0002','x','blau',0)").lastrowid
        mids = [c.execute("INSERT INTO media(sha256,path,title,kind,duration,origin,created) VALUES(?,?,?,'lied',5,'upload',0)",
                          (f"build{i}", f"{config.TM_SUB}/media/teil.mp3", f"Teil {i}")).lastrowid for i in range(2)]
        c.execute("INSERT INTO playlist(tonie_id,media_id,pos) VALUES(?,?,0)", (tid, mids[0]))
    folder = os.path.join(config.TM_DIR, "media")
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, "teil.mp3"), "wb") as f:
        f.write(b"x")
    yield tid, mids
    with db.tx() as c:
        c.execute("DELETE FROM tonies WHERE id=?", (tid,))
        c.executemany("DELETE FROM media WHERE id=?", [(m,) for m in mids])


def test_change_during_a_build_is_built_afterwards(split_video, monkeypatch):
    """Auf dem Raspberry Pi dauert ein Bau Minuten. Was in der Zeit geändert wird, darf nicht als „schon gebaut“ gelten."""
    tid, mids = split_video

    def row():
        return db.q1("SELECT * FROM tonies WHERE id=?", (tid,))

    def encode(inputs, target, total, check):
        shutil.copy(os.path.join(FIXTURES, "three-chapters.taf"), os.path.join(config.LIB_DIR, target))
        with db.tx() as c:
            c.execute("INSERT INTO playlist(tonie_id,media_id,pos) VALUES(?,?,1)", (tid, mids[1]))
    monkeypatch.setattr(builder.compat, "encode", encode)
    with db.tx() as c:
        c.execute("UPDATE tonies SET loudnorm=0 WHERE id=?", (tid,))
    before = builder.desired(row())
    builder.build(row(), before["units"], before["key"])
    assert row()["built_key"] == before["key"] != builder.desired(row())["key"]
    assert builder.built_ok(row())
    with db.tx() as c:      # wiederhergestellte Sicherung: Unter dem Namen liegt inzwischen etwas anderes
        c.execute("UPDATE tonies SET built_hash=? WHERE id=?", ("0" * 40, tid))
    assert not builder.built_ok(row())


def test_parts_of_a_split_video_move_together(split_video):
    _, mids = split_video
    main.media_patch(mids[0], {"kind": "geschichte"})
    paths = {r["path"] for r in db.q("SELECT path FROM media WHERE id IN (?,?)", mids)}
    assert len(paths) == 1 and os.path.exists(config.media_abs(paths.pop()))
