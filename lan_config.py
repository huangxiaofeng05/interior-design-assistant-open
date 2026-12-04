"""Local network discovery and a machine-local TLS identity for Plan Studio."""
import ipaddress
import json
import os
from pathlib import Path
import ssl
import subprocess
import tempfile
from datetime import datetime, timedelta, timezone


_RFC1918 = tuple(map(ipaddress.ip_network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))
PUBLIC_CERT = Path(__file__).resolve().parent / "同事接入" / "工作台证书.cer"


def discover():
    """Choose an active physical IPv4 interface with an RFC1918 address and gateway."""
    if os.name != "nt":
        return None
    script = """
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$rows = @(foreach ($a in Get-NetAdapter -Physical) {
    if ($a.Status -ne 'Up') { continue }
    $i = $a.ifIndex
    $routes = @(Get-NetRoute -AddressFamily IPv4 -DestinationPrefix '0.0.0.0/0' -InterfaceIndex $i -ErrorAction SilentlyContinue | Sort-Object RouteMetric)
    if (!$routes.Count) { continue }
    $metric = (Get-NetIPInterface -AddressFamily IPv4 -InterfaceIndex $i).InterfaceMetric
    foreach ($addr in Get-NetIPAddress -AddressFamily IPv4 -InterfaceIndex $i) {
        if ($addr.AddressState -ne 'Preferred' -or $addr.SkipAsSource) { continue }
        [pscustomobject]@{ip=$addr.IPAddress;prefix=$addr.PrefixLength;interface=$a.Name;index=$i;metric=($metric+$routes[0].RouteMetric)}
    }
})
ConvertTo-Json -Compress -InputObject @($rows | Sort-Object metric,index)
"""
    try:
        run = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                             capture_output=True, timeout=24, creationflags=subprocess.CREATE_NO_WINDOW)
        if run.returncode:
            return None
        entries = json.loads(run.stdout.decode("utf-8-sig").strip() or "[]")
        for item in entries:
            ip = ipaddress.IPv4Address(item["ip"])
            network = ipaddress.IPv4Network((ip, int(item["prefix"])), strict=False)
            if any(ip in private and network.subnet_of(private) for private in _RFC1918):
                return {"ip": str(ip), "cidr": str(network), "interface": item["interface"],
                        "index": int(item["index"]), "extra_cidrs": []}
    except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError):
        pass
    return None


def _write(path, data):
    if path.exists() and path.read_bytes() == data:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
        stream.write(data)
    try:
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def make_tls(ip, private_dir):
    """Return a TLS context. The CA private key exists only during enrollment."""
    from cryptography import x509
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    addr = ipaddress.IPv4Address(ip)
    if not any(addr in network for network in _RFC1918):
        raise ValueError("工作台局域网接口需要内网 IPv4 地址。")
    private_dir = Path(private_dir)
    private_dir.mkdir(parents=True, exist_ok=True)
    key_file = private_dir / "server.key"
    chain_file = private_dir / "server.pem"
    trust_file = private_dir / "team-ca.cer"
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    now = datetime.now(timezone.utc)
    try:
        current = x509.load_pem_x509_certificate(chain_file.read_bytes())
        trust = x509.load_der_x509_certificate(trust_file.read_bytes())
        current.verify_directly_issued_by(trust)
        sans = current.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        if addr not in sans.get_values_for_type(x509.IPAddress) or current.not_valid_after_utc < now + timedelta(days=7):
            raise ValueError("局域网地址或证书有效期已改变。")
        context.load_cert_chain(chain_file, key_file)
    except (OSError, ValueError, x509.ExtensionNotFound, InvalidSignature):
        issuer_key = ec.generate_private_key(ec.SECP256R1())
        server_key = ec.generate_private_key(ec.SECP256R1())
        issuer_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, f"Plan Studio LAN {addr}")])
        leaf_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, str(addr))])
        def builder(subject, key):
            return (x509.CertificateBuilder().issuer_name(issuer_name).subject_name(subject)
                    .public_key(key.public_key()).serial_number(x509.random_serial_number())
                    .not_valid_before(now-timedelta(minutes=10)).not_valid_after(now+timedelta(days=365)))
        issuer = (builder(issuer_name, issuer_key)
                  .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
                  .add_extension(x509.KeyUsage(False, False, False, False, False, True, True, False, False), True)
                  .add_extension(x509.SubjectKeyIdentifier.from_public_key(issuer_key.public_key()), False)
                  .sign(issuer_key, hashes.SHA256()))
        leaf = (builder(leaf_name, server_key)
                .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
                .add_extension(x509.SubjectAlternativeName([x509.IPAddress(addr)]), False)
                .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), False)
                .add_extension(x509.KeyUsage(True, False, False, False, False, False, False, False, False), True)
                .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(issuer_key.public_key()), False)
                .sign(issuer_key, hashes.SHA256()))
        _write(key_file, server_key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                 serialization.NoEncryption()))
        _write(chain_file, leaf.public_bytes(serialization.Encoding.PEM))
        _write(trust_file, issuer.public_bytes(serialization.Encoding.DER))
        context.load_cert_chain(chain_file, key_file)
    _write(PUBLIC_CERT, trust_file.read_bytes())
    return context


if __name__ == "__main__":
    print(json.dumps(discover(), ensure_ascii=True))
