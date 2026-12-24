"""Überwachung: Was klemmt gerade? Meldet es in der App und auf Wunsch aufs Handy (ntfy) oder an eine Webhook-Adresse.

Jede Minute wird geprüft. Gemeldet wird ein Problem erst, wenn es eine Weile besteht (ein Neustart von TeddyCloud ist keins),
dann einmal, und noch einmal, wenn es vorbei ist.
"""
import ipaddress
import json
import logging
import os
import platform
import re
import shutil
import threading
import time
from urllib.parse import urlsplit

from . import boxlog, builder, compat, config, db, media, security, tc, tls

log = logging.getLogger("watch")
VERSION = {"app": ""}
_since = {}         # Problem -> seit wann
_loop = {"thread": None, "beat": 0.0}

# Schlüssel: (nach wie vielen Sekunden melden, Titel de, Titel en)
KINDS = {
    "teddycloud": (300, "TeddyCloud ist nicht erreichbar", "TeddyCloud is not reachable"),
    "login": (300, "TeddyCloud verlangt eine Anmeldung", "TeddyCloud asks for a login"),
    "compat": (300, "TeddyCloud antwortet anders als erwartet", "TeddyCloud answers differently than expected"),
    "tonies": (900, "Ein Tonie lässt sich nicht laden", "A tonie cannot be loaded"),
    "space": (0, "Der Speicherplatz wird knapp", "Running out of disk space"),
    "backup": (0, "Die tägliche Sicherung fehlt", "The daily backup is missing"),
    "worker": (300, "Der Teddy Manager hängt, bitte neu starten", "Teddy Manager is stuck, please restart it"),
    "certificate": (0, "Das HTTPS-Zertifikat läuft bald ab", "The HTTPS certificate expires soon"),
    "podcasts": (86400, "Ein Podcast lässt sich nicht aktualisieren", "A podcast cannot be updated"),
    # Einmalige Ereignisse
    "repaired": (0, "Die Datenbank war beschädigt und wurde aus der Sicherung wiederhergestellt",
                 "The database was damaged and has been restored from the backup"),
    "tc_update": (0, "TeddyCloud wurde aktualisiert", "TeddyCloud was updated"),
    "update": (0, "Neue Version des Teddy Managers", "New version of Teddy Manager"),
    "test": (0, "Testnachricht vom Teddy Manager", "Test message from Teddy Manager"),
}


def problems():
    """{Schlüssel: Einzelheiten} – nur, was gerade nicht stimmt."""
    out = {}
    if tc.STATE["ok"] is False:
        out["teddycloud"] = tc.STATE["error"]
    elif tc.STATE["auth"]:
        out["login"] = ""
    elif compat.STATE["ok"] is False:
        out["compat"] = f"TeddyCloud {compat.STATE['version']}"
    if tc.STATE["ok"]:
        bad = db.q("SELECT name FROM tonies WHERE status='error' AND deleted_at IS NULL ORDER BY name")
        if bad:
            out["tonies"] = ", ".join(t["name"] for t in bad[:5]) + (" …" if len(bad) > 5 else "")
    free = shutil.disk_usage(config.LIB_DIR).free
    if free < 2_000_000_000:
        out["space"] = f"{free / 1e9:.1f} GB"
    newest = next(iter(db.backups()), None)
    if time.time() - (os.path.getmtime(newest) if newest else started) > 2 * 86400:
        out["backup"] = time.strftime("%Y-%m-%d", time.localtime(os.path.getmtime(newest))) if newest else "–"
    if not builder.worker.is_alive() or (builder.worker.current is None and builder.worker.overdue() > 120):
        out["worker"] = ""
    until = tls.own_until()
    if until and until - time.time() < 14 * 86400:
        out["certificate"] = time.strftime("%Y-%m-%d", time.localtime(until))
    pods = db.q("SELECT title FROM podcasts WHERE status='error' AND deleted_at IS NULL")
    if pods:
        out["podcasts"] = ", ".join(p["title"] for p in pods[:3])
    return out


started = time.time()


def lang():
    return "de" if db.get_setting("lang") == "de" else "en"


def title(key, resolved=False):
    text = KINDS[key][1 if lang() == "de" else 2]
    return (("Wieder in Ordnung: " if lang() == "de" else "Resolved: ") + text) if resolved else text


