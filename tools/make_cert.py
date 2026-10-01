"""A self-signed TLS certificate for serving the gateway over HTTPS (COMPANION_TLS=1).

Good for a LAN or a demo. For a public deployment, put a real certificate in data/keys/tls.crt
and data/keys/tls.key (or terminate TLS at a reverse proxy).
"""
import datetime
import ipaddress
import socket
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cryptography import x509  # noqa: E402
from cryptography.hazmat.primitives import hashes, serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import rsa  # noqa: E402
from cryptography.x509.oid import NameOID  # noqa: E402

from platform_core import config  # noqa: E402


def ensure_certificate() -> tuple[Path, Path]:
    cert_path, key_path = config.key_dir() / "tls.crt", config.key_dir() / "tls.key"
    if cert_path.exists() and key_path.exists():
        return cert_path, key_path
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    names = [x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
    try:
        names.append(x509.IPAddress(ipaddress.ip_address(socket.gethostbyname(socket.gethostname()))))
    except (OSError, ValueError):
        pass
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Cognitive Companion (self-signed)")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(minutes=5))
            .not_valid_after(now + datetime.timedelta(days=825))
            .add_extension(x509.SubjectAlternativeName(names), critical=False)
            .sign(key, hashes.SHA256()))
    key_path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                           serialization.NoEncryption()))
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return cert_path, key_path


if __name__ == "__main__":
    print(*ensure_certificate(), sep="\n")
