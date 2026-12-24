"""Client für die TeddyCloud-HTTP-API (getestet mit v0.7.0 und v0.7.1).

Genutzte Endpunkte (alle auch von der TeddyCloud-Weboberfläche verwendet):
  GET  /api/getTagIndex, /api/getTagInfo?ruid=
  POST /content/json/set/<ruid>              (source, tonie_model, live, nocloud)
  POST /api/fileEncode?special=library       (source=… mehrfach, target=…)  -> TAF, ein Kapitel je Quelle
  GET  /api/fileIndexV2?special=library&path=
  POST /api/toniesCustomJsonUpsert, /api/toniesCustomJsonDelete
  GET  /api/toniesJsonReload, /api/toniesJsonUpdate, /api/triggerWriteConfig
  GET  /content/download/<pfad>?tracks=      (einzelne Kapitel, ab 0.7.1)
  POST /api/auth/login                       (nur wenn in TeddyCloud die Web-Anmeldung aktiv ist, ab 0.7.1)

Verbindung: eine gemeinsame Verbindung (Cookies bleiben erhalten), kurze Wiederholungen bei Netzwerkfehlern,
Anmeldung bei HTTP 401 mit den hinterlegten Zugangsdaten. STATE hält fest, ob TeddyCloud erreichbar ist.
"""
import json
import logging
import os
import threading
import time

import httpx

from . import config, db, journal

log = logging.getLogger("tc")


class TCError(Exception):
    pass


class AuthRequired(TCError):
    """TeddyCloud verlangt eine Anmeldung (Web-Login aktiv), Zugangsdaten fehlen oder sind falsch."""


class DuplicateAudioId(TCError):
    """Ein fremder Eintrag in tonies.custom.json beschreibt dieselbe TAF (audio_id+hash)."""


STATE = {"ok": None, "since": None, "error": "", "auth": False, "version": None, "checked": None}
_lock = threading.Lock()
_shared = {"client": None}
RETRIES = (0.5, 1.5, 4.0)       # Wartezeiten zwischen Versuchen bei Netzwerkfehlern


def credentials():
    return ((db.get_setting("tc_user") or os.environ.get("TC_USER", "")).strip(),
            db.get_setting("tc_pass") or os.environ.get("TC_PASS", ""))


def _client(timeout=None):
    """Gemeinsamer Client (Verbindungen und Anmelde-Cookie werden wiederverwendet)."""
    with _lock:
        if _shared["client"] is None:
            _shared["client"] = httpx.Client(base_url=config.TC_URL, timeout=30.0,
                                             limits=httpx.Limits(max_connections=8, max_keepalive_connections=4))
        return _shared["client"]


def _reset_client():
    """Neue Verbindung für alle folgenden Anfragen. Die alte wird erst später geschlossen, damit laufende Anfragen
    anderer Threads (z. B. ein langes Kodieren) nicht abbrechen."""
    with _lock:
        c, _shared["client"] = _shared["client"], None
    if c:
        t = threading.Timer(600, lambda: _close_quietly(c))
        t.daemon = True
        t.start()


def _close_quietly(c):
    try:
        c.close()
    except Exception:
        pass


def _mark(ok, error=""):
    was = STATE["ok"]
    STATE.update(ok=ok, error=error, checked=time.time())
    if ok != was:
        STATE["since"] = time.time()
        if was is not None:
            log.warning("TeddyCloud %s%s", "wieder erreichbar" if ok else "nicht erreichbar", f": {error}" if error else "")
        for cb in list(_listeners):
            try:
                cb(ok, was)
            except Exception:
                log.exception("Listener")


_listeners = []


def on_change(cb):
    """cb(ok, vorher) wird aufgerufen, wenn TeddyCloud erreichbar/unerreichbar wird (vorher None = erster Check)."""
    _listeners.append(cb)


