"""Eigener TAF-Kodierer: Aufbau der Datei, Auffüllen der Blöcke und Ton."""
import hashlib
import os
import random
import struct
import subprocess

import pytest

from app import config, media, taf


def tone(name, seconds, freq=440):
    path = os.path.join(config.MEDIA_DIR, name)
    os.makedirs(config.MEDIA_DIR, exist_ok=True)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"sine=frequency={freq}:duration={seconds}", path], check=True)
    return os.path.relpath(path, config.LIB_DIR)


def frames(packet):
    """Nutzdaten eines Pakets ohne Padding (Gegenstück zu taf.pad, nach RFC 6716)."""
    code = packet[0] & 3
    if code != 3:
        return packet[0] >> 2, {0: 1, 1: 2, 2: 0x82}[code], packet[1:]
    count, i, zeros = packet[1], 2, 0
    if count & 0x40:
        while packet[i] == 255:
            zeros, i = zeros + 254, i + 1
        zeros, i = zeros + packet[i], i + 1
    return packet[0] >> 2, count & 0xBF, packet[i:len(packet) - zeros]


@pytest.mark.parametrize("head", [b"\xfc", b"\xfd", b"\xfe\x05", b"\xff\x03", b"\xff\x83\x05\x05", b"\xff\x43\x02"])
def test_padding_keeps_the_sound(head):
    p = head + bytes(range(1, 61)) + (b"\0\0" if head[1:] == b"\x43\x02" else b"")
    for extra in (*range(0, 12), *range(250, 262), *range(505, 515), 3000):
        q = taf.pad(p, extra)
        assert len(q) == len(p) + extra and frames(q) == frames(p), extra
        assert len(taf.pad(q, 7)) == len(q) + 7 and frames(taf.pad(q, 7)) == frames(p)


def test_every_block_can_be_filled():
    rnd = random.Random(1)
    for size in (4096, 4096 - 512):
        for _ in range(4000):
            block = []
            while True:
                n = rnd.choice([3, 10, 254, 255, 256, 700, 720, 1200]) + rnd.randrange(3)
                if len(block) >= 200 or taf._size([*map(len, block), n]) > size - 60:
                    break
                block.append(b"\xfc" + bytes(n - 1))
            assert taf._size(map(len, taf.fill(block, size))) == size


def test_file_layout_and_sound():
    media.make_dir(config.BUILD_DIR)
    target = f"{config.TM_SUB}/build/own.taf"
    taf.encode([tone("a.wav", 3), tone("b.wav", 1.5, 880), tone("c.wav", 5, 220)], target)
    path = config.media_abs(target)
    info = media.taf_info(path)
    assert len(info["chapters"]) == 3 and all(abs((b - a) - w) < 0.13 for (a, b), w in zip(info["chapters"], (3, 1.5, 5)))
    with open(path, "rb") as f:
        data = f.read()
    assert struct.unpack(">I", data[:4])[0] == 4092 and len(data) % 4096 == 0
    assert hashlib.sha1(data[4096:]).hexdigest() == info["sha1"]
    # jede Ogg-Seite beginnt an einer Blockgrenze
    assert data[4096:4100] == b"OggS" and all(data[i:i + 4] == b"OggS" for i in range(8192, len(data), 4096))
    # ffmpeg liest den ganzen Strom ohne Fehlermeldung (prüft auch die Ogg-Prüfsummen)
    r = subprocess.run(["ffmpeg", "-v", "warning", "-f", "ogg", "-i", "-", "-f", "null", "-"], input=data[4096:], capture_output=True)
    assert r.returncode == 0 and not r.stderr, r.stderr.decode()


def test_finished_chapters_are_reused(monkeypatch):
    media.make_dir(config.BUILD_DIR)
    a, b = tone("d.wav", 1), tone("e.wav", 1)
    taf.encode([a], f"{config.TM_SUB}/build/x.taf")
    ran, real = [], subprocess.run
    monkeypatch.setattr(taf.subprocess, "run", lambda *args, **kw: (ran.append(1), real(*args, **kw))[1])
    taf.encode([a, b], f"{config.TM_SUB}/build/x.taf")
    assert len(ran) == 1
