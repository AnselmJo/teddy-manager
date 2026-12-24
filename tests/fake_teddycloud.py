"""Nachgebildete TeddyCloud: gerade so viel von ihrer API, wie der Teddy Manager benutzt (docs/teddycloud-api.md).

Für Tests ohne Docker. Der echte Vergleich läuft in .github/workflows/e2e.yml gegen TeddyClouds Release und develop.
"""
import os
import threading
import time

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, Response

from app import media, taf, tc


class FakeTeddyCloud:
    def __init__(self, library, images):
        self.library, self.images = library, images
        self.asked_wrongly = []
        self.tags, self.custom, self.settings, self.writes = {}, {}, {"internal.version.id": "v0.7.1"}, []
        self.mode = "ok"        # ok | encoder (fileEncode scheitert) | changed (andere Antworten als bekannt)
        self.app = FastAPI()
        self.routes()

    def info(self, ruid):
        t = self.tags[ruid]
        path = os.path.join(self.library, t["source"][6:]) if t["source"].startswith("lib://") else ""
        valid = bool(path) and media.taf_ok(path)
        c = self.custom.get(t["tonie_model"]) or {}
        return {"ruid": ruid, "uid": tc.ruid_to_uid(ruid), "source": t["source"], "live": t["live"], "nocloud": t["nocloud"], "exists": valid, "valid": valid,
                "audioUrl": f"/content/download/{ruid[:8].upper()}/{ruid[8:].upper()}?overlay=&skip_header=true", "trackSeconds": [t for t, _ in media.taf_info(path)["chapters"]] if valid else [],
                "tonieInfo": {"model": t["tonie_model"], "series": c.get("series", ""), "episode": c.get("episodes", ""),
                                                                      "picture": c.get("pic", ""), "tracks": c.get("tracks", [])}}

    def routes(self):
        app = self.app

        @app.middleware("http")
        async def record(request: Request, call_next):
            if request.method == "POST":
                self.writes.append(request.url.path)
            return await call_next(request)

        @app.get("/api/getTagIndex")
        def index():
            return {"items": []} if self.mode == "changed" else {"tags": [self.info(r) for r in self.tags]}

        @app.get("/api/getTagInfo")
        def info(ruid: str):
            return {"tagInfo": self.info(ruid)} if ruid in self.tags else JSONResponse({}, 404)

        @app.post("/content/json/set/{ruid}")
        async def content(ruid: str, request: Request):
            t = self.tags.setdefault(ruid, {"source": "", "tonie_model": "", "live": False, "nocloud": False})
            for k, v in (await request.form()).items():
                t[k] = v == "true" if k in ("live", "nocloud") else v
            return PlainTextResponse("OK")

        @app.post("/api/fileEncode")
        async def encode(request: Request):
            form = await request.form()
            if self.mode == "encoder":
                return PlainTextResponse("could not encode", 500)
            taf.encode(form.getlist("source"), form["target"].lstrip("/"))
            return PlainTextResponse("OK")

        def root(special):
            return {"library": self.library, "custom_img": self.images}[special]

        @app.post("/api/fileUpload")
        async def upload(request: Request, special: str, path: str):
            folder = os.path.join(root(special), path.strip("/"))
            if not os.path.isdir(folder):
                return PlainTextResponse("invalid path", 500)
            for f in (await request.form()).getlist("file"):
                with open(os.path.join(folder, f.filename), "wb") as out:
                    out.write(await f.read())
            return PlainTextResponse("OK")

        @app.post("/api/dirCreate")
        async def make(request: Request, special: str):
            path = os.path.join(root(special), (await request.body()).decode())
            if os.path.isdir(path):
                return PlainTextResponse("exists", 500)
            os.mkdir(path)
            return PlainTextResponse("OK")

        @app.post("/api/fileMove")
        async def move(request: Request, special: str):
            form = await request.form()
            source, target = (os.path.join(root(special), form[k]) for k in ("source", "target"))
            if os.path.exists(target):
                return PlainTextResponse("exists", 500)
            os.rename(source, target)
            return PlainTextResponse("OK")

        @app.post("/api/fileDelete")
        async def remove(request: Request, special: str):
            os.remove(os.path.join(root(special), (await request.body()).decode()))
            return PlainTextResponse("OK")

        @app.post("/api/dirDelete")
        async def remove_dir(request: Request, special: str):
            try:
                os.rmdir(os.path.join(root(special), (await request.body()).decode()))
            except OSError as e:
                return PlainTextResponse(str(e), 500)
            return PlainTextResponse("OK")

        @app.get("/api/fileIndexV2")
        def files(path: str = "/", special: str = "library"):
            folder, out = os.path.join(root(special), path.strip("/")), []
            if not os.path.isdir(folder):
                self.asked_wrongly.append(path)         # die echte trennt hier die Verbindung, ohne zu antworten
                return PlainTextResponse("", 500)
            for e in os.scandir(folder):
                if e.name.endswith(".json") and os.path.exists(e.path[:-5]):        # zeigt auch die echte nicht
                    continue
                f = {"name": e.name, "date": int(e.stat().st_mtime), "size": e.stat().st_size, "isDir": e.is_dir()}
                if e.name.endswith(".taf") and media.taf_ok(e.path):
                    info = media.taf_info(e.path)
                    f["tafHeader"] = {"valid": True, "sha1Hash": info["sha1"].lower(), "trackSeconds": [s for s, _ in info["chapters"]]}
                out.append(f)
            return {"files": out}

        @app.post("/api/toniesCustomJsonUpsert")
        async def upsert(request: Request):
            d = await request.json()
            self.custom[d["model"]] = d
            return PlainTextResponse("OK")

        @app.post("/api/toniesCustomJsonDelete")
        async def delete(request: Request):
            for m in (await request.json())["models"]:
                self.custom.pop(m, None)
            return PlainTextResponse("OK")

        @app.get("/api/settings/get/{key}")
        def get(key: str, overlay: str = ""):
            return PlainTextResponse(self.settings.get(overlay + key, ""))

        @app.post("/api/settings/set/{key}")
        async def put(key: str, request: Request, overlay: str = ""):
            self.settings[overlay + key] = (await request.body()).decode()
            return PlainTextResponse("OK")

        @app.get("/api/getBoxes")
        def boxes():
            return {"boxes": [{"ID": "aabbccddeeff", "boxName": "Kinderzimmer", "boxModel": ""}]}

        @app.get("/api/toniesJsonReload")
        @app.get("/api/triggerWriteConfig")
        def ok():
            return PlainTextResponse("OK")

        @app.get("/api/toniesJson")
        def tonies():
            return [{"model": "10000001", "title": "Original", "audio_id": [], "category": "Hörspiele & Hörbücher"}]

        @app.get("/content/download/{a}/{b}")
        def download(a: str, b: str, skip_header: bool = False, tracks: str = ""):
            with open(os.path.join(self.library, self.tags[(a + b).lower()]["source"][6:]), "rb") as f:
                return Response(f.read()[4096 if skip_header or tracks else 0:], media_type="audio/ogg")

        @app.get("/custom_img/{path:path}")
        def picture(path: str):
            return FileResponse(os.path.join(self.images, path))

        @app.get("/{path:path}")
        def other(path: str):
            return HTMLResponse("<!doctype html><title>TeddyCloud</title>", 404)

    def start(self):
        self.server = uvicorn.Server(uvicorn.Config(self.app, host="127.0.0.1", port=0, log_level="error"))
        threading.Thread(target=self.server.run, daemon=True).start()
        while not self.server.started:
            time.sleep(0.02)
        return f"http://127.0.0.1:{self.server.servers[0].sockets[0].getsockname()[1]}"