def login():
    user, pw = credentials()
    if not user:
        raise AuthRequired("TeddyCloud verlangt eine Anmeldung – Benutzer und Passwort in den Einstellungen hinterlegen.")
    try:
        r = _client().post("/api/auth/login", json={"username": user, "password": pw}, timeout=10)
    except httpx.HTTPError as e:
        raise TCError(f"TeddyCloud nicht erreichbar ({type(e).__name__})") from e
    if r.status_code != 200:
        STATE["auth"] = True
        raise AuthRequired(f"Anmeldung bei TeddyCloud fehlgeschlagen (HTTP {r.status_code}).")
    try:   # Token zusätzlich als Bearer merken (Cookie kommt ohnehin)
        tok = (r.json() or {}).get("token") or (r.json() or {}).get("access_token")
    except ValueError:
        tok = None
    if tok:
        _client().headers["Authorization"] = f"Bearer {tok}"
    STATE["auth"] = False
    log.info("Bei TeddyCloud angemeldet (%s)", user)


def auth_headers():
    """Für direkte Abrufe (Audio-Proxy): Anmelde-Cookie bzw. Token der gemeinsamen Verbindung."""
    c = _client()
    h = {}
    if "Authorization" in c.headers:
        h["Authorization"] = c.headers["Authorization"]
    cookie = "; ".join(f"{k}={v}" for k, v in c.cookies.items())
    if cookie:
        h["Cookie"] = cookie
    return h


def request(method, path, *, params=None, data=None, json_body=None, content=None, headers=None, timeout=30.0,
            idempotent=None):
    """Anfrage mit Wiederholung bei Netzwerkfehlern und Anmeldung bei 401. Gibt die Antwort (jeder Status) zurück.
    Nicht idempotente Anfragen (POST) werden nur wiederholt, wenn die Verbindung gar nicht zustande kam."""
    idempotent = method == "GET" if idempotent is None else idempotent
    logged_in = False
    attempt = 0
    known_down = STATE["ok"] is False       # dann nicht jeden Aufruf warten lassen; die Überwachung meldet, wenn sie zurück ist
    retries = () if known_down else RETRIES
    timeout = httpx.Timeout(timeout, connect=2 if known_down else 5)
    while True:
        try:
            r = _client().request(method, path, params=params, data=data, json=json_body, content=content,
                                  headers=headers, timeout=timeout)
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.RemoteProtocolError, httpx.ReadError,
                httpx.ReadTimeout, httpx.PoolTimeout) as e:
            safe = idempotent or isinstance(e, (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout))
            if safe and attempt < len(retries):
                if isinstance(e, (httpx.RemoteProtocolError, httpx.ReadError)):
                    _reset_client()   # abgebrochene Keep-Alive-Verbindung (z. B. nach TeddyCloud-Neustart)
                time.sleep(retries[attempt])
                attempt += 1
                continue
            msg = f"TeddyCloud nicht erreichbar ({type(e).__name__}: {e})"
            _mark(False, msg)
            raise TCError(msg) from e
        except httpx.HTTPError as e:
            msg = f"TeddyCloud nicht erreichbar ({type(e).__name__}: {e})"
            _mark(False, msg)
            raise TCError(msg) from e
        except RuntimeError as e:          # Client wurde inzwischen geschlossen -> mit neuem noch einmal
            if attempt < len(RETRIES):
                _reset_client()
                attempt += 1
                continue
            raise TCError(f"TeddyCloud-Verbindung: {e}") from e
        if r.status_code == 401 and not logged_in and path != "/api/auth/login":
            STATE["auth"] = True
            try:
                login()
            except AuthRequired:
                _mark(True)
                STATE["auth"] = True
                raise
            logged_in = True
            continue
        if r.status_code != 401:
            STATE["auth"] = False
        _mark(True)
        return r


def _reason(r):
    """Text der Fehlerantwort für die Anzeige; TeddyClouds HTML-Fehlerseite sagt nicht mehr als der Statuscode."""
    text = r.text.strip()
    return "" if text[:200].lstrip().lower().startswith(("<!doctype", "<html")) else ": " + text[:300] if text else ""


def _call(method, path, *, params=None, data=None, json_body=None, content=None, timeout=30.0, idempotent=None):
    r = request(method, path, params=params, data=data, json_body=json_body, content=content, timeout=timeout,
                idempotent=idempotent)
    if r.status_code != 200:
        raise TCError(f"TeddyCloud {method} {path} -> HTTP {r.status_code}{_reason(r)}")
    return r


