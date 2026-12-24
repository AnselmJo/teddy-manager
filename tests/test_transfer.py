"""Fertige Dateien über TeddyClouds Schnittstelle: hochladen, prüfen, aufräumen."""
import os
import threading
import time

import pytest
from fake_teddycloud import FakeTeddyCloud

from app import config, media, tc, transfer


@pytest.fixture()
def cloud(monkeypatch, tmp_path):
    lib, img = tmp_path / "library", tmp_path / "custom_img"
    lib.mkdir()
    img.mkdir()
    c = FakeTeddyCloud(str(lib), str(img))
    monkeypatch.setattr(config, "TC_URL", c.start())
    monkeypatch.setattr(config, "BUILD_DIR", str(tmp_path / "build"))
    os.mkdir(config.BUILD_DIR)
    before = dict(tc.STATE)
    tc._reset_client()
    transfer.reset()
    yield c
    c.server.should_exit = True
    assert not c.asked_wrongly
    transfer.reset()
    tc.STATE.update(before)
    tc._reset_client()


def put(name, data):
    with open(os.path.join(config.BUILD_DIR, name), "wb") as f:
        f.write(data)


def there(cloud):
    folder = os.path.join(cloud.library, "_teddy-manager", "build")
    return {n: open(os.path.join(folder, n), "rb").read() for n in os.listdir(folder)} if os.path.isdir(folder) else {}


def test_upload_replace_and_remove(cloud):
    data = os.urandom(200_000)
    put("a.taf", data)
    transfer.deliver("library", "a.taf", new=True)
    assert transfer.STATE["library"] is False and there(cloud) == {"a.taf": data}
    writes = len(cloud.writes)
    transfer.deliver("library", "a.taf")
    assert len(cloud.writes) == writes                  # schon da: nichts zu tun
    put("a.taf", data[::-1])                            # gleich groß, anderer Inhalt
    transfer.deliver("library", "a.taf", new=True)
    assert there(cloud) == {"a.taf": data[::-1]}
    assert transfer.exists("_teddy-manager/build/a.taf") and not transfer.exists("gibt/es/nicht.taf") and not transfer.exists("nichts.taf")
    transfer.remove("library", "a.taf")
    assert there(cloud) == {}


@pytest.mark.parametrize("size", [0, 1, 1023, 65536, 65537, 200_000])
def test_every_size_arrives(cloud, size):
    data = os.urandom(size)
    put("g.taf", data)
    transfer.deliver("library", "g.taf", new=True)
    assert there(cloud) == {"g.taf": data}


def test_half_a_file_never_replaces_a_good_one(cloud, monkeypatch):
    put("a.taf", b"x" * 5000)
    transfer.deliver("library", "a.taf", new=True)
    put("a.taf", b"y" * 9000)
    real = tc.upload

    def cut(area, folder, source, name):
        with open(source, "rb") as f, open(source + ".half", "wb") as g:
            g.write(f.read(4000))
        real(area, folder, source + ".half", name)
    monkeypatch.setattr(tc, "upload", cut)
    with pytest.raises(tc.TCError):
        transfer.deliver("library", "a.taf", new=True)
    assert there(cloud)["a.taf"] == b"x" * 5000
    monkeypatch.setattr(tc, "upload", real)
    transfer.deliver("library", "a.taf", new=True)
    assert there(cloud) == {"a.taf": b"y" * 9000}


def test_tidy_keeps_what_a_figure_plays(cloud):
    for name in ("mine.taf", "played.taf", "old.taf"):
        put(name, name.encode())
        transfer.deliver("library", name, new=True)
        if name != "mine.taf":
            os.remove(os.path.join(config.BUILD_DIR, name))     # z. B. nach einer verlorenen Datenbank
    with open(os.path.join(cloud.library, "_teddy-manager", "build", "old.taf.json"), "w") as f:
        f.write("{}")
    cloud.tags["0100000050 0304e0".replace(" ", "")] = {"source": "lib://_teddy-manager/build/played.taf", "tonie_model": "", "live": False, "nocloud": True}
    transfer.tidy()
    assert set(there(cloud)) == {"mine.taf", "played.taf"}


