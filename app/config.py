"""Zentrale Einstellungen. Alles, was vom Setup abhängt, kommt aus Umgebungsvariablen."""
import os

# Name für die selbst gebauten NFC-Figuren (in TeddyCloud als Serie sichtbar). Bewusst nur hier definiert.
TERM = "Custom-Tonie"
TERM_PLURAL = "Custom-Tonies"

# Farbpalette (gleiche Schlüssel wie im Frontend); daneben sind freie Farben als "#rrggbb" erlaubt.
COLORS = {
    "rot": "#e53935", "orange": "#fb8c00", "gelb": "#fdd835", "limette": "#7cb342", "gruen": "#2e7d32",
    "tuerkis": "#00acc1", "hellblau": "#42a5f5", "blau": "#1e3a8a", "lila": "#8e24aa", "pink": "#ec407a",
    "braun": "#6d4c41", "schwarz": "#263238",
}


def color_hex(color):
    if color and len(color) == 7 and color.startswith("#"):
        return color.lower()
    return COLORS.get(color, COLORS["blau"])

DATA_DIR = os.environ.get("DATA_DIR", "/data")


def mounted(path):
    """Ist hier ein Ordner von außen eingebunden? Sonst ginge alles darin mit dem Container verloren."""
    try:
        with open("/proc/self/mountinfo", encoding="utf-8") as f:
            return any(line.split()[4].replace("\\040", " ") == path for line in f)
    except (OSError, IndexError):
        return os.path.ismount(path)


# TeddyClouds Adresse. Ohne TC_URL sucht der Teddy Manager sie selbst oder fragt in der App danach (tc.find, tc.use).
TC_URL_FIXED = bool(os.environ.get("TC_URL", "").strip())
TC_URL = (os.environ.get("TC_URL", "").strip() or "http://teddycloud:80").rstrip("/")
if "://" not in TC_URL:
    TC_URL = "http://" + TC_URL
# Adresse, unter der das Handy den Manager per HTTP erreicht (für die HTTP-Shortcuts-Konfiguration)
PUBLIC_URL = os.environ.get("PUBLIC_URL", "").rstrip("/")
# Port im Heimnetz (den Port im Container kennt das Handy nicht)
PUBLIC_PORT = int(os.environ.get("PUBLIC_PORT") or 8090)
PUBLIC_HTTPS_PORT = int(os.environ.get("PUBLIC_HTTPS_PORT") or 0)      # 0 = nicht nach außen geöffnet
# Wer neue Versionen einspielt, z. B. „Unraid“ (deploy/); leer = über die App oder von Hand
UPDATES_BY = os.environ.get("UPDATES_BY", "").strip()[:40]
# TeddyClouds Plugin-Ordner für den Menüeintrag „Teddy Manager“ (nicht eingebunden = kein Eintrag)
PLUGIN_DIR = os.environ.get("PLUGIN_DIR", "/plugins")
# TeddyClouds Weboberfläche für den Link in den Einstellungen; leer = https://<diese Adresse>:8443
TC_WEB_URL = os.environ.get("TC_WEB_URL", "").rstrip("/")
# Docker-Log-API für TeddyCloud (über docker-socket-proxy, nur lesend); leer = „Zuletzt aufgelegt“ aus
TC_LOG_URL = os.environ.get("TC_LOG_URL", "")

# TeddyClouds Library, wenn sie eingebunden ist, sonst ein eigener Ordner (dann werden fertige Tonies hochgeladen, transfer.py).
# Wir schreiben ausschließlich in TM_SUB.
LIB_DIR = os.environ.get("LIB_DIR") or ("/library" if mounted("/library") else os.path.join(DATA_DIR, "library"))
# Unterstrich: andere Library-Scanner (z. B. teddycloud-companion) überspringen solche Ordner.
# Ordnernamen: Standard für neue Installationen; ältere Installationen setzen TM_FOLDER/IMG_FOLDER in .env
TM_SUB = os.environ.get("TM_FOLDER", "_teddy-manager")
TM_DIR = os.path.join(LIB_DIR, TM_SUB)
MEDIA_DIR = os.path.join(TM_DIR, "media")
BUILD_DIR = os.path.join(TM_DIR, "build")
UNITS_DIR = os.path.join(TM_DIR, "cache", "units")  # vorbereitete Kapitel (Ausschnitt/Lautheit), reproduzierbar
YT_ORIGINALS = os.path.join(MEDIA_DIR, "originals", "youtube")  # geladene Audiospuren, unverändert
TMP_DIR = os.path.join(TM_DIR, "tmp")

# Bilder liegen in TeddyClouds custom_img (wird von TeddyCloud selbst ausgeliefert) oder werden dorthin hochgeladen.
IMG_FOLDER = os.environ.get("IMG_FOLDER", "teddy-manager")
IMG_DIR = os.environ.get("IMG_DIR") or os.path.join("/custom_img" if mounted("/custom_img") else os.path.join(DATA_DIR, "custom_img"), IMG_FOLDER)
IMG_TC_PREFIX = f"/custom_img/{IMG_FOLDER}"

# TeddyCloud-Config, nur lesend (tonies.json für die Bildersuche). Nicht eingebunden = Liste über die Schnittstelle holen.
TC_CONFIG_DIR = os.environ.get("TC_CONFIG_DIR", "/tc-config")

DB_PATH = os.path.join(DATA_DIR, "db.sqlite")
BACKUP_DIR = os.path.join(DATA_DIR, "backups")
YT_DIR = os.path.join(DATA_DIR, "ytdlp")          # yt-dlp-Umgebungen, cookies.txt, Selbsttest-Log
LOG_PATH = os.path.join(DATA_DIR, "teddy-manager.log")

DEBOUNCE_S = float(os.environ.get("DEBOUNCE_S", "5"))
MAX_TRACKS = 99  # Grenze von TeddyClouds /api/fileEncode
PURGE_AFTER_S = 7 * 24 * 3600
MODEL_PREFIX = "tm-"
TAF_HEADER = 4096

# Medientypen: key -> (Einzahl, Mehrzahl, Ordner). Erweiterbar (z. B. Podcast).
KINDS = {
    "lied": ("Lied", "Lieder", "lieder"),
    "geschichte": ("Geschichte", "Geschichten", "geschichten"),
    "podcast": ("Podcast", "Podcasts", "podcasts"),
}

def media_abs(path):
    """media.path ist relativ zur Library. Eigene Dateien liegen unter TM_SUB, übernommene TAFs bleiben,
    wo sie sind (werden nur gelesen, nie verändert oder gelöscht)."""
    return inside(LIB_DIR, path) or os.path.join(LIB_DIR, ".invalid")


def inside(folder, path):
    """Voller Pfad, oder None, wenn er aus dem Ordner herausführt (z. B. mit „..“ aus einer fremden Sicherung)."""
    folder = os.path.normpath(folder)
    full = os.path.normpath(os.path.join(folder, path))
    return full if full.startswith(folder + os.sep) else None


def media_owned(path):
    return path.startswith(TM_SUB + "/") and inside(os.path.join(LIB_DIR, TM_SUB), path[len(TM_SUB) + 1:]) is not None


AUDIO_EXT = {".opus", ".ogg", ".oga", ".mp3", ".m4a", ".m4b", ".aac", ".flac", ".wav", ".taf", ".webm", ".mp4"}
