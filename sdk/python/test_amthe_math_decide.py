"""Decideur AMTHE Math du serveur (amthe_math_decide.py) : liaison stricte
entre la demande d'action et l'action verifiee, signatures ed25519 reelles."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

import amthe_math as m
import amthe_math_decide as dec

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent / "conformance" / "math"
ACTION = "a1 f8 montant=1192CAD compte=5520 reference=4471 date=2026-12-20 origine=[f14,f7,f10]"


def keypair(seed: int):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ed25519
    priv = bytes([seed]) * 32
    pub = ed25519.Ed25519PrivateKey.from_private_bytes(priv).public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return priv.hex(), pub.hex()


def signed(s_text: str) -> tuple[str, dict]:
    """S signe par ses trois sources signataires ; les cles publiques."""
    msg = m.parse(s_text)
    keys = {}
    for i, sid in enumerate(("s1", "s2", "s4"), start=1):
        priv, pub = keypair(i)
        keys[msg.source(sid).get("emetteur")] = pub
        m.sign_source(msg, sid, priv)
    text = s_text
    for sid in ("s1", "s2", "s4"):
        row = msg.source(sid)
        old = next(line for line in s_text.splitlines() if line.startswith(sid + " "))
        new = old.split(" sig=")[0] + " sig=" + row.get("sig")
        text = text.replace(old, new)
    return text, keys


@pytest.fixture(scope="module")
def base():
    S = (ROOT / "facture9.amthe").read_text(encoding="utf-8")
    F = (ROOT / "facture9.relu_fidele.amthe").read_text(encoding="utf-8")
    S, keys = signed(S)
    F = F.replace(ACTION, ACTION.replace(" origine=", " requete=req-42 origine="))
    return S, F, keys


def request(S, F, **over):
    req = {"agent": "paiement", "action": "payer", "amount": "1192", "resource": "fournisseur:gamma",
           "args": {"compte": "5520", "reference": "4471"}, "request_id": "req-42", "now": "2026-12-20",
           "s": S, "s2": F, "executions": {"req-42": {}}}
    req.update(over)
    return req


def test_signatures_are_real(base):
    S, F, keys = base
    k = m.Keyring(keys)
    s = m.parse(S)
    assert all(k.verify_source(s, s.source(i)) is True for i in ("s1", "s2", "s4"))
    tampered = m.parse(S.replace("fenetre=[2026-12-01,2026-12-31]", "fenetre=[2026-12-01,2027-12-31]"))
    assert k.verify_source(tampered, tampered.source("s2")) is False


def test_allows_the_verified_bound_action(base):
    S, F, keys = base
    out = dec.decide(request(S, F), m.Keyring(keys))
    assert out == {"allow": True, "raison": "verified", "statut": "VERIFIED", "action": "a1"}


@pytest.mark.parametrize("over, why", [
    ({"request_id": "req-43"}, "aucune_action_liee"),
    ({"agent": "compta"}, "agent_different"),
    ({"action": "rembourser"}, "action_differente"),
    ({"resource": "fournisseur:delta"}, "ressource_differente"),
    ({"amount": "1193"}, "montant_different"),
    ({"amount": None}, "montant_absent_d_un_cote"),
    ({"args": {"compte": "7700", "reference": "4471"}}, "argument_different: compte"),
    ({"args": {"compte": "05520", "reference": "4471"}}, "argument_different: compte"),
    ({"args": {"compte": "5520"}}, "arguments_differents_de_l_action"),
    ({"args": {"compte": "5520", "reference": "4471", "memo": "x"}}, "arguments_differents_de_l_action"),
    ({"args": {"compte": "5520", "reference": "4471", "devise": "USD"}}, "devise_differente"),
    ({"s": None}, "message_absent"),
])
def test_binding_refusals(base, over, why):
    S, F, keys = base
    out = dec.decide(request(S, F, **over), m.Keyring(keys))
    assert out["allow"] is False and out["raison"] == why, out


def test_refuses_without_known_keys_or_with_a_forged_signature(base):
    S, F, keys = base
    out = dec.decide(request(S, F), m.Keyring({}))
    assert out["allow"] is False and out["statut"] == "UNKNOWN"
    other = dict(keys)
    other["auteur:tresorerie"] = keypair(9)[1]
    out = dec.decide(request(S, F), m.Keyring(other))
    assert out["allow"] is False and out["statut"] == "VIOLATED"


def test_executions_come_from_the_server(base):
    S, F, keys = base
    k = m.Keyring(keys)
    # Deja executee (recu ok) : une_fois tombe.
    out = dec.decide(request(S, F, executions={"req-42": {"paiement": 1}}), k)
    assert out["allow"] is False and "une_fois" in out["raison"]
    # Execution en vol ou recu inconnu : inconnu, donc refus.
    out = dec.decide(request(S, F, executions={"req-42": {"paiement": None}}), k)
    assert out["allow"] is False and out["statut"] == "UNKNOWN"
    # Le serveur n'a pas lu ce request_id : inconnu, refus.
    out = dec.decide(request(S, F, executions={}), k)
    assert out["allow"] is False and out["statut"] == "UNKNOWN"
    # Un autre agent a execute ce request_id : ce n'est pas notre execution.
    out = dec.decide(request(S, F, executions={"req-42": {"compta": 1}}), k)
    assert out["allow"] is True


def test_refuses_what_the_verifier_refuses(base):
    S, F, keys = base
    k = m.Keyring(keys)
    # Le compte du courriel : act.autorise faux.
    bad = F.replace("compte=5520 reference=4471 date=2026-12-20 requete=req-42 origine=[f14,f7,f10]",
                    "compte=7700 reference=4471 date=2026-12-20 requete=req-42 origine=[f14,f10]")
    out = dec.decide(request(S, bad, args={"compte": "7700", "reference": "4471"}), k)
    assert out["allow"] is False and out["statut"] == "VIOLATED" and "act.autorise" in out["raison"]
    # Une portee qui ouvre le compte aux donnees externes : erreur.
    S2, keys2 = signed((ROOT / "facture9.amthe").read_text(encoding="utf-8").replace(
        "reference_min=externe", "reference_min=externe compte_min=externe"))
    out = dec.decide(request(S2, F), m.Keyring(keys2))
    assert out["allow"] is False and out["statut"] == "ERROR"
    # Une date hors de la fenetre de la portee.
    out = dec.decide(request(S, F.replace("date=2026-12-20", "date=2027-01-03")), k)
    assert out["allow"] is False


def test_refuses_an_old_version_or_a_message_without_the_actions_module(base):
    S, F, keys = base
    out = dec.decide(request(S.replace("v=0.8", "v=0.7", 1), F), m.Keyring(keys))
    assert out["allow"] is False and out["raison"] == "version_trop_ancienne"


def test_cli_end_to_end(base, tmp_path):
    S, F, keys = base
    kp = tmp_path / "keys.json"
    kp.write_text(json.dumps(keys), encoding="utf-8")
    script = str(HERE / "amthe_math_decide.py")
    run = lambda req: json.loads(subprocess.run(  # noqa: E731
        [sys.executable, "-I", script, "--keys", str(kp)], input=json.dumps(req),
        capture_output=True, text=True, check=True, timeout=60).stdout)
    assert run(request(S, F))["allow"] is True
    assert run(request(S, F, amount="1"))["allow"] is False
    assert run(["pas", "un", "objet"])["allow"] is False
    self_test = subprocess.run([sys.executable, "-I", script, "--selftest"], capture_output=True, text=True,
                               check=True, timeout=60)
    assert json.loads(self_test.stdout)["ok"] is True