class Unexpected(TCError):
    """TeddyCloud antwortet, aber anders als bisher (z. B. nach einem Update). Dann lieber nichts tun als raten."""


def _json(r, what, key=None, kind=list):
    """Antwort lesen und prüfen, ob sie so aussieht, wie wir sie kennen."""
    try:
        data = r.json()
        value = data if key is None else data[key]
        if not isinstance(value, kind):
            raise TypeError(type(value).__name__)
        return [x for x in value if isinstance(x, dict)] if kind is list else value
    except (ValueError, KeyError, TypeError) as e:
        raise Unexpected(f"TeddyCloud antwortet anders als erwartet ({what}).") from e


def uid_to_ruid(uid):
    b = bytes.fromhex(uid)
    return b[::-1].hex()


def ruid_to_uid(ruid):
    return bytes.fromhex(ruid)[::-1].hex().upper()


def tag_index():
    return _json(_call("GET", "/api/getTagIndex"), "getTagIndex", "tags")


def tag_info(ruid):
    """Leer, wenn TeddyCloud den Tag nicht kennt (404) – z. B. nach einer Neuinstallation von TeddyCloud."""
    r = request("GET", "/api/getTagInfo", params={"ruid": ruid})
    if r.status_code == 404:
        return {}
    if r.status_code != 200:
        raise TCError(f"TeddyCloud GET /api/getTagInfo -> HTTP {r.status_code}{_reason(r)}")
    return _json(r, "getTagInfo", "tagInfo", dict)


def _content_set(ruid, **fields):
    data = {k: ("true" if v is True else "false" if v is False else str(v)) for k, v in fields.items()}
    _call("POST", f"/content/json/set/{ruid}", data=data, idempotent=True)


def content_state(info):
    """Das, was der Teddy Manager an einer Figur ändert, so wie es gerade in TeddyCloud steht."""
    return {"source": info.get("source") or "", "tonie_model": (info.get("tonieInfo") or {}).get("model") or "",
            "live": bool(info.get("live")), "nocloud": bool(info.get("nocloud"))}


def content_set(ruid, action="content", **fields):
    """Figur in TeddyCloud ändern: vorher merken, was dort stand (journal, für „zurück“ und die Deinstallation), hinterher
    nachsehen, ob es angekommen ist."""
    if action == "content" and db.get_setting("uninstalled"):       # ein Bau, der bei der Deinstallation noch lief
        raise TCError("Der Teddy Manager wird gerade entfernt.")
    before = content_state(tag_info(ruid))
    after = {**before, **fields}
    if before != after:
        journal.add(ruid, action, before, after)
    _content_set(ruid, **fields)
    if "source" in fields:
        got = tag_info(ruid)
        if got and (got.get("source") or "") != fields["source"]:
            raise Unexpected("TeddyCloud hat die Änderung an der Figur nicht übernommen.")
    if action == "release":
        journal.released(ruid)


def encode(sources, target, timeout):
    """sources/target relativ zur Library. TeddyCloud dekodiert per ffmpeg zu 48 kHz Stereo."""
    data = {"source": list(sources), "target": target}  # httpx sendet Listen als wiederholte Felder
    r = _call("POST", "/api/fileEncode", params={"special": "library"}, data=data, timeout=timeout)
    if r.text.strip() != "OK":
        raise TCError(f"Kodieren fehlgeschlagen: {r.text.strip()[:300]}")


def file_index(path):
    return _json(_call("GET", "/api/fileIndexV2", params={"special": "library", "path": path}), "fileIndexV2", "files")


def custom_upsert(entry):
    r = request("POST", "/api/toniesCustomJsonUpsert", content=json.dumps(entry, ensure_ascii=False).encode(),
                headers={"Content-Type": "application/json"}, idempotent=True)
    if r.status_code == 400 and "Duplicate audio_id" in r.text:
        raise DuplicateAudioId(r.text.strip()[:300])
    if r.status_code != 200:
        raise TCError(f"tonies.custom.json konnte nicht geschrieben werden: {r.text.strip()[:300]}")


