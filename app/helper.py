"""Der einzige Dienst mit Zugang zu Docker. Er kann genau zwei Dinge und nimmt dafür keine Vorgaben entgegen:

  GET  /containers/<TeddyCloud>/logs   Log-Zeilen des TeddyCloud-Containers (für „Zuletzt aufgelegt“)
  GET  /update, POST /update           das eigene Image neu laden und die eigenen Container damit neu starten

Der Docker-Socket erlaubt sonst alles, und auch rein lesende Zugriffe zeigen Umgebungsvariablen und Dateien aller Container.
Deshalb läuft das hier als eigener Dienst ohne Zugang zum Heimnetz: python -m app.helper
Update aus der App abschalten: UPDATES=0
"""
import http.client
import json
import os
import re
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlsplit

SOCKET = os.environ.get("DOCKER_SOCKET", "/var/run/docker.sock")
NAME = os.environ.get("TEDDYCLOUD_CONTAINER", "teddycloud")
UPDATES = os.environ.get("UPDATES", "1") not in ("0", "false", "no", "")
LIMIT = 50_000_000
RUNNER = "teddy-manager-update"
KEEP = "teddy-manager-previous"         # hält das alte Image fest, bis die neue Version läuft
HEALTH = "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/api/health', timeout=4)"


class DockerConnection(http.client.HTTPConnection):
    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(SOCKET)


class DockerError(Exception):
    pass


def docker(method, path, body=None, timeout=60, ok=(200, 201, 204, 304)):
    c = DockerConnection("docker", timeout=timeout)
    try:
        c.request(method, path, json.dumps(body) if body is not None else None, {"Content-Type": "application/json"})
        r = c.getresponse()
        raw = r.read(LIMIT)
        if r.status not in ok:
            raise DockerError(f"{method} {path.split('?')[0]}: HTTP {r.status} {raw[:300].decode(errors='replace')}")
        try:
            return json.loads(raw) if raw else None
        except ValueError:
            return raw.decode(errors="replace")
    finally:
        c.close()


# ---------------------------------------------------------------- Log

def docker_path(target):
    """Pfad für Docker oder None, wenn die Anfrage nicht genau die Logs des einen Containers meint."""
    parts = urlsplit(target)
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", NAME) or parts.path != f"/containers/{NAME}/logs":
        return None
    since = parse_qs(parts.query).get("since", ["0"])[0]
    if not since.isdigit():
        return None
    return f"/containers/{NAME}/logs?stdout=1&stderr=1&timestamps=1&since={since}"


# ---------------------------------------------------------------- Update

_job = {"running": False, "step": "", "error": ""}


def me():
    """Eigener Container (sein Hostname ist der Anfang der ID)."""
    return docker("GET", f"/containers/{quote(socket.gethostname(), safe='')}/json")


def split_ref(ref):
    """„ghcr.io/a/b:latest“ -> (Name, Tag). Feste Versionen per Digest lassen sich nicht aktualisieren."""
    name, _, tag = ref.partition("@")[0].rpartition(":")
    if "/" in tag or not name:
        name, tag = ref, "latest"
    return name, tag


def updatable(ref):
    return UPDATES and "@" not in ref and "/" in ref


def ours(ref):
    """Laufende Container mit genau unserem Image, der Teddy Manager selbst zuerst."""
    rows = [c for c in docker("GET", "/containers/json") if c["Image"] == ref or c["Image"] == c["ImageID"]]
    full = [docker("GET", f"/containers/{c['Id']}/json") for c in rows]
    mine = [c for c in full if c["Config"]["Image"] == ref and c["Name"] != "/" + RUNNER]
    return sorted(mine, key=lambda c: "app.helper" in " ".join(c["Config"].get("Cmd") or []))


def pull(ref):
    name, tag = split_ref(ref)
    out = docker("POST", f"/images/create?fromImage={quote(name, safe='')}&tag={quote(tag, safe='')}", timeout=1800)
    if isinstance(out, dict):
        out = json.dumps(out)
    if out and '"error"' in out:
        raise DockerError(out.strip().splitlines()[-1][:300])
    return docker("GET", f"/images/{quote(ref, safe='')}/json")["Id"]


