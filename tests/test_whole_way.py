"""Der ganze Weg vom Upload bis zur Figur: echter Start über `python -m app` gegen eine nachgebildete TeddyCloud."""
import io
import os
import random
import shutil
import signal
import socket
import subprocess
import sys
import time
import wave

import httpx
import pytest
from fake_teddycloud import FakeTeddyCloud

from app import config

ROOT = os.path.dirname(os.path.dirname(__file__))


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module", params=["shared folders", "only the address"])
def world(request, tmp_path_factory):
    shared = request.param == "shared folders"
    base = tmp_path_factory.mktemp("world")
    lib, img = base / "library", base / "custom_img"
    lib.mkdir()
    img.mkdir()
    cloud = FakeTeddyCloud(str(lib), str(img))
    mp = pytest.MonkeyPatch()
    mp.setattr(config, "LIB_DIR", str(lib))             # der Encoder der Nachbildung arbeitet in ihrer Bibliothek
    mp.setattr(config, "UNITS_DIR", str(base / "units"))
    (base / "units").mkdir()
    port, url = free_port(), cloud.start()
    env = {k: v for k, v in os.environ.items() if k not in ("LIB_DIR", "IMG_DIR", "TC_CONFIG_DIR")}
    env |= {"DATA_DIR": str(base / "data"), "PLUGIN_DIR": str(base / "plugins"), "TC_URL": url, "HOST": "127.0.0.1", "HTTP_PORT": str(port),
            "HTTPS_PORT_INTERNAL": "0", "UPDATE_REPO": "", "DEBOUNCE_S": "1"}
    if shared:
        env |= {"LIB_DIR": str(lib), "IMG_DIR": str(img / "teddy-manager"), "TC_CONFIG_DIR": str(base)}
    else:                       # Adresse nicht vorgegeben, sondern in der App eingetragen
        env["TC_URL"] = ""
    p = subprocess.Popen([sys.executable, "-m", "app"], cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    c = httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=30)
    end = time.time() + 20
    while time.time() < end:
        try:
            if not shared and c.post("/api/teddycloud/address", json={"url": url}).status_code == 200:
                break
            if c.get("/api/health", params={"tc": 1}).json().get("tc_ok"):
                break
        except httpx.HTTPError:
            pass
        time.sleep(0.2)
    cloud.shared, cloud.base, cloud.env = shared, base, env
    yield cloud, c
    assert not cloud.asked_wrongly
    p.send_signal(signal.SIGTERM)
    assert p.wait(10) in (0, -signal.SIGTERM)           # hält zügig an, docker stop wartet nur 10 s
    cloud.server.should_exit = True
    mp.undo()


def test_way_to_teddycloud_is_found_out(world):
    cloud, c = world
    checks = {x["key"]: x for x in c.get("/api/setup").json()["checks"]}
    assert checks["library"]["info"] == ("" if cloud.shared else "upload")
    assert checks["pictures"]["ok"] and checks["encode"]["ok"]
    assert os.path.isdir(cloud.base / "data" / "library") != cloud.shared


