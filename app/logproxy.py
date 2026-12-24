"""Gibt genau eine Sache aus Docker heraus: die Log-Zeilen des TeddyCloud-Containers (für „Zuletzt aufgelegt“).

Der Docker-Socket erlaubt sonst alles, und auch rein lesende Zugriffe zeigen Umgebungsvariablen und Dateien aller Container.
Deshalb läuft das hier als eigener Dienst ohne Zugang zum Heimnetz: python -m app.logproxy
"""
import http.client
import os
import re
import socket
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

SOCKET = os.environ.get("DOCKER_SOCKET", "/var/run/docker.sock")
NAME = os.environ.get("TEDDYCLOUD_CONTAINER", "teddycloud")
LIMIT = 50_000_000


class DockerConnection(http.client.HTTPConnection):
    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(SOCKET)


def docker_path(target):
    """Pfad für Docker oder None, wenn die Anfrage nicht genau die Logs des einen Containers meint."""
    parts = urlsplit(target)
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", NAME) or parts.path != f"/containers/{NAME}/logs":
        return None
    since = parse_qs(parts.query).get("since", ["0"])[0]
    if not since.isdigit():
        return None
    return f"/containers/{NAME}/logs?stdout=1&stderr=1&timestamps=1&since={since}"


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        path = docker_path(self.path)
        if not path:
            return self.send_error(403)
        c = DockerConnection("docker", timeout=15)
        try:
            c.request("GET", path)
            r = c.getresponse()
            body = r.read(LIMIT) if r.status == 200 else b""
            self.send_response(r.status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except OSError as e:
            self.send_error(502, str(e)[:80])
        finally:
            c.close()

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 2375), Handler).serve_forever()