def update():
    """Neues Image laden und, wenn es wirklich neu ist, einen kurzlebigen Container mit dem Tausch beauftragen: Dieser Dienst
    kann sich nicht selbst ersetzen. Der Auftrag läuft noch mit dem alten, erprobten Image."""
    try:
        self_ = me()
        ref = self_["Config"]["Image"]
        if not updatable(ref):
            raise DockerError("no update source")
        _job.update(step="pull")
        docker("POST", f"/images/{quote(self_['Image'], safe='')}/tag?repo={KEEP}&tag=latest")
        new = pull(ref)
        if all(c["Image"] == new for c in ours(ref)):
            _job.update(step="current")
            return
        _job.update(step="restart")
        docker("DELETE", f"/containers/{RUNNER}?force=1", ok=(204, 404))
        docker("POST", f"/containers/create?name={RUNNER}", {
            "Image": self_["Image"], "Cmd": ["python", "-m", "app.helper", "replace", ref], "User": "0", "NetworkDisabled": True,
            "Healthcheck": {"Test": ["NONE"]},
            "HostConfig": {"Binds": [f"{source(self_)}:/var/run/docker.sock"], "CapDrop": ["ALL"], "SecurityOpt": ["no-new-privileges:true"],
                           "RestartPolicy": {"Name": "no"}}})
        docker("POST", f"/containers/{RUNNER}/start")
        collect()
    except Exception as e:
        _job.update(step="error", error=str(e)[:300])
    finally:
        _job["running"] = False
        cleanup()


def source(container):
    """Wo der Docker-Socket auf dem Gerät liegt."""
    return next(m["Source"] for m in container["Mounts"] if m["Destination"] == "/var/run/docker.sock")


def result():
    """Ergebnis des Tauschs: letzte Zeile im Log des kurzlebigen Containers. None, solange er läuft."""
    c = docker("GET", f"/containers/{RUNNER}/json")
    if c["State"]["Running"] or c["State"]["Status"] == "created":
        return None
    raw = docker("GET", f"/containers/{RUNNER}/logs?stdout=1&stderr=1&tail=1") or ""
    found = re.search(r"\{.*\}", raw if isinstance(raw, str) else json.dumps(raw))
    try:
        return json.loads(found.group(0))
    except (AttributeError, ValueError):
        return {"step": "error", "error": f"exit {c['State']['ExitCode']}"}


def collect(seconds=900):
    """Auf das Ende des Tauschs warten und sein Ergebnis merken."""
    end = time.time() + seconds
    while time.time() < end:
        r = result()
        if r:
            _job.update({"error": "", **r})
            docker("DELETE", f"/containers/{RUNNER}?force=1", ok=(204, 404))
            return
        time.sleep(1)
    raise DockerError("timeout")


def cleanup():
    """Das festgehaltene alte Image freigeben. Läuft es noch (Update nicht nötig oder gescheitert), verschwindet nur der Name."""
    try:
        docker("DELETE", f"/images/{KEEP}:latest?force=1", ok=(200, 404, 409))
    except (DockerError, OSError):
        pass


def resume():
    """Nach dem Start: Hat uns gerade ein Update ersetzt oder zurückgeholt? Dann dessen Ergebnis abholen."""
    try:
        docker("GET", f"/containers/{RUNNER}/json")
    except (DockerError, OSError):
        return
    _job.update(running=True, step="restart")
    try:
        collect()
    except (DockerError, OSError) as e:
        _job.update(step="error", error=str(e)[:300])
    finally:
        _job["running"] = False
        cleanup()


def status():
    ref = me()["Config"]["Image"]
    return {"possible": updatable(ref), "image": ref, "step": _job["step"], "error": _job["error"]}


# ---------------------------------------------------------------- Tausch (im kurzlebigen Container)

def rebuilt(old, image, ref, target):
    """Dieselben Einstellungen, aber mit neuem Image. Was aus dem alten Image stammte, kommt nun aus dem neuen."""
    cfg, base, fresh = dict(old["Config"]), image["Config"], {}
    for k in ("Cmd", "Entrypoint", "WorkingDir", "Healthcheck", "User", "StopSignal"):
        if cfg.get(k) and cfg.get(k) != base.get(k):
            fresh[k] = cfg[k]
    fresh["Env"] = [e for e in cfg.get("Env") or [] if e not in (base.get("Env") or [])]
    fresh["Labels"] = {k: v for k, v in (cfg.get("Labels") or {}).items() if (base.get("Labels") or {}).get(k) != v}
    if "com.docker.compose.image" in fresh["Labels"]:
        fresh["Labels"]["com.docker.compose.image"] = target
    if cfg.get("Hostname") and not old["Id"].startswith(cfg["Hostname"]):
        fresh["Hostname"] = cfg["Hostname"]
    fresh.update({k: cfg[k] for k in ("ExposedPorts", "Tty", "OpenStdin") if cfg.get(k)}, Image=ref, HostConfig=old["HostConfig"])
    nets = {}
    for name, n in (old["NetworkSettings"].get("Networks") or {}).items():
        nets[name] = {k: n[k] for k in ("IPAMConfig", "Links", "DriverOpts", "MacAddress") if n.get(k) and k != "MacAddress"}
        nets[name]["Aliases"] = [a for a in n.get("Aliases") or [] if not old["Id"].startswith(a)]
    return fresh, nets


