#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""
amthe_guard.py -- cote SYSTEME VISE : refuser toute action sans autorisation
signee par le serveur AMTHE (couche 9 obligatoire, 2026-11-20).

Avant : la couche 9 repondait allowed/denied, mais c'etait l'agent qui
choisissait de demander. Un agent qui agissait sans demander n'etait pas
bloque. Ici, c'est le systeme qui execute l'action (base de donnees, API,
outil) qui exige la preuve :

    guard = AmtheGuard(open("amthe_adn.db.server_key.pub").read())  # cle epinglee
    guard.run(token, "wipe_db", wipe_db, proof=proof, proof_body=body,
              call_args=args)   # leve Unauthorized sinon

et l'agent obtient le jeton par
`AmtheAgent.authorize("wipe_db", args=args, bind_key=True)`, puis la preuve
par `agent.prove(token, body)`.

Le jeton est verifie contre la cle PUBLIQUE du serveur, distribuee hors bande
(fichier `<base>.server_key.pub`) : la cle `server_key` recopiee dans la
reponse du serveur n'est JAMAIS utilisee pour verifier (un faux serveur
pourrait y mettre la sienne). Message canonique identique a
`src/server/server_key.rs::Authorization::message`.

Verifie : signature, action, agent (optionnel), validite dans le temps, et
usage unique (un request_id deja execute est refuse). Le registre d'usage
est en memoire, ou dans un fichier SQLite (`replay_db=`) pour survivre a un
redemarrage du systeme vise.

Revue d'attaque du 2026-12-02 :
- usage unique par (agent, request_id), et plus par request_id seul, que
  l'agent choisit : un agent ne peut plus "griller" la demande d'un autre ;
- le registre oublie les jetons expires (memoire et SQLite bornees) ;
- montants compares en decimal exact (Decimal), plus en virgule flottante ;
- jeton LIE a la cle de l'agent (`agent_key`, demande avec
  `authorize(..., bind_key=True)`) : il ne vaut qu'avec une preuve signee par
  cette cle sur le corps de la requete (`proof_message`). Un jeton intercepte
  ne sert plus a rien.

Ferme par defaut depuis le 2026-12-08 (0.2.0), comme le garde Rust : un jeton
non lie a la cle de l'agent, ou qui ne fixe pas les arguments exacts, est
refuse (`unbound_token`, `unbound_args`). L'agent demande donc
`authorize(action, args=..., bind_key=True)` et le systeme vise passe
`proof=agent.prove(token, body), proof_body=body, call_args=...`.
`require_proof=False` / `require_args=False` les desactivent explicitement.

Le plus simple (2026-12-09), un appel de chaque cote :

    call = agent.prepare_call("refund_order", {"order_id": 42, "amount": 80},
                              amount_arg="amount")      # ActionDenied si refuse
    # ... envoyer call.body avec call.headers (ou agent.send_call(url, ...))
    guard = AmtheGuard.load("amthe_adn.db.server_key.pub")
    guard.execute(headers, body, "refund_order", refund_order, amount_arg="amount")
"""
import base64
import hashlib
import json
import os
import re
import sqlite3
import threading
import time
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Callable, Mapping, Optional

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

AUTHZ_VERSION = "amthe-authz-v1"
PROOF_VERSION = "amthe-proof-v2"


class Unauthorized(Exception):
    """Action refusee par le systeme vise : jeton absent, invalide ou deja utilise."""

    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(f"action refusee : {reason}")


@dataclass(frozen=True)
class AuthorizationToken:
    agent: str
    action: str
    request_id: str
    issued_at: int
    expires_at: int
    audit_hash: str
    signature: str
    # Montant autorise (2026-11-21), tel qu'ecrit par le serveur, ou None.
    amount: Optional[str] = None
    # Cle publique de l'agent (2026-12-02), si le jeton est lie a sa cle.
    agent_key: Optional[str] = None
    # Empreinte des arguments exacts (2026-12-05) : `args_sha256(args)`.
    args_sha256: Optional[str] = None
    # Version de la politique, mandat et son auteur racine (2026-12-05).
    policy_hash: Optional[str] = None
    mandate: Optional[str] = None
    on_behalf_of: Optional[str] = None

    def message(self) -> bytes:
        text = (f"{AUTHZ_VERSION}\nagent={self.agent}\naction={self.action}\nrequest_id={self.request_id}\n"
                f"issued_at={self.issued_at}\nexpires_at={self.expires_at}\naudit_hash={self.audit_hash}")
        if self.amount is not None:
            text += f"\namount={self.amount}"
        if self.agent_key is not None:
            text += f"\nagent_key={self.agent_key}"
        if self.args_sha256 is not None:
            text += f"\nargs_sha256={self.args_sha256}"
        for k in ("policy_hash", "mandate", "on_behalf_of"):
            if getattr(self, k) is not None:
                text += f"\n{k}={getattr(self, k)}"
        return text.encode()

    def is_single_line(self) -> bool:
        """Each field on one line. A value holding a line break could take the
        place of the next field in the signed text and keep the signature
        valid (found by fuzzing, 2026-12-19): refused as `bad_signature`."""
        return not any(isinstance(v, str) and ("\n" in v or "\r" in v)
                       for v in (self.agent, self.action, self.request_id, self.audit_hash, self.amount,
                                 self.agent_key, self.args_sha256, self.policy_hash, self.mandate, self.on_behalf_of))

    @classmethod
    def from_response(cls, resp) -> Optional["AuthorizationToken"]:
        """Jeton d'une reponse `action_authorization` (AmtheResponse), ou None
        si la decision n'est pas `allowed` ou si un champ manque."""
        f = resp.fields
        if f.get("decision") != "allowed":
            return None
        try:
            return cls(agent=f["receiver"], action=f["action"], request_id=f["request_id"],
                       issued_at=int(f["issued_at"]), expires_at=int(f["expires_at"]),
                       audit_hash=f["audit_hash"], signature=f["authorization"], amount=f.get("amount"),
                       agent_key=f.get("agent_key"), args_sha256=f.get("args_sha256"),
                       policy_hash=f.get("policy_hash"), mandate=f.get("mandate"), on_behalf_of=f.get("on_behalf_of"))
        except (KeyError, ValueError):
            return None


