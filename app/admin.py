"""Verwaltung: Zustand, Benachrichtigungen, Sicherung, HTTPS, Updates, Übernahme vorhandener Figuren."""
import logging
import os
import re
import secrets
import tempfile
import threading
import time

import httpx
from fastapi import APIRouter, Body, File, Form, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import PlainTextResponse, Response, StreamingResponse

from . import backup, compat, config, db, journal, media, security, setup, sources, tc, tls, vault, watch

log = logging.getLogger("admin")

router = APIRouter()


def need(cond, msg, code=400):
    if not cond:
        raise HTTPException(code, msg)


# ---------------------------------------------------------------- Zustand

@router.get("/api/status")
def status(request: Request):
    return {"problems": [{"kind": k, "info": v} for k, v in watch.problems().items()],
            "notices": watch.notices(), "compat": compat.status(), "metrics": db.get_setting("metrics") == "1",
            "notify": {"on": bool(db.get_setting("notify_url")), "type": db.get_setting("notify_type") or "ntfy"},
            "https": tls.status(request.headers.get("host"))}


@router.post("/api/status/check")
def status_check():
    """Verträglichkeit mit TeddyCloud jetzt prüfen und dem Kodierer eine neue Chance geben."""
    tc.ping()
    need(tc.STATE["ok"], tc.STATE["error"] or "TeddyCloud nicht erreichbar", 502)
    compat.check()
    compat.encoder_ok()
    setup.check(0)
    return compat.status()


@router.post("/api/encoder")
def encoder(body: dict = Body(...)):
    need(body.get("mode") in ("auto", "own"), "Wert?")
    db.set_setting("encoder", body["mode"] if body["mode"] == "own" else None)
    return compat.status()


@router.post("/api/notify")
def notify(body: dict = Body(...)):
    url = str(body.get("url") or "").strip()[:500]
    kind = body.get("type", "ntfy")
    need(kind in ("ntfy", "webhook"), "Wert?")
    if url:
        try:
            security.check_url(url)
        except security.Blocked as e:
            raise HTTPException(400, str(e)) from e
        need(kind != "ntfy" or re.fullmatch(r"https?://[^/]+/[A-Za-z0-9_-]{1,64}/?", url), "ntfy-Adresse: https://Server/Thema")
    db.set_setting("notify_url", url or None)
    db.set_setting("notify_type", kind)
    return {"ok": True}


@router.post("/api/notify/test")
def notify_test():
    try:
        need(watch.send("test"), "Adresse fehlt.")
    except (httpx.HTTPError, security.Blocked) as e:
        raise HTTPException(502, f"Nicht angekommen: {type(e).__name__}") from e
    return {"ok": True}


@router.post("/api/metrics")
def metrics_switch(body: dict = Body(...)):
    db.set_setting("metrics", "1" if body.get("on") else None)
    return {"ok": True}


@router.get("/metrics")
def metrics():
    need(db.get_setting("metrics") == "1", "Not found", 404)
    return PlainTextResponse(watch.metrics(), media_type="text/plain; version=0.0.4; charset=utf-8")


@router.get("/api/report")
def report():
    return PlainTextResponse(watch.report(setup.check(600)))


@router.get("/api/journal")
def journal_list():
    """Was der Teddy Manager an Figuren in TeddyCloud geändert hat."""
    names = {tc.uid_to_ruid(r["uid"]): r["name"] for r in db.q("SELECT uid, name FROM tonies")}
    return {"entries": [{"ts": e["ts"], "name": names.get(e["ruid"]) or "…" + e["ruid"][:4], "action": e["action"],
                         "before": e["before"].get("source") or "", "after": e["after"].get("source") or ""} for e in journal.entries(200)]}


# ---------------------------------------------------------------- Sicherung

_tickets = {}


@router.get("/api/backup/size")
def backup_size():
    small, big = backup.size()
    return {"small": small, "big": big}


@router.post("/api/backup/prepare")
def backup_prepare(body: dict = Body(...)):
    """Das Passwort gehört nicht in eine Adresse: einmal gültiges Ticket für den Download."""
    password = str(body.get("password") or "")
    need(not password or 8 <= len(password) <= 200, "Passwort: mindestens 8 Zeichen")
    for k in [k for k, v in _tickets.items() if v[2] < time.monotonic() - 300]:
        _tickets.pop(k)
    ticket = secrets.token_urlsafe(24)
    _tickets[ticket] = (password, bool(body.get("media")), time.monotonic())
    return {"ticket": ticket}


