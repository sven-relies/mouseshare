"""This computer's own identity: an ECDSA P-256 key with a self-signed certificate.

The certificate is never checked against a CA. Computers know each other by the
SHA-256 fingerprint of the certificate, which they store when you pair them
(see trust.py), the same idea as SSH host keys.
"""

import datetime
import hashlib
import os
import sys

from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

KEY_FILE = "device-key.pem"
CERT_FILE = "device-cert.pem"


def fingerprint(cert_der):
    return hashlib.sha256(cert_der).digest()


def short_fp(fp):
    """Human readable: the first 16 hex digits in groups, e.g. 3F2A 9C1B 77E0 41D2."""
    h = fp.hex().upper()[:16]
    return " ".join(h[i:i + 4] for i in range(0, 16, 4))


def _write_private(path, data):
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    os.replace(tmp, path)


class Identity:
    def __init__(self, folder):
        self.folder = folder
        self.key_path = os.path.join(folder, KEY_FILE)
        self.cert_path = os.path.join(folder, CERT_FILE)
        if not (os.path.exists(self.key_path) and os.path.exists(self.cert_path)):
            self._create()
        with open(self.key_path, "rb") as f:
            self.key = serialization.load_pem_private_key(f.read(), password=None)
        with open(self.cert_path, "rb") as f:
            cert = x509.load_pem_x509_certificate(f.read())
        self.cert_der = cert.public_bytes(serialization.Encoding.DER)
        self.fp = fingerprint(self.cert_der)

    def _create(self):
        os.makedirs(self.folder, exist_ok=True)
        key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "mouseshare device")])
        now = datetime.datetime.now(datetime.timezone.utc)
        cert = (x509.CertificateBuilder()
                .subject_name(name).issuer_name(name)
                .public_key(key.public_key())
                .serial_number(x509.random_serial_number())
                .not_valid_before(now - datetime.timedelta(days=1))
                .not_valid_after(now + datetime.timedelta(days=365 * 30))
                .sign(key, hashes.SHA256()))
        _write_private(self.key_path, key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption()))
        with open(self.cert_path, "wb") as f:
            f.write(cert.public_bytes(serialization.Encoding.PEM))
        if sys.platform != "win32":
            os.chmod(self.cert_path, 0o644)

    def sign(self, data):
        return self.key.sign(data, ec.ECDSA(hashes.SHA256()))


def verify(cert_der, data, sig):
    """True if sig is a valid signature of data by the key in cert_der (P-256 only)."""
    try:
        pub = x509.load_der_x509_certificate(cert_der).public_key()
        if not isinstance(pub, ec.EllipticCurvePublicKey) or pub.curve.name != "secp256r1":
            return False
        pub.verify(sig, data, ec.ECDSA(hashes.SHA256()))
        return True
    except (InvalidSignature, ValueError, TypeError):
        return False
