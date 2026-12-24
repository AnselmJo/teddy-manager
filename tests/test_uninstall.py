"""Deinstallation: Jede Figur bekommt zurück, was sie vorher hatte, und nichts Fremdes wird gelöscht."""
import os
import subprocess

import pytest

from app import boxplan, builder, compat, config, db, journal, tc, uninstall

A, B, C = "E00403500AAA0001", "E00403500AAA0002", "E00403500AAA0003"
BEFORE = {"source": "lib://vorher.taf", "tonie_model": "", "live": False, "nocloud": False, "hide": False}


@pytest.fixture()
def cloud(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "PLUGIN_DIR", str(tmp_path))
    with open(os.path.join(config.LIB_DIR, "vorher.taf"), "wb") as f:
        f.write(b"x")
    ours = {"source": f"lib://{config.TM_SUB}/build/1.taf"}
    tags = {tc.uid_to_ruid(A): {**ours, "tonie_model": builder.model_for(A)}, tc.uid_to_ruid(B): {**ours, "tonie_model": builder.model_for(B)},
            tc.uid_to_ruid(C): {"source": "lib://von-hand.taf", "tonie_model": "anders"}}
    done = {"set": {}, "deleted": [], "boxes": []}
    monkeypatch.setattr(tc, "ping", lambda: True)
    monkeypatch.setitem(tc.STATE, "auth", False)
    for area in ("library", "custom_img"):
        monkeypatch.setitem(uninstall.transfer.STATE, area, True)
    monkeypatch.setattr(tc, "tag_info", lambda ruid: tags[ruid])
    monkeypatch.setattr(tc, "content_state", lambda info: dict(info))
    monkeypatch.setattr(tc, "content_set", lambda ruid, action, **f: done["set"].update({ruid: (action, f)}))
    monkeypatch.setattr(tc, "custom_delete", lambda models: done["deleted"].extend(models))
    monkeypatch.setattr(tc, "reload_tonies", lambda: None)
    monkeypatch.setattr(tc, "set_box_setting", lambda *a: done["boxes"].append(a))
    monkeypatch.setattr(tc, "save_settings", lambda: None)
    monkeypatch.setattr(journal, "original", lambda ruid: dict(BEFORE) if ruid == tc.uid_to_ruid(A) else None)
    with db.tx() as c:
        for uid in (A, B, C):
            c.execute("INSERT INTO tonies(uid,name,color,created) VALUES(?,?,'blau',0)", (uid, uid[-1]))
    boxplan.save_plan("abc", {"evening": {"on": True}, "applied": "evening", "day": {"vol_spk": 3}})
    os.makedirs(os.path.join(config.PLUGIN_DIR, "teddy-manager"), exist_ok=True)
    yield done
    with db.tx() as c:
        c.execute("DELETE FROM tonies WHERE uid LIKE 'E00403500AAA%'")
    db.set_setting(uninstall.FLAG, None)
    db.set_setting("box_plan_abc", None)
    os.remove(os.path.join(config.LIB_DIR, "vorher.taf"))


def test_dry_run_changes_nothing(cloud, capsys):
    assert uninstall.main(["--dry-run", "--files"]) == 0
    assert cloud == {"set": {}, "deleted": [], "boxes": []} and os.path.isdir(os.path.join(config.PLUGIN_DIR, "teddy-manager"))
    assert not db.get_setting(uninstall.FLAG) and "would restore 1: lib://vorher.taf" in capsys.readouterr().out


def test_figures_get_back_what_they_had(cloud):
    assert uninstall.main([]) == 0
    assert cloud["set"][tc.uid_to_ruid(A)] == ("release", BEFORE)
    assert cloud["set"][tc.uid_to_ruid(B)] == ("release", {"source": "", "tonie_model": ""})
    assert tc.uid_to_ruid(C) not in cloud["set"]            # inzwischen von Hand geändert: nicht anfassen
    assert cloud["boxes"] == [("abc", "toniebox.max_vol_spk", "3")]
    assert not os.path.isdir(os.path.join(config.PLUGIN_DIR, "teddy-manager")) and os.path.isdir(config.LIB_DIR)
    with pytest.raises(tc.TCError):
        compat.guard()                                      # der laufende Teddy Manager richtet nichts mehr ein


def test_songs_stay_when_something_failed(cloud, monkeypatch):
    os.makedirs(config.TM_DIR, exist_ok=True)

    def refuse(*a, **k):
        raise tc.TCError("nein")
    monkeypatch.setattr(tc, "content_set", refuse)
    assert uninstall.main(["--files"]) == 1 and os.path.isdir(config.TM_DIR)


def test_a_build_that_was_still_running_changes_nothing():
    db.set_setting(uninstall.FLAG, "1")
    try:
        with pytest.raises(tc.TCError):
            tc.content_set(tc.uid_to_ruid(A), source="lib://x")
    finally:
        db.set_setting(uninstall.FLAG, None)


STUB = """#!/bin/sh
echo "$*" >>"$LOG"
case "$*" in *State.Running*) echo true ;; *'eq .Type "volume"'*) echo data ;; esac
"""


@pytest.mark.parametrize("args,answers,deleted", [(["-a"], "y\\nn\\n", False), (["-a", "-y"], "", True), ([], "y\\ny\\n", True), (["-y"], "", False)])
def test_script_deletes_songs_only_after_a_yes(tmp_path, args, answers, deleted):
    root = os.path.dirname(os.path.dirname(__file__))
    with open(os.path.join(root, "uninstall.sh"), encoding="utf-8") as f:
        script = f.read().replace("</dev/tty", "")          # Antworten kommen hier über die Standardeingabe
    (tmp_path / "uninstall.sh").write_text(script, encoding="utf-8")
    for name in ("docker", "crontab"):
        (tmp_path / name).write_text(STUB)
        (tmp_path / name).chmod(0o755)
    env = {**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}", "LOG": str(tmp_path / "log"), "LANG": "C"}
    subprocess.run(["sh", str(tmp_path / "uninstall.sh"), *args], input=answers.replace("\\n", "\n"), text=True, env=env, capture_output=True, check=True, timeout=30)
    log = (tmp_path / "log").read_text()
    assert "app.uninstall" in log
    assert ("app.uninstall --files" in log, "volume rm data" in log) == (deleted, deleted)
