"""HTTPS im Heimnetz ohne Domain: eigene kleine Zertifizierungsstelle, deren Zertifikat man einmal auf dem Handy installiert.

Erst mit HTTPS erlauben Browser das Installieren als App, Abspielen ohne Netz und NFC. Das Stammzertifikat gilt nur für
Adressen im Heimnetz (Name Constraints): Selbst wenn jemand den Schlüssel stiehlt, kann er damit keine Webseite im Internet
fälschen. Eigenes Zertifikat statt dessen: TLS_CERT und TLS_KEY (Dateien).
"""
import datetime as dt
import ipaddress
import logging
import os
import plistlib
import ssl
import threading
import uuid

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from . import config, security, vault

log = logging.getLogger("tls")
DIR = os.path.join(config.DATA_DIR, "tls")
OWN = (os.environ.get("TLS_CERT", ""), os.environ.get("TLS_KEY", ""))
CA, CERT = os.path.join(DIR, "ca.pem"), os.path.join(DIR, "server.pem")       # jeweils Zertifikat + Schlüssel
NETS = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8", "169.254.0.0/16", "100.64.0.0/10", "fc00::/7", "fe80::/10", "::1/128")
_lock = threading.Lock()
_context = {"ctx": None}


def _name(text):
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, text), x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Teddy Manager")])


def _save(path, cert, key):
    vault.write_private(path, cert.public_bytes(serialization.Encoding.PEM) + key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))


def _load(path):
    try:
        with open(path, "rb") as f:
            data = f.read()
        return x509.load_pem_x509_certificate(data), serialization.load_pem_private_key(data, None)
    except (OSError, ValueError):
        return None, None


def _general(host):
    try:
        return x509.IPAddress(ipaddress.ip_address(host))
    except ValueError:
        return x509.DNSName(host)


def _covered(ca, host):
    """Darf das Stammzertifikat für diese Adresse gelten?"""
    permitted = ca.extensions.get_extension_for_class(x509.NameConstraints).value.permitted_subtrees or []
    try:
        ip = ipaddress.ip_address(host)
        return any(isinstance(p, x509.IPAddress) and ip.version == p.value.version and ip in p.value for p in permitted)
    except ValueError:
        return any(isinstance(p, x509.DNSName) and (host == p.value or host.endswith("." + p.value)) for p in permitted)


def _now():
    return dt.datetime.now(dt.UTC)


def _make_ca(hosts):
    key, name = ec.generate_private_key(ec.SECP256R1()), _name("Teddy Manager Heimnetz")
    names = {e.lstrip(".") for e in security.LOCAL} | {h for h in hosts if "." not in h and ":" not in h} | {"localhost"}
    permitted = [x509.DNSName(n) for n in sorted(names)] + [x509.IPAddress(ipaddress.ip_network(n)) for n in NETS]
    ski = x509.SubjectKeyIdentifier.from_public_key(key.public_key())
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(_now() - dt.timedelta(days=1))
            .not_valid_after(_now() + dt.timedelta(days=3650))
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), True)
            .add_extension(x509.KeyUsage(False, False, False, False, False, True, True, False, False), True)
            .add_extension(x509.NameConstraints(permitted, None), True).add_extension(ski, False).sign(key, hashes.SHA256()))
    _save(CA, cert, key)
    log.info("Stammzertifikat für das Heimnetz angelegt")
    return cert, key


def _hosts(cert):
    san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    return {str(v.value) for v in san}


def fingerprint(cert):
    return ":".join(f"{b:02X}" for b in cert.fingerprint(hashes.SHA256()))


