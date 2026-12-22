"""Red team 2026-12-22 : le garde en ligne (`live_status`) face a un serveur
hostile ou usurpe. Toute reponse qui n'est pas un `valid` frais, signe et
apparie est refusee, dans le delai `online_timeout`, quoi que le serveur
envoie. Avant, le delai valait pour chaque lecture : un octet toutes les
100 ms tenait le garde sans fin, et un flot continu le faisait tourner a
100 % du processeur."""
import socket
import threading
import time

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives import serialization

from amthe_guard import AmtheGuard, AuthorizationToken

KEY = Ed25519PrivateKey.from_private_bytes(bytes([22] + [0] * 31))
OTHER = Ed25519PrivateKey.from_private_bytes(bytes(32))
PUB = KEY.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex()


def _request(c):
    buf = b""
    while b"---END---" not in buf:
        d = c.recv(65536)
        if not d:
            break
        buf += d
    f = {}
    for line in buf.decode().splitlines():
        if line.startswith("INTENT_PAYLOAD ["):
            for p in line[16:-1].split(", "):
                k, _, v = p.partition("=")
                f[k] = v
    return f


def _serve(c, mode):
    try:
        if mode == "silent":  # accepte, ne lit rien, ne repond rien
            time.sleep(10)
            return
        req = _request(c)
        status, nonce, hsh, purpose, signer = "valid", req.get("nonce"), req.get("audit_hash"), "token_status", KEY
        consume = req.get("consume") == "true"
        if mode == "used":
            status = "used"
        elif mode == "bad_signature":
            signer = OTHER
        elif mode == "other_nonce":
            nonce = "0" * 32
        elif mode == "other_hash":
            hsh = "sha256:" + "cd" * 32
        elif mode == "other_purpose":
            purpose = "token_statuz"
        elif mode == "unknown_status":
            status = "approved"
        elif mode == "strip_consume":
            consume = False
        elif mode == "no_end":
            c.sendall(b"INTENT_PAYLOAD [purpose=token_status]\n")
            return
        elif mode == "reflect":
            c.sendall(f"INTENT_PAYLOAD [purpose=token_status, audit_hash={hsh}, nonce={nonce}, "
                      "consume=true, status=valid]\n---END---\n".encode())
            return
        elif mode == "drip":
            for _ in range(600):
                c.sendall(b"x")
                time.sleep(0.1)
            return
        elif mode == "flood":
            junk = b"A" * 65536
            for _ in range(1 << 15):
                c.sendall(junk)
            return
        checked = "2026-12-22T00:00:00Z"
        msg = (f"amthe-token-status-v1\naudit_hash={hsh}\nstatus={status}\nnonce={nonce}\nchecked_at={checked}"
               + ("\nconsume=true" if consume else ""))
        sig = signer.sign(msg.encode()).hex()
        c.sendall((f"#!AMTHE v5.0.0 MODE=A\nMETA [encoder=server]\nINTENT_PAYLOAD [purpose={purpose}, sender=server, "
                   f"receiver=amthe_guard, audit_hash={hsh}, nonce={nonce}, status={status}, checked_at={checked}"
                   f"{', consume=true' if consume else ''}, signature={sig}]\n---END---\n").encode())
    except OSError:
        pass  # le garde a raccroche : attendu pour drip et flood
    finally:
        c.close()


@pytest.fixture
def hostile():
    servers = []

    def start(mode):
        ls = socket.socket()
        ls.bind(("127.0.0.1", 0))
        ls.listen(8)
        servers.append(ls)

        def loop():
            try:
                while True:
                    c, _ = ls.accept()
                    threading.Thread(target=_serve, args=(c, mode), daemon=True).start()
            except OSError:
                pass
        threading.Thread(target=loop, daemon=True).start()
        return ls.getsockname()[1]
    yield start
    for s in servers:
        s.close()


@pytest.mark.parametrize("mode,want", [
    # live_status rend le statut du serveur tel quel ; run() nomme `used` already_used.
    ("honest", "valid"), ("used", "used"), ("bad_signature", "status_unavailable"),
    ("other_nonce", "status_unavailable"), ("other_hash", "status_unavailable"),
    ("other_purpose", "status_unavailable"), ("unknown_status", "status_unavailable"),
    ("strip_consume", "status_unavailable"), ("no_end", "status_unavailable"), ("reflect", "status_unavailable"),
    ("drip", "status_unavailable"), ("flood", "status_unavailable"), ("silent", "status_unavailable"),
])
def test_online_guard_against_a_hostile_server(hostile, mode, want):
    g = AmtheGuard(PUB, online=("127.0.0.1", hostile(mode)), online_timeout=2.0)
    t = AuthorizationToken(agent="bot", action="pay", request_id="r1", issued_at=0, expires_at=0,
                           audit_hash="sha256:" + "ab" * 32, signature="00" * 64)
    start = time.monotonic()
    got = g.live_status(t, consume=True)
    took = time.monotonic() - start
    assert took < 4, f"{mode} : {got} apres {took:.1f} s (delai 2 s)"
    assert got == want


# -- Sous TLS (2026-12-22) ----------------------------------------------------
# Le garde Python parle TLS (AMTHE_TLS_CA_PATH), et garde son delai sous TLS,
# meme quand le faux serveur envoie un enregistrement TLS octet par octet.

