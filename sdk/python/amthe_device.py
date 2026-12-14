"""Cle materielle a bouton pour les approbateurs (FIDO2/WebAuthn, 2026-12-14).

Avec `AMTHE_APPROVAL_DEVICE=changes` (ou `all`), le serveur n'accepte un
« oui » que s'il porte une assertion WebAuthn d'une cle inscrite pour cet
approbateur : il faut appuyer sur le bouton de la cle. La pression vaut pour
UNE demande et SES arguments (le defi est lie a `approval_id` et
`args_sha256`), sur le site inscrit seulement (`rp_id`, `origin`) : un site
d'hameconnage n'obtient rien d'utilisable.

- `challenge(approval_id, args_sha256)` : le defi a faire signer.
- `docs/device_approve.html` : page qui fait signer une vraie cle dans le
  navigateur et donne le JSON a passer a `approve(..., device=...)` ou a
  `amthe-approve approve <id> --device-json <fichier>`.
- `SoftwareAuthenticator` : cle LOGICIELLE pour les tests. Elle ne prouve
  rien (n'importe quel programme l'utilise sans bouton) : ne l'inscrivez
  jamais en production.

Limite : une cle a bouton prouve qu'un humain etait la et a appuye, pas ce
qu'il a lu. L'ecran qui montre la demande est celui de l'ordinateur. Une cle
a ecran (qui affiche elle-meme le montant et l'IBAN) est plus forte.
"""

import base64
import hashlib
import json
import struct
from typing import Optional


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def challenge(approval_id: str, args_sha256: Optional[str] = None) -> str:
    """Defi (base64url) que la cle signe pour cette demande."""
    msg = f"amthe-device-v1\n{approval_id}\n{args_sha256 or ''}".encode()
    return _b64(hashlib.sha256(msg).digest())


class SoftwareAuthenticator:
    """Authentificateur WebAuthn en logiciel (ES256), pour les TESTS.

    `assertion(...)` rend le dict a passer a `approve(..., device=...)`.
    `user_present=False` simule une signature sans pression du bouton."""

    def __init__(self, rp_id: str, origin: str, credential_id: Optional[str] = None):
        from cryptography.hazmat.primitives.asymmetric import ec
        import secrets
        self.rp_id, self.origin = rp_id, origin
        self.credential_id = credential_id or _b64(secrets.token_bytes(16))
        self._key = ec.generate_private_key(ec.SECP256R1())
        self.counter = 0

    @property
    def public_key(self) -> str:
        """Cle publique brute (SEC1 non compressee, 65 octets) en hex."""
        from cryptography.hazmat.primitives import serialization
        return self._key.public_key().public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint).hex()

    def assertion(self, approval_id: str, args_sha256: Optional[str] = None, *, user_present: bool = True,
                  user_verified: bool = False, origin: Optional[str] = None, rp_id: Optional[str] = None,
                  counter: Optional[int] = None) -> dict:
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec
        if counter is None:
            self.counter += 1
            counter = self.counter
        flags = (0x01 if user_present else 0) | (0x04 if user_verified else 0)
        auth = hashlib.sha256((rp_id or self.rp_id).encode()).digest() + bytes([flags]) + struct.pack(">I", counter)
        client = json.dumps({"type": "webauthn.get", "challenge": challenge(approval_id, args_sha256),
                             "origin": origin or self.origin, "crossOrigin": False}, separators=(",", ":")).encode()
        sig = self._key.sign(auth + hashlib.sha256(client).digest(), ec.ECDSA(hashes.SHA256()))
        return {"credential_id": self.credential_id, "authenticator_data": _b64(auth),
                "client_data": _b64(client), "signature": _b64(sig)}
