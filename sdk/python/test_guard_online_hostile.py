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
    ("drip", "status_unavailable"), ("flood", "status_unavailable"),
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