def test_from_upload_to_playback(world):
    _, c = world
    r = subprocess.run([sys.executable, os.path.join(ROOT, "tests", "e2e", "run.py"), str(c.base_url)], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0 and "all ok" in r.stdout, r.stdout + r.stderr


def test_changed_teddycloud_is_left_alone(world):
    cloud, c = world
    cloud.mode = "changed"
    c.post("/api/status/check")
    cloud.writes.clear()
    t = c.post("/api/tonies", json={"uid": "E00403500CCC0001", "name": "Wartet", "color": "rot"}).json()
    c.post(f"/api/tonies/{t['id']}/publish")
    c.post("/api/sync")
    time.sleep(3)
    assert cloud.writes == []
    assert c.get("/api/settings").json()["tc"]["compat"] is False
    cloud.mode = "ok"
    c.post("/api/status/check")
    c.post("/api/sync")
    end = time.time() + 15
    while time.time() < end and not any(p.startswith("/content/json/set") for p in cloud.writes):
        time.sleep(0.3)
    assert any(p.startswith("/content/json/set") for p in cloud.writes)     # danach geht es von selbst weiter


def test_pages_of_every_area_answer(world):
    _, c = world
    for path in ("/", "/sw.js", "/manifest.webmanifest", "/api/tonies", "/api/tags", "/api/media", "/api/stations", "/api/podcasts", "/api/categories", "/api/kids",
                 "/api/settings", "/api/setup", "/api/updates", "/api/update", "/api/status", "/api/journal", "/api/report", "/api/adopt", "/api/backup/size",
                 "/api/boxes", "/api/media/duplicates", "/api/sources", "/api/sources/available", "/api/images", "/api/events", "/api/import/settings", "/static/lang/fr.json"):
        assert c.get(path).status_code == 200, path


def test_lost_files_are_uploaded_again(world):
    """TeddyCloud neu aufgesetzt, Bibliothek leer: Beim nächsten Abgleich ist alles wieder da."""
    cloud, c = world
    if cloud.shared:
        pytest.skip("nur beim Hochladen")
    song = io.BytesIO()
    with wave.open(song, "wb") as w:
        w.setparams((1, 2, 8000, 0, "NONE", ""))
        w.writeframes(bytes(random.Random(1).randrange(256) for _ in range(48000)))
    mid = c.post("/api/media", files=[("files", ("lied.wav", song.getvalue(), "audio/wav"))]).json()["results"][0]["media"]["id"]
    t = c.post("/api/tonies", json={"uid": "E00403500CCC0002", "name": "Kommt wieder", "color": "rot"}).json()
    c.put(f"/api/tonies/{t['id']}/playlist", json={"media_ids": [mid]})
    c.post(f"/api/tonies/{t['id']}/publish")
    path = os.path.join(cloud.library, "_teddy-manager", "build", "0002-kommt-wieder.taf")

    def wait():
        end = time.time() + 20
        while time.time() < end and not (os.path.exists(path) and c.get(f"/api/tonies/{t['id']}").json()["status"] == "ok"):
            time.sleep(0.2)
        return os.path.exists(path)
    now = c.get(f"/api/tonies/{t['id']}").json()
    assert wait(), (now["status"], now.get("error"), os.listdir(os.path.dirname(path)))
    os.remove(path)
    c.get("/api/setup", params={"fresh": 1})            # liest TeddyClouds Liste neu
    c.post("/api/sync")
    assert wait()
    c.delete(f"/api/tonies/{t['id']}")


def test_take_over_a_figure(world):
    """Was jemand in TeddyCloud schon eingerichtet hat, bleibt Byte für Byte gleich – die Box lädt nichts neu."""
    cloud, c = world
    uid, ruid = "E00403500CCC0003", "0300cc0c500304e0"
    os.makedirs(os.path.join(cloud.library, "Eigene"), exist_ok=True)
    theirs = os.path.join(cloud.library, "Eigene", "Opas Geschichte.taf")
    shutil.copy(os.path.join(ROOT, "tests", "fixtures", "three-chapters.taf"), theirs)
    cloud.tags[ruid] = {"source": "lib://Eigene/Opas Geschichte.taf", "tonie_model": "", "live": False, "nocloud": True}
    assert [f["name"] for f in c.get("/api/adopt").json()["figures"]] == ["Opas Geschichte"]
    r = c.post("/api/adopt", json={"figures": [{"uid": uid}]}).json()
    assert len(r["adopted"]) == 1 and not r["failed"], r
    end = time.time() + 15
    while time.time() < end and (t := c.get(f"/api/tonies/{r['adopted'][0]}").json())["status"] != "ok":
        time.sleep(0.2)
    assert t["status"] == "ok", (t["status"], t.get("error"))
    source = cloud.tags[ruid]["source"]
    assert source == ("lib://Eigene/Opas Geschichte.taf" if cloud.shared else "lib://_teddy-manager/build/0003-opas-geschichte.taf")
    with open(theirs, "rb") as a, open(os.path.join(cloud.library, source[6:]), "rb") as b:
        assert a.read() == b.read()
    c.delete(f"/api/tonies/{t['id']}")
    end = time.time() + 15
    while time.time() < end and cloud.tags[ruid]["source"] != "lib://Eigene/Opas Geschichte.taf":
        time.sleep(0.2)
    assert cloud.tags[ruid]["source"] == "lib://Eigene/Opas Geschichte.taf" and os.path.exists(theirs)      # und ist nach dem Löschen wieder da


def test_uninstall_leaves_nothing(world):
    """Zuletzt: Was dem Benutzer gehört, bleibt; von uns bleibt nichts, auch kein leerer Ordner."""
    cloud, c = world
    before = sorted(os.listdir(cloud.library))
    assert "_teddy-manager" in before or not cloud.shared
    run = [sys.executable, "-m", "app.uninstall", "--files"]
    dry = subprocess.run([*run, "--dry-run"], cwd=ROOT, env=cloud.env, capture_output=True, text=True, timeout=30)
    assert dry.returncode == 0 and sorted(os.listdir(cloud.library)) == before, dry.stdout + dry.stderr
    r = subprocess.run(run, cwd=ROOT, env=cloud.env, capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stdout + r.stderr
    c.post("/api/sync")                                 # der noch laufende Teddy Manager richtet nichts wieder ein
    time.sleep(1.5)
    assert sorted(os.listdir(cloud.library)) == [n for n in before if n != "_teddy-manager"] and os.listdir(cloud.images) == []
