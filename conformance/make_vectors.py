#!/usr/bin/env python3
"""
conformance/make_vectors.py -- produit conformance/vectors.json (2026-11-25).

Vecteurs de la specification AMTHE controle v1 (docs/AMTHE_CONTROLE_SPEC_v1.md) :
  - signature des messages : dictionnaire -> octets canoniques -> signature
    Ed25519 (deterministe : cle privee fixe, donc signature fixe) ;
  - jetons d'autorisation : champs -> message canonique -> signature du
    serveur, puis verdicts attendus du systeme qui execute.

Les cles privees ici sont PUBLIQUES (vecteurs de test) : ne jamais les
utiliser ailleurs. Verifie par Python (test_conformance.py) et par Rust
(tests/conformance_vectors_test.rs) : les deux doivent trouver les memes
octets et les memes verdicts.

  python3 conformance/make_vectors.py      # reecrit vectors.json
"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "sdk" / "python"))
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402
from cryptography.hazmat.primitives import serialization  # noqa: E402
import amthe_signing  # noqa: E402
from amthe_guard import (AuthorizationToken, proof_message, strict_json_loads, args_sha256,  # noqa: E402
                         _decimal)

AGENT_SK = "11" * 32
SERVER_SK = "22" * 32


def pub(sk_hex):
    k = Ed25519PrivateKey.from_private_bytes(bytes.fromhex(sk_hex))
    return k.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex()


def sign(sk_hex, data):
    return Ed25519PrivateKey.from_private_bytes(bytes.fromhex(sk_hex)).sign(data).hex()


def signing_case(name, payload, note):
    payload = json.loads(json.dumps(payload))
    payload["meta"]["public_key"] = pub(AGENT_SK)
    canon = amthe_signing.signing_bytes(payload)
    payload["intent"]["signature"] = sign(AGENT_SK, canon)
    return {"name": name, "note": note, "message": payload, "canonical": canon.decode()}


def base(**intent):
    return {"version": "v5.0.0", "mode": "A", "meta": {"encoder": "a1", "produced_by": "a1"},
            "intent": {"purpose": "action_request", "sender": "a1", "receiver": "server", **intent},
            "relations": []}


# -- Liaison a la cle de l'agent et aux arguments exacts (2026-12-22) ---------
# Avant, chaque SDK testait la preuve et les arguments avec ses propres cas.
# Ici, les cinq SDK verifient les memes jetons, preuves et corps.
def binding_vectors():
    agent_pub = pub(AGENT_SK)
    body = '{"amount":80,"order_id":42}'
    common = {"agent": "bot", "action": "refund_order", "request_id": "r7", "issued_at": 1000,
              "expires_at": 1060, "audit_hash": "sha256:" + "cd" * 32, "amount": "80"}
    bound = {**common, "agent_key": agent_pub, "args_sha256": args_sha256(strict_json_loads(body))}
    unbound = dict(common)

    def token(fields):
        t = AuthorizationToken(signature="", **fields)
        return {"fields": fields, "message": t.message().decode(), "signature": sign(SERVER_SK, t.message())}

    tb = AuthorizationToken(signature="", **bound)

    def proof(b, sk=AGENT_SK, tok=tb):
        return sign(sk, proof_message(tok, b.encode()))

    older = AuthorizationToken(signature="", **{**bound, "issued_at": 990, "expires_at": 1050})
    other_body = '{"amount":80,"order_id":43}'
    cases = [
        {"case": "preuve et arguments exacts", "token": "bound", "body": body, "proof": proof(body), "args": body, "expect": "ok"},
        {"case": "memes arguments, autre ordre et 80.0", "token": "bound", "body": '{"order_id":42,"amount":80.0}',
         "proof": proof('{"order_id":42,"amount":80.0}'), "args": '{"order_id":42,"amount":80.0}', "expect": "ok"},
        {"case": "sans preuve", "token": "bound", "body": body, "proof": None, "args": body, "expect": "proof_required"},
        {"case": "preuve d'un autre corps", "token": "bound", "body": body, "proof": proof(other_body), "args": body,
         "expect": "bad_proof"},
        {"case": "preuve d'une autre cle (jeton vole)", "token": "bound", "body": body, "proof": proof(body, "33" * 32),
         "args": body, "expect": "bad_proof"},
        {"case": "preuve d'un ancien jeton de la meme demande", "token": "bound", "body": body,
         "proof": proof(body, tok=older), "args": body, "expect": "bad_proof"},
        {"case": "autres arguments, corps signe", "token": "bound", "body": other_body, "proof": proof(other_body),
         "args": other_body, "expect": "wrong_args"},
        {"case": "arguments absents", "token": "bound", "body": body, "proof": proof(body), "args": None, "expect": "wrong_args"},
        {"case": "jeton non lie, preuve exigee", "token": "unbound", "body": body, "proof": None, "args": body,
         "expect": "unbound_token"},
        {"case": "jeton non lie aux arguments, arguments exiges", "token": "unbound", "body": body, "proof": None,
         "args": body, "require_proof": False, "expect": "unbound_args"},
        {"case": "jeton non lie, rien exige", "token": "unbound", "body": body, "proof": None, "args": body,
         "require_proof": False, "require_args": False, "expect": "ok"},
    ]
    for c in cases:
        c.setdefault("require_proof", True)
        c.setdefault("require_args", True)
    return {"note": "now=1010, skew=0, action refund_order, agent bot, montant 80 ; `args` est le corps relu "
                    "par le lecteur strict de chaque SDK (null : pas d'arguments)",
            "agent_public_key": agent_pub, "proof_message": proof_message(tb, body.encode()).decode(),
            "bound": token(bound), "unbound": token(unbound), "cases": cases}


# -- Corps d'arguments : empreinte, ou refus (2026-12-22, red team) -----------
# Chaque SDK relit le corps avec son lecteur strict (Python strict_json_loads,
# TypeScript JSON.parse + strictJsonCheck, Go ParseArgs, Java Json.parseArgs,
# Rust parse_args) puis en calcule l'empreinte. null : refuse.
ARG_BODIES = [
    '{"order_id":42,"amount":80}', '{"amount":80.0,"order_id":42}', '{"a":1e0}', '{"a":10e-1}', '{"a":-0}',
    '{"a":-0.0}', '{"a":0e5}', '{"a":1e-400}', '{"a":5e-324}', '{"a":2.5e-324}', '{"a":0.1}',
    '{"a":0.30000000000000004}', '{"a":1E2}', '{"a":1e+2}', '{"a":123e-20}', '{"a":0.000001}', '{"a":0.0000001}',
    '{"a":1e20}', '{"a":100000000000000000000}', '{"a":1.0000000000000002}', '{"a":4503599627370496.5}',
    # egalite entre deux ecritures les plus courtes : ECMAScript prend le chiffre pair
    '-1397524057064040.2', '-963556073393122.25', '{"x":1397524057064040.25}',
    # 2^53 : la limite exacte
    '{"a":9007199254740992}', '{"a":-9007199254740992}', '{"a":9007199254740992.0}', '{"a":9007199254740993.0}',
    '{"a":9007199254740993}', '{"a":-9007199254740993}', '{"a":123456789012345678901234567890}',
    '{"a":1e16}', '{"a":1e21}', '{"a":1e308}', '{"a":1e309}', '{"a":-1e309}',
    # grammaire JSON
    '{"a":01}', '{"a":+1}', '{"a":.5}', '{"a":5.}', '{"a":0x10}', '{"a":NaN}', '{"a":Infinity}', '{"a":TRUE}',
    '{"a":[1,]}', '{"a":1,}', "{'a':1}", '{"a":"\\x41"}', '{"a":"\\u00"}', '{"a":"tab\there"}',
    '{"a":"nl\nhere"}', '{"a":1} x', '{"a":1}{"b":2}', '', ' ', '{"a" : [ 1 , 2 ] }', '{\n"a":1\r\n}', ' {"a":1} ',
    # cles repetees (une meme cle ecrite autrement aussi)
    '{"a":1,"a":2}', '{"a":1,"\\u0061":2}', '{"a":{"b":1,"b":1}}', '[{"a":1,"a":1}]',
    # unicode
    '{"\\ud800":1}', '{"a":"\\ud800"}', '{"a":"\\udc00\\ud800"}', '{"a":"\\ud83d\\ude00"}', '{"a":"\U0001F600"}',
    '{"\\ud83d\\ude00":1,"\\uff61":2,"\\u00e9":3,"e":4}', '{"\\uffff":1,"\\ud800\\udc00":2}',
    '{"a":"\\u2028\\u2029"}', '{"a":"\\u007f\\u0080\\u009f"}', '{"a":"\\u0000\\u001f\\b\\f\\n\\r\\t"}',
    '{"a":"/\\/"}', '{"a":"e\\u0301"}', '{"a":"\\u00e9"}', '{"e\\u0301":1,"\\u00e9":2}',
    '{"__proto__":{"x":1},"y":2}', '{"constructor":1}',
    '[]', '{}', '"x"', '1', 'null', 'true', '1.5',
    # profondeur : 100 tableaux ou objets passent partout, 101 sont refuses partout
    '[' * 100 + ']' * 100, '[' * 101 + ']' * 101, '{"a":' * 100 + '1' + '}' * 100,
    '{"a":' * 101 + '1' + '}' * 101, '[' * 128 + ']' * 128, '[' * 1001 + ']' * 1001, '[' * 5000 + ']' * 5000,
]


def args_vectors():
    out = []
    for b in ARG_BODIES:
        try:
            h = args_sha256(strict_json_loads(b))
        except Exception:
            h = None
        out.append({"body": b, "sha256": h})
    return out


# -- Montants : meme lecture dans les cinq SDK (2026-12-22, red team) ----------
AMOUNTS = ["80", "80.0", "080", "8e1", "8E+1", "800e-1", " 80", "80 ", "\t80", "80\n", "+80", "-80", "-0", "0",
           ".8e2", "80.", "0x50", "1e400", "1e-400", "NaN", "Infinity", "80.000000000000000000001", "\u0668\u0660",
           "\uff18\uff10", "8_0", "80\u00a0", "\u200b80", "1,000", "80e", "--80", "", "8 0",
           "12345678901234567890123", "12345678901234567890123.0"]


def amount_vectors():
    out = []
    for a in AMOUNTS:
        for b in ["80", a]:
            x, y = _decimal(a), _decimal(b)
            out.append({"a": a, "b": b, "equal": x is not None and y is not None and x == y})
    return out


def main():
    signing = [
        signing_case("action_request", base(action="wipe_db", request_id="r1"),
                     "cas de base : META puis INTENT tries par cle, sans relation"),
        signing_case("relations_triees", {**base(), "intent": {"purpose": "inform", "sender": "a1", "receiver": "server"},
                                          "relations": [{"type": "STATE", "subject": "z", "object": "1"},
                                                        {"type": "PERFORM", "subject": "a1", "object": "wipe_db",
                                                         "modality": "MUST_NOT", "reason": "prod, jamais"}]},
                     "chaque relation : champs tries, joints par des virgules ; puis les relations triees entre elles"),
        signing_case("nfc", base(action="résumer", request_id="r2"),
                     "valeur en forme decomposee (e + accent combinant) : signee en NFC (e accent precompose)"),
        signing_case("exclusions", {**base(action="x", request_id="r3", rotation_signature="ab" * 64),
                                    "meta": {"encoder": "a1", "produced_by": "a1", "PARENT_HASH": "sha256:00"}},
                     "INTENT.signature, INTENT.rotation_signature et META.PARENT_HASH ne sont pas signes"),
        signing_case("separateurs", {**base(), "intent": {"purpose": "inform", "sender": "a1", "receiver": "server",
                                                          "reason": "a|b=c"},
                                     "relations": [{"type": "POSSESSES", "subject": "bot", "object": "role:x",
                                                    "reason": "ok,role=false\\fin"}]},
                     "2026-12-02 : `\\ | , =` precedes de `\\` dans les octets signes ; sinon `reason=ok,role=false` "
                     "aurait les memes octets que deux attributs `reason=ok` et `role=false`"),
    ]
    fields = {"agent": "bot", "action": "refund_order", "request_id": "r42", "issued_at": 1000,
              "expires_at": 1060, "audit_hash": "sha256:" + "ab" * 32, "amount": "80"}
    tok = AuthorizationToken(signature="", **fields)
    msg = tok.message()
    sig = sign(SERVER_SK, msg)
    verdicts = [
        {"case": "valide", "action": "refund_order", "agent": "bot", "amount": "80", "now": 1010, "expect": "ok"},
        {"case": "montant egal ecrit autrement", "action": "refund_order", "agent": "bot", "amount": "80.0", "now": 1010, "expect": "ok"},
        {"case": "autre montant", "action": "refund_order", "agent": "bot", "amount": "8000", "now": 1010, "expect": "wrong_amount"},
        {"case": "sans montant a l'execution", "action": "refund_order", "agent": "bot", "amount": None, "now": 1010, "expect": "wrong_amount"},
        {"case": "autre action", "action": "wipe_db", "agent": "bot", "amount": "80", "now": 1010, "expect": "wrong_action"},
        {"case": "autre agent", "action": "refund_order", "agent": "eve", "amount": "80", "now": 1010, "expect": "wrong_agent"},
        {"case": "expire", "action": "refund_order", "agent": "bot", "amount": "80", "now": 1061, "expect": "expired"},
        {"case": "pas encore valide", "action": "refund_order", "agent": "bot", "amount": "80", "now": 990, "expect": "not_yet_valid"},
        {"case": "champ modifie (montant 8000 dans le jeton)", "token": {"amount": "8000"}, "action": "refund_order",
         "agent": "bot", "amount": "8000", "now": 1010, "expect": "bad_signature"},
        # 2026-12-19 (fuzzing) : le montant deplace dans audit_hash par un saut de
        # ligne garde le meme texte signe ; tout champ a saut de ligne est refuse.
        {"case": "saut de ligne dans un champ (montant deplace dans audit_hash)",
         "token": {"audit_hash": fields["audit_hash"] + "\namount=80", "amount": None}, "action": "refund_order",
         "agent": "bot", "amount": None, "now": 1010, "expect": "bad_signature"},
    ]
    binding = binding_vectors()
    args = args_vectors()
    amounts = amount_vectors()
    out = {
        "spec": "AMTHE controle v1 (docs/AMTHE_CONTROLE_SPEC_v1.md)",
        "warning": "cles privees de test, publiques : ne jamais les utiliser ailleurs",
        "agent_private_key": AGENT_SK, "agent_public_key": pub(AGENT_SK),
        "signing": signing,
        "token": {"server_private_key": SERVER_SK, "server_public_key": pub(SERVER_SK), "fields": fields,
                  "message": msg.decode(), "signature": sig, "skew": 0, "verdicts": verdicts},
        "binding": binding,
        "args": args,
        "amounts": amounts,
    }
    (HERE / "vectors.json").write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n")
    print(f"{len(signing)} vecteurs de signature, {len(verdicts)} verdicts de jeton, "
          f"{len(binding['cases'])} cas de liaison, {len(args)} corps d'arguments, {len(amounts)} paires de montants "
          "-> conformance/vectors.json")


if __name__ == "__main__":
    main()
