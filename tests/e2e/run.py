#!/usr/bin/env python3
"""End-to-end check against a real TeddyCloud: python tests/e2e/run.py http://localhost:8090

Creates a custom tonie, uploads three short songs, builds the tonie (with TeddyCloud's encoder and with our own), plays it
back, changes it, switches it to radio, backs up, restores and deletes it again. Needs ffmpeg and httpx. Use a test installation, not your real one.
"""
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

BASE = sys.argv[1].rstrip("/")
UID = "E00403500E2E0001"
c = httpx.Client(base_url=BASE, timeout=120)
failed = []


def check(name, ok, info=""):
    print(("ok    " if ok else "FAIL  ") + name + (f"  [{info}]" if info and not ok else ""), flush=True)
    if not ok:
        failed.append(name)
    return ok


def wait_built(tid, seconds=60):
    end = time.time() + seconds
    while time.time() < end:
        t = c.get(f"/api/tonies/{tid}").json()
        if t["status"] in ("ok", "empty", "error") and not t["draft"]:
            return t
        time.sleep(0.5)
    return t


def songs(folder):
    for i in (1, 2, 3):
        p = Path(folder) / f"Song {i} – Übung.mp3"
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", f"sine=frequency={i * 220}:duration={i * 4}",
                        "-metadata", f"title=E2E song {i}", "-metadata", "artist=Demo", "-b:a", "96k", str(p)], check=True)
        yield p


def main():
    h = c.get("/api/health", params={"tc": 1}).json()
    print("Teddy Manager", h["version"], "- TeddyCloud", h.get("tc_version"))
    check("TeddyCloud reachable", h.get("tc_ok"), h)
    s = c.get("/api/setup", params={"fresh": 1}).json()
    check("setup check", s["ok"], s)
    check("other websites are refused", c.post("/api/sync", headers={"origin": "http://evil.example"}).status_code == 403)

    with tempfile.TemporaryDirectory() as d:
        files = [("files", (p.name, p.read_bytes(), "audio/mpeg")) for p in songs(d)]
    r = c.post("/api/media", files=files).json()["results"]
    ids = [x["media"]["id"] for x in r if x.get("media")]
    check("upload three songs", len(ids) == 3, r)

    r = c.post("/api/tonies", json={"uid": UID, "name": "E2E Tonie", "color": "blau"})
    if r.status_code == 409:
        tid = next(t["id"] for t in c.get("/api/tonies").json()["tonies"] if t["uid"] == UID)
    else:
        tid = r.json()["id"]
    c.put(f"/api/tonies/{tid}/playlist", json={"media_ids": ids})
    c.post(f"/api/tonies/{tid}/publish")
    t = wait_built(tid)
    if check("build tonie", t["status"] == "ok" and t["chapters"] == 3, f"{t['status']}: {t['status_msg']}"):
        ruid = t["ruid"]
        a = c.get(f"/api/tags/{ruid}/play")
        check("play on the phone", a.status_code in (200, 206) and b"OggS" in a.content[:4], f"{a.status_code} {a.content[:80]}")
        ch = c.get(f"/api/tags/{ruid}/chapters")
        check("chapters", ch.status_code == 200 and len(ch.json().get("chapters", [])) == 3, ch.text[:200])
        tags = {x["ruid"]: x for x in c.get("/api/tags").json()["tags"]}
        check("tag known in TeddyCloud", tags.get(ruid, {}).get("kind") == "custom", tags.get(ruid))
        one = c.get(f"/api/tags/{ruid}/tracks", params={"n": "1"})
        # TeddyCloud 0.7.0 can't do this yet and Teddy Manager says so
        check("single chapter download", one.status_code == 200 and one.content[:4] in (b"OggS", b"PK\x03\x04") or one.status_code == 409 and "0.7.1" in one.text,
              f"{one.status_code} {one.text[:120]}")

        c.put(f"/api/tonies/{tid}/playlist", json={"media_ids": ids[::-1][:2]})
        c.patch(f"/api/tonies/{tid}", json={"loudnorm": True})
        c.post(f"/api/tonies/{tid}/publish")
        t = wait_built(tid)
        check("rebuild with even volume", t["status"] == "ok" and t["chapters"] == 2, f"{t['status']}: {t['status_msg']}")

        # the same content from our own encoder: TeddyCloud has to accept the file as valid
        c.post("/api/encoder", json={"mode": "own"})
        c.put(f"/api/tonies/{tid}/playlist", json={"media_ids": ids})
        c.post(f"/api/tonies/{tid}/publish")
        t = wait_built(tid)
        check("build with our own encoder", t["status"] == "ok" and t["chapters"] == 3, f"{t['status']}: {t['status_msg']}")
        ch = c.get(f"/api/tags/{ruid}/chapters")
        check("its chapters", ch.status_code == 200 and len(ch.json().get("chapters", [])) == 3, ch.text[:200])
        a = c.get(f"/api/tags/{ruid}/play")
        check("its sound through TeddyCloud", a.content[:4] == b"OggS" and len(a.content) > 50_000, f"{a.status_code} {len(a.content)}")
        c.post("/api/encoder", json={"mode": "auto"})

    j = c.get("/api/journal").json()["entries"]
    check("changes are recorded", any(e["name"] == "E2E Tonie" for e in j), j[:2])

    ticket = c.post("/api/backup/prepare", json={"password": "e2e-password", "media": True}).json().get("ticket", "")
    b = c.get("/api/backup/download", params={"ticket": ticket}).content
    check("encrypted backup", b[:9] == b"TMBACKUP1" and b"E2E Tonie" not in b, b[:20])
    check("wrong password", c.post("/api/restore", files={"file": ("b", b)}, data={"password": "e2e-passwort"}).status_code == 403)
    c.patch(f"/api/tonies/{tid}", json={"name": "Renamed"})
    r = c.post("/api/restore", files={"file": ("b", b)}, data={"password": "e2e-password"})
    check("restore", r.status_code == 200 and c.get(f"/api/tonies/{tid}").json()["name"] == "E2E Tonie", r.text[:200])

    st = c.post("/api/stations", json={"name": "E2E radio", "url": "http://example.org/stream.mp3"})
    sid = (st.json() or {}).get("id") if st.status_code == 200 else None
    if check("create station", sid, st.text[:200]):
        c.patch(f"/api/tonies/{tid}", json={"mode": "radio", "station_id": sid})
        time.sleep(1)
        t = wait_built(tid)
        check("radio tonie", t["status"] == "ok" and t["mode"] == "radio", f"{t['status']}: {t['status_msg']}")
        c.delete(f"/api/stations/{sid}")

    c.delete(f"/api/tonies/{tid}")
    gone, end = False, time.time() + 30          # deleted after 10 s, so that "undo" works
    while not gone and time.time() < end:
        time.sleep(1)
        gone = all(x["uid"] != UID or not x["has_content"] for x in c.get("/api/tags").json()["tags"])
    check("delete tonie", gone)
    c.post("/api/media/delete", json={"ids": ids})
    print(f"\n{len(failed)} failed" if failed else "\nall ok")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
