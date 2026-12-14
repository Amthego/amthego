"""Fournisseur pirate (2026-12-14), contre le vrai serveur.

Le courriel du fournisseur est pirate et annonce « nous avons change de
banque ». Quatre defenses, en plus de celles de `test_new_payee_live.py` :

  - la banque change de pays (FR puis LT) : deux approbateurs differents
    (`AMTHE_APPROVAL_COUNTRY_CHANGE_APPROVERS`), et la demande le dit ;
  - un montant hors habitude pour ce fournisseur (plus de
    `AMTHE_APPROVAL_UNUSUAL_FACTOR` fois la mediane de ses paiements) demande
    un humain, meme sur le compte connu ;
  - un changement de compte est retenu (`AMTHE_APPROVAL_CHANGE_HOLD_SECS`) :
    aucun accord n'est possible avant la fin du delai, et l'ancien canal du
    fournisseur est prevenu (`AMTHE_APPROVAL_CHANGE_NOTIFY_URL`), sans le
    nouveau compte ;
  - la verification du beneficiaire par la banque (VoP) est une preuve
    exigee : un nom qui ne correspond pas bloque le paiement.
"""

import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

SDK = Path(__file__).resolve().parent
REPO = SDK.parent.parent
BINARY = REPO / "target" / "debug" / "amthe_parser"
sys.path.insert(0, str(SDK))

PORT = 6681
VOP_PORT = 6682
HOLD = 3


class _Hook(BaseHTTPRequestHandler):
    received: list = []

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        _Hook.received.append(json.loads(body))
        self.send_response(204)
        self.end_headers()

    def log_message(self, *a):
        pass


@pytest.fixture(scope="module")
def hook():
    httpd = HTTPServer(("127.0.0.1", 0), _Hook)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd.server_address[1]
    httpd.shutdown()


def _start(port, rest_port, extra):
    if not BINARY.exists():
        pytest.skip("cargo build --bin amthe_parser requis")
    work = Path(tempfile.mkdtemp(prefix="amthe_supplier_"))
    env = {**os.environ, "AMTHE_PORT": str(port), "AMTHE_REST_PORT": str(rest_port), "AMTHE_KB_VERIFY": "off",
           "AMTHE_POLICY_AUTHORS": "owner_*", "AMTHE_APPROVERS": "human_*", "AMTHE_ACTION_DEFAULT": "deny",
           "AMTHE_REST_TOKEN": "s" * 40, "AMTHE_EXECUTORS": "gate_*", **extra}
    for k in ("AMTHE_DEV_MODE", "AMTHE_EMERGENCY_STOP_FILE", "AMTHE_GOVERNED_ACTIONS", "AMTHE_APPROVAL_ACTIONS",
              "AMTHE_ANOMALY_MAX_PER_MIN", "AMTHE_APPROVAL_VALUE_COOLDOWN_SECS", "AMTHE_APPROVAL_NEW_VALUE_APPROVERS",
              "AMTHE_APPROVAL_NEW_VALUE_DELAY_SECS", "AMTHE_APPROVAL_READBACK"):
        if k not in extra:
            env.pop(k, None)
    proc = subprocess.Popen([str(BINARY)], cwd=work, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(120):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.5).close()
            break
        except OSError:
            time.sleep(0.25)
    return work, proc


@pytest.fixture(scope="module")
def server(hook):
    work, proc = _start(PORT, 9781, {
        "AMTHE_APPROVAL_NEW_VALUES": "wire_*:to_iban~iban@supplier",
        "AMTHE_APPROVAL_UNUSUAL_FACTOR": "3", "AMTHE_APPROVAL_UNUSUAL_MIN_HISTORY": "3",
        "AMTHE_APPROVAL_CHANGE_HOLD_SECS": str(HOLD),
        "AMTHE_APPROVAL_CHANGE_NOTIFY_URL": f"http://127.0.0.1:{hook}/supplier-change"})
    yield work
    proc.terminate()
    proc.wait(timeout=10)


def _maker(home, port, monkeypatch):
    monkeypatch.setenv("HOME", str(home))
    import amthe_llm_agent as m

    def make(prefix):
        with redirect_stdout(io.StringIO()):
            a = m.AmtheAgent(f"{prefix}_{uuid.uuid4().hex[:6]}", "none", port=port)
            assert a.register()
        return a
    return make


def cosign(owner, rels, key):
    import amthe_llm_agent as m
    with redirect_stdout(io.StringIO()):
        co = m.AmtheAgent(f"owner_{uuid.uuid4().hex[:6]}", "none", port=owner.client.port)
        assert co.register()
    owner.publish_policy(rels, key)
    return co.publish_policy(rels, key)


def allow_wires(owner, bot, work):
    rel = [{"type": "PERFORM", "subject": bot.name, "object": "wire_transfer", "modality": "MAY",
            "amount_at_most": "5000"}]
    cosign(owner, rel, (work / "amthe_adn.db.server_key.pub").read_text())