def _es_number(x) -> str:
    """Un nombre JSON ecrit comme ECMAScript (Number.prototype.toString,
    RFC 8785) : `80.0` -> `80`, `1e-7` -> `1e-7` ; au-dela de 2^53 : refuse. Ainsi
    Python et TypeScript (JSON.stringify) donnent les memes octets."""
    if isinstance(x, bool):
        raise ArgsError("booleen inattendu")
    if isinstance(x, int):
        if abs(x) > 2 ** 53:
            raise ArgsError(f"entier hors de la plage exacte de JSON : {x}")
        return str(x)
    if x != x or x in (float("inf"), float("-inf")):
        raise ArgsError("nombre non fini")
    # Au-dela de 2^53 tout double est entier : meme refus que l'entier ecrit
    # en chiffres, dans tous les SDK (fuzz canonical_args, 2026-12-19).
    if abs(x) > 2 ** 53:
        raise ArgsError("number beyond 2^53")
    if x == 0:
        return "0"
    sign = "-" if x < 0 else ""
    r = repr(abs(x))                       # chiffres les plus courts qui relisent x
    mant, _, exp = r.partition("e")
    ip, _, fp = mant.partition(".")
    digits = (ip + fp).lstrip("0")
    point = len(ip) + (int(exp) if exp else 0)   # position de la virgule
    point -= len(ip + fp) - len((ip + fp).lstrip("0"))
    digits = digits.rstrip("0") or "0"
    k, n = len(digits), point
    if k <= n <= 21:
        out = digits + "0" * (n - k)
    elif 0 < n <= 21:
        out = digits[:n] + "." + digits[n:]
    elif -6 < n <= 0:
        out = "0." + "0" * (-n) + digits
    else:
        e = n - 1
        out = digits[0] + ("." + digits[1:] if k > 1 else "") + "e" + ("+" if e >= 0 else "-") + str(abs(e))
    return sign + out


class ArgsError(ValueError):
    """Arguments impossibles a ecrire en JSON canonique."""


def _canon(v) -> str:
    import json
    if v is None or isinstance(v, bool):
        return json.dumps(v)
    if isinstance(v, (int, float)):
        return _es_number(v)
    if isinstance(v, str):
        try:
            v.encode("utf-8")
        except UnicodeEncodeError:
            raise ArgsError("texte avec un demi-caractere UTF-16 isole")
        return json.dumps(v, ensure_ascii=False)
    if isinstance(v, (list, tuple)):
        return "[" + ",".join(_canon(x) for x in v) + "]"
    if isinstance(v, dict):
        if not all(isinstance(k, str) for k in v):
            raise ArgsError("cle d'objet qui n'est pas un texte")
        keys = sorted(v, key=lambda k: k.encode("utf-16-be"))
        return "{" + ",".join(_canon(k) + ":" + _canon(v[k]) for k in keys) + "}"
    raise ArgsError(f"type non JSON : {type(v).__name__}")


def _no_duplicate_keys(pairs):
    out = {}
    for k, v in pairs:
        if k in out:
            raise ValueError(f"cle repetee : {k}")
        out[k] = v
    return out


def _bad_constant(name):
    raise ValueError(f"nombre non fini : {name}")


def strict_json_loads(body):
    """Corps JSON sans ambiguite (2026-12-10) : une cle repetee dans un meme
    objet (json.loads garde la derniere, d'autres analyseurs la premiere),
    NaN et Infinity sont refuses (ValueError). Un entier au-dela de 2^53 est
    refuse ensuite par canonical_args."""
    import json
    try:
        v = json.loads(body, object_pairs_hook=_no_duplicate_keys, parse_constant=_bad_constant)
    except RecursionError:
        # 2026-12-22 (red team) : un corps trop imbrique levait RecursionError,
        # qu'execute() ne traduisait pas en refus (bad_body).
        raise ValueError("JSON trop imbrique") from None
    _check_args_depth(v)
    return v


# Imbrication d'un corps d'arguments (2026-12-22, red team) : 100 tableaux ou
# objets au plus, la meme limite dans les cinq SDK. Avant, Rust refusait des
# 128 niveaux, Python vers 500 et Go acceptait 1001 : un meme corps etait
# execute par l'un et refuse par l'autre.
MAX_ARGS_DEPTH = 100


def _check_args_depth(v) -> None:
    todo = [(v, 1)]
    while todo:
        x, d = todo.pop()
        if isinstance(x, (dict, list)):
            if d > MAX_ARGS_DEPTH:
                raise ValueError("arguments imbriques sur plus de 100 niveaux")
            todo.extend((y, d + 1) for y in (x.values() if isinstance(x, dict) else x))


