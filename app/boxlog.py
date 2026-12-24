"""„Zuletzt aufgelegt“: von TeddyCloud erfragt, dazu aus ihren Live-Ereignissen (neuere Versionen) und ihrem Log (über den Dienst helper.py).

Erfragt: TeddyCloud merkt sich zu jeder Box die letzte Figur. Das geht mit jeder Version und ohne Zugriff auf Docker, zeigt aber nicht,
wenn dieselbe Figur noch einmal aufgelegt wird.

Live-Ereignisse: TagRequested (von jeder Box, sobald TeddyCloud es kann) und TagValid/TagInvalid (Boxen mit RTNL).

Log: Ohne RTNL meldet die Box das Auflegen einer Figur nicht direkt. Sie schickt aber bei fast jedem Auflegen einen
„claim“ (bzw. bei neuem Inhalt eine Inhaltsanfrage) an TeddyCloud – diese Zeilen werten wir aus:
  >> client claim requested rUID <ruid>
  >> client requested content for rUID <ruid>
Welche Box es war, steht nicht im Log. Dafür verrät es, welchen Stand eine Box gespeichert hat (box_state).
"""
import logging
import re
import struct
import threading
import time
from datetime import datetime

import httpx

from . import config, db

log = logging.getLogger("boxlog")
LINE = re.compile(r"^(\S+)\s.*?(claim requested rUID|requested content for rUID) ([0-9a-f]{16})")
# Beim Aufwachen meldet die Box ihren Speicher: „uid: E004…, nocloud: 1, live: 0, updated: 0, audioid: 6AE79882 (…)“
FRESH = re.compile(r"^(\S+)\s.*process_freshness_check\|\s+uid: (E0[0-9A-F]{14}), .*?audioid: ([0-9A-F]{8})")
_state = {"ok": None, "error": ""}
_live = {"on": False, "tags": False}      # verbunden / schon eine Figur gemeldet bekommen
_asked = {"names": {}, "ts": 0.0, "last": {}, "ok": False}
ASK_S, ASK_IDLE_S = 3, 30       # solange jemand die App offen hat / sonst
_looked = 0.0


def _frames(raw):
    """Docker-Log-Stream (ohne TTY) ist gemultiplext: 8 Byte Kopf (Typ, 0, 0, 0, Länge) + Daten."""
    out, i = [], 0
    while i + 8 <= len(raw):
        size = struct.unpack(">I", raw[i + 4:i + 8])[0]
        out.append(raw[i + 8:i + 8 + size])
        i += 8 + size
    if i == 0 and raw:   # Container mit TTY: kein Multiplexing
        return [raw]
    return out


def _ts(iso):
    return datetime.fromisoformat(iso[:26].replace("Z", "") + "+00:00").timestamp()


def poll(since):
    r = httpx.get(config.TC_LOG_URL, params={"stdout": 1, "stderr": 1, "timestamps": 1, "since": int(since)}, timeout=15)
    r.raise_for_status()
    events, cache = [], []
    for chunk in _frames(r.content):
        for line in chunk.decode("utf-8", "replace").splitlines():
            m = LINE.search(line)
            if m:
                events.append((_ts(m.group(1)), m.group(3), "claim" if m.group(2).startswith("claim") else "content"))
                continue
            f = FRESH.search(line)
            if f:
                cache.append((f.group(2), int(f.group(3), 16), _ts(f.group(1))))
    if cache:
        store_cache(cache)
    return events


def store_cache(rows):
    """Welche Audio-ID hat eine Box für eine Figur gespeichert (letzte Meldung je ID)."""
    with db.tx() as c:
        c.executemany("""INSERT INTO box_cache(uid, audio_id, ts) VALUES(?,?,?)
                         ON CONFLICT(uid, audio_id) DO UPDATE SET ts=MAX(ts, excluded.ts)""", rows)


def box_state(t):
    """Hat die Box den aktuellen Stand eines Custom-Tonies? -> current | old | pending | None
    TeddyCloud vergibt Audio-IDs als Zeit - 0x50000000; die Box meldet sie mit dem Versatz zurück."""
    if not config.TC_LOG_URL or t["mode"] != "playlist" or not t["built_audio_id"]:
        return None
    expected = (int(t["built_audio_id"]) + 0x50000000) & 0xFFFFFFFF
    built_at = t["built_at"] or ((t["hint_until"] or 0) - 900)
    from . import tc
    ruid = tc.uid_to_ruid(t["uid"])
    if db.q1("SELECT 1 FROM box_cache WHERE uid=? AND audio_id=?", (t["uid"], expected)) or \
            db.q1("SELECT 1 FROM tag_events WHERE ruid=? AND kind='content' AND ts>?", (ruid, built_at)):
        return "current"
    if db.q1("SELECT 1 FROM box_cache WHERE uid=? AND ts>?", (t["uid"], built_at)):
        return "old"
    return "pending"


