"""Schnelle Antworten auch auf dem Raspberry Pi mit großer Bibliothek.

Listen werden einmal berechnet und wiederverwendet, bis sich in der Datenbank etwas ändert (SQLite zählt das mit:
data_version). Es rechnet immer nur einer: viele kleine Abfragen aus mehreren Threads bremsen sich in Python gegenseitig aus.
Dazu ETag (unverändert = 304 ohne Inhalt) und gzip.
"""
import gzip
import hashlib
import json
import threading
import time

from fastapi.responses import Response
from starlette.middleware.gzip import GZipMiddleware

from . import db

MAX_AGE = 10        # manches hängt von der Uhr ab (z. B. „Box holt den neuen Inhalt …“)
_locks, _cache = {}, {}
_guard = threading.Lock()
_watch = {"c": None, "generation": None}


def _data_version():
    """Ändert sich, sobald eine andere Verbindung etwas geschrieben hat (diese hier schreibt nie)."""
    with _guard:
        if _watch["c"] is None or _watch["generation"] != db.generation():
            import sqlite3
            if _watch["c"]:
                _watch["c"].close()
            _watch["c"] = sqlite3.connect(db.config.DB_PATH, timeout=30, check_same_thread=False, isolation_level=None)
            _watch["generation"] = db.generation()
        return db.generation(), _watch["c"].execute("PRAGMA data_version").fetchone()[0]


def answer(request, name, build, *key):
    """JSON-Antwort aus build(). key: alles, wovon das Ergebnis außer der Datenbank abhängt."""
    with _guard:
        lock = _locks.setdefault(name, threading.Lock())
    with lock:
        version = (_data_version(), key)            # vor dem Berechnen: was danach geschrieben wird, zählt als neu
        hit = _cache.get(name)
        if not hit or hit["version"] != version or time.monotonic() - hit["at"] > MAX_AGE:
            body = json.dumps(build(), ensure_ascii=False, separators=(",", ":")).encode()
            etag = f'W/"{hashlib.sha1(body).hexdigest()[:20]}"'
            hit = {"version": version, "at": time.monotonic(), "body": body, "etag": etag,
                   "gzip": gzip.compress(body, 5, mtime=0) if len(body) > 1000 else None}
            _cache[name] = hit
    headers = {"ETag": hit["etag"], "Cache-Control": "no-cache", "Vary": "Accept-Encoding"}
    if request.headers.get("if-none-match") == hit["etag"]:
        return Response(status_code=304, headers=headers)
    if hit["gzip"] and "gzip" in request.headers.get("accept-encoding", ""):
        return Response(hit["gzip"], media_type="application/json", headers={**headers, "Content-Encoding": "gzip"})
    return Response(hit["body"], media_type="application/json", headers=headers)


class Static:
    """gzip und langes Aufbewahren für die Dateien der Oberfläche (ihre Adresse trägt die Version: ?v=…). Alles andere bleibt
    unberührt, vor allem Audio: Dort springt der Player mit Range-Anfragen."""

    def __init__(self, app):
        self.app, self.zipped = app, GZipMiddleware(app, minimum_size=1000, compresslevel=6)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not (scope["path"] == "/" or scope["path"].startswith("/static/")):
            return await self.app(scope, receive, send)
        versioned = b"v=" in scope.get("query_string", b"")

        async def out(message):
            if message["type"] == "http.response.start" and versioned and message["status"] == 200:
                message["headers"] = [*message["headers"], (b"cache-control", b"public, max-age=31536000, immutable")]
            await send(message)
        await self.zipped(scope, receive, out)