def canonical_args(args) -> bytes:
    """JSON canonique des arguments d'une action (2026-12-05, spec 7.8) :
    cles triees (unites UTF-16), aucun espace, nombres ECMAScript, UTF-8.
    Identique a `canonicalArgs` en TypeScript (RFC 8785)."""
    try:
        return _canon(args).encode("utf-8")
    except RecursionError:
        raise ArgsError("arguments trop imbriques") from None


def args_sha256(args) -> str:
    """Empreinte des arguments exacts, a demander dans le jeton
    (`authorize(..., args=...)`) et a verifier avant d'executer."""
    return hashlib.sha256(canonical_args(args)).hexdigest()


# -- Objet reference fige (2026-12-13) -----------------------------------------
# Un argument est souvent une REFERENCE : un numero de facture, un chemin, un
# alias de destinataire. Le jeton lie la reference, pas ce qu'elle designe :
# si la facture change entre l'autorisation et l'execution, le jeton vaut
# encore et le systeme paie une autre facture que celle qui a ete autorisee.
#
# Ici, celui qui prepare l'appel resout la reference et ajoute l'empreinte de
# l'objet resolu dans les arguments, sous la cle `$resolved` :
#     {"invoice_id": "F-12", "$resolved": {"invoice_id": "<sha256>"}}
# Le jeton lie donc aussi cette empreinte. Le systeme vise resout de nouveau
# juste avant d'executer, avec SES resolveurs, et refuse si l'objet a change
# (`snapshot_changed:<arg>`), si l'empreinte manque (`snapshot_missing:<arg>`)
# ou si la resolution echoue (`snapshot_unavailable:<arg>`). Ferme par defaut.
SNAPSHOT_KEY = "$resolved"
SNAPSHOT_VERSION = "amthe-snapshot-v1"


def snapshot_sha256(value) -> str:
    """Empreinte d'un objet resolu : des octets tels quels, un texte en UTF-8,
    tout le reste en JSON canonique (comme les arguments). Le type fait partie
    de l'empreinte : b"80" et "80" et 80 different."""
    if isinstance(value, (bytes, bytearray, memoryview)):
        kind, data = "bytes", bytes(value)
    elif isinstance(value, str):
        kind, data = "text", value.encode("utf-8")
    else:
        kind, data = "json", canonical_args(value)
    return hashlib.sha256(f"{SNAPSHOT_VERSION}\n{kind}\n".encode() + data).hexdigest()


def _resolve_one(args: dict, name: str, resolver: Callable) -> str:
    if name not in args:
        raise Unauthorized(f"snapshot_arg_missing:{name}")
    try:
        return snapshot_sha256(resolver(args[name]))
    except Exception:  # noqa: BLE001 -- ferme par defaut : rien a comparer
        raise Unauthorized(f"snapshot_unavailable:{name}") from None


def with_snapshots(args: dict, resolvers: Mapping[str, Callable]) -> dict:
    """Copie de `args` avec l'empreinte de chaque objet reference
    (`resolvers` : nom d'argument -> fonction qui rend l'objet designe).
    A passer a `authorize(..., args=...)` ou `prepare_call(..., resolvers=...)`.
    Leve Unauthorized si un argument manque ou ne se resout pas."""
    if not isinstance(args, dict):
        raise TypeError("les arguments sont un objet JSON (dict)")
    if SNAPSHOT_KEY in args:
        raise ValueError(f"{SNAPSHOT_KEY} est reserve aux empreintes")
    if not resolvers:
        raise ValueError("aucun resolveur")
    out = dict(args)
    out[SNAPSHOT_KEY] = {name: _resolve_one(args, name, r) for name, r in resolvers.items()}
    return out


def verify_snapshots(args: dict, resolvers: Mapping[str, Callable]) -> dict:
    """Cote systeme vise : resout de nouveau chaque reference et compare a
    l'empreinte liee au jeton. Rend les arguments SANS `$resolved` (ceux que
    la fonction recoit). Leve Unauthorized sinon. Une empreinte que le
    systeme ne sait pas verifier est refusee (`snapshot_unexpected`), pour
    qu'aucune ne passe pour verifiee sans l'etre."""
    if not resolvers:
        raise ValueError("aucun resolveur")
    snaps = args.get(SNAPSHOT_KEY)
    if snaps is None:
        raise Unauthorized(f"snapshot_missing:{next(iter(resolvers))}")
    if not isinstance(snaps, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in snaps.items()):
        raise Unauthorized("snapshot_malformed")
    for name in snaps:
        if name not in resolvers:
            raise Unauthorized(f"snapshot_unexpected:{name}")
    for name, resolver in resolvers.items():
        if name not in snaps:
            raise Unauthorized(f"snapshot_missing:{name}")
        if _resolve_one(args, name, resolver) != snaps[name]:
            raise Unauthorized(f"snapshot_changed:{name}")
    return {k: v for k, v in args.items() if k != SNAPSHOT_KEY}