def _pki(tmp_path):
    import datetime
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
    now = datetime.datetime.now(datetime.timezone.utc)
    ca_key, key = ec.generate_private_key(ec.SECP256R1()), ec.generate_private_key(ec.SECP256R1())
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "test ca")])
    ca = (x509.CertificateBuilder().subject_name(ca_name).issuer_name(ca_name).public_key(ca_key.public_key())
          .serial_number(1).not_valid_before(now).not_valid_after(now + datetime.timedelta(days=1))
          .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
          .add_extension(x509.KeyUsage(digital_signature=True, key_cert_sign=True, crl_sign=True, content_commitment=False,
                                       key_encipherment=False, data_encipherment=False, key_agreement=False,
                                       encipher_only=False, decipher_only=False), critical=True)
          .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
          .sign(ca_key, hashes.SHA256()))
    cert = (x509.CertificateBuilder().subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")]))
            .issuer_name(ca_name).public_key(key.public_key()).serial_number(2).not_valid_before(now)
            .not_valid_after(now + datetime.timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
            .sign(ca_key, hashes.SHA256()))
    pem = serialization.Encoding.PEM
    (tmp_path / "ca.pem").write_bytes(ca.public_bytes(pem))
    (tmp_path / "cert.pem").write_bytes(cert.public_bytes(pem))
    (tmp_path / "key.pem").write_bytes(key.private_bytes(pem, serialization.PrivateFormat.PKCS8,
                                                         serialization.NoEncryption()))
    return tmp_path


def _tls_serve(c, mode, sctx):
    import ssl
    inc, out = ssl.MemoryBIO(), ssl.MemoryBIO()
    obj = sctx.wrap_bio(inc, out, server_side=True)

    def pump(step):
        while True:
            try:
                return step()
            except ssl.SSLWantReadError:
                if out.pending:
                    c.sendall(out.read())
                d = c.recv(65536)
                if not d:
                    raise OSError("closed")
                inc.write(d)
    try:
        pump(obj.do_handshake)
        if out.pending:
            c.sendall(out.read())
        req = b""
        while b"---END---" not in req:
            req += pump(lambda: obj.read(65536))
        f = {}
        for line in req.decode().splitlines():
            if line.startswith("INTENT_PAYLOAD ["):
                for p in line[16:-1].split(", "):
                    k, _, v = p.partition("=")
                    f[k] = v
        msg = (f"amthe-token-status-v1\naudit_hash={f['audit_hash']}\nstatus=valid\nnonce={f['nonce']}"
               "\nchecked_at=2026-12-22T00:00:00Z\nconsume=true")
        answer = (f"INTENT_PAYLOAD [purpose=token_status, sender=server, audit_hash={f['audit_hash']}, status=valid, "
                  f"nonce={f['nonce']}, checked_at=2026-12-22T00:00:00Z, consume=true, "
                  f"signature={KEY.sign(msg.encode()).hex()}]\n---END---\n").encode()
        if mode == "honest":
            obj.write(answer)
            c.sendall(out.read())
        elif mode == "drip":  # un octet en clair toutes les 100 ms, chacun dans son enregistrement
            for _ in range(600):
                obj.write(b"x")
                c.sendall(out.read())
                time.sleep(0.1)
        else:  # slow_record : la reponse signee, ses octets chiffres un par un
            obj.write(answer)
            for b in out.read():
                c.sendall(bytes([b]))
                time.sleep(0.1)
    except OSError:
        pass
    finally:
        c.close()


@pytest.mark.parametrize("mode,want", [("honest", "valid"), ("drip", "status_unavailable"),
                                       ("slow_record", "status_unavailable")])
def test_online_guard_under_tls(tmp_path, monkeypatch, mode, want):
    import ssl
    d = _pki(tmp_path)
    sctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    sctx.load_cert_chain(d / "cert.pem", d / "key.pem")
    ls = socket.socket()
    ls.bind(("127.0.0.1", 0))
    ls.listen(4)

    def loop():
        try:
            while True:
                c, _ = ls.accept()
                threading.Thread(target=_tls_serve, args=(c, mode, sctx), daemon=True).start()
        except OSError:
            pass
    threading.Thread(target=loop, daemon=True).start()
    try:
        t = AuthorizationToken(agent="bot", action="pay", request_id="r1", issued_at=0, expires_at=0,
                               audit_hash="sha256:" + "ab" * 32, signature="00" * 64)
        port = ls.getsockname()[1]
        plain = AmtheGuard(PUB, online=("127.0.0.1", port), online_timeout=2.0)
        monkeypatch.setenv("AMTHE_TLS_CA_PATH", str(d / "ca.pem"))
        g = AmtheGuard(PUB, online=("127.0.0.1", port), online_timeout=2.0)
        start = time.monotonic()
        got = g.live_status(t, consume=True)
        took = time.monotonic() - start
        assert took < 4, f"{mode} : {got} apres {took:.1f} s (delai 2 s)"
        assert got == want
        if mode == "honest":
            monkeypatch.setenv("AMTHE_TLS_SERVER_NAME", "example.com")  # autre nom que le certificat
            assert g.live_status(t, consume=True) == "status_unavailable"
            monkeypatch.delenv("AMTHE_TLS_CA_PATH")
            assert plain.live_status(t, consume=True) == "status_unavailable"  # en clair face a TLS
    finally:
        ls.close()