def event(key, info="", resolved=False):
    """Festhalten (für „Zustand“ in der App) und verschicken."""
    with db.tx() as c:
        c.execute("INSERT INTO notices(ts,kind,info,resolved) VALUES(?,?,?,?)", (time.time(), key, info[:300], int(resolved)))
        c.execute("DELETE FROM notices WHERE ts<?", (time.time() - 90 * 86400,))
    (log.info if resolved or key in ("tc_update", "update", "test") else log.warning)("%s %s", title(key, resolved), info)
    threading.Thread(target=_send_quietly, args=(key, info, resolved), daemon=True).start()


def tick():
    now, current = time.time(), problems()
    for key, info in current.items():
        entry = _since.setdefault(key, {"at": now, "told": False})
        if not entry["told"] and now - entry["at"] >= KINDS[key][0]:
            entry["told"] = True
            event(key, info)
    for key in [k for k in _since if k not in current]:
        if _since.pop(key)["told"]:
            event(key, "", True)
    if db.get_setting("repaired"):
        db.set_setting("repaired", None)
        event("repaired")
    return current


def _run():
    while True:
        try:
            tick()
        except Exception:
            log.exception("Überwachung")
        _loop["beat"] = time.time()
        time.sleep(60)


def start(version):
    VERSION["app"] = version
    compat.on_update(lambda old, new, bad: event("tc_update", f"{old} → {new}" + (", " + title("compat") if bad else "")))
    _loop["thread"] = threading.Thread(target=_run, daemon=True, name="watch")
    _loop["thread"].start()


def notices(limit=30):
    return [{"ts": r["ts"], "kind": r["kind"], "info": r["info"], "resolved": bool(r["resolved"]),
             "ok": bool(r["resolved"]) or r["kind"] in ("tc_update", "update", "test")}
            for r in db.q("SELECT * FROM notices ORDER BY id DESC LIMIT ?", (limit,)) if r["kind"] in KINDS]


# ---------------------------------------------------------------- Verschicken

def send(key, info="", resolved=False):
    """Wirft eine Ausnahme, wenn es nicht klappt (für den Test-Knopf)."""
    url, form = db.get_setting("notify_url"), db.get_setting("notify_type") or "ntfy"
    if not url:
        return False
    text = title(key, resolved)
    with security.client(15) as c:
        if form == "ntfy":          # als JSON an den Server, damit Umlaute auch im Titel ankommen
            parts = urlsplit(url)
            topic = parts.path.strip("/")
            r = c.post(f"{parts.scheme}://{parts.netloc}/", json={"topic": topic, "title": "Teddy Manager", "message": f"{text}\n{info}".strip(),
                                                                  "priority": 3 if resolved or key in ("tc_update", "update", "test") else 4})
        else:
            r = c.post(url, json={"app": "teddy-manager", "event": key, "resolved": resolved, "title": text, "message": info, "time": int(time.time())})
        r.raise_for_status()
    return True


def _send_quietly(*args):
    for wait in (0, 30, 300):
        time.sleep(wait)
        try:
            send(*args)
            return
        except Exception as e:
            log.warning("Benachrichtigung nicht verschickt: %s", redact(str(e)))


# ---------------------------------------------------------------- Messwerte und Fehlerbericht

def metrics():
    """Prometheus-Text. Nur Zahlen, keine Namen."""
    def count(sql):
        return db.q1(sql)["n"]
    usage, now = shutil.disk_usage(config.LIB_DIR), time.time()
    newest = next(iter(db.backups()), None)
    rows = [("up", "Teddy Manager is running", 1), ("teddycloud_up", "TeddyCloud is reachable", int(bool(tc.STATE["ok"]))),
            ("teddycloud_compatible", "TeddyCloud answers as expected", int(compat.STATE["ok"] is not False)),
            ("tonies", "Custom tonies", count("SELECT COUNT(*) n FROM tonies WHERE deleted_at IS NULL")),
            ("tonies_failed", "Custom tonies with an error", count("SELECT COUNT(*) n FROM tonies WHERE deleted_at IS NULL AND status='error'")),
            ("media", "Songs, stories and episodes", count("SELECT COUNT(*) n FROM media WHERE deleted_at IS NULL")),
            ("queue", "Tonies waiting to be built", len(builder.worker.due) + (builder.worker.current is not None)),
            ("disk_free_bytes", "Free space in the library", usage.free), ("disk_total_bytes", "Size of the library's disk", usage.total),
            ("backup_age_seconds", "Age of the newest database backup", int(now - os.path.getmtime(newest)) if newest else -1),
            ("problems", "Current problems", len(problems())), ("uptime_seconds", "Seconds since the start", int(now - started))]
    out = [f"# HELP teddy_manager_{n} {h}\n# TYPE teddy_manager_{n} gauge\nteddy_manager_{n} {v}" for n, h, v in rows]
    out.append("# HELP teddy_manager_info Versions\n# TYPE teddy_manager_info gauge\nteddy_manager_info"
               f'{{version="{VERSION["app"]}",teddycloud="{re.sub(chr(34) + "|" + chr(92) * 2, "", tc.STATE["version"] or "")}"}} 1')
    return "\n".join(out) + "\n"


