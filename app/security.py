"""Schutz im Heimnetz. Die App läuft ohne Anmeldung (oder mit PIN), aber der Browser im Heimnetz besucht auch fremde
Seiten – und die dürfen hier nichts auslösen oder lesen:

  Host      Nur Adressen, die zum Heimnetz gehören. Sonst könnte eine fremde Seite ihren Namen auf unsere IP zeigen lassen
            (DNS-Rebinding) und alles lesen.
  Herkunft  Ändernde Anfragen nur von der eigenen Oberfläche (oder von Programmen ohne Browser, z. B. HTTP Shortcuts).
  Abrufe    Adressen, die jemand eingibt (Podcast, Sender, Bild), führen nicht zu internen Diensten dieses Containers.
"""
import html
import ipaddress
import os
import socket
from urllib.parse import urlsplit

import httpx

from . import config

# Endungen, die es öffentlich nicht gibt oder die nur im eigenen Netz aufgelöst werden
LOCAL = (".local", ".lan", ".home", ".home.arpa", ".internal", ".intranet", ".localdomain", ".localhost", ".fritz.box",
         ".speedport.ip", ".ts.net", ".test")
ALLOWED = [h.strip().lower() for h in os.environ.get("ALLOWED_HOSTS", "").split(",") if h.strip()]
SAFE_METHODS = ("GET", "HEAD", "OPTIONS")


class Blocked(ValueError):
    pass


def hostname(value):
    """„name:8090“, „[::1]:8090“ oder URL → Name ohne Port, klein."""
    try:
        return (urlsplit(value if "://" in value else "//" + value).hostname or "").rstrip(".").lower()
    except ValueError:
        return ""


def _listed(host):
    return any(a == "*" or host == a or (a.startswith("*.") and host.endswith(a[1:])) for a in ALLOWED)


def host_allowed(host):
    if not host:
        return False
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        pass
    return "." not in host or host.endswith(LOCAL) or host == hostname(config.PUBLIC_URL) or _listed(host)


def refusal(request):
    """Grund, warum die Anfrage abgelehnt wird, sonst None. ('host', name) oder ('origin', herkunft)"""
    host = hostname(request.headers.get("host", ""))
    if not host_allowed(host):
        return "host", host
    if request.method in SAFE_METHODS:
        return None
    site = request.headers.get("sec-fetch-site")        # schicken Browser nur an https und localhost
    if site in ("same-origin", "none"):
        return None
    origin = request.headers.get("origin")
    if origin is None and site is None:
        return None                                     # kein Browser
    own = {request.headers.get("host", "").lower(), request.headers.get("x-forwarded-host", "").lower()}
    if config.PUBLIC_URL:
        own.add(urlsplit(config.PUBLIC_URL).netloc.lower())
    if origin and origin != "null" and urlsplit(origin).netloc.lower() in own - {""}:
        return None
    return "origin", origin or site


def host_page(host):
    h = html.escape(host or "?")
    return f"""<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Teddy Manager</title>
<body style="font:16px/1.5 system-ui;max-width:36em;margin:3em auto;padding:0 1em"><h1>Teddy Manager</h1>
<p>The address <b>{h}</b> is not allowed yet. This protects your home network from other websites. If it is yours, add this line to
<code>environment</code> in the compose file (or to <code>.env</code>) and start Teddy Manager again:</p>
<p>Die Adresse <b>{h}</b> ist noch nicht freigegeben. Das schützt dein Heimnetz vor fremden Webseiten. Wenn es deine ist, diese Zeile
eintragen und den Teddy Manager neu starten:</p><pre>ALLOWED_HOSTS: {h}</pre>"""


def headers(request):
    host = hostname(request.headers.get("host", ""))
    name = f"[{host}]" if ":" in host else host
    # einbetten dürfen Seiten auf demselben Gerät (TeddyCloud) und freigegebene Adressen (z. B. Home Assistant)
    frames = " ".join(["'self'"] + [f"{s}://{n}:*" for n in [name, *(a for a in ALLOWED if a != "*")] if n for s in ("http", "https")])
    return {
        "Content-Security-Policy": "default-src 'self'; img-src 'self' http: https: data: blob:; media-src 'self' http: https: blob:; "
                                   "style-src 'self' 'unsafe-inline'; connect-src 'self' blob:; object-src 'none'; base-uri 'none'; "
                                   f"form-action 'self'; frame-ancestors {'*' if '*' in ALLOWED else frames}",
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
    }


# ---------------------------------------------------------------- Abrufe eingegebener Adressen

def _ips(host):
    try:
        return {ipaddress.ip_address(a[4][0].split("%")[0]) for a in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)}
    except (OSError, ValueError):
        return set()


def check_url(url):
    """Geräte im Heimnetz sind erlaubt (eigener Radio- oder Podcast-Server), der eigene Container und der Log-Zugang nicht."""
    parts = urlsplit(str(url))
    host = hostname(str(url))
    if parts.scheme not in ("http", "https") or not host:
        raise Blocked("Adresse nicht erlaubt.")
    ips = _ips(host)
    log_host = hostname(config.TC_LOG_URL) if config.TC_LOG_URL else ""
    if (log_host and (host == log_host or ips & _ips(log_host))) or any(
            (getattr(i, "ipv4_mapped", None) or i).is_loopback or i.is_link_local or i.is_unspecified or i.is_multicast for i in ips):
        raise Blocked("Adresse nicht erlaubt.")


def client(timeout=30, headers=None):
    """httpx-Client für eingegebene Adressen – prüft auch jede Weiterleitung."""
    return httpx.Client(timeout=timeout, follow_redirects=True, headers=headers,
                        event_hooks={"request": [lambda r: check_url(r.url)]})


def fetch(url, timeout=30, headers=None, limit=20_000_000):
    with client(timeout, headers) as c, c.stream("GET", url) as r:
        r.raise_for_status()
        data = bytearray()
        for chunk in r.iter_bytes(1 << 16):
            data += chunk
            if len(data) > limit:
                raise ValueError("Antwort zu groß.")
        return bytes(data)