def healthy(cid, app, seconds=120):
    end = time.time() + seconds
    while time.time() < end:
        state = docker("GET", f"/containers/{cid}/json")
        if state["RestartCount"] or not state["State"]["Running"]:
            return False
        if not app:
            time.sleep(3)
            return docker("GET", f"/containers/{cid}/json")["State"]["Running"]
        ex = docker("POST", f"/containers/{cid}/exec", {"Cmd": ["python", "-c", HEALTH], "AttachStdout": True, "AttachStderr": True})["Id"]
        docker("POST", f"/exec/{ex}/start", {"Detach": False, "Tty": False}, timeout=30)
        if docker("GET", f"/exec/{ex}/json")["ExitCode"] == 0:
            return True
        time.sleep(2)
    return False


def swap(old, image, ref, target):
    """Einen Container ersetzen. -> (Name, alte ID, neue ID); bei Problemen läuft der alte wieder."""
    name, oid = old["Name"].lstrip("/"), old["Id"]
    body, nets = rebuilt(old, image, ref, target)
    first = old["HostConfig"].get("NetworkMode")
    first = first if first in nets else next(iter(nets), None)
    if first and old["HostConfig"].get("NetworkMode") not in ("host", "none"):
        body["NetworkingConfig"] = {"EndpointsConfig": {first: nets[first]}}
    docker("DELETE", f"/containers/{name}-old?force=1", ok=(204, 404))
    docker("POST", f"/containers/{oid}/rename?name={name}-old")
    new = None
    try:
        new = docker("POST", f"/containers/create?name={name}", body)["Id"]
        for net in [n for n in nets if n != first]:
            docker("POST", f"/networks/{quote(net, safe='')}/connect", {"Container": new, "EndpointConfig": nets[net]})
        docker("POST", f"/containers/{oid}/stop?t=20", timeout=60)
        docker("POST", f"/containers/{new}/start")
        if not healthy(new, "app.helper" not in " ".join(old["Config"].get("Cmd") or [])):
            raise DockerError("new version does not start")
        return name, oid, new
    except Exception:
        back(name, oid, new)
        raise


def attempt(method, path, **kw):
    """Mit Wiederholung und ohne Abbruch: Auf einer langsamen SD-Karte braucht Docker schon mal länger als erlaubt."""
    for wait in (2, 5, 10, 0):
        try:
            docker(method, path, **kw)
            return True
        except Exception as e:
            print(f"{method} {path.split('?')[0]}: {e}", flush=True)
            time.sleep(wait)
    return False


def back(name, oid, new):
    """Jeder Schritt für sich: Was auch immer schiefgeht, am Ende wird der alte Container gestartet."""
    if new and not attempt("DELETE", f"/containers/{new}?force=1", ok=(204, 404)):
        attempt("POST", f"/containers/{new}/stop?t=5")
        attempt("POST", f"/containers/{new}/rename?name={name}-failed")
    if docker_name(oid) != name:
        attempt("POST", f"/containers/{oid}/rename?name={name}")
    attempt("POST", f"/containers/{oid}/start")


def docker_name(cid):
    try:
        return docker("GET", f"/containers/{cid}/json")["Name"].lstrip("/")
    except Exception:
        return None


def replace(ref):
    done = []
    try:
        target = docker("GET", f"/images/{quote(ref, safe='')}/json")["Id"]
        for c in ours(ref):
            if c["Image"] != target:
                done.append(swap(c, docker("GET", f"/images/{c['Image']}/json"), ref, target))
        for _, oid, _ in done:          # die neuen laufen; ein Rest stört nicht und wird beim nächsten Update entfernt
            attempt("DELETE", f"/containers/{oid}?force=1", ok=(204, 404))
        out = {"step": "done"}
    except Exception as e:
        for name, oid, new in reversed(done):       # alle oder keiner
            back(name, oid, new)
        out = {"step": "error", "error": str(e)[:300]}
    print(json.dumps(out), flush=True)
    return 0 if out["step"] == "done" else 1


# ---------------------------------------------------------------- Dienst

class Handler(BaseHTTPRequestHandler):
    def answer(self, status, body, kind="application/json"):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/update":
            try:
                return self.answer(200, json.dumps(status()).encode())
            except Exception as e:
                return self.answer(502, json.dumps({"possible": False, "error": str(e)[:200]}).encode())
        path = docker_path(self.path)
        if not path:
            return self.send_error(403)
        c = DockerConnection("docker", timeout=15)
        try:
            c.request("GET", path)
            r = c.getresponse()
            self.answer(r.status, r.read(LIMIT) if r.status == 200 else b"", "application/octet-stream")
        except OSError as e:
            self.send_error(502, str(e)[:80])
        finally:
            c.close()

    def do_POST(self):
        if self.path != "/update" or not UPDATES:
            return self.send_error(403)
        if not _job["running"]:
            _job.update(running=True, step="pull", error="")
            threading.Thread(target=update, daemon=True).start()
        self.answer(202, b"{}")

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    if sys.argv[1:2] == ["replace"]:
        sys.exit(replace(sys.argv[2]))
    if UPDATES:
        threading.Thread(target=resume, daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", 2375), Handler).serve_forever()
