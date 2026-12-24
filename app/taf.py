"""Eigener TAF-Kodierer. Springt ein, wenn TeddyCloud nicht kodieren kann (Absturz, geänderte Schnittstelle), und ist auf Wunsch
der Standard: Er behält fertige Kapitel, ein zusätzliches Lied kostet dann nur die Zeit für dieses eine Lied.

TAF = 4096 Byte Kopf (Länge + Protobuf) und danach ein Ogg-Opus-Strom, in dem jede Ogg-Seite genau einen 4096-Byte-Block füllt.
Der erste Block beginnt mit den beiden Opus-Kopfseiten (zusammen 512 Byte). Kapitel beginnen am Anfang eines Blocks.
Den Ton liefert ffmpeg (Opus, 48 kHz Stereo, 60 ms je Paket wie TeddyCloud); hier werden die Pakete auf Blöcke verteilt und das
jeweils letzte mit Opus-Padding (RFC 6716, 3.2.5) auf die passende Länge gebracht.
"""
import hashlib
import logging
import os
import struct
import subprocess
import time
import zlib
from concurrent.futures import ThreadPoolExecutor

from . import config, media

log = logging.getLogger("taf")
BLOCK, HEAD = 4096, 512
SAMPLES = 2880                  # 60 ms bei 48 kHz
ID_OFFSET = 0x50000000          # TeddyCloud nummeriert eigene Dateien so: Zeit minus Versatz
VENDOR = b"Teddy Manager"


class TafError(Exception):
    pass


# ---------------------------------------------------------------- Ogg

_MIRROR = bytes(int(f"{i:08b}"[::-1], 2) for i in range(256))


def _crc(data):
    """Ogg rechnet dieselbe Prüfsumme wie zlib, nur mit gespiegelten Bits – so übernimmt zlib die Arbeit."""
    r = zlib.crc32(data.translate(_MIRROR), 0xFFFFFFFF) ^ 0xFFFFFFFF
    return int(f"{r:032b}"[::-1], 2)


