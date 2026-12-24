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
import re
import secrets
import socket
import threading
import time
from urllib.parse import urlsplit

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


def verify():
    """TeddyClouds Zertifikat ist immer selbst ausgestellt. Sicherer als http ist es trotzdem."""
    return not config.TC_URL.startswith("https:")


def credentials():
    user, pw = (db.get_setting("tc_user") or "").strip(), db.get_setting("tc_pass") or ""
    if not config.TC_URL_FIXED:
        if db.get_setting("tc_login_url") not in (None, config.TC_URL):     # für eine andere Adresse eingetragen, geht nur dorthin
            user = pw = ""
        if db.get_setting("tc_url"):    # in der App gewählt: Zugangsdaten aus der Compose-Datei gehören zu einer anderen Adresse
            return user, pw
    return user or os.environ.get("TC_USER", "").strip(), pw or os.environ.get("TC_PASS", "")


def _client(timeout=None):
    """Gemeinsamer Client (Verbindungen und Anmelde-Cookie werden wiederverwendet)."""
    with _lock:
        if _shared["client"] is None:
            _shared["client"] = httpx.Client(base_url=config.TC_URL, timeout=30.0, verify=verify(),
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


def file_index(path, area="library"):
    return _json(_call("GET", "/api/fileIndexV2", params={"special": area, "path": path}), "fileIndexV2", "files")


def make_dir(path, area="library"):
    """Meldet einen Fehler, wenn es den Ordner schon gibt – ob er da ist, zeigt sich beim Hochladen."""
    request("POST", "/api/dirCreate", params={"special": area}, content=path.encode(), idempotent=True)


class _Form:
    """Datei als Formular. Bis 0.7.1 legt TeddyCloud eine leere Datei an, wenn der Kopf und der Anfang der Datei in getrennten Paketen
    ankommen. Deshalb geht beides zusammen hinaus."""

    def __init__(self, source, name):
        self.source, self.boundary = source, secrets.token_hex(16)
        self.head = (f'--{self.boundary}\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\n'
                     "Content-Type: application/octet-stream\r\n\r\n").encode()
        self.tail = f"\r\n--{self.boundary}--\r\n".encode()
        self.length = len(self.head) + os.path.getsize(source) + len(self.tail)

    def __iter__(self):
        with open(self.source, "rb") as f:
            chunk = self.head + f.read(65536)
            while data := f.read(65536):
                yield chunk
                chunk = data
            yield chunk + self.tail


def upload(area, folder, source, name):
    form = _Form(source, name)
    r = request("POST", "/api/fileUpload", params={"special": area, "path": "/" + folder}, content=form, timeout=120,
                headers={"Content-Type": f"multipart/form-data; boundary={form.boundary}", "Content-Length": str(form.length), "Connection": "close"})
    if r.status_code != 200:
        raise TCError(f"Hochladen zu TeddyCloud fehlgeschlagen (HTTP {r.status_code}){_reason(r)}")


def download(path, target):
    """Datei von TeddyCloud holen."""
    with _client().stream("GET", path, headers=auth_headers(), timeout=60) as r:
        if r.status_code != 200:
            raise TCError(f"TeddyCloud antwortet mit HTTP {r.status_code}")
        with open(target, "wb") as f:
            for chunk in r.iter_bytes(1 << 16):
                f.write(chunk)


def move_file(source, target, area="library"):
    _call("POST", "/api/fileMove", params={"special": area}, data={"source": source, "target": target})


def delete_file(path, area="library"):
    _call("POST", "/api/fileDelete", params={"special": area}, content=path.encode())


def delete_dir(path, area="library"):
    """Nur leere Ordner."""
    request("POST", "/api/dirDelete", params={"special": area}, content=path.encode())


def tonies_json():
    """TeddyClouds Liste der Original-Tonies als Bytes."""
    return _call("GET", "/api/toniesJson", timeout=60).content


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


def setting(key):
    """Allgemeine Einstellung von TeddyCloud."""
    return _call("GET", f"/api/settings/get/{key}").text.strip()


def set_setting(key, value):
    """Bis 0.7.1 kann TeddyCloud beim schnellen Umschalten noch einmal die alte Datei einlesen. Deshalb nach dem Speichern nachsehen."""
    for _ in range(3):
        _call("POST", f"/api/settings/set/{key}", content=str(value).encode(), idempotent=True)
        save_settings()
        time.sleep(0.3)
        if setting(key) == str(value):
            return
    raise TCError(f"Einstellung {key} nicht übernommen.")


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
    with httpx.Client(base_url=config.TC_URL, verify=verify(), headers=auth_headers(), timeout=httpx.Timeout(45, connect=5)) as c:   # Lebenszeichen alle 15 s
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


# ---------------------------------------------------------------- Adresse

def _is_teddycloud(url):
    try:
        with httpx.Client(base_url=url, timeout=httpx.Timeout(6, connect=2), verify=not url.startswith("https:")) as c:
            r = c.get("/api/settings/get/internal.version.id")
            if r.status_code == 401:        # Anmeldung nötig. Andere Dienste antworten auch so, dann bekämen sie das Passwort
                r = c.get("/api/auth/status")
                return r.status_code == 200 and {"enabled", "loggedIn", "userCount"} <= set(r.json())
            return r.status_code == 200 and bool(re.fullmatch(r"[\w.+-]{2,60}", r.text.strip()))
    except (httpx.HTTPError, httpx.InvalidURL, ValueError, TypeError):
        return False


def use(text):
    """Adresse aus der App übernehmen, wenn dort eine TeddyCloud antwortet. „192.168.1.5“ genügt. -> Adresse oder None"""
    text = text.strip().rstrip("/")
    try:
        parts = urlsplit(text if "://" in text else "http://" + text)
        parts.port      # noqa: B018 – wirft bei Unsinn
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username:
        return None
    for url in [f"{parts.scheme}://{parts.netloc}"] if "://" in text else [f"http://{parts.netloc}", f"https://{parts.netloc}", f"https://{parts.hostname}:8443"]:
        if _is_teddycloud(url):
            if url != config.TC_URL:
                for key in ("tc_user", "tc_pass", "tc_login_url"):      # gehören zur bisherigen Adresse
                    db.set_setting(key, None)
            _set(url)
            db.set_setting("tc_url", url)
            return url
    return None


def _set(url):
    config.TC_URL = url
    STATE.update(ok=None, auth=False, version=None, error="")
    _reset_client()


# TeddyCloud als App in Home Assistant (mrueg/hassos-addons): Der Name besteht aus dem Kürzel der Quelle und dem der App
HOME_ASSISTANT = ("http://ff7725ba-teddycloud", "http://local-teddycloud")


def find():
    """TeddyCloud suchen: im selben Docker-Netz oder auf demselben Gerät."""
    if config.TC_URL_FIXED or db.get_setting("tc_url"):
        return False
    for url in ("http://teddycloud", *(HOME_ASSISTANT if os.environ.get("SUPERVISOR_TOKEN") else ()),
                *(f"{scheme}{host}{port}" for host in ("host.docker.internal", *_gateway()) for scheme, port in (("http://", ""), ("https://", ":8443")))):
        if _is_teddycloud(url):
            log.info("TeddyCloud gefunden: %s", url)
            if url != config.TC_URL:
                _set(url)
            return True
    return False


def _gateway():
    """Das Gerät, auf dem der Container läuft."""
    try:
        with open("/proc/net/route", encoding="ascii") as f:
            return [socket.inet_ntoa(bytes.fromhex(x.split()[2])[::-1]) for x in f if x.split()[1] == "00000000"][:1]
    except (OSError, IndexError, ValueError):
        return []


_pings = []


def on_ping(cb):
    """cb() nach jeder regelmäßigen Prüfung der Verbindung."""
    _pings.append(cb)


def connect():
    """Erreichbar? Sonst dort suchen, wo TeddyCloud sein könnte."""
    return ping() or (find() and ping())


def use_saved():
    """Die in der App eingetragene Adresse gilt, außer die Compose-Datei gibt eine vor."""
    if db.get_setting("tc_url") and not config.TC_URL_FIXED:
        _set(db.get_setting("tc_url"))


def _monitor():
    use_saved()
    while True:
        try:
            connect()
            for cb in list(_pings):
                cb()
        except Exception:
            log.exception("TeddyCloud-Überwachung")
        time.sleep(30 if STATE["ok"] else 10)


def start_monitor():
    threading.Thread(target=_monitor, daemon=True, name="tc-monitor").start()
