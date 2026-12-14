"""Cle a bouton pour les approbateurs (FIDO2/WebAuthn, 2026-12-14), contre le
vrai serveur, avec un authentificateur LOGICIEL (amthe_device.py).

Avec `AMTHE_APPROVAL_DEVICE=changes`, un nouveau beneficiaire (ou un
changement de compte) n'est approuve que si l'approbateur appuie sur SA cle,
inscrite par deux auteurs. La pression vaut pour cette demande et ces
arguments, sur le site inscrit, une seule fois.
"""

import io
import os
import socket
import subprocess
import sys
import tempfile
import time
import uuid
from contextlib import redirect_stdout
from pathlib import Path

import pytest

SDK = Path(__file__).resolve().parent
REPO = SDK.parent.parent
BINARY = REPO / "target" / "debug" / "amthe_parser"
sys.path.insert(0, str(SDK))
PORT = 6691
RP, ORIGIN = "approve.acme.example", "https://approve.acme.example"


@pytest.fixture(scope="module")
def server():
    if not BINARY.exists():
        pytest.skip("cargo build --bin amthe_parser requis")
    work = Path(tempfile.mkdtemp(prefix="amthe_device_"))
    env = {**os.environ, "AMTHE_PORT": str(PORT), "AMTHE_REST_PORT": "9791", "AMTHE_KB_VERIFY": "off",
           "AMTHE_POLICY_AUTHORS": "owner_*", "AMTHE_APPROVERS": "human_*", "AMTHE_ACTION_DEFAULT": "deny",
           "AMTHE_APPROVAL_NEW_VALUES": "wire_*:to_iban", "AMTHE_APPROVAL_DEVICE": "changes",
           "AMTHE_REST_TOKEN": "d" * 40, "AMTHE_EXECUTORS": "gate_*"}
    for k in ("AMTHE_DEV_MODE", "AMTHE_EMERGENCY_STOP_FILE", "AMTHE_GOVERNED_ACTIONS", "AMTHE_APPROVAL_ACTIONS",
              "AMTHE_ANOMALY_MAX_PER_MIN", "AMTHE_APPROVAL_VALUE_COOLDOWN_SECS", "AMTHE_APPROVAL_NEW_VALUE_APPROVERS",
              "AMTHE_APPROVAL_NEW_VALUE_DELAY_SECS", "AMTHE_APPROVAL_READBACK", "AMTHE_APPROVAL_CHANGE_HOLD_SECS"):
        env.pop(k, None)
    proc = subprocess.Popen([str(BINARY)], cwd=work, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(120):
        try:
            socket.create_connection(("127.0.0.1", PORT), timeout=0.5).close()
            break
        except OSError:
            time.sleep(0.25)
    yield work
    proc.terminate()
    proc.wait(timeout=10)


@pytest.fixture
def mk(server, monkeypatch):
    monkeypatch.setenv("HOME", str(server))
    import amthe_llm_agent as m

    def make(prefix):
        with redirect_stdout(io.StringIO()):
            a = m.AmtheAgent(f"{prefix}_{uuid.uuid4().hex[:6]}", "none", port=PORT)
            assert a.register()
        return a
    return make


def test_a_new_payee_is_approved_only_with_the_approvers_own_key_pressed(server, mk):
    import amthe_llm_agent as m
    from amthe_device import SoftwareAuthenticator
    owner, owner2, bot, human = mk("owner"), mk("owner"), mk("bot"), mk("human")
    key = (server / "amthe_adn.db.server_key.pub").read_text()
    rel = [{"type": "PERFORM", "subject": bot.name, "object": "wire_transfer", "modality": "MAY", "amount_at_most": "500"}]
    owner.publish_policy(rel, key)
    owner2.publish_policy(rel, key)
    usb, thief = SoftwareAuthenticator(RP, ORIGIN), SoftwareAuthenticator(RP, ORIGIN)

    def deny(who, fn):
        with pytest.raises(m.ControlDenied) as e:
            fn()
        return e.value.reason

    # Inscription : deux auteurs differents, la meme cle ; jamais l'approbateur.
    assert deny(human, lambda: human.enroll_device(human.name, usb.credential_id, usb.public_key, RP, ORIGIN)) == "not_authorized"
    first = owner.enroll_device(human.name, usb.credential_id, usb.public_key, RP, ORIGIN)
    assert first["state"] == "pending"
    assert deny(owner, lambda: owner.enroll_device(human.name, usb.credential_id, usb.public_key, RP, ORIGIN)) == "already_proposed_by_you"
    assert deny(owner2, lambda: owner2.enroll_device(human.name, usb.credential_id, thief.public_key, RP, ORIGIN)) == "device_differs"
    assert deny(owner2, lambda: owner2.enroll_device(human.name, usb.credential_id, usb.public_key, RP, "https://evil.example")) == "invalid_origin"
    assert owner2.enroll_device(human.name, usb.credential_id, usb.public_key, RP, ORIGIN)["state"] == "on"

    args = {"to_iban": "FR76 3000 6000 0112", "amount": 120}
    with pytest.raises(m.ApprovalRequired) as e:
        bot.authorize("wire_transfer", amount=120, args=args)
    aid = e.value.approval_id
    row = [r for r in human.pending_approvals() if r["approval_id"] == aid][0]
    h = row["args_sha256"]

    assert deny(human, lambda: human.approve(aid)) == "device_required", "un clic ne suffit plus"
    stolen = {**thief.assertion(aid, h), "credential_id": usb.credential_id}
    assert deny(human, lambda: human.approve(aid, device=stolen)) == "device_bad_signature"
    assert deny(human, lambda: human.approve(aid, device=thief.assertion(aid, h))) == "device_unknown"
    assert deny(human, lambda: human.approve(aid, device=usb.assertion(aid, h, user_present=False))) == "device_user_not_present"
    assert deny(human, lambda: human.approve(aid, device=usb.assertion(aid, h, origin="https://approve-acme.example"))) == "device_wrong_origin"
    assert deny(human, lambda: human.approve(aid, device=usb.assertion("other-id", h))) == "device_wrong_challenge"
    assert deny(human, lambda: human.approve(aid, device=usb.assertion(aid, "0" * 64))) == "device_wrong_challenge"
    pressed = usb.assertion(aid, h)
    assert human.approve(aid, device=pressed)["device"] == usb.credential_id
    assert bot.authorize("wire_transfer", amount=120, args=args, approval_id=aid)

    # Rejouer la meme pression sur une autre demande : refuse.
    other = {"to_iban": "DE89 3704 0044 0532 0130 00", "amount": 50}
    with pytest.raises(m.ApprovalRequired) as e2:
        bot.authorize("wire_transfer", amount=50, args=other)
    aid2 = e2.value.approval_id
    h2 = [r for r in human.pending_approvals() if r["approval_id"] == aid2][0]["args_sha256"]
    assert deny(human, lambda: human.approve(aid2, device=pressed)) == "device_wrong_challenge"
    # Une cle clonee (compteur qui ne monte pas) : refusee.
    assert deny(human, lambda: human.approve(aid2, device=usb.assertion(aid2, h2, counter=1))) == "device_counter_replayed"

    # Une hausse de montant sur un beneficiaire connu n'est pas un changement : pas de cle.
    with pytest.raises(m.ApprovalRequired) as big:
        bot.authorize("wire_transfer", amount=400, args={**args, "amount": 400})
    assert big.value.above_approved == ["to_iban"]
    assert human.approve(big.value.approval_id)

    # Cle perdue : un auteur la retire, plus aucun oui possible avec elle.
    assert owner.enroll_device(human.name, usb.credential_id, usb.public_key, RP, ORIGIN, on=False)["removed"] == "true"
    assert deny(human, lambda: human.approve(aid2, device=usb.assertion(aid2, h2))) == "device_unknown"
    # Un non reste toujours possible, sans cle.
    assert human.reject(aid2, reason="cle perdue")