def ensure(host=None):
    """Zertifikat bereitstellen; host: Adresse, unter der gerade jemand zugreift. -> neu ausgestellt?"""
    if OWN[0]:
        return False
    host = security.hostname(host) if host else None
    with _lock:
        os.makedirs(DIR, mode=0o700, exist_ok=True)
        ca, ca_key = _load(CA)
        cert, _ = _load(CERT)
        hosts = (_hosts(cert) if cert else {"localhost", "127.0.0.1"}) | ({host} if host else set())
        public = security.hostname(config.PUBLIC_URL)
        if public:
            hosts.add(public)
        if ca is None:
            ca, ca_key = _make_ca(hosts)
            cert = None
        hosts = {h for h in hosts if _covered(ca, h)}
        if cert and hosts <= _hosts(cert) and cert.not_valid_after_utc - _now() > dt.timedelta(days=30) \
                and cert.issuer == ca.subject and _signed(cert, ca):
            return False
        key = ec.generate_private_key(ec.SECP256R1())
        cert = (x509.CertificateBuilder().subject_name(_name("Teddy Manager")).issuer_name(ca.subject).public_key(key.public_key())
                .serial_number(x509.random_serial_number()).not_valid_before(_now() - dt.timedelta(days=1))
                .not_valid_after(_now() + dt.timedelta(days=397))       # länger akzeptieren iPhones nicht
                .add_extension(x509.SubjectAlternativeName([_general(h) for h in sorted(hosts)]), False)
                .add_extension(x509.BasicConstraints(ca=False, path_length=None), True)
                .add_extension(x509.KeyUsage(True, False, False, False, False, False, False, False, False), True)
                .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), False)
                .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), False)
                .sign(ca_key, hashes.SHA256()))
        _save(CERT, cert, key)
        log.info("Zertifikat ausgestellt für: %s", ", ".join(sorted(hosts)))
        if _context["ctx"]:
            _context["ctx"].load_cert_chain(CERT)       # gilt sofort für neue Verbindungen
        return True


def _signed(cert, ca):
    try:
        cert.verify_directly_issued_by(ca)
        return True
    except Exception:
        return False


def covers(host):
    if OWN[0]:
        return True
    cert, _ = _load(CERT)
    return bool(cert) and security.hostname(host) in _hosts(cert)


def context(*_):
    """TLS-Einstellungen für den Server (uvicorn: ssl_context_factory)."""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    if OWN[0]:
        ctx.load_cert_chain(OWN[0], OWN[1] or None)
    else:
        ensure()
        ctx.load_cert_chain(CERT)
    _context["ctx"] = ctx
    return ctx


def refresh():
    """Täglich: rechtzeitig erneuern; eigene Zertifikate neu einlesen (z. B. nach der Erneuerung durch certbot)."""
    if OWN[0]:
        if _context["ctx"]:
            _context["ctx"].load_cert_chain(OWN[0], OWN[1] or None)
    elif os.path.exists(CERT):
        ensure()


def own_until():
    """Ablauf eines selbst mitgebrachten Zertifikats (das eigene erneuert sich)."""
    if not OWN[0]:
        return None
    try:
        with open(OWN[0], "rb") as f:
            return x509.load_pem_x509_certificate(f.read()).not_valid_after_utc.timestamp()
    except (OSError, ValueError):
        return None


def ca_der():
    ca, _ = _load(CA)
    return ca.public_bytes(serialization.Encoding.DER) if ca else None


def ios_profile():
    """Konfigurationsprofil: Safari lädt es, installiert wird es in den Einstellungen."""
    der = ca_der()
    ids = [str(uuid.uuid5(uuid.NAMESPACE_OID, der.hex() + x)).upper() for x in ("a", "b")]
    return plistlib.dumps({
        "PayloadType": "Configuration", "PayloadVersion": 1, "PayloadIdentifier": "teddy-manager.home", "PayloadUUID": ids[0],
        "PayloadDisplayName": "Teddy Manager", "PayloadDescription": "Teddy Manager (HTTPS, home network only)",
        "PayloadContent": [{"PayloadType": "com.apple.security.root", "PayloadVersion": 1, "PayloadIdentifier": "teddy-manager.home.ca",
                            "PayloadUUID": ids[1], "PayloadDisplayName": "Teddy Manager Heimnetz", "PayloadContent": der}]})


def status(host=None):
    out = {"enabled": _context["ctx"] is not None, "port": config.PUBLIC_HTTPS_PORT, "own": bool(OWN[0]), "covers": bool(host) and covers(host)}
    ca, _ = _load(CA)
    cert, _ = _load(CERT)
    if ca and cert and not OWN[0]:
        out.update(fingerprint=fingerprint(ca), until=cert.not_valid_after_utc.timestamp(), hosts=sorted(_hosts(cert)))
    return out
