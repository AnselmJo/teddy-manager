"""Ist alles richtig verbunden? Prüft die Einrichtung so, wie sie später gebraucht wird, und nennt den Punkt, der klemmt.

Die häufigsten Stolpersteine sind Ordner: Der Teddy Manager legt eine Datei ab, und TeddyCloud muss genau diese sehen.
"""
import os
import shutil
import threading
import time
import uuid

import httpx

from . import config, media, selftest, tc

_lock = threading.Lock()
_last = {"ts": 0.0, "checks": None}


def _teddycloud():
    tc.ping()
    if not tc.STATE["ok"]:
        return False, tc.STATE["error"] or config.TC_URL
    return True, tc.STATE["version"] or ""


def _library():
    """Eigene Datei anlegen und in TeddyClouds Verzeichnisliste suchen."""
    media.make_dir(config.BUILD_DIR)
    name = f".setup-{uuid.uuid4().hex[:8]}.wav"
    path = os.path.join(config.BUILD_DIR, name)
    try:
        with open(path, "wb") as f:
            f.write(b"x")
        return any(f.get("name") == name for f in tc.file_index(f"/{config.TM_SUB}/build")), ""
    except tc.AuthRequired:
        raise
    except tc.TCError:       # Ordner gibt es bei TeddyCloud nicht
        return False, ""
    finally:
        media.discard(path)


def _pictures():
    fname = media.coin_image("#1e3a8a")
    r = httpx.get(f"{config.TC_URL}{config.IMG_TC_PREFIX}/{fname}", timeout=10, headers=tc.auth_headers())
    with open(os.path.join(config.IMG_DIR, fname), "rb") as f:
        return r.content == f.read(), f"HTTP {r.status_code}"


def _figures():
    return os.path.isfile(os.path.join(config.TC_CONFIG_DIR, "tonies.json")), ""


def _space():
    free = shutil.disk_usage(config.LIB_DIR).free
    return free > 2_000_000_000, f"{free / 1e9:.1f} GB"


# Reihenfolge wie angezeigt. need: Ohne diesen Punkt ergibt die Prüfung keinen Sinn.
CHECKS = (("teddycloud", _teddycloud, None), ("library", _library, "teddycloud"), ("encode", lambda: (selftest.encode_ok(), ""), "library"),
          ("pictures", _pictures, "teddycloud"), ("figures", _figures, None), ("space", _space, None))


def check(max_age=0):
    """-> [{key, ok: True|False|None (nicht prüfbar), info}]"""
    with _lock:
        if _last["checks"] and time.time() - _last["ts"] < max_age:
            return _last["checks"]
        done, out = {}, []
        for key, run, need in CHECKS:
            if need and not done.get(need):
                ok, info = None, ""
            else:
                try:
                    ok, info = run()
                except Exception as e:
                    ok, info = False, str(e)[:200]
            done[key] = ok
            out.append({"key": key, "ok": ok, "info": info})
        _last.update(ts=time.time(), checks=out)
        return out
