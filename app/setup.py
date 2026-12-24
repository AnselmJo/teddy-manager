"""Ist alles richtig verbunden? Prüft die Einrichtung so, wie sie später gebraucht wird, und nennt den Punkt, der klemmt.

Die häufigsten Stolpersteine sind Ordner: Der Teddy Manager legt eine Datei ab, und TeddyCloud muss genau diese sehen.
"""
import os
import shutil
import threading
import time

import httpx

from . import config, media, selftest, tc, toniesjson, transfer

_lock = threading.Lock()
_last = {"ts": 0.0, "checks": None}


def _teddycloud():
    tc.ping()
    if not tc.STATE["ok"]:
        return False, tc.STATE["error"] or config.TC_URL
    return True, tc.STATE["version"] or ""


def _data():
    """Ohne Volume gingen Datenbank und Lieder beim nächsten Update verloren."""
    return not os.path.exists("/.dockerenv") or config.mounted(config.DATA_DIR), ""


def _library():
    return True, "" if transfer.look("library") else "upload"


def _pictures():
    fname = media.coin_image("#1e3a8a")
    if not transfer.look("custom_img"):
        if transfer.busy():             # nicht minutenlang auf einen großen Upload warten
            return None, ""
        transfer.deliver("custom_img", fname)
    r = httpx.get(f"{config.TC_URL}{config.IMG_TC_PREFIX}/{fname}", timeout=10, headers=tc.auth_headers(), verify=tc.verify())
    with open(os.path.join(config.IMG_DIR, fname), "rb") as f:
        return r.content == f.read(), f"HTTP {r.status_code}"


def _figures():
    return toniesjson.available(), ""


def _space():
    free = shutil.disk_usage(config.LIB_DIR).free
    return free > 2_000_000_000, f"{free / 1e9:.1f} GB"


# Reihenfolge wie angezeigt. need: Ohne diesen Punkt ergibt die Prüfung keinen Sinn.
CHECKS = (("teddycloud", _teddycloud, None), ("library", _library, "teddycloud"), ("encode", lambda: (selftest.encode_ok(), ""), "library"),
          ("pictures", _pictures, "teddycloud"), ("figures", _figures, None), ("space", _space, None), ("data", _data, None))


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
            if key == "data" and ok:        # nur erwähnen, wenn etwas fehlt
                continue
            out.append({"key": key, "ok": ok, "info": info})
        _last.update(ts=time.time(), checks=out)
        return out
