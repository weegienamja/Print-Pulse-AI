"""Private hub identity. Only the CA's public certificate goes into the APK."""
import ipaddress
import json
import os
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
from .identity import protect, unprotect
from .adapters import private_host

def atomic(path, data):
    tmp = path.with_name(path.name+"."+secrets.token_hex(8)+".tmp")
    try:
        tmp.write_bytes(data)
        os.replace(tmp,path)
    finally:
        tmp.unlink(missing_ok=True)

def name(label):
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,label)])

def credentials(home, host):
    host = private_host(host)
    tls = home/"mobile-tls"
    tls.mkdir(parents=True,exist_ok=True)
    ca_store = tls/"authority.dpapi"
    now = datetime.now(timezone.utc)
    pem = serialization.Encoding.PEM
    if ca_store.exists():
        record = json.loads(unprotect(ca_store.read_bytes()))
        ca = x509.load_pem_x509_certificate(record["cert"].encode())
        issuer = serialization.load_pem_private_key(record["key"].encode(),password=None)
        try:
            ca.extensions.get_extension_for_class(x509.SubjectKeyIdentifier)
            refresh_authority = False
        except x509.ExtensionNotFound:
            refresh_authority = True
        dn = ca.subject
    else:
        issuer = ec.generate_private_key(ec.SECP256R1())
        dn = name("PrintPulse home workspace "+secrets.token_hex(4))
        refresh_authority = True
    if refresh_authority:
        ca = (x509.CertificateBuilder().subject_name(dn).issuer_name(dn).public_key(issuer.public_key())
              .serial_number(x509.random_serial_number()).not_valid_before(now-timedelta(days=1))
              .not_valid_after(now+timedelta(days=3650)).add_extension(x509.BasicConstraints(ca=True,path_length=0),True)
              .add_extension(x509.SubjectKeyIdentifier.from_public_key(issuer.public_key()),False)
              .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(issuer.public_key()),False)
              .add_extension(x509.KeyUsage(False,False,False,False,False,True,True,False,False),True)
              .sign(issuer, hashes.SHA256()))
        key = issuer.private_bytes(pem,serialization.PrivateFormat.PKCS8,serialization.NoEncryption())
        atomic(ca_store,protect(json.dumps({"cert":ca.public_bytes(pem).decode(),"key":key.decode()}).encode()))
    atomic(tls/"authority.pem",ca.public_bytes(pem))
    leaf = ec.generate_private_key(ec.SECP256R1())
    cert = (x509.CertificateBuilder().subject_name(name("PrintPulse PC")).issuer_name(ca.subject)
            .public_key(leaf.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now-timedelta(days=1)).not_valid_after(now+timedelta(days=360))
            .add_extension(x509.BasicConstraints(ca=False,path_length=None),True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(leaf.public_key()),False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(issuer.public_key()),False)
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.IPv4Address(host))]),False)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]),False)
            .sign(issuer,hashes.SHA256()))
    password = secrets.token_urlsafe(32)
    # Uvicorn loads the newly encrypted leaf into its SSL context at startup.
    cert_file, key_file = tls/"server.pem", tls/"server-key.pem"
    atomic(cert_file,cert.public_bytes(pem))
    atomic(key_file,leaf.private_bytes(pem,serialization.PrivateFormat.PKCS8,
                                       serialization.BestAvailableEncryption(password.encode())))
    return dict(ssl_certfile=str(cert_file),ssl_keyfile=str(key_file),ssl_keyfile_password=password)

def configured_host(home):
    cfg = home/"mobile-host.json"
    return private_host(json.loads(cfg.read_text())["host"]) if cfg.exists() else None
