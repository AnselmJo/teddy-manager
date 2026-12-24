"""Wie fertige Tonies und Bilder zu TeddyCloud kommen.

Geteilte Ordner: TeddyCloud sieht unsere Dateien ohnehin, es ist nichts zu tun.
Sonst laden wir sie über TeddyClouds Schnittstelle hoch. Dann genügt zum Einrichten TeddyClouds Adresse, auch auf einem anderen Gerät.

Was davon gilt, wird nicht eingestellt, sondern nachgesehen: In unseren Ordnern liegt eine Datei mit zufälligem Namen. Taucht sie in
TeddyClouds Verzeichnisliste auf, ist es derselbe Ordner.
"""
import logging
import os
import secrets
import threading
import time

from . import config, db, media, tc

log = logging.getLogger("transfer")
AREAS = {"library": (lambda: config.BUILD_DIR, lambda: f"{config.TM_SUB}/build"), "custom_img": (lambda: config.IMG_DIR, lambda: config.IMG_FOLDER)}
STATE = {"library": None, "custom_img": None}       # True = geteilt, False = hochladen, None = noch nicht nachgesehen
KEEP_S = 60
_lists = {}
_lock = threading.RLock()       # eine Übertragung nach der anderen


def _marker(folder):
    name = db.get_setting("marker")
    if not name:
        name = f".tm-{secrets.token_hex(6)}"
        db.set_setting("marker", name)
    path = os.path.join(folder, name)
    if not os.path.exists(path):
        media.make_dir(folder)
        with open(path, "w", encoding="utf-8") as f:
            f.write("Teddy Manager: is this folder shared with TeddyCloud?\n")
    return name


def _index(area, remote):
    """Inhalt unseres Ordners. Nach einem Ordner, den es nicht gibt, darf man nicht fragen: TeddyCloud trennt dann nur die Verbindung,
    als wäre sie weg. Deshalb von oben her nachsehen."""
    path = ""
    for part in remote.split("/"):
        if not any(f.get("name") == part and f.get("isDir") for f in tc.file_index(path or "/", area)):
            return []
        path += "/" + part
    return tc.file_index(path, area)


def exists(rel):
    """Gibt es diese Datei in TeddyClouds Library?"""
    if shared():
        return os.path.exists(config.inside(config.LIB_DIR, rel))
    folder, _, name = rel.strip("/").rpartition("/")
    return any(f.get("name") == name for f in (_index("library", folder) if folder else tc.file_index("/")))


def listing(area, fresh=False):
    """{Name: Größe} der Dateien, die TeddyCloud in unserem Ordner sieht. Stellt dabei fest, ob er geteilt ist."""
    folder, remote = (f() for f in AREAS[area])
    with _lock:
        old = _lists.get(area)
        if old and not fresh and time.time() - old[0] < KEEP_S:
            return old[1]
        marker = _marker(folder)
        files = {f.get("name"): f.get("size") for f in _index(area, remote) if not f.get("isDir")}
        shared = marker in files
        if shared != STATE[area]:
            log.info("%s: %s", area, "Ordner ist mit TeddyCloud geteilt" if shared else "nicht geteilt, Dateien werden hochgeladen")
        STATE[area] = shared
        _lists[area] = (time.time(), files)
        return files


def reset():
    """Andere TeddyCloud: neu nachsehen, alles noch einmal prüfen."""
    with _lock:
        _lists.clear()
        STATE.update(library=None, custom_img=None)
        with db.tx() as c:
            c.execute("UPDATE tonies SET sent_hash=''")


def shared(area="library"):
    if STATE[area] is None:
        listing(area)
    return STATE[area]


def deliver(area, name, new=False):
    """Dafür sorgen, dass TeddyCloud die Datei hat. new: unter dem Namen kann dort noch eine ältere liegen."""
    folder, remote = (f() for f in AREAS[area])
    src = os.path.join(folder, name)
    size = os.path.getsize(src)
    with _lock:
        files = listing(area, fresh=new)
        if STATE[area] or (not new and files.get(name) == size):
            return
        if area == "library":
            tc.make_dir(config.TM_SUB, area)
        tc.make_dir(remote, area)
        # erst vollständig unter anderem Namen, dann umbenennen: Eine Box, die gerade lädt, bekommt nie eine halbe Datei
        tmp = f"up-{name}"
        tc.upload(area, remote, src, tmp)
        got = listing(area, fresh=True)
        if STATE[area]:             # inzwischen doch derselbe Ordner
            media.discard(os.path.join(folder, tmp))
            return
        if got.get(tmp) != size:
            raise tc.TCError("Die Datei ist bei TeddyCloud nicht vollständig angekommen.")
        if name in got:
            tc.delete_file(f"{remote}/{name}", area)
        tc.move_file(f"{remote}/{tmp}", f"{remote}/{name}", area)
        got.pop(tmp)
        got[name] = size
        log.info("Hochgeladen: %s (%.1f MB)", name, size / 1e6)


def remove(area, name):
    """Datei auch bei TeddyCloud löschen (bei geteiltem Ordner ist sie mit unserer schon weg). Klappt es nicht, räumt tidy() auf."""
    try:
        with _lock:
            if shared(area) or name not in listing(area):
                return
            tc.delete_file(f"{AREAS[area][1]()}/{name}", area)
            # Neben einer TAF legt TeddyCloud „<datei>.json“ an und zeigt es erst, wenn die TAF weg ist
            if name + ".json" in listing(area, fresh=area == "library"):
                tc.delete_file(f"{AREAS[area][1]()}/{name}.json", area)
            _lists.pop(area, None)
    except tc.TCError as e:
        log.warning("%s bei TeddyCloud nicht gelöscht: %s", name, e)


def tidy():
    """Einmal am Tag: Hochgeladenes löschen, das es hier nicht mehr gibt und das keine Figur mehr spielt (z. B. nach einem Abbruch)."""
    try:
        with _lock:
            if shared("library"):
                return
            used = {str(t.get("source") or "").rpartition("/")[2] for t in tc.tag_index()}
            for name in list(listing("library", fresh=True)):
                base = name.removesuffix(".json")
                if base not in used and not os.path.exists(os.path.join(config.BUILD_DIR, base)):
                    remove("library", name)
    except tc.TCError as e:
        log.info("Aufräumen verschoben: %s", e)


def remove_all():
    """Bei der Deinstallation: alles, was wir hochgeladen haben."""
    for area, folders in (("library", (f"{config.TM_SUB}/build", config.TM_SUB)), ("custom_img", (config.IMG_FOLDER,))):
        for _ in () if shared(area) else (1, 2):        # beim zweiten Mal, was TeddyCloud vorher nicht gezeigt hat (remove)
            for name in list(listing(area, fresh=True)):
                tc.delete_file(f"{AREAS[area][1]()}/{name}", area)
        for folder in () if shared(area) else folders:
            tc.delete_dir(folder, area)
