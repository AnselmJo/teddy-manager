"""Verschlüsselung gespeicherter Geheimnisse und Sicherungen.

Geheimnisse (Passwort für TeddyCloud, Schlüssel, Benachrichtigungs-Adresse) liegen verschlüsselt in der Datenbank. Der Schlüssel
steht daneben in secret.key, nur für den Dienst lesbar. Das hilft gegen eine Kopie der Datenbank in falschen Händen (Sicherung,
Fehlerbericht), nicht gegen jemanden mit vollem Zugriff auf das Gerät.

Sicherungen mit Passwort: scrypt für den Schlüssel, AES-256-GCM in Blöcken. Nummer und Ende stecken in jedem Block, eine
vertauschte, gekürzte oder veränderte Datei fällt beim Lesen auf.
"""
import os
import struct
import threading

from cryptography.exceptions import InvalidTag
from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from . import config

MARK = "enc:v1:"
KEY_PATH = os.path.join(config.DATA_DIR, "secret.key")
_lock = threading.Lock()
_box = {"path": None, "fernet": None}


def _fernet():
    with _lock:
        if _box["fernet"] is None or _box["path"] != KEY_PATH:
            if not os.path.exists(KEY_PATH):
                write_private(KEY_PATH, Fernet.generate_key())
            with open(KEY_PATH, "rb") as f:
                _box.update(path=KEY_PATH, fernet=Fernet(f.read().strip()))
        return _box["fernet"]


def write_private(path, data):
    """Nur für den eigenen Benutzer lesbar, und entweder ganz oder gar nicht geschrieben."""
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def seal(text):
    return MARK + _fernet().encrypt(text.encode()).decode()


def unseal(value):
    """Klartext; None, wenn der Schlüssel nicht (mehr) passt – dann muss der Wert neu eingegeben werden."""
    if not value or not value.startswith(MARK):
        return value
    try:
        return _fernet().decrypt(value[len(MARK):].encode()).decode()
    except InvalidToken:
        return None


# ---------------------------------------------------------------- Dateien mit Passwort

MAGIC = b"TMBACKUP1\n"
CHUNK = 1 << 20


class WrongPassword(ValueError):
    pass


def _aes(password, salt):
    return AESGCM(Scrypt(salt=salt, length=32, n=2 ** 15, r=8, p=1).derive(password.encode()))


def encrypt(chunks, password):
    """Bytes-Strom -> verschlüsselter Bytes-Strom."""
    salt = os.urandom(16)
    aes, n, buf = _aes(password, salt), 0, bytearray()
    yield MAGIC + salt
    for c in chunks:
        buf += c
        while len(buf) > CHUNK:         # mindestens ein Byte bleibt für den letzten Block
            yield aes.encrypt(struct.pack(">QI", n, 0), bytes(buf[:CHUNK]), None)
            del buf[:CHUNK]
            n += 1
    yield aes.encrypt(struct.pack(">QI", n, 1), bytes(buf), None)


def is_encrypted(path):
    with open(path, "rb") as f:
        return f.read(len(MAGIC)) == MAGIC


def decrypt(path, password):
    """Gegenstück zu encrypt; liefert Blöcke."""
    with open(path, "rb") as f:
        if f.read(len(MAGIC)) != MAGIC:
            raise ValueError("Keine Sicherung des Teddy Managers.")
        aes, n = _aes(password, f.read(16)), 0
        block = f.read(CHUNK + 16)
        while True:
            after = f.read(CHUNK + 16)
            try:
                yield aes.decrypt(struct.pack(">QI", n, 0 if after else 1), block, None)
            except InvalidTag as e:
                raise WrongPassword("Passwort falsch oder Datei beschädigt.") from e
            if not after:
                return
            block, n = after, n + 1
