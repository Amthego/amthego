#!/usr/bin/env python3
"""
test_decision_replay_live.py -- rejeu des decisions contre le VRAI serveur
(2026-12-21).

Une decision ancienne (maillon `seq` de l'audit) est decidee de nouveau avec la
politique d'alors et celle d'aujourd'hui. Le verdict separe :
  - agent_misbehaved : une regle explicite refusait, alors et aujourd'hui ;
  - policy_changed : la politique d'aujourd'hui decide autrement ;
  - ambiguous : aucune regle n'a tranche (defaut), ou des regles contraires ;
  - consistent : permise par une regle explicite, alors et aujourd'hui ;
  - outside_policy : une autre couche a decide (ici l'arret d'urgence).
Saute si target/debug/amthe_parser n'est pas compile.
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
BINARY = SDK.parent.parent / "target" / "debug" / "amthe_parser"
sys.path.insert(0, str(SDK))


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def start(work, **extra):
    port, rest = free_port(), free_port()
    env = {k: v for k, v in os.environ.items() if not k.startswith("AMTHE_")}
    env.update({"AMTHE_PORT": str(port), "AMTHE_REST_PORT": str(rest), "AMTHE_KB_VERIFY": "off",
                "AMTHE_POLICY_AUTHORS": "owner_*", "AMTHE_ACTION_DEFAULT": "deny"})
    env.update(extra)
    proc = subprocess.Popen([str(BINARY)], cwd=work, env=env, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    for _ in range(240):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.5).close()
            break
        except OSError:
            time.sleep(0.25)
    else:
        proc.terminate()
        pytest.fail("serveur injoignable")
    return proc, port


def stop(proc):
    proc.terminate()
    proc.wait(timeout=15)


@pytest.fixture(scope="module")
def server():
    if not BINARY.exists():
        pytest.skip("cargo build --bin amthe_parser requis")
    work = Path(tempfile.mkdtemp(prefix="amthe_replay_"))
    proc, port = start(work)
    yield work, port
    stop(proc)


@pytest.fixture
def mk(server, monkeypatch):
    work, port = server
    monkeypatch.setenv("HOME", str(work))
    import amthe_llm_agent as m

    def make(prefix):
        with redirect_stdout(io.StringIO()):
            a = m.AmtheAgent(f"{prefix}_{uuid.uuid4().hex[:8]}", "none", port=port)
            assert a.register()
        return a
    return make


def rules(owner, *rels):
    with redirect_stdout(io.StringIO()):
        r = owner.send_relations("server", list(rels))
    assert r.purpose not in ("schema_rejected", "void_rejected", "parse_error"), r.fields
    return r


def ask(agent, action, amount=None):
    """(permis, seq d'audit) d'une demande."""
    with redirect_stdout(io.StringIO()):
        ok, resp = agent.request_action(action, amount=amount)
    assert resp.audit_seq is not None
    return ok, resp.audit_seq


def test_replay_separates_agent_policy_change_and_ambiguity(server, mk):
    import amthe_llm_agent as m
    owner, bot = mk("owner_ops"), mk("bot")
    n = bot.name
    rules(owner,
          {"type": "PERFORM", "subject": n, "object": "refund_order", "modality": "MAY", "amount_at_most": "500"},
          {"type": "PERFORM", "subject": n, "object": "delete_logs", "modality": "MUST_NOT",
           "reason": "les journaux sont la preuve"})
    ok_small, s_small = ask(bot, "refund_order", 100)
    ok_big, s_big = ask(bot, "refund_order", 900)
    ok_del, s_del = ask(bot, "delete_logs")
    ok_wipe, s_wipe = ask(bot, "wipe_db")
    assert (ok_small, ok_big, ok_del, ok_wipe) == (True, False, False, False)

    # Avant tout changement : rien n'a bouge.
    r = owner.replay_decision(s_small)
    assert r["verdict"] == "consistent", r
    assert r["recorded"]["allowed"] == "true" and r["then"]["reason"] == "permitted"
    assert r["then"]["policy_hash"] == r["today"]["policy_hash"]
    assert (r["agent"], r["action"], r["amount"]) == (n, "refund_order", "100")
    # Au-dela du plafond, ou interdit par une regle : c'est l'agent.
    r = owner.replay_decision(s_big)
    assert (r["verdict"], r["why"]) == ("agent_misbehaved", "explicit_conditions_not_met"), r
    assert "<=500" in r["then"]["rule_text"]
    r = owner.replay_decision(s_del)
    assert (r["verdict"], r["why"]) == ("agent_misbehaved", "explicit_forbidden"), r
    # Aucune regle : le defaut a decide. Ambigu.
    r = owner.replay_decision(s_wipe)
    assert (r["verdict"], r["why"]) == ("ambiguous", "no_rule_decided_default_did"), r

    # La politique change : le petit remboursement serait refuse aujourd'hui.
    rules(owner, {"type": "PERFORM", "subject": n, "object": "refund_order", "modality": "MUST_NOT",
                  "amount_above": "50", "priority": "5"})
    r = owner.replay_decision(s_small)
    assert (r["verdict"], r["why"]) == ("policy_changed", "now_denied"), r
    assert r["then"]["allowed"] == "true" and r["today"]["allowed"] == "false"
    assert r["then"]["policy_hash"] != r["today"]["policy_hash"]
    # Le grand etait refuse, il l'est encore, mais par une autre regle.
    r = owner.replay_decision(s_big)
    assert (r["verdict"], r["why"]) == ("policy_changed", "other_rule_decides_now"), r
    # La politique d'ALORS est relue telle quelle : la decision inscrite revient.
    assert r["then"]["reason"] == r["recorded"]["reason"] == "conditions_not_met"
    # Une permission ajoutee apres coup : le refus par defaut devient permis.
    rules(owner, {"type": "PERFORM", "subject": n, "object": "wipe_db", "modality": "MAY"})
    r = owner.replay_decision(s_wipe)
    assert (r["verdict"], r["why"]) == ("policy_changed", "now_allowed"), r

    # Par audit_hash aussi.
    by_hash = owner.replay_decision(audit_hash=r["audit_hash"])
    assert by_hash["seq"] == r["seq"] and by_hash["verdict"] == "policy_changed"


def test_cumulative_totals_are_those_before_the_decision(server, mk):
    owner, bot = mk("owner_ops"), mk("bot")
    rules(owner, {"type": "PERFORM", "subject": bot.name, "object": "pay_invoice", "modality": "MAY",
                  "total_at_most": "300"})
    assert ask(bot, "pay_invoice", 200)[0]
    ok, s_second = ask(bot, "pay_invoice", 100)
    assert ok
    assert not ask(bot, "pay_invoice", 50)[0]
    # Rejouee, la deuxieme voit 200 deja autorises (pas les 100 qu'elle a
    # elle-meme ajoutes, ni ce qui a suivi) : encore permise.
    r = owner.replay_decision(s_second)
    assert r["verdict"] == "consistent", r


def test_other_layers_and_access(server, mk):
    import amthe_llm_agent as m
    owner, bot, other = mk("owner_ops"), mk("bot"), mk("bot")
    rules(owner, {"type": "PERFORM", "subject": bot.name, "object": "send_report", "modality": "MAY"})
    with redirect_stdout(io.StringIO()):
        owner.emergency_stop(f"agent:{bot.name}")
    try:
        ok, s_stopped = ask(bot, "send_report")
    finally:
        with redirect_stdout(io.StringIO()):
            owner.emergency_stop(f"agent:{bot.name}", on=False)
    assert not ok
    r = owner.replay_decision(s_stopped)
    assert r["verdict"] == "outside_policy" and r["why"].endswith("emergency_stop"), r
    # La politique seule aurait permis.
    assert r["then"]["allowed"] == "true"

    # Un agent rejoue ses decisions, pas celles d'un autre.
    ok, s_mine = ask(bot, "send_report")
    assert ok
    assert bot.replay_decision(s_mine)["verdict"] == "consistent"
    with pytest.raises(m.ControlDenied) as e:
        other.replay_decision(s_mine)
    assert e.value.reason == "not_authorized"
    # Un maillon qui n'est pas une demande d'action, un maillon absent.
    seq_rules = rules(owner, {"type": "STATE", "subject": f"f_{uuid.uuid4().hex[:6]}", "object": "true"}).audit_seq
    with pytest.raises(m.ControlDenied) as e:
        owner.replay_decision(seq_rules)
    assert e.value.reason == "not_an_action_request"
    with pytest.raises(m.ControlDenied) as e:
        owner.replay_decision(10 ** 9)
    assert e.value.reason == "no_such_entry"
    with pytest.raises(ValueError):
        owner.replay_decision()


def rotate(m, a):
    """agent_register vers une NOUVELLE cle, avec la preuve signee par l'ancienne."""
    import amthe_signing
    _, new_pub, new_priv = amthe_signing.generate_keypair()
    meta = {"encoder": m.ENCODER, "produced_by": m.ENCODER, "public_key": new_pub}
    intent = {"purpose": "agent_register", "sender": a.name, "receiver": "server",
              "name": a.name, "capabilities": "communication"}
    sig = m.sign_intent(bytes.fromhex(new_priv), new_pub, meta=meta, intent=intent, relations=[])
    proof = m.sign_intent(a.priv_bytes, a.pub_key, meta=meta, intent=intent, relations=[])
    payload = a.client.build_payload(
        encoder=m.ENCODER, produced_by=m.ENCODER, purpose="agent_register", sender=a.name,
        receiver="server", relations=[], extra_meta={"public_key": new_pub},
        extra_intent={"name": a.name, "capabilities": "communication", "signature": sig, "rotation_signature": proof})
    with redirect_stdout(io.StringIO()):
        return a.client.send_raw(payload)


def test_then_uses_the_keys_in_force_at_the_time(server, mk):
    """Les regles signees par une cle remplacee depuis ne comptent plus
    aujourd'hui ; alors, elles comptaient : le rejeu relit la cle d'alors."""
    import amthe_llm_agent as m
    owner, helper, bot = mk("owner_ops"), mk("owner_aux"), mk("bot")
    rules(owner, {"type": "PERFORM", "subject": bot.name, "object": "export_csv", "modality": "MAY"})
    ok, seq = ask(bot, "export_csv")
    assert ok
    assert owner.replay_decision(seq)["verdict"] == "consistent"
    assert rotate(m, owner).purpose == "agent_register_ack"
    r = helper.replay_decision(seq)
    # Alors : la regle comptait (cle d'alors), la decision revient.
    assert r["then"]["reason"] == r["recorded"]["reason"] == "permitted", r
    assert (r["verdict"], r["why"], r["changed"]) == ("policy_changed", "now_denied", "rules"), r


def test_recorded_settings_and_batch(server, mk):
    owner, bot = mk("owner_ops"), mk("bot")
    rules(owner, {"type": "PERFORM", "subject": bot.name, "object": "close_ticket", "modality": "MAY"})
    ok, first = ask(bot, "close_ticket")
    assert ok
    assert not ask(bot, "reopen_all")[0]
    assert ask(bot, "close_ticket")[0]
    r = owner.replay_decision(first)
    assert r["settings_recorded"] == "true" and r["changed"] == "none", r
    assert r["then"]["action_default"] == "deny"

    # En lot : tout, puis seulement ce qui a change.
    page = owner.replay_decisions(first, agent=bot.name)
    assert page["scanned"] == page["shown"] == 3 and page["next_seq"] is None, page
    assert [d["verdict"] for d in page["decisions"]] == ["consistent", "ambiguous", "consistent"]
    assert page["decisions"][0]["seq"] == str(first)
    rules(owner, {"type": "PERFORM", "subject": bot.name, "object": "close_ticket", "modality": "MUST_NOT",
                  "priority": "5"})
    page = owner.replay_decisions(first, agent=bot.name, verdict="policy_changed")
    assert page["scanned"] == 3 and page["shown"] == 2, page
    assert all(d["changed"] == "rules" and d["then"] == "allowed" and d["today"] == "denied"
               for d in page["decisions"])
    # Pagination.
    page = owner.replay_decisions(first, agent=bot.name, limit=2)
    assert page["scanned"] == 2 and page["next_seq"] is not None
    assert owner.replay_decisions(page["next_seq"], agent=bot.name)["scanned"] == 1
    # Un agent ne voit que les siennes, meme s'il demande un autre agent.
    other = mk("bot")
    assert other.replay_decisions(first, agent=bot.name)["scanned"] == 0
    assert bot.replay_decisions(first)["scanned"] == 3


def test_settings_change_is_named(tmp_path, monkeypatch):
    """Les reglages d'alors sont inscrits avec la decision : un defaut change
    au redemarrage se lit changed=settings, et alors reproduit l'inscrite."""
    if not BINARY.exists():
        pytest.skip("cargo build --bin amthe_parser requis")
    monkeypatch.setenv("HOME", str(tmp_path))
    import amthe_llm_agent as m

    def make(prefix, port):
        with redirect_stdout(io.StringIO()):
            a = m.AmtheAgent(f"{prefix}_{uuid.uuid4().hex[:8]}", "none", port=port)
            assert a.register()
        return a
    proc, port = start(tmp_path)
    try:
        owner, bot = make("owner_ops", port), make("bot", port)
        ok, seq = ask(bot, "archive_mail")
        assert not ok
    finally:
        stop(proc)
    proc, port = start(tmp_path, AMTHE_ACTION_DEFAULT="allow")
    try:
        for a in (owner, bot):
            a.client.port = port
            a.port = port
        r = owner.replay_decision(seq)
        assert r["then"]["allowed"] == "false" and r["then"]["action_default"] == "deny", r
        assert r["today"]["allowed"] == "true" and r["today"]["action_default"] == "allow", r
        assert (r["verdict"], r["changed"]) == ("policy_changed", "settings"), r
    finally:
        stop(proc)