def proof_message(token: AuthorizationToken, body: bytes) -> bytes:
    """Ce que l'agent signe pour presenter un jeton lie (identique a
    src/server/server_key.rs::proof_message).

    Version 2 (2026-12-05) : la preuve couvre aussi `issued_at` et
    `expires_at`, donc CE jeton-la. En version 1, un jeton redelivre pour la
    meme demande etait valide avec l'ancienne preuve capturee."""
    return (f"{PROOF_VERSION}\nagent={token.agent}\nrequest_id={token.request_id}\n"
            f"audit_hash={token.audit_hash}\nissued_at={token.issued_at}\nexpires_at={token.expires_at}\n"
            f"body_sha256={hashlib.sha256(body).hexdigest()}").encode()


def make_proof(priv_bytes: bytes, token: AuthorizationToken, body: bytes) -> str:
    """Preuve de possession (hex) signee par la cle privee de l'agent."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    return Ed25519PrivateKey.from_private_bytes(priv_bytes).sign(proof_message(token, body)).hex()


def env_flag(name: str, default: bool) -> bool:
    """Interrupteur d'environnement : 1/true/yes/on ou 0/false/no/off, sinon `default`."""
    v = os.environ.get(name, "").strip().lower()
    if v in ("1", "true", "yes", "on"):
        return True
    if v in ("0", "false", "no", "off"):
        return False
    return default


# Same grammar in the five SDKs (2026-12-22, red team): ASCII digits only,
# ASCII spaces trimmed, exponent within 400. Decimal() alone also read
# "٨٠", "８０" and "8_0" as 80, which no other SDK did.
_AMOUNT_RE = re.compile(r"[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE]([+-]?[0-9]+))?")


def _decimal(v) -> Optional[Decimal]:
    s = str(v).strip(" \t\n\r")
    m = _AMOUNT_RE.fullmatch(s)
    if m is None or (m.group(1) is not None and abs(int(m.group(1))) > 400):
        return None
    try:
        d = Decimal(s)
    except (InvalidOperation, ValueError):
        return None
    return d if d.is_finite() else None


# -- Transport d'un appel signe (2026-12-09) -----------------------------------
# Un appel signe voyage en HTTP (ou tout transport a en-tetes) : le corps est
# le JSON des arguments, le jeton et la preuve vont dans deux en-tetes. Cote
# agent : `AmtheAgent.prepare_call` / `send_call` ; cote systeme vise :
# `AmtheGuard.execute`. Memes en-tetes que amthe-gate et le proxy A2A.
TOKEN_HEADER = "X-AMTHE-Authorization"
PROOF_HEADER = "X-AMTHE-Proof"


def encode_token(token: "AuthorizationToken") -> str:
    """Jeton -> texte pour un en-tete (JSON en base64url, sans `=`)."""
    d = {k: getattr(token, k) for k in ("agent", "action", "request_id", "issued_at", "expires_at",
                                         "audit_hash", "signature", "amount")}
    # Tous les champs optionnels signes : sans eux, la signature ne se
    # verifie plus de l'autre cote (`bad_signature`).
    for k in ("agent_key", "args_sha256", "policy_hash", "mandate", "on_behalf_of"):
        if getattr(token, k, None) is not None:
            d[k] = getattr(token, k)
    return base64.urlsafe_b64encode(json.dumps(d, separators=(",", ":")).encode()).decode().rstrip("=")


def decode_token(text: str) -> "AuthorizationToken":
    """Texte d'un en-tete -> jeton. ValueError si illisible."""
    try:
        d = json.loads(base64.urlsafe_b64decode(text + "=" * (-len(text) % 4)))
        opt = {k: None if d.get(k) is None else str(d[k])
               for k in ("amount", "agent_key", "args_sha256", "policy_hash", "mandate", "on_behalf_of")}
        return AuthorizationToken(agent=str(d["agent"]), action=str(d["action"]), request_id=str(d["request_id"]),
                                  issued_at=int(d["issued_at"]), expires_at=int(d["expires_at"]),
                                  audit_hash=str(d["audit_hash"]), signature=str(d["signature"]), **opt)
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        raise ValueError(f"jeton illisible : {e}") from None


def call_body(args) -> bytes:
    """Corps d'un appel signe : le JSON des arguments (un objet)."""
    if not isinstance(args, dict):
        raise TypeError("les arguments d'un appel signe sont un objet JSON (dict)")
    return json.dumps(args, separators=(",", ":"), ensure_ascii=False).encode()


@dataclass(frozen=True)
class SignedCall:
    """Un appel pret a envoyer : `body` en corps, `headers` en en-tetes."""
    action: str
    args: dict
    body: bytes
    headers: dict
    token: "AuthorizationToken"


def _header(headers, name: str) -> Optional[str]:
    if headers is None:
        return None
    get = getattr(headers, "get", None)
    if get is not None:
        v = get(name)
        if v is not None:
            return v
    low = name.lower()
    for k, v in (headers.items() if hasattr(headers, "items") else headers):
        if str(k).lower() == low:
            return v
    return None


def consume_proof(signature_hex: str) -> str:
    """Preuve qu'un garde detient le jeton (2026-12-18, audit 2) : sha256 hex de
    sa signature hex. Envoyee avec `consume=true` ; le serveur la compare a
    celle qu'il a gardee en delivrant le jeton."""
    return hashlib.sha256(str(signature_hex or "").strip().lower().encode()).hexdigest()


def _shutdown(sock) -> None:
    """Coupe une connexion en cours (echeance du garde en ligne)."""
    if sock is None:
        return
    import socket
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass


