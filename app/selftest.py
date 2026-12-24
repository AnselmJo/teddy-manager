"""Kurzer Selbsttest gegen TeddyCloud: erreichbar? kann kodieren? (für die Update-Skripte)

    docker exec teddy-manager python -m app.selftest      -> Exit 0 = alles gut

Kodiert eine Sekunde Stille aus dem eigenen Ordner (build/) zu einer TAF und löscht beides wieder.
"""
import os
import struct
import sys
import time
import wave

from . import config, media, tc, transfer
from . import taf as own


def encode_ok(timeout=120):
    media.make_dir(config.BUILD_DIR)
    name = f".selftest-{int(time.time() * 1000)}"
    wav, taf = os.path.join(config.BUILD_DIR, name + ".wav"), os.path.join(config.BUILD_DIR, name + ".taf")
    try:
        with wave.open(wav, "wb") as w:
            w.setnchannels(2), w.setsampwidth(2), w.setframerate(48000)
            w.writeframes(struct.pack("<hh", 0, 0) * 48000)
        rel = f"{config.TM_SUB}/build/{name}"
        if transfer.shared():
            tc.encode([rel + ".wav"], rel + ".taf", timeout=timeout)
        else:                       # selbst bauen und zur Probe hochladen
            own.encode([rel + ".wav"], rel + ".taf")
            transfer.deliver("library", name + ".taf", new=True)
            transfer.remove("library", name + ".taf")
        return os.path.getsize(taf) > 4096
    finally:
        for p in (wav, taf, taf + ".json"):
            try:
                os.remove(p)
            except OSError:
                pass


def main():
    try:
        print("TeddyCloud", tc.version())
        ok = encode_ok()
    except Exception as e:          # Absturz, Zeitüberschreitung, Fehlermeldung – alles zählt als „geht nicht“
        print("Fehler:", e)
        return 1
    print("Kodieren:", "ok" if ok else "keine Datei")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