def test_teddycloud_away(cloud, monkeypatch):
    put("a.taf", b"x")
    monkeypatch.setattr(config, "TC_URL", "http://127.0.0.1:9")
    monkeypatch.setattr(tc, "RETRIES", ())
    tc._reset_client()
    with pytest.raises(tc.TCError):
        transfer.deliver("library", "a.taf", new=True)
    transfer.remove("library", "a.taf")                 # scheitert still
    transfer.tidy()
    assert transfer.STATE["library"] is None


def test_shared_folder_needs_nothing(cloud, monkeypatch):
    monkeypatch.setattr(config, "BUILD_DIR", os.path.join(cloud.library, "_teddy-manager", "build"))
    monkeypatch.setattr(config, "IMG_DIR", os.path.join(cloud.images, config.IMG_FOLDER))
    os.makedirs(config.BUILD_DIR)
    put("a.taf", b"x")
    transfer.deliver("library", "a.taf", new=True)
    assert transfer.STATE["library"] is True and cloud.writes == []
    transfer.remove("library", "a.taf")
    transfer.tidy()
    transfer.remove_all()
    assert "a.taf" in there(cloud) and cloud.writes == []


def test_remove_everything(cloud):
    for name in ("a.taf", "b.taf"):
        put(name, b"x")
        transfer.deliver("library", name, new=True)
        with open(os.path.join(cloud.library, "_teddy-manager", "build", name + ".json"), "w") as f:
            f.write("{}")                               # legt TeddyCloud an, sobald die Datei gespielt wird
    transfer.remove("library", "b.taf")
    assert set(there(cloud)) == {"a.taf", "a.taf.json"}
    transfer.remove_all()
    assert os.listdir(cloud.library) == []


def test_copied_folder_is_not_a_shared_one(cloud):
    """TeddyCloud ist samt Ordnern umgezogen: Darin liegt noch unsere Datei von damals."""
    transfer.look("library")
    old = next(n for n in os.listdir(config.BUILD_DIR) if n.startswith(".tm-"))
    build = os.path.join(cloud.library, "_teddy-manager", "build")
    os.makedirs(build)
    open(os.path.join(build, old), "w").close()
    transfer.reset()                                    # neue Adresse
    put("a.taf", b"x" * 5000)
    transfer.deliver("library", "a.taf", new=True)
    assert transfer.STATE["library"] is False and "a.taf" in there(cloud)
    os.utime(os.path.join(config.BUILD_DIR, old), (1, 1))
    transfer.reset()
    transfer.look("library")
    assert old not in os.listdir(config.BUILD_DIR)      # Altes sammelt sich nicht an


def test_files_of_others_stay(cloud):
    build = os.path.join(cloud.library, "_teddy-manager", "build")
    os.makedirs(build)
    with open(os.path.join(build, "anderer.taf"), "wb") as f:
        f.write(b"nicht von uns")
    put("a.taf", b"x" * 5000)
    transfer.deliver("library", "a.taf", new=True)
    transfer.remove("library", "anderer.taf")
    transfer.tidy()
    assert set(there(cloud)) == {"a.taf", "anderer.taf"}
    transfer.remove_all()
    assert there(cloud) == {"anderer.taf": b"nicht von uns"}


def test_same_content_is_not_sent_again(cloud):
    fixture = os.path.join(os.path.dirname(__file__), "fixtures", "three-chapters.taf")
    with open(fixture, "rb") as f:
        put("a.taf", f.read())
    sha = media.taf_info(fixture)["sha1"]
    transfer.deliver("library", "a.taf", new=True, sha=sha)
    writes = len(cloud.writes)
    transfer.reset()
    transfer.deliver("library", "a.taf", new=True, sha=sha)
    assert len(cloud.writes) == writes
    transfer.deliver("library", "a.taf", new=True, sha="00" * 20)
    assert len(cloud.writes) > writes


def test_long_upload_blocks_nobody(cloud):
    transfer.look("library")
    started, go = threading.Event(), threading.Event()

    def upload():
        with transfer._lock:
            started.set()
            go.wait(20)
    t = threading.Thread(target=upload)
    t.start()
    started.wait(5)
    try:
        began = time.time()
        assert transfer.busy() and transfer.look("library") is False
        transfer.reset()
        assert time.time() - began < 5
    finally:
        go.set()
        t.join()
    assert not transfer.busy()
