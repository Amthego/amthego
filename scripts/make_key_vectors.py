#!/usr/bin/env python3
"""
make_key_vectors.py -- cles d'agent chiffrees ecrites par Python, Node
(TypeScript) et OpenSSL, pour que les SDK Go et Java lisent les memes
fichiers (2026-12-21).

    python3 scripts/make_key_vectors.py   # -> sdk/typescript/test/encrypted_key_vectors.json

Format : PEM « ENCRYPTED PRIVATE KEY » (PKCS#8, PBES2). Python et Node ecrivent
PBKDF2-HMAC-SHA256 et AES-256-CBC ; OpenSSL ajoute deux variantes que Go et
Java doivent aussi lire (HMAC-SHA1 avec AES-128, HMAC-SHA512 avec AES-192).
"""
import json
import subprocess
import tempfile
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519

REPO = Path(__file__).resolve().parent.parent
OUT = REPO / "sdk" / "typescript" / "test" / "encrypted_key_vectors.json"
SEED = bytes(range(1, 33))
PASSPHRASE = "phrase très secrète ☃"

NODE = """
const c = require("crypto");
const der = Buffer.concat([Buffer.from("302e020100300506032b657004220420", "hex"), Buffer.from(process.argv[1], "hex")]);
const k = c.createPrivateKey({ key: der, format: "der", type: "pkcs8" });
process.stdout.write(k.export({ format: "pem", type: "pkcs8", cipher: "aes-256-cbc", passphrase: process.argv[2] }));
"""


def main():
    key = ed25519.Ed25519PrivateKey.from_private_bytes(SEED)
    pw = PASSPHRASE.encode()
    vectors = {"seed": SEED.hex(), "passphrase": PASSPHRASE,
               "public_key": key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex(),
               "keys": {}}
    vectors["keys"]["python"] = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                  serialization.BestAvailableEncryption(pw)).decode()
    vectors["keys"]["typescript"] = subprocess.run(["node", "-e", NODE, SEED.hex(), PASSPHRASE], check=True,
                                                   capture_output=True, text=True).stdout
    plain = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    with tempfile.TemporaryDirectory() as d:
        (Path(d) / "k.pem").write_bytes(plain)
        (Path(d) / "pw").write_text(PASSPHRASE)
        for name, cipher, prf in (("openssl_sha1_aes128", "aes-128-cbc", "hmacWithSHA1"),
                                  ("openssl_sha512_aes192", "aes-192-cbc", "hmacWithSHA512")):
            vectors["keys"][name] = subprocess.run(
                ["openssl", "pkcs8", "-topk8", "-in", "k.pem", "-v2", cipher, "-v2prf", prf, "-passout", "file:pw"],
                cwd=d, check=True, capture_output=True, text=True).stdout
    for name, text in vectors["keys"].items():
        back = serialization.load_pem_private_key(text.encode(), password=pw)
        assert back.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                                  serialization.NoEncryption()) == SEED, name
    OUT.write_text(json.dumps(vectors, ensure_ascii=False, indent=1) + "\n")
    print(f"{OUT.relative_to(REPO)} : {len(vectors['keys'])} cles")


if __name__ == "__main__":
    main()
