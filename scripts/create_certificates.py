import argparse
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID


def create_certificate(common_name, issuer=None, *, ca=False, hostname=None, client=False):
    key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common_name)])
    now = datetime.now(timezone.utc)
    issuer_cert, issuer_key = issuer if issuer else (None, key)
    builder = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(issuer_cert.subject if issuer_cert else name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=365 if ca else 90))
        .add_extension(x509.BasicConstraints(ca=ca, path_length=0 if ca else None), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True, content_commitment=False, key_encipherment=not ca,
                data_encipherment=False, key_agreement=False, key_cert_sign=ca,
                crl_sign=ca, encipher_only=False, decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(issuer_key.public_key()), critical=False
        )
    )
    if hostname:
        builder = builder.add_extension(x509.SubjectAlternativeName([x509.DNSName(hostname)]), False)
    if client or hostname:
        builder = builder.add_extension(
            x509.ExtendedKeyUsage([
                ExtendedKeyUsageOID.CLIENT_AUTH if client else ExtendedKeyUsageOID.SERVER_AUTH
            ]),
            critical=False,
        )
    return builder.sign(issuer_key, hashes.SHA256()), key


def write_pair(directory, name, pair):
    cert, key = pair
    with (directory / f"{name}.pem").open("xb") as file:
        file.write(cert.public_bytes(serialization.Encoding.PEM))
    with (directory / f"{name}.key").open("xb") as file:
        file.write(key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ))


def main():
    parser = argparse.ArgumentParser(description="Generate POC certificates in an ACL-protected directory.")
    parser.add_argument("--directory", type=Path, required=True)
    args = parser.parse_args()
    directory = args.directory
    if not directory.is_dir() or any(directory.iterdir()):
        raise ValueError("Provide an existing empty, nonsynced, ACL-protected directory.")
    vpn_root = create_certificate("P2S Agent VPN Root", ca=True)
    vpn_client = create_certificate("P2S Agent Local Client", vpn_root, client=True)
    for name, pair in (
        ("vpn-root", vpn_root), ("vpn-client", vpn_client),
    ):
        write_pair(directory, name, pair)
    with (directory / "vpn-root.cer").open("xb") as file:
        file.write(vpn_root[0].public_bytes(serialization.Encoding.DER))
    print("Created VPN CA and client certificate.")
    print("Private keys were written only to the supplied directory; no key material was logged.")


if __name__ == "__main__":
    main()