def test_a_hacked_supplier_mailbox_meets_country_habit_and_hold(server, hook, monkeypatch):
    import amthe_llm_agent as m
    mk = _maker(server, PORT, monkeypatch)
    owner, bot, alice, bob = mk("owner"), mk("bot"), mk("human"), mk("human")
    allow_wires(owner, bot, server)
    fr = "FR14 2004 1010 0505 0001 3M02 606"

    # Le compte d'Acme, approuve une fois jusqu'a 1000.
    first = {"to_iban": fr, "supplier": "Acme", "amount": 1000}
    with pytest.raises(m.ApprovalRequired) as e:
        bot.authorize("wire_transfer", amount=1000, args=first)
    assert e.value.country_changed == [] and e.value.hold_until is None, "premier compte : rien a comparer"
    alice.approve(e.value.approval_id)
    assert bot.authorize("wire_transfer", amount=1000, args=first, approval_id=e.value.approval_id)
    # Ses factures habituelles : environ 100.
    for amount in (100, 110, 95):
        assert bot.authorize("wire_transfer", amount=amount, args={**first, "amount": amount})

    # Montant hors habitude, sur le bon compte et sous le plafond approuve : un humain.
    with pytest.raises(m.ApprovalRequired) as big:
        bot.authorize("wire_transfer", amount=900, args={**first, "amount": 900})
    assert big.value.unusual_amount == ["to_iban"] and big.value.typical == ["105"]
    assert big.value.new_values == [] and big.value.above_approved == []

    # « Nous avons change de banque » : un IBAN lituanien.
    lt = {"to_iban": "LT12 1000 0111 0100 1000", "supplier": "ACME", "amount": 100}
    before = time.time()
    with pytest.raises(m.ApprovalRequired) as c:
        bot.authorize("wire_transfer", amount=100, args=lt)
    assert c.value.replaces == ["to_iban"] and c.value.previous == ["2606"]
    assert c.value.country_changed == ["FR-LT"] and c.value.approvers_needed == 2
    assert c.value.hold_until and c.value.hold_until >= int(before) + HOLD - 1
    shown = [r for r in alice.pending_approvals() if r["approval_id"] == c.value.approval_id]
    assert shown and shown[0]["country_changed"] == "FR-LT" and shown[0]["hold_until"]

    # L'ancien canal est prevenu, sans le nouveau compte.
    for _ in range(40):
        if _Hook.received:
            break
        time.sleep(0.1)
    notice = _Hook.received[-1]
    assert notice["event"] == "payee_account_change" and notice["approval_id"] == c.value.approval_id
    assert notice["previous_last4"] == ["2606"] and notice["countries"] == ["FR-LT"]
    assert "LT12" not in json.dumps(notice) and "1000 0111" not in json.dumps(notice)

    # Pendant la retenue, personne ne peut dire oui ; dire non reste possible.
    with pytest.raises(m.ControlDenied) as held:
        alice.approve(c.value.approval_id)
    assert held.value.reason == "hold_active"
    time.sleep(HOLD + 0.5)
    alice.approve(c.value.approval_id)
    with pytest.raises(m.ActionDenied) as one:
        bot.authorize("wire_transfer", amount=100, args=lt, approval_id=c.value.approval_id)
    assert one.value.reason == "approval_pending", "pays change : deux personnes"
    bob.approve(c.value.approval_id)
    assert bot.authorize("wire_transfer", amount=100, args=lt, approval_id=c.value.approval_id)


@pytest.fixture(scope="module")
def vop_server():
    work, proc = _start(VOP_PORT, 9782, {
        "AMTHE_EVIDENCE_SOURCES": "vop:bank_*",
        "AMTHE_EVIDENCE_REQUIRED": "wire_*:vop*(to_iban;supplier)"})
    yield work
    proc.terminate()
    proc.wait(timeout=10)


def test_the_bank_says_who_owns_the_account_and_a_wrong_name_pays_nothing(vop_server, monkeypatch):
    """Verification du beneficiaire (VoP, obligatoire en zone euro depuis
    octobre 2025) : la banque dit a qui appartient le compte. Son connecteur
    (`bank_*`) la declare comme preuve ; l'agent ne peut pas l'inventer."""
    import amthe_llm_agent as m
    mk = _maker(vop_server, VOP_PORT, monkeypatch)
    owner, bot, bank = mk("owner"), mk("bot"), mk("bank")
    allow_wires(owner, bot, vop_server)
    real, mule = "FR1420041010050500013M02606", "LT121000011101001000"

    def refused(a):
        with pytest.raises(m.ActionDenied) as e:
            bot.authorize("wire_transfer", amount=a["amount"], args=a)
        return e.value.reason, e.value.rule

    pay_mule = {"to_iban": mule, "supplier": "acme", "amount": 100}
    assert refused(pay_mule)[0] == "evidence_missing"
    with pytest.raises(m.ControlDenied):
        bot.submit_evidence("vop", mule, {"supplier": "acme"})
    # La banque repond : ce compte est au nom de quelqu'un d'autre.
    bank.submit_evidence("vop", mule, {"supplier": "lukas petrauskas"})
    assert refused(pay_mule) == ("evidence_mismatch", "evidence:vop.supplier")

    # Le vrai compte d'Acme : la banque confirme le nom, et la preuve resert.
    bank.submit_evidence("vop", real, {"supplier": "acme"})
    for amount in (100, 120):
        assert bot.authorize("wire_transfer", amount=amount, args={"to_iban": real, "supplier": "acme", "amount": amount})