def store(events, box=None):
    added = 0
    for ts, ruid, kind in sorted(events):
        last = db.q1("SELECT id, ts, box FROM tag_events WHERE ruid=? ORDER BY ts DESC LIMIT 1", (ruid,))
        if last and ts - last["ts"] < 20:   # claim + content desselben Auflegens zusammenfassen
            if box and not last["box"] and abs(ts - last["ts"]) < 60:
                with db.tx() as c:
                    c.execute("UPDATE tag_events SET box=? WHERE id=?", (box, last["id"]))
            continue
        with db.tx() as c:
            c.execute("INSERT INTO tag_events(ruid, ts, kind, box) VALUES(?,?,?,?)", (ruid, ts, kind, box))
        added += 1
    return added


def loop():
    last = time.time() - 120
    while True:
        try:
            events = poll(last - 2)
            if events:
                store(events)
                last = max(last, max(e[0] for e in events))
            else:
                last = max(last, time.time() - 30)
            _state.update(ok=True, error="")
        except Exception as e:
            if _state["ok"] is not False:
                log.warning("TeddyCloud-Log nicht lesbar (%s) – „Zuletzt aufgelegt“ pausiert", e)
            _state.update(ok=False, error=str(e)[:200])
            time.sleep(27)
        time.sleep(3)


def looked():
    """Jemand hat die App offen: häufiger nachfragen."""
    global _looked
    _looked = time.time()


def ask():
    """Letzte Figur jeder Box erfragen."""
    from . import tc
    now = time.time()
    if now - _asked["ts"] > 60:
        _asked.update(ts=now, names={b["ID"]: b.get("boxName") or b["ID"] for b in tc.boxes() if b.get("ID")})
    for box in _asked["names"]:
        ruid = tc.box_setting(box, "internal.last_ruid").lower()
        if not re.fullmatch(r"[0-9a-f]{16}", ruid) or ruid == "f" * 16 or _asked["last"].get(box) == ruid:
            continue
        ts = tc.box_setting(box, "internal.last_ruid_time")
        store([(min(int(ts), now) if ts.isdigit() and int(ts) > 0 else now, ruid, "claim")], box)
        _asked["last"][box] = ruid
    _asked["ok"] = bool(_asked["names"])


def ask_loop():
    from . import tc
    while True:
        try:
            if tc.STATE["ok"] and not tc.STATE["auth"]:
                ask()
        except Exception as e:      # TeddyCloud gerade weg oder anders als bekannt: Das meldet schon die Überwachung
            log.debug("Letzte Figur nicht erfragt: %s", e)
        waited = 0
        while waited < ASK_IDLE_S and time.time() - _looked > 15:
            time.sleep(1)
            waited += 1
        time.sleep(ASK_S)


def box_name(box):
    return db.get_setting(f"box_name_{box}") or _asked["names"].get(box) if box else None


def favourites(days=30, limit=5):
    """Am häufigsten aufgelegt: [(ruid, wie oft)]"""
    return [(r["ruid"], r["n"]) for r in db.q("""SELECT ruid, COUNT(*) n FROM tag_events WHERE ts>? GROUP BY ruid HAVING n>1
                                                 ORDER BY n DESC, MAX(ts) DESC LIMIT ?""", (time.time() - days * 86400, limit))]


def prune():
    """Verlauf auf 90 Tage begrenzen."""
    with db.tx() as c:
        c.execute("DELETE FROM tag_events WHERE ts < ?", (time.time() - 90 * 86400,))


def _ruid(value):
    """Figur aus einem Ereignis: TagRequested schickt {"ruid", "box"}, TagValid die UID."""
    text = str(value.get("ruid") if isinstance(value, dict) else value or "")
    if not re.fullmatch(r"[0-9A-Fa-f]{16}", text):
        return None
    from . import tc
    return tc.uid_to_ruid(text) if text.upper().startswith("E0") else text.lower()


def listen():
    from . import tc
    while True:
        try:
            if tc.STATE["ok"] and not tc.STATE["auth"] and tc.has_json_store():
                for kind, data in tc.events():
                    _live["on"] = True
                    ruid = _ruid(data) if kind in ("TagRequested", "TagValid", "TagInvalid") else None
                    if ruid:
                        _live["tags"] = True
                        store([(time.time(), ruid, "claim")])
        except Exception as e:
            if _live["on"]:
                log.info("Live-Ereignisse unterbrochen: %s", e)
        _live["on"] = False
        time.sleep(3 if tc.STATE["ok"] is None else 30)     # gleich nach dem Start ist der Zustand noch unbekannt


def enabled():
    return bool(config.TC_LOG_URL) or _live["tags"] or _asked["ok"]


def status():
    works = _asked["ok"] or (_live["tags"] and _live["on"])
    return {"enabled": enabled(), **_state, "live": _live["on"], **({"ok": True, "error": ""} if works else {})}


def start():
    if config.TC_LOG_URL:
        threading.Thread(target=loop, daemon=True, name="boxlog").start()
    threading.Thread(target=ask_loop, daemon=True, name="tc-boxes").start()
    threading.Thread(target=listen, daemon=True, name="tc-events").start()