def _page(packets, granule, serial, number, flags=0):
    lacing = b"".join(b"\xff" * (len(p) // 255) + bytes([len(p) % 255]) for p in packets)
    head = struct.pack("<4sBBqIII", b"OggS", 0, flags, granule, serial, number, 0) + bytes([len(lacing)]) + lacing
    page = bytearray(head + b"".join(packets))
    page[22:26] = struct.pack("<I", _crc(page))
    return bytes(page)


def packets(path):
    """Pakete einer Ogg-Opus-Datei ohne die beiden Kopfpakete."""
    out, rest = [], b""
    with open(path, "rb") as f:
        while True:
            h = f.read(27)
            if not h:
                break
            if len(h) < 27 or h[:4] != b"OggS":
                raise TafError("Ogg-Seite erwartet")
            sizes = f.read(h[26])
            body, i = f.read(sum(sizes)), 0
            for s in sizes:
                rest += body[i:i + s]
                i += s
                if s < 255:
                    out.append(rest)
                    rest = b""
    if len(out) < 3 or not out[0].startswith(b"OpusHead") or not out[1].startswith(b"OpusTags"):
        raise TafError("Kein Opus-Ton")
    return out[2:]


# ---------------------------------------------------------------- Opus-Pakete verlängern

def pad(packet, extra):
    """Dasselbe Paket, um genau extra Byte länger (Ton unverändert)."""
    if extra == 0:
        return packet
    toc, code = packet[0], packet[0] & 3
    if code == 3:
        count, i = packet[1], 2
        if count & 0x40:            # schon aufgefüllt: vorhandenes Padding mitzählen und neu schreiben
            zeros = 0
            while packet[i] == 255:
                zeros, i = zeros + 254, i + 1
            zeros, i = zeros + packet[i], i + 1
            extra += zeros + i - 2
            body = packet[i:len(packet) - zeros]
        else:
            body = packet[2:]
        frames = count & 0xBF
    else:
        frames, body = {0: 1, 1: 2, 2: 0x80 | 2}[code], packet[1:]
        extra -= 1                  # das Byte mit der Anzahl kommt dazu
    head = bytes([toc | 3])
    if extra == 0:
        return head + bytes([frames]) + body
    full, last = divmod(extra - 1, 255)
    return head + bytes([frames | 0x40]) + b"\xff" * full + bytes([last]) + body + bytes(254 * full + last)


def _size(lengths):
    return 27 + sum(n // 255 + 1 + n for n in lengths)


def fill(block, size):
    """Pakete so verlängern, dass die Ogg-Seite genau size Byte hat."""
    block = list(block)
    for _ in range(4):
        lengths = [len(p) for p in block]
        missing = size - _size(lengths)
        if missing == 0:
            return block
        n = lengths[-1]
        for grow in range(max(1, missing - missing // 255 - 2), missing + 1):
            if (n + grow) // 255 - n // 255 + grow == missing:
                block[-1] = pad(block[-1], grow)
                return block
        # Eine Längenstufe (255) lässt sich nicht genau treffen: ein anderes Paket um ein Byte verlängern und noch einmal
        block[0] = pad(block[0], 1)
    raise TafError("Block lässt sich nicht füllen")


# ---------------------------------------------------------------- Datei schreiben

def _varint(v):
    out = bytearray()
    while v > 127:
        out.append(v & 127 | 128)
        v >>= 7
    out.append(v)
    return bytes(out)


def _header(sha1, size, audio_id, starts, granule, count, blocks):
    pages = b"".join(map(_varint, starts))
    front = b"\x0a\x14" + sha1 + b"\x10" + _varint(size) + b"\x18" + _varint(audio_id) + b"\x22" + _varint(len(pages)) + pages
    back = b"\x30" + _varint(granule) + b"\x38" + _varint(count) + b"\x40" + _varint(blocks) + b"\x48" + _varint(blocks + 2)
    room = BLOCK - 4 - len(front) - len(back) - 3
    body = front + b"\x2a" + struct.pack("<BB", room & 127 | 128, room >> 7) + bytes(room) + back
    if len(body) != BLOCK - 4:
        raise TafError("Kopf passt nicht")
    return struct.pack(">I", len(body)) + body


def write(target, chapters, audio_id):
    """chapters: je Kapitel eine Liste von Opus-Paketen."""
    sha, starts, granule, count, blocks = hashlib.sha1(), [], 0, 0, 0
    head = struct.pack("<8sBBHIHB", b"OpusHead", 1, 2, 312, 48000, 0, 0)
    tags = b"OpusTags" + struct.pack("<I", len(VENDOR)) + VENDOR + struct.pack("<I", 1)
    tags += struct.pack("<I", 436 - len(tags) - 4)
    tags += b"pad=" + b"0" * (436 - len(tags) - 4)
    with open(target, "wb") as f:
        f.write(bytes(BLOCK))
        used = 0

        def put(data):
            nonlocal used
            f.write(data)
            sha.update(data)
            used += len(data)
        put(_page([head], 0, audio_id, 0, 2))
        put(_page([tags], 0, audio_id, 1))
        for chapter in chapters:
            starts.append(blocks)
            block = []
            for p in [*chapter, None]:
                size = BLOCK - (HEAD if blocks == 0 else 0)
                # 60 Byte Luft: so bleibt der Rest immer auffüllbar
                if block and (p is None or len(block) >= 200 or _size([*map(len, block), len(p)]) > size - 60):
                    granule += SAMPLES * len(block)
                    count += len(block)
                    put(_page(fill(block, size), granule, audio_id, blocks + 2))
                    blocks += 1
                    block = []
                if p is not None:
                    block.append(p)
        if used != blocks * BLOCK:
            raise TafError("Blockgrenzen stimmen nicht")
        f.seek(0)
        f.write(_header(sha.digest(), used, audio_id, starts, granule, count + 2, blocks))


def _opus(rel):
    """Eine Datei als Opus-Pakete im Cache. rel: Pfad relativ zur Library."""
    path = config.media_abs(rel)
    st = os.stat(path)
    key = hashlib.sha1(f"{rel}|{st.st_size}|{st.st_mtime_ns}|96k60".encode()).hexdigest()[:24]
    dst = os.path.join(config.UNITS_DIR, key + ".opus")
    if os.path.exists(dst):
        os.utime(dst)
        return dst
    args, stdin = media.open_input(path)
    tmp = media.tmp_for(dst)
    try:
        subprocess.run(["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-y", *args, "-map", "0:a:0", "-vn", "-ar", "48000", "-ac", "2",
                        "-map_metadata", "-1", "-c:a", "libopus", "-b:a", "96k", "-vbr", "on", "-frame_duration", "60", "-f", "ogg", tmp],
                       stdin=stdin or subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=3600, check=True)
        os.replace(tmp, dst)
    except subprocess.CalledProcessError as e:
        raise TafError(f"ffmpeg: {e.stderr.decode(errors='replace')[-300:]}") from e
    finally:
        media.discard(tmp)
        if stdin:
            stdin.close()
    return dst


def encode(sources, target):
    """sources/target relativ zur Library, ein Kapitel je Quelle – wie tc.encode, nur ohne TeddyCloud."""
    media.make_dir(config.UNITS_DIR)
    with ThreadPoolExecutor(max(1, min(3, (os.cpu_count() or 2) - 1))) as pool:     # einen Kern für den Rest freihalten
        files = list(pool.map(_opus, sources))
    out = config.media_abs(target)
    tmp = media.tmp_for(out)
    try:
        write(tmp, map(packets, files), max(1, int(time.time()) - ID_OFFSET))
        os.replace(tmp, out)
    finally:
        media.discard(tmp)
