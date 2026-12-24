"""Der ganze Weg vom Upload bis zur Figur: echter Start über `python -m app` gegen eine nachgebildete TeddyCloud."""
import os
import signal
import socket
import subprocess
import sys
import time

import httpx
import pytest
from fake_teddycloud import FakeTeddyCloud

from app import config

ROOT = os.path.dirname(os.path.dirname(__file__))


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    base = tmp_path_factory.mktemp("world")
    lib, img = base / "library", base / "custom_img"
    lib.mkdir()
    img.mkdir()
    cloud = FakeTeddyCloud(str(lib), str(img))
    mp = pytest.MonkeyPatch()
    mp.setattr(config, "LIB_DIR", str(lib))             # der Encoder der Nachbildung arbeitet in derselben Bibliothek
    mp.setattr(config, "UNITS_DIR", str(base / "units"))
    (base / "units").mkdir()
    port = free_port()
    env = {**os.environ, "DATA_DIR": str(base / "data"), "LIB_DIR": str(lib), "IMG_DIR": str(img / "teddy-manager"), "TC_CONFIG_DIR": str(base),
           "PLUGIN_DIR": str(base / "plugins"), "TC_URL": cloud.start(), "HOST": "127.0.0.1", "HTTP_PORT": str(port), "HTTPS_PORT_INTERNAL": "0", "UPDATE_REPO": ""}
    p = subprocess.Popen([sys.executable, "-m", "app"], cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    c = httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=30)
    end = time.time() + 20
    while time.time() < end:
        try:
            if c.get("/api/health", params={"tc": 1}).json().get("tc_ok"):
                break
        except httpx.HTTPError:
            pass
        time.sleep(0.2)
    yield cloud, c
    p.send_signal(signal.SIGTERM)
    assert p.wait(10) in (0, -signal.SIGTERM)           # hält zügig an, docker stop wartet nur 10 s
    cloud.server.should_exit = True
    mp.undo()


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