def custom_delete(models):
    r = request("POST", "/api/toniesCustomJsonDelete", json_body={"models": models}, idempotent=True)
    # 4xx, wenn der Eintrag nicht (mehr) existiert -> für uns gleichbedeutend mit Erfolg
    if r.status_code >= 500:
        raise TCError(f"Eintrag konnte nicht gelöscht werden: {r.text.strip()[:300]}")


def reload_tonies():
    _call("GET", "/api/toniesJsonReload")


def boxes():
    return _json(_call("GET", "/api/getBoxes"), "getBoxes", "boxes")


def box_setting(box_id, key):
    """Einstellung einer Box (Overlay = Box-ID, z. B. toniebox.max_vol_spk)."""
    return _call("GET", f"/api/settings/get/{key}", params={"overlay": box_id}).text.strip()


def set_box_setting(box_id, key, value):
    """Wird der Box beim nächsten Abgleich (Freshness-Check) mitgeschickt."""
    _call("POST", f"/api/settings/set/{key}", params={"overlay": box_id}, content=str(value).encode(), idempotent=True)
    # TeddyCloud 0.7.0 schickt „OK“ mit Content-Length 0 (Antwort kommt leer an) – daher Wert zurücklesen
    got = box_setting(box_id, key)
    if got != str(value):
        raise TCError(f"Einstellung {key} nicht übernommen (gesetzt {value}, gelesen {got or '–'})")


def save_settings():
    """TeddyCloud hält per API gesetzte Werte nur im Speicher; ohne Speichern sind sie nach dem nächsten
    Neustart weg (die eigene Weboberfläche ruft dafür ebenfalls triggerWriteConfig auf)."""
    _call("GET", "/api/triggerWriteConfig")


def version():
    text = _call("GET", "/api/settings/get/internal.version.id", timeout=8).text.strip()
    return "" if text.startswith("<") else text[:40]


def has_json_store():
    """Eigener Speicher in TeddyCloud (nach 0.7.1). Unbekannte Adressen beantwortet TeddyCloud mit einer HTML-Seite."""
    r = request("GET", "/api/jsonStore/teddy-manager")
    text = r.text.strip()
    return r.status_code in (200, 404) and bool(text) and not text.startswith("<")


def events():
    """Live-Ereignisse als (Name, Daten). Endet mit einer Ausnahme, wenn die Verbindung abbricht.
    Nur für Versionen mit has_json_store(): In älteren kann eine dauerhafte Verbindung TeddyCloud blockieren."""
    with httpx.Client(base_url=config.TC_URL, headers=auth_headers(), timeout=httpx.Timeout(45, connect=5)) as c:   # Lebenszeichen alle 15 s
        with c.stream("GET", "/api/sse") as r:
            if r.status_code != 200:
                raise TCError(f"TeddyCloud GET /api/sse -> HTTP {r.status_code}")
            for line in r.iter_lines():
                if line.startswith("data:"):
                    try:
                        d = json.loads(line[5:])
                        yield d["type"], d.get("data")
                    except (ValueError, KeyError, TypeError):
                        continue


def update_tonies_json():
    """Offizielle Figurenliste (tonies.json) in TeddyCloud neu herunterladen."""
    _call("GET", "/api/toniesJsonUpdate", timeout=120)


def ping():
    """Erreichbarkeit prüfen und Version merken (für Statusanzeige und Überwachung)."""
    try:
        STATE["version"] = version() or "?"      # „?“: erreichbar, sagt aber nicht, welche Version
        return True
    except AuthRequired:
        return True
    except TCError:
        return False


_pings = []


def on_ping(cb):
    """cb() nach jeder regelmäßigen Prüfung der Verbindung."""
    _pings.append(cb)


def _monitor():
    while True:
        try:
            ping()
            for cb in list(_pings):
                cb()
        except Exception:
            log.exception("TeddyCloud-Überwachung")
        time.sleep(30 if STATE["ok"] else 10)


def start_monitor():
    threading.Thread(target=_monitor, daemon=True, name="tc-monitor").start()
