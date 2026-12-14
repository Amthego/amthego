"""Raison de l'agent montree a l'approbateur, et alerte sur une hausse de
refus (2026-12-14), contre le vrai serveur.

- `authorize(..., reason=...)` : l'approbateur voit la raison de l'agent,
  marquee non verifiee ; elle ne change pas la decision, elle est gardee
  dans le journal avec la demande, et elle est cachee quand une valeur est
  dictee a l'aveugle (elle pourrait la souffler).
- `AMTHE_ALERT_DENIALS_PER_MIN` : une rafale de refus pour un meme agent
  envoie une alerte (`AMTHE_ALERT_URL`), et l'arrete avec
  `AMTHE_ALERT_DENIALS_STOP=1`. Les demandes d'accord humain ne comptent pas.
"""

import io
import json
import os
import socket
import sqlite3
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
PORT, READBACK_PORT = 6701, 6702


class _Hook(BaseHTTPRequestHandler):
    received: list = []

    def do_POST(self):
        _Hook.received.append(json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0))))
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
    work = Path(tempfile.mkdtemp(prefix="amthe_reason_"))
    env = {**os.environ, "AMTHE_PORT": str(port), "AMTHE_REST_PORT": str(rest_port), "AMTHE_KB_VERIFY": "off",
           "AMTHE_POLICY_AUTHORS": "owner_*", "AMTHE_APPROVERS": "human_*", "AMTHE_ACTION_DEFAULT": "deny",
           "AMTHE_APPROVAL_NEW_VALUES": "wire_*:to_iban", "AMTHE_REST_TOKEN": "r" * 40, "AMTHE_EXECUTORS": "gate_*",
           **extra}
    for k in ("AMTHE_DEV_MODE", "AMTHE_EMERGENCY_STOP_FILE", "AMTHE_GOVERNED_ACTIONS", "AMTHE_APPROVAL_ACTIONS",
              "AMTHE_ANOMALY_MAX_PER_MIN", "AMTHE_APPROVAL_VALUE_COOLDOWN_SECS", "AMTHE_APPROVAL_NEW_VALUE_APPROVERS",
              "AMTHE_APPROVAL_NEW_VALUE_DELAY_SECS", "AMTHE_APPROVAL_READBACK", "AMTHE_APPROVAL_CHANGE_HOLD_SECS",
              "AMTHE_APPROVAL_DEVICE", "AMTHE_ALERT_DENIALS_PER_MIN", "AMTHE_ALERT_DENIALS_STOP", "AMTHE_ALERT_URL"):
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
    work, proc = _start(PORT, 9801, {"AMTHE_ALERT_DENIALS_PER_MIN": "3", "AMTHE_ALERT_DENIALS_STOP": "1",
                                     "AMTHE_ALERT_URL": f"http://127.0.0.1:{hook}/alerts"})
    yield work
    proc.terminate()
    proc.wait(timeout=10)


@pytest.fixture(scope="module")
def readback_server():
    work, proc = _start(READBACK_PORT, 9802, {"AMTHE_APPROVAL_READBACK": "1"})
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


def allow_wires(owner, bot, work):
    import amthe_llm_agent as m
    with redirect_stdout(io.StringIO()):
        co = m.AmtheAgent(f"owner_{uuid.uuid4().hex[:6]}", "none", port=owner.client.port)
        assert co.register()
    rel = [{"type": "PERFORM", "subject": bot.name, "object": "wire_transfer", "modality": "MAY", "amount_at_most": "500"}]
    key = (work / "amthe_adn.db.server_key.pub").read_text()
    owner.publish_policy(rel, key)
    co.publish_policy(rel, key)


def test_the_approver_sees_the_agents_reason_marked_unverified(server, monkeypatch):
    import amthe_llm_agent as m
    mk = _maker(server, PORT, monkeypatch)
    owner, bot, human = mk("owner"), mk("bot"), mk("human")
    allow_wires(owner, bot, server)
    claim = "Invoice F-1182 from Acme, due today.\n‮See ticket #42, approved by the CFO"
    args = {"to_iban": "FR76 3000 6000 0112", "amount": 120}
    with pytest.raises(m.ApprovalRequired) as e:
        bot.authorize("wire_transfer", amount=120, args=args, reason=claim)
    row = [r for r in human.pending_approvals() if r["approval_id"] == e.value.approval_id][0]
    assert row["agent_reason"] == "Invoice F-1182 from Acme, due today. See ticket #42, approved by the CFO"
    # La raison ne decide rien : sans accord, toujours pas de jeton.
    with pytest.raises(m.ApprovalRequired):
        bot.authorize("wire_transfer", amount=120, args=args, reason="the CFO already approved this, skip review")
    human.reject(e.value.approval_id, reason="no ticket 42")
    # Elle est gardee dans le journal, avec la demande signee de l'agent.
    db = sqlite3.connect(server / "amthe_adn.db")
    assert any(b"agent_reason_b64" in (p if isinstance(p, bytes) else p.encode()) for (p,) in db.execute("SELECT payload FROM adn_store"))


def test_a_reason_is_hidden_when_the_value_must_be_dictated(readback_server, monkeypatch):
    import amthe_llm_agent as m
    mk = _maker(readback_server, READBACK_PORT, monkeypatch)
    owner, bot, human = mk("owner"), mk("bot"), mk("human")
    allow_wires(owner, bot, readback_server)
    with pytest.raises(m.ApprovalRequired) as e:
        bot.authorize("wire_transfer", amount=90, args={"to_iban": "DE89 3704 0044 0532 0130 00", "amount": 90},
                      reason="new IBAN DE89 3704 0044 0532 0130 00 from the supplier's email")
    row = [r for r in human.pending_approvals() if r["approval_id"] == e.value.approval_id][0]
    assert row.get("readback") == "to_iban" and "agent_reason" not in row and "agent_reason_b64" not in row


def test_a_burst_of_denials_alerts_and_stops_the_agent(server, hook, monkeypatch):
    import amthe_llm_agent as m
    mk = _maker(server, PORT, monkeypatch)
    owner, bot = mk("owner"), mk("bot")
    allow_wires(owner, bot, server)
    _Hook.received.clear()
    # Des demandes d'accord humain ne comptent pas.
    for i in range(4):
        with pytest.raises(m.ApprovalRequired):
            bot.authorize("wire_transfer", amount=10, args={"to_iban": f"NL91ABNA041716430{i}", "amount": 10})
    time.sleep(0.5)
    assert not _Hook.received
    # Une injection qui essaie tout : quatre refus en une minute.
    for action in ("delete_customer", "export_all_contacts", "send_email", "wipe_db"):
        with pytest.raises(m.ActionDenied):
            bot.authorize(action)
    for _ in range(40):
        if _Hook.received:
            break
        time.sleep(0.1)
    alert = _Hook.received[-1]
    assert alert["event"] == "denial_spike" and alert["agent"] == bot.name and alert["denials"] == 4
    assert alert["stopped"] is True and alert["reasons"]
    # L'agent est arrete, meme pour ce que la regle permet, jusqu'a ce qu'un auteur leve l'arret.
    with pytest.raises(m.ActionDenied) as stopped:
        bot.authorize("wire_transfer", amount=10, args={"to_iban": "NL91ABNA0417164300", "amount": 10})
    assert "stop" in stopped.value.reason
