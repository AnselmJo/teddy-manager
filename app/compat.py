"""Verträgt sich der Teddy Manager mit der laufenden TeddyCloud?

TeddyCloud entwickelt sich weiter, und niemand soll nach einem Update vor stummen Tonies sitzen. Deshalb:
- Entscheidend ist, was TeddyCloud kann, nicht welche Nummer sie trägt.
- Nach jedem Versionswechsel wird geprüft, ob die Antworten noch so aussehen wie erwartet. Wenn nicht, ändert der Teddy Manager
  nichts mehr an den Figuren, bis es wieder passt. Was auf den Tonies ist, spielt TeddyCloud unabhängig davon weiter.
- Kann TeddyCloud nicht kodieren, übernimmt das der eigene Kodierer (taf.py).
"""
import json
import logging
import threading
import time

import httpx

from . import db, taf, tc, transfer

log = logging.getLogger("compat")
READS = (("tags", tc.tag_index), ("files", lambda: tc.file_index("/")), ("boxes", tc.boxes))
STATE = {"version": None, "ok": None, "ts": 0.0, "problems": []}
_lock = threading.Lock()
_listeners = []


def on_update(cb):
    """cb(alte Version, neue Version, Probleme) nach einem Versionswechsel."""
    _listeners.append(cb)


def check():
    """Antworten prüfen, ohne etwas zu verändern. Nur eine unerwartete Antwort zählt, nicht eine fehlende Verbindung."""
    with _lock:
        problems = []
        for name, read in READS:
            try:
                read()
            except tc.Unexpected as e:
                problems.append({"what": name, "error": str(e)})
        STATE.update(version=tc.STATE["version"], ok=not problems, ts=time.time(), problems=problems)
        return problems


def watch():
    """Nach jedem Lebenszeichen von TeddyCloud: neue Version? Dann prüfen; bei Problemen alle 5 Minuten noch einmal."""
    version = tc.STATE["version"]
    if not tc.STATE["ok"] or tc.STATE["auth"] or not version:
        return
    changed = version != STATE["version"]
    if not changed and (STATE["ok"] or time.time() - STATE["ts"] < 300):
        return
    was_ok = STATE["ok"]
    try:
        problems = check()
    except tc.TCError as e:         # gerade wieder weg – beim nächsten Lebenszeichen
        log.info("Prüfung verschoben: %s", e)
        STATE["version"] = None
        return
    seen = db.get_setting("tc_seen")
    if seen != version:
        db.set_setting("tc_seen", version)
        db.set_setting("encoder_failed", None)      # die neue Version bekommt eine neue Chance
        if seen:
            log.info("TeddyCloud %s -> %s, %s", seen, version, "alles wie erwartet" if not problems else problems)
            for cb in list(_listeners):
                try:
                    cb(seen, version, problems)
                except Exception:
                    log.exception("Listener")
    elif problems and was_ok is not False:
        log.warning("TeddyCloud %s antwortet anders als erwartet: %s", version, problems)


def guard():
    """Vor jeder Änderung an TeddyCloud."""
    if db.get_setting("uninstalled"):
        raise tc.TCError("Der Teddy Manager wird gerade entfernt.")
    if STATE["ok"] is False:
        raise tc.Unexpected(f"TeddyCloud {STATE['version']} antwortet anders als erwartet. Der Teddy Manager ändert deshalb nichts. "
                            "Bitte nach einer neuen Version des Teddy Managers sehen.")


# ---------------------------------------------------------------- Kodieren

def encoder():
    """Wer kodiert: „teddycloud“ (Standard), „own“ (so eingestellt) oder „fallback“ (TeddyCloud konnte es zuletzt nicht)."""
    if db.get_setting("encoder") == "own":
        return "own"
    failed = json.loads(db.get_setting("encoder_failed") or "null")
    return "fallback" if failed and failed["n"] >= 2 and failed["version"] == tc.STATE["version"] else "teddycloud"


def _failed(error, crashed=False):
    old = json.loads(db.get_setting("encoder_failed") or "null") or {}
    version = tc.STATE["version"]
    n = 2 if crashed else old.get("n", 0) + 1 if old.get("version") == version else 1
    db.set_setting("encoder_failed", json.dumps({"version": version, "n": n, "error": str(error)[:200]}))


def encoder_ok():
    db.set_setting("encoder_failed", None)


def encode(sources, target, seconds, valid):
    """Kodieren und prüfen. Klappt es über TeddyCloud nicht, dann selbst. valid(): Ergebnis brauchbar?"""
    if encoder() == "teddycloud" and transfer.shared():     # ohne geteilten Ordner kommt TeddyCloud nicht an die Lieder
        crashed = False
        try:
            tc.encode(sources, target, timeout=180 + seconds / 3)
            if valid():
                return "teddycloud"
            error = "Datei ungültig"
        except tc.AuthRequired:
            raise
        except tc.TCError as e:
            error = e
            # Verbindung mittendrin weg: TeddyCloud ist wohl abgestürzt (0.7.1 kann das) – kein zweites Mal, sonst bricht auf den Boxen alles ab
            crashed = isinstance(e.__cause__, (httpx.RemoteProtocolError, httpx.ReadError))
        log.warning("TeddyCloud konnte nicht kodieren (%s) – der Teddy Manager macht es selbst", error)
        taf.encode(sources, target)
        if valid():                 # erst jetzt ist klar, dass es nicht an den Dateien lag
            _failed(error, crashed)
            return "fallback"
    else:
        taf.encode(sources, target)
        if valid():
            return "own"
    raise taf.TafError("Die gebaute TAF ist ungültig.")


def status():
    failed = json.loads(db.get_setting("encoder_failed") or "null")
    return {"ok": STATE["ok"], "version": STATE["version"], "problems": STATE["problems"], "encoder": encoder(),
            "encoder_setting": db.get_setting("encoder") or "auto", "encoder_error": failed["error"] if failed else ""}