@router.get("/api/backup/download")
def backup_download(ticket: str):
    password, with_media, _ = _tickets.pop(ticket, (None, None, None))
    need(password is not None, "Abgelaufen.", 404)
    name = f"teddy-manager-{time.strftime('%Y-%m-%d')}.{'tmbackup' if password else 'tar'}"
    return StreamingResponse(backup.create(watch.VERSION["app"], password, with_media), media_type="application/octet-stream",
                             headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})


_restoring = threading.Lock()


@router.post("/api/restore")
async def restore(file: UploadFile = File(...), password: str = Form("")):
    need(_restoring.acquire(blocking=False), "Eine Sicherung wird gerade wiederhergestellt.", 409)
    path = None
    try:
        media.make_dir(config.TMP_DIR)
        fd, path = tempfile.mkstemp(dir=config.TMP_DIR, suffix=".restore")
        with os.fdopen(fd, "wb") as out:
            while chunk := await file.read(1 << 20):
                await run_in_threadpool(out.write, chunk)
        return await run_in_threadpool(backup.restore, path, password)
    except vault.WrongPassword as e:
        raise HTTPException(403, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    finally:
        if path:
            media.discard(path)
        _restoring.release()


# ---------------------------------------------------------------- HTTPS

@router.post("/api/https/prepare")
def https_prepare(request: Request):
    """Zertifikat auf die Adresse ausstellen, die dieses Gerät gerade benutzt."""
    host = request.headers.get("host", "")
    tls.ensure(host)
    need(tls.covers(host), "Für diese Adresse geht das nicht. Bitte die IP-Adresse im Heimnetz verwenden.")
    return tls.status(host)


@router.get("/api/https/teddy-manager.crt")
def https_root():
    der = tls.ca_der()
    need(der, "Datei?", 404)
    return Response(der, media_type="application/x-x509-ca-cert", headers={"Content-Disposition": 'attachment; filename="teddy-manager.crt"'})


@router.get("/api/https/teddy-manager.mobileconfig")
def https_profile():
    need(tls.ca_der(), "Datei?", 404)
    return Response(tls.ios_profile(), media_type="application/x-apple-aspen-config",
                    headers={"Content-Disposition": 'attachment; filename="teddy-manager.mobileconfig"'})


# ---------------------------------------------------------------- Update aus der App

def _helper():
    return config.TC_LOG_URL.split("/containers/")[0] if "/containers/" in config.TC_LOG_URL else ""


@router.get("/api/update")
def update_status():
    if not _helper():
        return {"possible": False, "step": ""}
    try:
        r = httpx.get(_helper() + "/update", timeout=10)
        return {**r.json(), "auto": db.get_setting("auto_update") == "1"} if r.status_code == 200 else {"possible": False, "step": ""}
    except (httpx.HTTPError, ValueError):
        return {"possible": False, "step": ""}


@router.post("/api/update")
def update_start():
    need(update_status().get("possible"), "Update aus der App ist bei dieser Installation nicht möglich.")
    db.backup()
    httpx.post(_helper() + "/update", timeout=10).raise_for_status()
    return {"ok": True}


# ---------------------------------------------------------------- Vorhandene Figuren übernehmen

@router.get("/api/adopt")
def adopt_list():
    return {"figures": sources.candidates()}


@router.post("/api/adopt")
def adopt(body: dict = Body(...)):
    """{figures: [{uid, name?}]}"""
    found = {c["uid"]: c for c in sources.candidates()}
    done, failed = [], []
    for want in list(body.get("figures") or [])[:200]:
        item = found.get(str(want.get("uid") or "").upper())
        if not item:
            continue
        try:
            done.append(sources.adopt(item, str(want.get("name") or "") or None))
        except (OSError, ValueError, IndexError, KeyError, tc.TCError, httpx.HTTPError):
            log.exception("Übernehmen fehlgeschlagen: %s", item["uid"])
            failed.append({"name": item["name"]})
    return {"adopted": done, "failed": failed}