def _ipv6(m):
    try:
        ipaddress.IPv6Address(m.group(0).split("%")[0])
        return "<ip>"
    except ValueError:
        return m.group(0)           # Uhrzeit oder Ähnliches


def redact(text, names=()):
    """Was in einem öffentlichen Fehlerbericht nichts zu suchen hat: Adressen, Kennungen, Namen."""
    text = re.sub(r"\b[\w.+-]+@[\w-]+\.[\w.]+\b", "<mail>", text)
    text = re.sub(r"(https?://)[^\s/\"')]+(/[^\s\"')]*)?", lambda m: m.group(1) + "<address>" + ("/…" if m.group(2) and m.group(2) != "/" else ""), text)
    text = re.sub(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", "<ip>", text)
    text = re.sub(r"(?<![\w:.])[0-9A-Fa-f:]*:[0-9A-Fa-f:]*:[0-9A-Fa-f:.]*(?:%\w+)?", _ipv6, text)
    text = re.sub(r"\b[\w-]+(?:\.[\w-]+)*\.(?:local|lan|home|box|internal|intranet|arpa|localdomain)\b", "<host>", text)
    text = re.sub(r"(Anfrage abgelehnt \(\w+) [^)]*\)", r"\1 <host>)", text)
    text = re.sub(rf"({re.escape(config.TM_SUB)}/\w+/)[^\s\"'),]+", r"\1…", text)       # Dateinamen enthalten den Namen des Tonies
    text = re.sub(r"\b[0-9a-f]{4}-[\w.-]+\.taf\b", "….taf", text)
    text = re.sub(r"\b(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}\b|\b[0-9A-Fa-f]{12}\b", "<box>", text)
    text = re.sub(r"\b(E0[0-9A-F]{2})[0-9A-F]{8}([0-9A-F]{4})\b", r"\1…\2", text)
    text = re.sub(r"\b([0-9a-f]{4})[0-9a-f]{8}([0-9a-f]{2}e0|[0-9a-f]{4})\b", r"\1…\2", text)
    for n in sorted((n for n in names if len(n) > 2), key=len, reverse=True):
        text = text.replace(n, "<name>")
    return text


def report(checks):
    """Text für einen Fehlerbericht auf GitHub."""
    names = {r["n"] for sql in ("SELECT name n FROM tonies", "SELECT title n FROM media", "SELECT artist n FROM media", "SELECT title n FROM podcasts",
                                "SELECT name n FROM stations", "SELECT orig_name n FROM media") for r in db.q(sql) if r["n"]}
    names |= {media.slugify(n, 80) for n in names} - {"titel"}
    names |= {db.get_setting("tc_user") or "", *(r["value"] for r in db.q("SELECT value FROM settings WHERE key LIKE 'box_name_%'"))}
    c = compat.status()
    head = {"Teddy Manager": VERSION["app"], "TeddyCloud": tc.STATE["version"] or tc.STATE["error"] or "–", "Python": platform.python_version(),
            "System": f"{platform.system()} {platform.release()} {platform.machine()}", "Encoder": f"{c['encoder']} {c['encoder_error']}".strip(),
            "Last placed": json.dumps(boxlog.status()), "HTTPS": tls.status()["enabled"], "Metrics": metrics_line()}
    lines = [f"{k}: {v}" for k, v in head.items()] + ["", "Checks:"]
    lines += [f"  {'ok  ' if x['ok'] else 'FAIL' if x['ok'] is False else '–   '} {x['key']} {x['info']}" for x in checks]
    lines += ["", "Problems:"] + [f"  {k} {v}" for k, v in problems().items()]
    try:
        with open(config.LOG_PATH, encoding="utf-8", errors="replace") as f:
            lines += ["", "Log:"] + [x.rstrip() for x in f.readlines()[-200:]]
    except OSError:
        pass
    return redact("\n".join(lines), names) + "\n"


def metrics_line():
    return " ".join(x.replace("teddy_manager_", "").replace(" ", "=") for x in metrics().splitlines() if not x.startswith("#") and "info{" not in x)