def _read_answer(sock, deadline: float) -> Optional[bytes]:
    """La reponse jusqu'a `---END---`, avant l'echeance (`time.monotonic()`),
    64 Kio au plus ; None sinon."""
    buf = bytearray()
    while True:
        left = deadline - time.monotonic()
        if left <= 0:
            return None
        sock.settimeout(left)
        chunk = sock.recv(65536)
        if not chunk:
            break
        start = max(0, len(buf) - 8)
        buf += chunk
        if buf.find(b"---END---", start) >= 0:
            break
        if len(buf) > 64 * 1024:
            return None
    return bytes(buf)


class AmtheGuard:
    def __init__(self, server_public_key_hex: str, *, skew: int = 5,
                 replay_db: Optional[str] = None, clock: Callable[[], float] = time.time,
                 online: Optional[tuple] = None, online_timeout: float = 5.0,
                 require_proof: Optional[bool] = None, require_args: Optional[bool] = None,
                 step_memory: Optional[int] = None, max_age: Optional[int] = None):
        """`step_memory` (2026-12-15) : combien de secondes le garde se souvient
        d'une etape (agent, request_id) executee, au-dela de l'expiration de son
        jeton. 86400 par defaut (AMTHE_STEP_MEMORY_SECS). Sans cela, une reponse
        perdue puis un nouvel essai apres l'expiration recevait un second jeton
        pour la meme etape, que le garde acceptait : l'action avait lieu deux
        fois. Pour reessayer expres une etape qui a echoue : `forget()`, ou un
        autre request_id.

        `online=(hote, port)` (2026-11-25) : avant d'executer, demander au
        serveur AMTHE si le jeton vaut ENCORE (purpose=token_status). Refus si
        la cle de l'agent a ete revoquee (`revoked`), si un arret d'urgence le
        couvre (`stopped`), si le serveur ne le connait pas (`unknown`) ou s'il
        ne repond pas (`status_unavailable`, ferme par defaut). La reponse est
        verifiee sous la cle du serveur, avec un nonce neuf."""
        # Plusieurs cles (2026-12-22) : separees par des virgules ou des espaces,
        # pour une rotation de la cle du serveur ou plusieurs serveurs. Une
        # signature est valide sous l'une d'elles.
        parts = [p for p in re.split(r"[\s,]+", server_public_key_hex.strip()) if p]
        if not parts:
            raise ValueError("cle publique du serveur invalide : vide")
        try:
            self._keys = [Ed25519PublicKey.from_public_bytes(bytes.fromhex(p)) for p in parts]
        except ValueError as e:
            raise ValueError(f"cle publique du serveur invalide : {e}") from e
        self.skew, self.clock = skew, clock
        if step_memory is None:
            step_memory = int(os.environ.get("AMTHE_STEP_MEMORY_SECS", "86400"))
        if step_memory < 0:
            raise ValueError("step_memory : un nombre de secondes >= 0")
        self.step_memory = step_memory
        # `max_age` (2026-12-19): refuse (`expired`) a token issued more than
        # this many seconds ago, whatever its expiry. It shortens the window in
        # which an offline guard still accepts a token after a revocation or a
        # stop. None or 0: no limit. AMTHE_TOKEN_MAX_AGE_SECS sets it.
        if max_age is None:
            raw = os.environ.get("AMTHE_TOKEN_MAX_AGE_SECS", "").strip()
            try:
                max_age = int(raw) if raw else 0
            except ValueError:
                raise ValueError("AMTHE_TOKEN_MAX_AGE_SECS : un nombre de secondes >= 0") from None
        if max_age < 0:
            raise ValueError("max_age : un nombre de secondes >= 0")
        self.max_age = max_age or None
        if online is None and os.environ.get("AMTHE_GUARD_ONLINE"):
            # Pour les proxys MCP/A2A et amthe-gate, sans changer leur code.
            host, _, port = os.environ["AMTHE_GUARD_ONLINE"].rpartition(":")
            online = (host or "127.0.0.1", int(port))
        self.online, self.online_timeout = online, online_timeout
        # Ferme par defaut (2026-12-08), comme le garde Rust : un jeton non lie
        # a la cle de l'agent (`unbound_token`) ou qui ne fixe pas les
        # arguments exacts (`unbound_args`) est refuse. Avant, ces deux
        # controles etaient desactives sauf configuration. Pour les desactiver
        # explicitement : require_proof=False / require_args=False, ou
        # AMTHE_REQUIRE_PROOF=0 / AMTHE_REQUIRE_ARGS=0.
        if require_proof is None:
            require_proof = env_flag("AMTHE_REQUIRE_PROOF", True)
        self.require_proof = require_proof
        if require_args is None:
            require_args = env_flag("AMTHE_REQUIRE_ARGS", True)
        self.require_args = require_args
        self._lock = threading.Lock()
        # (agent, request_id) -> expires_at ; les jetons expires sont oublies.
        self._used: dict[str, int] = {}
        # Heure la plus recente a laquelle un jeton a ete accepte (2026-12-22).
        # Une horloge revenue plus loin en arriere que `skew` est refusee
        # (`clock_went_back`) : sinon, apres un saut en avant, le menage de la
        # memoire oubliait des jetons qui redevenaient valides au retour.
        self._latest = 0
        self._db = None
        if replay_db is None:
            # 2026-12-03 : AMTHE_REPLAY_DB rend le registre durable sans toucher au code.
            replay_db = os.environ.get("AMTHE_REPLAY_DB") or None
        if replay_db in ("none", ":memory:"):
            replay_db = None
        if replay_db:
            self._db = sqlite3.connect(replay_db, check_same_thread=False)
            self._db.execute("CREATE TABLE IF NOT EXISTS used_authorizations (request_id TEXT PRIMARY KEY, action TEXT, used_at INTEGER)")
            self._db.execute("CREATE TABLE IF NOT EXISTS used_tokens_v2 (key TEXT PRIMARY KEY, expires_at INTEGER)")
            self._db.execute("CREATE TABLE IF NOT EXISTS guard_clock (id INTEGER PRIMARY KEY CHECK (id = 1), latest INTEGER NOT NULL)")
            self._db.commit()

    def close(self) -> None:
        """Ferme la base anti-rejeu (`replay_db`), s'il y en a une. Le garde
        refuse ensuite tout jeton (`replay_store_unavailable`). Aussi : `with
        AmtheGuard(...) as guard:`."""
        with self._lock:
            if self._db is not None:
                self._db.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def check(self, token: Optional[AuthorizationToken], action: str, agent: Optional[str] = None,
              amount=None, proof: Optional[str] = None, body: bytes = b"", *, call_args=None,
              _consume: bool = False) -> None:
        """Leve Unauthorized si le jeton ne permet pas `action` maintenant (et
        pour `amount`, si le systeme vise execute un montant). Ne consomme PAS
        le jeton (voir `run`)."""
        if token is None:
            raise Unauthorized("no_token")
        if not token.is_single_line():
            raise Unauthorized("bad_signature")
        try:
            self._verify(bytes.fromhex(token.signature), token.message())
        except (InvalidSignature, ValueError):
            raise Unauthorized("bad_signature")
        if token.action != action:
            raise Unauthorized("wrong_action")
        if agent is not None and token.agent != agent:
            raise Unauthorized("wrong_agent")
        # Montant (2026-11-21) : le jeton autorise UN montant precis. Executer
        # un autre montant, ou un montant avec un jeton qui n'en porte pas
        # (obtenu sans le declarer), est refuse.
        if amount is not None or token.amount is not None:
            a = None if amount is None else _decimal(amount)
            b = None if token.amount is None else _decimal(token.amount)
            if a is None or b is None or a != b:
                raise Unauthorized("wrong_amount")
        # Preuve de possession (2026-12-02).
        if token.agent_key is not None:
            if not proof:
                raise Unauthorized("proof_required")
            try:
                Ed25519PublicKey.from_public_bytes(bytes.fromhex(token.agent_key)).verify(
                    bytes.fromhex(proof), proof_message(token, body))
            except (InvalidSignature, ValueError):
                raise Unauthorized("bad_proof")
        elif self.require_proof:
            raise Unauthorized("unbound_token")
        # Arguments exacts (2026-12-05) : `call_args` = ce que le systeme va
        # REELLEMENT executer. Un jeton lie aux arguments ne vaut que pour eux.
        if token.args_sha256 is not None:
            try:
                ok = call_args is not None and args_sha256(call_args) == token.args_sha256
            except ArgsError:
                ok = False
            if not ok:
                raise Unauthorized("wrong_args")
        elif self.require_args:
            raise Unauthorized("unbound_args")
        now = self.clock()
        if token.issued_at > now + self.skew:
            raise Unauthorized("not_yet_valid")
        if now > token.expires_at + self.skew or (self.max_age and now > token.issued_at + self.max_age + self.skew):
            raise Unauthorized("expired")
        if self.online is not None:
            status = self.live_status(token, consume=_consume)
            if status != "valid":
                raise Unauthorized("already_used" if status == "used" else status)

    def live_status(self, token: AuthorizationToken, consume: bool = False) -> str:
        """Etat du jeton selon le serveur, en direct : valid, used, expired,
        revoked, stopped, unknown, ou status_unavailable (pas de reponse
        signee).

        consume=True (2026-12-05) : le serveur MARQUE le jeton utilise, de
        facon atomique ; `valid` veut alors dire « valide, et c'est vous qui
        l'utilisez ». L'usage unique est ainsi partage par tous les gardes
        qui interrogent le meme serveur (plusieurs copies d'une gate...).
        La reponse doit porter `consume=true` sous la signature du serveur :
        un intermediaire qui retirerait la demande est detecte."""
        import secrets
        import socket
        nonce = secrets.token_hex(16)
        text = ("#!AMTHE v5.0.0 MODE=A\nMETA [encoder=amthe_guard, produced_by=amthe_guard]\n"
                f"INTENT_PAYLOAD [purpose=token_status, sender=amthe_guard, receiver=server, "
                f"audit_hash={token.audit_hash}, nonce={nonce}{', consume=true' if consume else ''}"
                # Audit 2 (2026-12-18) : consommer demande l'empreinte de la signature
                # du jeton ; l'audit_hash seul (dans le journal) ne suffit plus.
                f"{', token_proof=' + consume_proof(token.signature) if consume else ''}]\n---END---\n")
        # Red team 2026-12-22 : `online_timeout` borne l'echange ENTIER (avant,
        # chaque lecture : un serveur hostile qui envoie un octet a la fois
        # bloquait le garde sans fin), et la reponse fait au plus 64 Kio.
        import time as _time
        deadline = _time.monotonic() + self.online_timeout
        # TLS (2026-12-22), comme les gardes TypeScript, Go et Java :
        # AMTHE_TLS_CA_PATH, AMTHE_TLS_SERVER_NAME (localhost) et, en TLS mutuel,
        # AMTHE_TLS_CLIENT_CERT_PATH / AMTHE_TLS_CLIENT_KEY_PATH. Avant, le garde
        # Python ne parlait que TCP en clair. A l'echeance, la connexion est
        # coupee quoi qu'il arrive : une lecture TLS peut attendre plusieurs fois
        # le socket pour un seul enregistrement, qu'un faux serveur enverrait
        # octet par octet.
        conn = [None]
        cut = threading.Timer(self.online_timeout, lambda: _shutdown(conn[0]))
        cut.daemon = True
        try:
            conn[0] = socket.create_connection(self.online, timeout=self.online_timeout)
            cut.start()
            ctx = self._tls_context()
            if ctx is not None:
                conn[0] = ctx.wrap_socket(conn[0], server_hostname=os.environ.get("AMTHE_TLS_SERVER_NAME") or "localhost")
            conn[0].sendall(text.encode())
            buf = _read_answer(conn[0], deadline)
        except (OSError, ValueError):
            buf = None
        finally:
            cut.cancel()
            if conn[0] is not None:
                conn[0].close()
        if buf is None:
            return "status_unavailable"
        fields = {}
        for line in buf.decode(errors="replace").splitlines():
            if line.startswith("INTENT_PAYLOAD ["):
                for part in line[len("INTENT_PAYLOAD ["):].rstrip("]").split(", "):
                    k, _, v = part.partition("=")
                    fields[k.strip()] = v.strip()
        status = fields.get("status", "")
        msg = (f"amthe-token-status-v1\naudit_hash={token.audit_hash}\nstatus={status}\n"
               f"nonce={nonce}\nchecked_at={fields.get('checked_at', '')}" + ("\nconsume=true" if consume else ""))
        try:
            if fields.get("purpose") != "token_status" or fields.get("nonce") != nonce \
                    or fields.get("audit_hash") != token.audit_hash \
                    or (consume and fields.get("consume") != "true"):
                return "status_unavailable"
            self._verify(bytes.fromhex(fields.get("signature", "")), msg.encode())
        except (InvalidSignature, ValueError):
            return "status_unavailable"
        return status if status in ("valid", "used", "expired", "revoked", "stopped", "unknown", "policy_changed") else "status_unavailable"

    def _verify(self, signature, message):
        """Leve InvalidSignature si aucune cle du serveur ne valide `signature`."""
        for k in self._keys:
            try:
                k.verify(signature, message)
                return
            except InvalidSignature:
                pass
        raise InvalidSignature()

    def _tls_context(self):
        """Contexte TLS d'apres l'environnement, ou None (TCP en clair)."""
        ca = os.environ.get("AMTHE_TLS_CA_PATH")
        if not ca:
            return None
        import ssl
        ctx = ssl.create_default_context(cafile=ca)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        cert = os.environ.get("AMTHE_TLS_CLIENT_CERT_PATH")
        if cert:
            ctx.load_cert_chain(cert, os.environ.get("AMTHE_TLS_CLIENT_KEY_PATH") or None)
        return ctx

    def _consume(self, token: AuthorizationToken) -> None:
        key = f"{token.agent}\n{token.request_id}"
        with self._lock:
            now = int(self.clock())
            if len(self._used) > 10000:
                # Un jeton expire est refuse par `check` : inutile de s'en souvenir.
                self._used = {k: e for k, e in self._used.items() if e + self.skew >= now}
            if key in self._used:
                raise Unauthorized("already_used")
            if now < self._latest - self.skew:
                raise Unauthorized("clock_went_back")
            # Souvenir de l'etape : au moins jusqu'a l'expiration du jeton, et
            # `step_memory` secondes apres l'usage (2026-12-15).
            keep_until = max(int(token.expires_at), now + self.step_memory)
            if self._db is not None:
                try:
                    # Lire l'heure la plus recente, menage et inscription : une
                    # seule transaction, pour tous les processus du fichier.
                    self._db.execute("BEGIN IMMEDIATE")
                    row = self._db.execute("SELECT latest FROM guard_clock WHERE id = 1").fetchone()
                    if row is not None and now < int(row[0]) - self.skew:
                        self._db.rollback()
                        raise Unauthorized("clock_went_back")
                    self._db.execute("INSERT INTO guard_clock VALUES (1, ?) ON CONFLICT(id) DO UPDATE "
                                     "SET latest = MAX(latest, excluded.latest)", (now,))
                    self._db.execute("DELETE FROM used_tokens_v2 WHERE expires_at < ?", (now - self.skew,))
                    self._db.execute("INSERT INTO used_tokens_v2 VALUES (?, ?)", (key, keep_until))
                    self._db.commit()
                except sqlite3.IntegrityError:
                    # 2026-12-22 : sans rollback, la transaction ouverte par le
                    # DELETE gardait le verrou d'ecriture ; un seul rejeu refuse
                    # bloquait 5 s puis faisait planter (database is locked)
                    # tous les autres gardes du meme fichier.
                    self._db.rollback()
                    raise Unauthorized("already_used") from None
                except sqlite3.Error:
                    self._db.rollback()
                    raise Unauthorized("replay_store_unavailable") from None
            self._used[key] = keep_until
            self._latest = max(self._latest, now)

    def forget(self, agent: str, request_id: str) -> None:
        """Oublie une etape executee (2026-12-15) : un nouveau jeton pour ce
        request_id sera accepte. A n'utiliser que si l'on SAIT que l'action
        n'a pas eu lieu."""
        key = f"{agent}\n{request_id}"
        with self._lock:
            self._used.pop(key, None)
            if self._db is not None:
                self._db.execute("DELETE FROM used_tokens_v2 WHERE key = ?", (key,))
                self._db.commit()

    def run(self, token: Optional[AuthorizationToken], action: str, func: Callable, *args,
            agent: Optional[str] = None, amount=None, proof: Optional[str] = None, proof_body: bytes = b"",
            call_args=None, resolvers: Optional[Mapping[str, Callable]] = None, **kwargs):
        """Execute `func` SEULEMENT avec un jeton valide, jamais utilise, pour
        `action` (et pour `amount` : le montant que `func` va reellement
        executer). Le jeton est consomme AVANT l'execution : une action qui
        echoue en cours de route demande un nouveau jeton. Avec `online`, il
        est aussi consomme aupres du serveur (usage unique partage).

        `resolvers` (2026-12-13) : nom d'argument -> fonction qui rend l'objet
        designe. Apres la consommation du jeton, juste avant `func`, chaque
        reference est resolue de nouveau et comparee a l'empreinte liee au
        jeton (`$resolved` dans `call_args`). Un objet qui a change brule le
        jeton : il faut une nouvelle autorisation, sur le nouvel objet."""
        if resolvers and call_args is None:
            raise ValueError("resolvers demande call_args")
        self.check(token, action, agent, amount, proof, proof_body, call_args=call_args, _consume=True)
        self._consume(token)
        if resolvers:
            verify_snapshots(call_args, resolvers)
        elif isinstance(call_args, dict) and SNAPSHOT_KEY in call_args:
            # Une empreinte que personne ne verifie donnerait une fausse assurance.
            raise Unauthorized("snapshot_not_checked")
        return func(*args, **kwargs)

    @classmethod
    def load(cls, key: str, **kw) -> "AmtheGuard":
        """`AmtheGuard.load("amthe_adn.db.server_key.pub")` : la cle publique du
        serveur, depuis un fichier ou en hexadecimal."""
        if os.path.isfile(key):
            with open(key) as f:
                key = f.read()
        return cls(key.strip(), **kw)

    def execute(self, headers: Mapping, body: bytes, action: str, func: Callable, *,
                amount_arg: Optional[str] = None, agent: Optional[str] = None,
                resolvers: Optional[Mapping[str, Callable]] = None):
        """Le systeme vise, en un appel (2026-12-09) : lit le jeton et la preuve
        dans les en-tetes (`X-AMTHE-Authorization`, `X-AMTHE-Proof`), les
        arguments dans le corps JSON, verifie TOUT (signature, action, agent,
        montant `args[amount_arg]`, arguments exacts, preuve de la cle de
        l'agent, temps, usage unique), puis appelle `func(**args)`. Leve
        Unauthorized sinon ; rien n'est execute.

            result = guard.execute(request.headers, request.get_data(),
                                   "refund_order", refund_order, amount_arg="amount")

        `resolvers` (2026-12-13) : voir `run`. `func` recoit les arguments
        sans `$resolved`.

            guard.execute(headers, body, "pay_invoice", pay_invoice,
                          resolvers={"invoice_id": load_invoice})
        """
        raw = _header(headers, TOKEN_HEADER)
        if not raw:
            raise Unauthorized("no_token")
        try:
            token = decode_token(raw.strip())
        except ValueError:
            raise Unauthorized("bad_token")
        if isinstance(body, str):
            body = body.encode()
        try:
            args = strict_json_loads(body or b"{}")
        except ValueError:
            raise Unauthorized("bad_body")
        if not isinstance(args, dict):
            raise Unauthorized("bad_body")
        amount = None
        if amount_arg is not None:
            if amount_arg not in args:
                raise Unauthorized("missing_amount")
            amount = args[amount_arg]
        # Les arguments passent par une fermeture : un argument nomme `amount`
        # ou `agent` ne doit pas se confondre avec ceux de `run`.
        plain = {k: v for k, v in args.items() if k != SNAPSHOT_KEY}
        return self.run(token, action, lambda: func(**plain), agent=agent, amount=amount,
                        proof=_header(headers, PROOF_HEADER), proof_body=body, call_args=args,
                        resolvers=resolvers)


def strict_json(text):
    """Le message JSON-RPC, ou ValueError. Refuse les cles en double et
    NaN/Infinity : le serveur MCP pourrait les lire autrement que le proxy
    (premiere cle au lieu de la derniere) et executer un appel que le proxy
    n'a pas vu (audit 3, 2026-12-18)."""
    def pairs(items):
        d = {}
        for k, v in items:
            if k in d:
                raise ValueError(f"cle en double : {k}")
            d[k] = v
        return d

    def bad_constant(c):
        raise ValueError(f"constante JSON invalide : {c}")

    def finite(s):
        x = float(s)
        if x in (float("inf"), float("-inf")):
            raise ValueError(f"nombre hors limites : {s}")
        return x
    return json.loads(text, object_pairs_hook=pairs, parse_constant=bad_constant, parse_float=finite)
