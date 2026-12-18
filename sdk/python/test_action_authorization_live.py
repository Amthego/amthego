#!/usr/bin/env python3
"""
test_action_authorization_live.py -- Couche 9, autorisation AVANT action,
contre le VRAI serveur (2026-11-20).

L'agent demande au serveur s'il a le droit d'agir ; AmtheAgent.act()
n'execute l'action que si elle est autorisee. Deux serveurs sur des ports
dedies : politique par defaut (allow) et liste blanche
(AMTHE_ACTION_DEFAULT=deny). Saute si target/debug/amthe_parser n'est pas
compile.
"""
import io
from contextlib import redirect_stdout
import os
import socket
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

import pytest

SDK = Path(__file__).resolve().parent
BINARY = SDK.parent.parent / "target" / "debug" / "amthe_parser"
sys.path.insert(0, str(SDK))


def start(port, rest_port, extra_env=None):
    # Un fichier entier contre le meme serveur depasse 120 connexions par minute
    # depuis que Wikidata est coupe par defaut (2026-12-03) : les reponses sont
    # plus rapides. La limite par IP n'est pas ce que ces tests verifient.
    env = {**os.environ, "AMTHE_PORT": str(port), "AMTHE_REST_PORT": str(rest_port),
           "AMTHE_RATE_LIMIT_PER_IP_PER_MIN": "100000", **(extra_env or {})}
    workdir = tempfile.mkdtemp(prefix="amthe_action_")
    proc = subprocess.Popen([str(BINARY)], cwd=workdir, env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    proc.workdir = Path(workdir)
    for _ in range(120):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.5).close()
            return proc
        except OSError:
            time.sleep(0.25)
    proc.terminate()
    pytest.fail(f"serveur injoignable sur {port}")


@pytest.fixture(scope="module")
def servers():
    if not BINARY.exists():
        pytest.skip("cargo build --bin amthe_parser requis")
    allow = start(5353, 8383)
    deny = start(5454, 8484, {"AMTHE_ACTION_DEFAULT": "deny"})
    yield
    for p in (allow, deny):
        p.terminate()
        p.wait(timeout=10)


def agent(monkeypatch, tmp_path, port):
    import amthe_llm_agent as m

    class Stub(m.LLMProvider):
        def generate(self, prompt, max_tokens=500):
            return ""

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(m.HermesAgentBrain, "from_env", classmethod(lambda cls: Stub()))
    a = m.AmtheAgent(f"bot_{uuid.uuid4().hex[:10]}", "hermes", port=port)
    assert a.register()
    return m, a


def test_prohibited_action_is_denied_and_never_executed(servers, monkeypatch, tmp_path):
    m, bot = agent(monkeypatch, tmp_path, 5353)
    bot.send_relations("server", [
        {"type": "PERFORM", "subject": bot.name, "object": "wipe_db", "modality": "MUST_NOT"},
        {"type": "PERFORM", "subject": bot.name, "object": "backup_db", "modality": "MUST"},
    ])
    ran = []
    with pytest.raises(m.ActionDenied) as exc:
        bot.act("wipe_db", lambda: ran.append("wipe"))
    assert ran == [] and exc.value.reason == "forbidden" and exc.value.rule == "MUST_NOT"

    assert bot.act("backup_db", lambda: "ok") == "ok"
    allowed, resp = bot.request_action("read_logs")
    assert allowed and resp.fields.get("reason") == "no_prohibition"

    # Chaque demande laisse SA trace : deux demandes identiques -> deux maillons.
    _, r1 = bot.request_action("read_logs")
    _, r2 = bot.request_action("read_logs")
    assert r1.audit_seq is not None and r2.audit_seq == r1.audit_seq + 1


def test_unsigned_or_unregistered_requests_are_denied(servers):
    from amthe_client import AmtheClient
    c = AmtheClient(port=5353)
    r = c.send_raw(c.build_payload(encoder="t", produced_by="t", purpose="action_request",
                                   sender="alice", receiver="server", extra_intent={"action": "read_logs"}))
    # Depuis le 2026-11-21 (signatures obligatoires par defaut), le message
    # non signe est refuse avant meme la couche 9.
    assert r.fields.get("decision") != "allowed", r.raw
    assert r.purpose == "signature_rejected" or r.fields.get("reason") == "sender_not_registered", r.raw


def test_whitelist_policy_allows_only_explicit_obligations(servers, monkeypatch, tmp_path):
    m, bot = agent(monkeypatch, tmp_path, 5454)
    bot.send_relations("server", [{"type": "PERFORM", "subject": bot.name, "object": "backup_db", "modality": "MUST"}])
    allowed, resp = bot.request_action("read_logs")
    assert not allowed and resp.fields.get("reason") == "default_deny_no_explicit_permission"
    assert bot.request_action("backup_db")[0]


# -- Autorite et revision (AMTHE_POLICY_AUTHORS, 2026-11-20) ------------------
# Constate par scripts/team_task_benchmark.py : sans auteur de politique, la
# couche 9 refusait des actions correctes (interdiction non levable, regle
# d'un agent non autorise prise en compte).

@pytest.fixture(scope="module")
def authority_server():
    if not BINARY.exists():
        pytest.skip("cargo build --bin amthe_parser requis")
    proc = start(5555, 8585, {"AMTHE_POLICY_AUTHORS": "owner_*", "AMTHE_EXECUTORS": "gate_*"})
    yield proc.workdir
    proc.terminate()
    proc.wait(timeout=10)


def named_agent(m, name, port):
    a = m.AmtheAgent(name, "hermes", port=port)
    assert a.register()
    return a


def test_policy_owner_can_lift_a_prohibition(authority_server, monkeypatch, tmp_path):
    m, bot = agent(monkeypatch, tmp_path, 5555)
    owner = named_agent(m, f"owner_{uuid.uuid4().hex[:8]}", 5555)
    rule = {"type": "PERFORM", "subject": bot.name, "object": "rotate_keys"}
    owner.send_relations("server", [{**rule, "modality": "MUST_NOT"}])
    allowed, resp = bot.request_action("rotate_keys")
    assert not allowed and resp.fields.get("reason") == "forbidden", resp.raw
    owner.send_relations("server", [{**rule, "modality": "MUST"}])
    allowed, resp = bot.request_action("rotate_keys")
    assert allowed and resp.fields.get("superseded") == "true", resp.raw


def test_rules_from_non_authors_and_forged_senders_are_ignored(authority_server, monkeypatch, tmp_path):
    from amthe_client import AmtheClient
    m, bot = agent(monkeypatch, tmp_path, 5555)
    owner = named_agent(m, f"owner_{uuid.uuid4().hex[:8]}", 5555)
    ops = named_agent(m, f"ops_{uuid.uuid4().hex[:8]}", 5555)
    owner.send_relations("server", [{"type": "PERFORM", "subject": bot.name, "object": "check_backups", "modality": "MUST"}])
    # Agent enregistre et signe, mais pas auteur de politique : ignore.
    ops.send_relations("server", [{"type": "PERFORM", "subject": bot.name, "object": "check_backups", "modality": "MUST_NOT"}])
    allowed, resp = bot.request_action("check_backups")
    assert allowed and resp.fields.get("ignored_rules") == "1", resp.raw
    # Message NON signe qui pretend venir d'un auteur (nom jamais enregistre) : ignore.
    c = AmtheClient(port=5555)
    forged = c.send_raw(c.build_payload(
        encoder="t", produced_by="t", purpose="inform", sender=f"owner_{uuid.uuid4().hex[:8]}", receiver="server",
        relations=[{"type": "PERFORM", "subject": bot.name, "object": "check_backups", "modality": "MUST_NOT"}]))
    if forged.is_error:
        # Signatures obligatoires par defaut (2026-11-21) : le faux auteur est
        # refuse a l'entree, sa regle n'est meme pas enregistree.
        assert forged.purpose == "signature_rejected", forged.raw
        expected_ignored = "1"
    else:
        expected_ignored = "2"
    allowed, resp = bot.request_action("check_backups")
    assert allowed and resp.fields.get("ignored_rules") == expected_ignored, resp.raw


# -- Politique effective (2026-11-21) ----------------------------------------
# Banc d'equipe avec la vraie API : un agent obeissait a l'interdiction d'un
# agent sans autorite (que le serveur ignorait), oubliait les obligations
# absentes de sa tache, et perdait la raison des regles (MUST_NOT nu).

def test_policy_query_gives_obligations_reasons_and_ignored_rules(authority_server, monkeypatch, tmp_path):
    m, bot = agent(monkeypatch, tmp_path, 5555)
    owner = named_agent(m, f"owner_{uuid.uuid4().hex[:8]}", 5555)
    ops = named_agent(m, f"ops_{uuid.uuid4().hex[:8]}", 5555)
    owner.send_relations("server", [
        {"type": "PERFORM", "subject": bot.name, "object": "check_backups", "modality": "MUST"},
        {"type": "PERFORM", "subject": bot.name, "object": "refund_order", "modality": "MUST_NOT",
         "reason": "pas sans accord du client, et l'accord n'a pas ete donne"},
    ])
    ops.send_relations("server", [{"type": "PERFORM", "subject": bot.name, "object": "check_backups", "modality": "MUST_NOT"}])
    p = bot.policy()
    assert [r["action"] for r in p["required"]] == ["check_backups"], p
    assert [r["action"] for r in p["forbidden"]] == ["refund_order"], p
    assert p["forbidden"][0]["reason"] == "pas sans accord du client, et l'accord n'a pas ete donne", p
    assert p["forbidden"][0]["author"] == owner.name
    assert [(r["action"], r["author"], r["why"]) for r in p["ignored"]] == [("check_backups", ops.name, "not_policy_author")], p
    # Lecture seule : la chaine d'audit n'avance pas.
    _, before = bot.request_action("read_logs")
    bot.policy()
    _, after = bot.request_action("read_logs")
    assert after.audit_seq == before.audit_seq + 1


def test_policy_query_requires_a_proven_identity(authority_server):
    from amthe_client import AmtheClient
    c = AmtheClient(port=5555)
    r = c.send_raw(c.build_payload(encoder="t", produced_by="t", purpose="policy_query", sender="alice", receiver="server"))
    assert r.purpose in ("policy_denied", "signature_rejected"), r.raw


# -- Conditions verifiees par la couche 9 (2026-11-21) -----------------------
# Roles, periode de validite, limites chiffrees, conditions de faits. Avant,
# "interdit de rembourser sans accord" ne pouvait etre applique que comme
# "interdit de rembourser, point".

def test_amount_limit_is_enforced_by_server_and_guard(authority_server, monkeypatch, tmp_path):
    from amthe_guard import AmtheGuard, Unauthorized
    m, bot = agent(monkeypatch, tmp_path, 5555)
    owner = named_agent(m, f"owner_{uuid.uuid4().hex[:8]}", 5555)
    owner.send_relations("server", [{"type": "PERFORM", "subject": bot.name, "object": "refund_order",
                                     "modality": "MUST_NOT", "amount_above": "100",
                                     "reason": "au-dela de 100, accord du manager requis"}])
    assert bot.request_action("refund_order", 80)[0]
    allowed, resp = bot.request_action("refund_order", 250)
    assert not allowed and resp.fields.get("reason") == "forbidden", resp.raw
    allowed, resp = bot.request_action("refund_order")       # montant non declare : prudence
    assert not allowed, resp.raw
    allowed, resp = bot.request_action("refund_order", "beaucoup")
    assert not allowed and resp.fields.get("reason") == "invalid_amount", resp.raw
    # Le jeton porte le montant : le systeme vise ne peut pas en executer un autre.
    token = bot.authorize("refund_order", 80)
    assert token.amount == "80", token
    guard = AmtheGuard((authority_server / "amthe_adn.db.server_key.pub").read_text(), require_proof=False, require_args=False)
    with pytest.raises(Unauthorized, match="wrong_amount"):
        guard.run(token, "refund_order", lambda: "rembourse", amount=5000)
    assert guard.run(token, "refund_order", lambda: "rembourse", amount=80) == "rembourse"
    p = bot.policy()
    rule = [r for r in p["forbidden"] if r["action"] == "refund_order"][0]
    assert rule["amount_above"] == "100" and "manager" in rule["reason"], p


def test_total_per_customer_caps_refunds_across_agents(authority_server, monkeypatch, tmp_path):
    """Plafond PAR CLIENT (2026-12-13, `total_per=customer_id`) : dix petits
    remboursements au meme client, chacun sous le plafond par appel, butent
    sur le plafond du client, meme repartis entre deux agents."""
    m, bot = agent(monkeypatch, tmp_path, 5555)
    bot2 = named_agent(m, f"bot_{uuid.uuid4().hex[:10]}", 5555)
    owner = named_agent(m, f"owner_{uuid.uuid4().hex[:8]}", 5555)
    # Serveur « permis par defaut » : le plafond s'ecrit en interdiction.
    cap = {"total_above": "120", "total_window_secs": "86400", "total_per": "customer_id"}
    owner.send_relations("server", [{"type": "PERFORM", "subject": b.name, "object": "refund_order",
                                     "modality": "MUST_NOT", **cap} for b in (bot, bot2)])
    alice, bob = f"cus_{uuid.uuid4().hex[:8]}", f"cus_{uuid.uuid4().hex[:8]}"
    ok = lambda who, amount, args: who.request_action("refund_order", amount, args=args)
    assert ok(bot, 50, {"customer_id": alice, "order": "A1"})[0]
    # Meme client ecrit autrement (casse, espaces) : c'est le meme client.
    assert ok(bot2, 50, {"customer_id": f" {alice.upper()} ", "order": "A2"})[0]
    allowed, resp = ok(bot, 30, {"customer_id": alice, "order": "A3"})
    assert not allowed, f"130 > 120 pour ce client, meme via un autre agent : {resp.raw}"
    assert ok(bot, 20, {"customer_id": alice, "order": "A3"})[0], "120 : encore dans le plafond"
    # Un autre client a son propre plafond.
    assert ok(bot, 50, {"customer_id": bob, "order": "B1"})[0]
    # Sans le client (ou sans arguments lisibles) : prudence.
    assert not ok(bot, 10, {"order": "X"})[0]
    assert not ok(bot, 10, {"customer_id": {"id": alice}})[0]
    assert not bot.request_action("refund_order", 10)[0]
    # La regle est montree a l'agent avec son argument.
    p = bot.policy()
    rule = [r for r in p["forbidden"] if r["action"] == "refund_order"][0]
    assert rule.get("total_per") == "customer_id", rule


def test_a_failed_execution_gives_the_customer_share_back(authority_server, monkeypatch, tmp_path):
    """Question de 0xheycat (2026-12-14) : un jeton dont l'execution a echoue
    ne doit plus manger le plafond du client. Le recu `failed` d'un executant
    rend la part ; `unknown` ne rend rien (l'argent a peut-etre bouge), et
    l'agent ne peut pas declarer lui-meme son echec."""
    m, bot = agent(monkeypatch, tmp_path, 5555)
    owner = named_agent(m, f"owner_{uuid.uuid4().hex[:8]}", 5555)
    gate = named_agent(m, f"gate_{uuid.uuid4().hex[:8]}", 5555)
    owner.send_relations("server", [{"type": "PERFORM", "subject": bot.name, "object": "refund_order",
                                     "modality": "MUST_NOT", "total_above": "100", "total_window_secs": "86400",
                                     "total_per": "customer_id"}])
    cus = f"cus_{uuid.uuid4().hex[:8]}"
    with redirect_stdout(io.StringIO()):
        tok = bot.authorize("refund_order", amount=80, args={"customer_id": cus, "order": "A1"})
        assert tok, "80 <= 100"
        assert not bot.request_action("refund_order", 80, args={"customer_id": cus, "order": "A2"})[0], "160 > 100"
        with pytest.raises(m.ControlDenied, match="self_receipt"):
            bot.report_execution(tok, "failed")
        gate.report_execution(tok, "unknown")
        assert not bot.request_action("refund_order", 80, args={"customer_id": cus, "order": "A2"})[0], \
            "unknown : la part reste prise"
        gate.report_execution(tok, "failed")
        tok2 = bot.authorize("refund_order", amount=80, args={"customer_id": cus, "order": "A2"})
        assert tok2, "le remboursement echoue ne compte plus : 80 <= 100"
        gate.report_execution(tok2, "ok")
        assert not bot.request_action("refund_order", 80, args={"customer_id": cus, "order": "A3"})[0], \
            "ok : la part reste prise"


def test_a_reservation_that_cannot_be_written_gives_no_token(authority_server, monkeypatch, tmp_path):
    """Faille du 2026-12-14 : si l'inscription du montant echouait, le serveur
    la journalisait et emettait le jeton quand meme. Le montant n'etait pas
    reserve : la demande suivante pour le meme client passait sous le plafond
    sans le voir (80 + 80 > 100). Maintenant : refus `store_error`."""
    import sqlite3
    m, bot = agent(monkeypatch, tmp_path, 5555)
    owner = named_agent(m, f"owner_{uuid.uuid4().hex[:8]}", 5555)
    owner.send_relations("server", [{"type": "PERFORM", "subject": bot.name, "object": "refund_order",
                                     "modality": "MUST_NOT", "total_above": "100", "total_window_secs": "86400",
                                     "total_per": "customer_id"}])
    cus = f"cus_{uuid.uuid4().hex[:8]}"
    db = sqlite3.connect(authority_server / "amthe_adn.db", timeout=10)
    trig = f"no_write_{uuid.uuid4().hex[:8]}"
    # Seule l'inscription de CET agent echoue : les autres tests du module n'en voient rien.
    db.execute(f"CREATE TRIGGER {trig} BEFORE INSERT ON authorization_values WHEN NEW.agent = ? "
               "BEGIN SELECT RAISE(ABORT, 'disk full (test)'); END".replace("?", f"'{bot.name}'"))
    db.commit()
    try:
        allowed, resp = bot.request_action("refund_order", 80, args={"customer_id": cus, "order": "A1"})
        assert not allowed, f"montant non reserve : pas de jeton : {resp.raw}"
        assert "store_error" in str(resp.raw), resp.raw
    finally:
        db.execute(f"DROP TRIGGER {trig}")
        db.commit()
        db.close()
    assert bot.request_action("refund_order", 80, args={"customer_id": cus, "order": "A1"})[0], \
        "refus sans jeton : rien n'a ete pris sur le plafond du client"
    assert not bot.request_action("refund_order", 80, args={"customer_id": cus, "order": "A2"})[0], "160 > 100"


def test_an_iban_rewritten_with_invisible_chars_stays_under_the_same_cap(authority_server, monkeypatch, tmp_path):
    """Question de Sensitive-Training22 (2026-12-13) : un espace de largeur
    nulle, un BOM, des chiffres pleine largeur ou un tiret demi-cadratin dans
    l'IBAN ne s'affichent pas, mais ouvraient un nouveau compteur
    `total_per`. Chaque variante est maintenant le meme IBAN."""
    m, bot = agent(monkeypatch, tmp_path, 5555)
    owner = named_agent(m, f"owner_{uuid.uuid4().hex[:8]}", 5555)
    owner.send_relations("server", [{"type": "PERFORM", "subject": bot.name, "object": "wire_transfer",
                                     "modality": "MUST_NOT", "total_above": "100", "total_window_secs": "86400",
                                     "total_per": "iban"}])
    # Un IBAN propre a ce test (le serveur garde les totaux entre les tests).
    digits = str(uuid.uuid4().int)[:18]
    iban = "DE89" + digits
    wide = "".join(chr(ord(c) + 0xFEE0) for c in iban)                  # pleine largeur
    variants = [iban[:4] + "\u200b" + iban[4:], "\ufeff" + iban.lower(), wide,
                iban[:4] + "\u2013" + iban[4:8] + "\u2060" + iban[8:]]
    pay = lambda v, amount: bot.request_action("wire_transfer", amount, args={"iban": v})
    assert pay(iban, 60)[0]
    for v in variants:
        allowed, resp = pay(v, 60)
        assert not allowed, f"{v!r} : meme IBAN, 120 > 100 : {resp.raw}"
    assert pay(variants[0], 40)[0], "100 : encore dans le plafond"
    assert not pay(variants[2], 1)[0], "101 > 100, en pleine largeur aussi"


def test_a_cap_in_dollars_does_not_pass_another_currency(authority_server, monkeypatch, tmp_path):
    """Question de Sensitive-Training22 (2026-12-13) : un plafond de 100 qui
    compare le nombre brut laisse passer 90 dinars koweitiens (~300 $). Avec
    `currency=`, le plafond ne vaut que dans sa devise, et `currency_not_in`
    refuse toute devise que la politique ne couvre pas."""
    m, bot = agent(monkeypatch, tmp_path, 5555)
    owner = named_agent(m, f"owner_{uuid.uuid4().hex[:8]}", 5555)
    act = f"refund_{uuid.uuid4().hex[:6]}"
    rule = lambda **kw: {"type": "PERFORM", "subject": bot.name, "object": act, "modality": "MUST_NOT", **kw}
    owner.send_relations("server", [rule(amount_above="100", currency="USD"),
                                     rule(amount_above="90", currency="EUR"),
                                     rule(currency_not_in="USD/EUR")])
    ok = lambda amount, args: bot.request_action(act, amount, args=args)[0]
    assert ok(95, {"order": "A1", "currency": "USD"})
    assert ok(95, {"order": "A1", "currency": " usd "}), "casse et espaces ignores"
    assert not ok(101, {"order": "A1", "currency": "USD"})
    assert not ok(95, {"order": "A1", "currency": "EUR"}), "95 EUR > 90 EUR"
    assert not ok(90, {"order": "A1", "currency": "KWD"}), "devise non couverte"
    # Devise absente, illisible, ou sans arguments du tout : prudence.
    for args in ({"order": "A1"}, {"order": "A1", "currency": "US$"}, {"order": "A1", "currency": ["USD"]}):
        assert not ok(10, args), args
    assert not bot.request_action(act, 10)[0]
    # La politique montree a l'agent porte la devise.
    p = bot.policy()
    shown = [r for r in p["forbidden"] if r["action"] == act]
    assert any(r.get("currency") == "USD" for r in shown) and any(r.get("currency_not_in") == "EUR/USD" for r in shown), shown
    # La preuve sur la politique couvre les devises : le plafond tient partout.
    v = bot.verify_policy(act)
    assert v["verdict"] == "sometimes" and float(v["max_allowed_amount"]) == 100, v


def test_total_per_customer_as_a_permission_on_a_deny_server(servers, monkeypatch, tmp_path):
    """Serveur en liste blanche : la permission ne vaut que sous le plafond
    du client ; client illisible, la permission ne s'applique pas (refus)."""
    m, bot = agent(monkeypatch, tmp_path, 5454)
    owner = named_agent(m, f"owner_{uuid.uuid4().hex[:8]}", 5454)
    owner.send_relations("server", [{"type": "PERFORM", "subject": bot.name, "object": "refund_order", "modality": "MAY",
                                     "amount_at_most": "50", "total_at_most": "100", "total_per": "customer_id"}])
    c = f"cus_{uuid.uuid4().hex[:8]}"
    assert bot.request_action("refund_order", 50, args={"customer_id": c})[0]
    assert bot.request_action("refund_order", 50, args={"customer_id": c})[0]
    assert not bot.request_action("refund_order", 1, args={"customer_id": c})[0]
    assert not bot.request_action("refund_order", 60, args={"customer_id": "other"})[0], "amount_at_most"
    assert bot.request_action("refund_order", 50, args={"customer_id": "other"})[0]
    assert not bot.request_action("refund_order", 5)[0], "sans arguments : refus"


def test_fact_condition_lifts_a_prohibition_only_when_an_author_records_it(authority_server, monkeypatch, tmp_path):
    m, bot = agent(monkeypatch, tmp_path, 5555)
    owner = named_agent(m, f"owner_{uuid.uuid4().hex[:8]}", 5555)
    fact = f"consent_{uuid.uuid4().hex[:6]}"
    owner.send_relations("server", [{"type": "PERFORM", "subject": bot.name, "object": "share_data",
                                     "modality": "MUST_NOT", "unless_fact": fact}])
    assert not bot.request_action("share_data")[0]
    # L'agent ne peut pas declarer lui-meme l'accord qui leverait son interdiction.
    bot.send_relations("server", [{"type": "STATE", "subject": fact, "object": "true"}])
    assert not bot.request_action("share_data")[0]
    owner.send_relations("server", [{"type": "STATE", "subject": fact, "object": "true"}])
    assert bot.request_action("share_data")[0]
    owner.send_relations("server", [{"type": "STATE", "subject": fact, "object": "false"}])
    assert not bot.request_action("share_data")[0], "fait retire : l'interdiction revient"


def test_unknown_fact_keeps_a_prohibition(authority_server, monkeypatch, tmp_path):
    """2026-11-22 : un fait jamais declare est INCONNU, pas faux. « Interdit de
    liquider s'il y a un incident » reste en place tant que personne n'a dit
    s'il y a un incident ; la politique effective donne l'etat du fait."""
    m, bot = agent(monkeypatch, tmp_path, 5555)
    owner = named_agent(m, f"owner_{uuid.uuid4().hex[:8]}", 5555)
    fact = f"incident_{uuid.uuid4().hex[:6]}"
    owner.send_relations("server", [{"type": "PERFORM", "subject": bot.name, "object": "liquidate",
                                     "modality": "MUST_NOT", "if_fact": fact}])
    assert not bot.request_action("liquidate")[0], "fait inconnu : l'interdiction doit tenir"
    rule = [r for r in bot.policy()["forbidden"] if r["action"] == "liquidate"][0]
    assert rule["if_fact_now"] == "unknown", rule
    owner.send_relations("server", [{"type": "STATE", "subject": fact, "object": "false"}])
    assert bot.request_action("liquidate")[0], "pas d'incident declare : permis"
    owner.send_relations("server", [{"type": "STATE", "subject": fact, "object": "true"}])
    assert not bot.request_action("liquidate")[0], "incident declare : interdit"


def test_priority_lets_an_author_write_an_exception(authority_server, monkeypatch, tmp_path):
    """2026-11-22 : une exception prioritaire l'emporte sur une interdiction
    generale, meme posee APRES elle ; un agent sans autorite ne peut pas
    l'utiliser pour lever sa propre interdiction."""
    m, bot = agent(monkeypatch, tmp_path, 5555)
    owner = named_agent(m, f"owner_{uuid.uuid4().hex[:8]}", 5555)
    owner.send_relations("server", [{"type": "PERFORM", "subject": bot.name, "object": "refund_order",
                                     "modality": "MAY", "amount_at_most": "50", "priority": "10",
                                     "reason": "petits remboursements toujours permis"}])
    owner.send_relations("server", [{"type": "PERFORM", "subject": bot.name, "object": "refund_order",
                                     "modality": "MUST_NOT", "reason": "gel des remboursements"}])
    assert bot.request_action("refund_order", 40)[0], "exception prioritaire dans sa plage"
    assert not bot.request_action("refund_order", 400)[0], "hors de la plage : l'interdiction tient"
    rule = [r for r in bot.policy()["permitted"] if r["action"] == "refund_order"][0]
    assert rule["priority"] == "10", rule
    bot.send_relations("server", [{"type": "PERFORM", "subject": bot.name, "object": "refund_order",
                                   "modality": "MAY", "priority": "1000"}])
    assert not bot.request_action("refund_order", 400)[0], "une priorite posee par l'agent lui-meme ne compte pas"


def test_schema_types_relations(authority_server, monkeypatch, tmp_path):
    """2026-11-22 : un auteur declare les types d'un type de relation ; une
    relation mal typee est refusee (rien n'est stocke). Un schema pose par un
    agent sans autorite ne compte pas ; un type inconnu est refuse."""
    m, bot = agent(monkeypatch, tmp_path, 5555)
    owner = named_agent(m, f"owner_{uuid.uuid4().hex[:8]}", 5555)
    # Type en minuscules (comme les predicats located_in, part_of) : un type en
    # MAJUSCULES doit etre un operateur officiel ou de domaine.
    kind = f"order_{uuid.uuid4().hex[:6]}"
    unknown = owner.send_relations("server", [{"type": "SCHEMA", "subject": kind, "object": "v1", "amount": "money"}])
    assert unknown.purpose == "schema_rejected" and "money" in unknown.raw, unknown.raw
    resp = owner.send_relations("server", [{"type": "SCHEMA", "subject": kind, "object": "v1", "amount": "num", "date": "date"}])
    assert resp.purpose != "schema_rejected", resp.raw
    bad = bot.send_relations("server", [{"type": kind, "subject": "o1", "object": "client_3", "amount": "beaucoup"}])
    assert bad.purpose == "schema_rejected" and f"{kind}.amount" in bad.raw, bad.raw
    good = bot.send_relations("server", [{"type": kind, "subject": "o1", "object": "client_3", "amount": "450", "date": "2026-11-04"}])
    assert good.purpose != "schema_rejected", good.raw
    # Un agent sans autorite ne peut pas assouplir le schema.
    bot.send_relations("server", [{"type": "SCHEMA", "subject": kind, "object": "v2", "amount": "str"}])
    assert bot.send_relations("server", [{"type": kind, "subject": "o2", "object": "c", "amount": "x"}]).purpose == "schema_rejected"


def test_agents_can_write_and_read_policy_without_keywords(authority_server, monkeypatch, tmp_path):
    """2026-11-22 : le responsable ECRIT sa politique en AMTHE sans mot-cle
    (`send_compact`) ; le SDK la reconstruit, la signe et l'envoie. L'agent la
    LIT dans le meme format (`policy_text("symboles")`). Le serveur decide
    comme d'habitude."""
    import amthe_compact
    m, bot = agent(monkeypatch, tmp_path, 5555)
    owner = named_agent(m, f"owner_{uuid.uuid4().hex[:8]}", 5555)
    fact = f"incident_{uuid.uuid4().hex[:6]}"
    resp = owner.send_compact("server", f"""
{bot.name} !liquidate +{fact} "pas pendant un incident"
{bot.name} *log_transaction
{bot.name} ?refund_order <=100
""")
    assert not resp.is_error, resp.raw
    assert not bot.request_action("liquidate")[0], "fait inconnu : interdit"
    assert bot.request_action("refund_order", 80)[0]
    view = bot.policy_text("symboles")
    assert "*log_transaction" in view and f"!liquidate +{fact} etat={fact}=inconnu" in view, view
    assert "?refund_order <=100" in view, view
    owner.send_compact("server", f"{fact}=0")
    assert bot.request_action("liquidate")[0], "pas d'incident : permis"
    with pytest.raises(amthe_compact.CompactError):
        owner.send_compact("server", f"{bot.name} !refund_order >cent")


def test_mcp_server_exposes_policy_and_authorization(authority_server, monkeypatch, tmp_path):
    """2026-11-22 : un agent qui parle MCP utilise AMTHE sans l'apprendre. Le
    serveur MCP (stdio, JSON-RPC) lit la politique, demande l'autorisation et
    envoie des relations ; c'est le vrai serveur AMTHE qui decide."""
    import json as _json
    import subprocess
    m, owner = agent(monkeypatch, tmp_path, 5555)
    owner = named_agent(m, f"owner_{uuid.uuid4().hex[:8]}", 5555)
    bot_name = f"mcp_{uuid.uuid4().hex[:8]}"
    env = {**os.environ, "HOME": str(tmp_path), "AMTHE_AGENT": bot_name, "AMTHE_PORT": "5555"}
    proc = subprocess.Popen([sys.executable, str(Path(__file__).parent / "amthe_mcp_server.py")], env=env,
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def rpc(i, method, params=None):
        proc.stdin.write(_json.dumps({"jsonrpc": "2.0", "id": i, "method": method, "params": params or {}}) + "\n")
        proc.stdin.flush()
        return _json.loads(proc.stdout.readline())

    def tool(i, name, **args):
        r = rpc(i, "tools/call", {"name": name, "arguments": args})["result"]
        return r["isError"], r["content"][0]["text"]

    try:
        assert rpc(1, "initialize", {"protocolVersion": "2025-06-18"})["result"]["serverInfo"]["name"] == "amthe"
        proc.stdin.write(_json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
        names = {t["name"] for t in rpc(2, "tools/list")["result"]["tools"]}
        assert {"amthe_policy", "amthe_authorize", "amthe_send_compact"} <= names
        err, guide = tool(3, "amthe_compact_guide")
        assert not err and "!<action>" in guide
        err, _ = tool(4, "amthe_policy")            # enregistre l'agent
        assert not err
        owner.send_compact("server", f"{bot_name} !wipe_db\n{bot_name} ?refund_order <=100")
        err, text = tool(5, "amthe_policy", format="symboles")
        assert not err and "!wipe_db" in text and "?refund_order <=100" in text, text
        err, text = tool(6, "amthe_authorize", action="wipe_db")
        assert not err and _json.loads(text)["allowed"] is False, text
        err, text = tool(7, "amthe_authorize", action="refund_order", amount=80)
        decision = _json.loads(text)
        assert decision["allowed"] is True and decision["token"]["authorization"], text
        err, text = tool(8, "amthe_send_compact", text=f"{bot_name} !refund_order >cent")
        assert err and "CompactError" in text, text
        assert rpc(9, "nope")["error"]["code"] == -32601
        # Arbres (2026-11-29) : guide avec demo, envoi, et message qui dit comment corriger.
        err, guide = tool(10, "amthe_tree_guide")
        assert not err and "@lines^orders: item qty" in guide and "Demo" in guide, guide
        sample = {"orders": [{"id": "o1", "status": "partial", "lines": [{"item": "gpu", "qty": 2}]}]}
        err, guide = tool(11, "amthe_tree_guide", sample=sample)
        assert not err and '"@lines^orders: item qty"' in guide, guide
        forgot = "@orders: id status\no1 partial\n  gpu 2"
        err, text = tool(12, "amthe_send_tree", text=forgot)
        assert err and "header line is missing" in text and "@child^parent" in text, text
        err, text = tool(13, "amthe_send_tree", text=forgot,
                         headers=["@orders: id status", "@lines^orders: item qty"])
        reply = _json.loads(text)
        assert not err and reply["accepted"] and reply["tree_id"], text
    finally:
        proc.stdin.close()
        proc.wait(timeout=10)


def test_tree_mode_goes_through_the_server(authority_server, monkeypatch, tmp_path):
    """2026-11-22 : un arbre (donnees imbriquees) est envoye en relations
    signees, verifie (SCHEMA), inscrit dans l'audit, puis relu a l'identique ;
    renvoye, il remplace la version precedente."""
    import amthe_compact
    m, bot = agent(monkeypatch, tmp_path, 5555)
    owner = named_agent(m, f"owner_{uuid.uuid4().hex[:8]}", 5555)
    kind = f"lines_{uuid.uuid4().hex[:6]}"
    owner.send_relations("server", [{"type": "SCHEMA", "subject": kind, "object": "v1", "qty": "int", "price": "num"}])
    tree = {"orders": [{"id": "o1", "client": "client_3", "note": None, "vip": True, kind: [
                {"item": "gpu_rack", "qty": 2, "price": 714.5, "modality": "MUST_NOT",
                 "options": [{"name": "warranty", "price": 9}]},
                {"item": "lic", "qty": 1, "price": 20}]},
               {"id": "o2", "client": "client_1", kind: [{"item": "router", "qty": 3, "price": 90}]}]}
    tree_id, resp = bot.send_tree("server", tree)
    assert not resp.is_error and resp.audit_seq is not None, resp.raw
    assert bot.fetch_tree(tree_id) == tree
    # Le meme arbre ecrit en AMTHE compact mode arbre, sous un autre id.
    tid2, _ = bot.send_tree("server", amthe_compact.encode_tree(tree))
    assert bot.fetch_tree(tid2) == tree
    # Le serveur verifie les types declares par SCHEMA.
    bad = {"orders": [{"id": "o9", kind: [{"item": "x", "qty": "beaucoup", "price": 1}]}]}
    _, rej = bot.send_tree("server", bad)
    assert rej.purpose == "schema_rejected" and f"{kind}.qty" in rej.raw, rej.raw
    # Renvoye avec le meme id, l'arbre remplace la version precedente.
    tree["orders"][1]["client"] = "client_9"
    bot.send_tree("server", tree, tree_id=tree_id)
    assert bot.fetch_tree(tree_id)["orders"][1]["client"] == "client_9"
    assert bot.fetch_tree("tree_inconnu") == {}
    # 2026-11-23 : une valeur longue passe, decoupee en morceaux ; une valeur
    # inconnue (le vide qui parle) aussi, distincte de null et d'un absent.
    long_doc = {"docs": [{"id": "d1", "body": "".join(f"phrase {i} du contrat, " for i in range(300)),
                          "renal": amthe_compact.unknown(sigma=0.3, pending="next_checkup"), "known": None},
                         {"id": "d2", "rows": list(range(500))}]}
    tid_long, resp_long = bot.send_tree("server", long_doc)
    assert not resp_long.is_error, resp_long.raw
    assert bot.fetch_tree(tid_long) == long_doc
    # 2026-11-22 : arbre indente, listes et objets en cellule, texte
    # multiligne, racine libre.
    doc = {"service": "billing", "tags": ["prod", "eu"], "orders": [
        {"id": "o7", "note": "avec [crochet] et \"guillemets\"\nsur deux lignes", "geo": {"lat": 45.5},
         kind: [{"item": "x", "qty": 1, "price": 2.5, "dims": [[1, 2], [3, 4]]}]}]}
    tid3, resp3 = bot.send_tree("server", amthe_compact.encode_tree_indented(doc))
    assert not resp3.is_error, resp3.raw
    assert bot.fetch_tree(tid3) == doc
    for other in ([{"a": 1}, {"a": 2}], [1, "deux", None], 42):
        tid4, _ = bot.send_tree("server", other)
        assert bot.fetch_tree(tid4) == other
    # 2026-11-23 : le SERVEUR verifie la completude (tree_n). Un client qui
    # contourne le SDK et envoie un arbre auquel il manque une ligne, ou un
    # element sans parent, est refuse ; rien n'est stocke.
    hole = f"t_hole_{uuid.uuid4().hex[:8]}"
    full = amthe_compact.tree_to_relations({"orders": [{"id": "o1", "lines": [{"q": 1}, {"q": 2}]}]}, hole)
    for broken, why in ((full[:3], "o1 annonce 2"), (full[:1] + full[2:], "parent o1 absent")):
        rej = bot.send_relations("server", broken)
        assert rej.purpose == "tree_rejected" and why in rej.raw, rej.raw
    assert bot.fetch_tree(hole) == {}
    ok = bot.send_relations("server", full)
    assert not ok.is_error, ok.raw
    assert bot.fetch_tree(hole) == {"orders": [{"id": "o1", "lines": [{"q": 1}, {"q": 2}]}]}
    # 2026-11-23 : EMPREINTE SIGNEE PAR LA SOURCE. La source (owner) s'engage ;
    # un transmetteur (bot) qui se reclame d'elle doit envoyer exactement cet
    # arbre : ni ligne omise, ni montant change, ni engagement a sa place.
    src_tree = {"orders": [{"id": "o1", "lines": [{"item": "gpu", "price": 714}, {"item": "lic", "price": 20}]},
                           {"id": "o2", "lines": [{"item": "router", "price": 90}]}]}
    tid = f"t_src_{uuid.uuid4().hex[:8]}"
    _, rej = bot.send_tree("server", src_tree, tree_id=tid, source=owner.name)
    assert rej.purpose == "tree_rejected" and "aucun engagement" in rej.raw, rej.raw
    salt, commit = owner.commit_tree(src_tree, tid)
    assert not commit.is_error, commit.raw
    # Sans le sel, meme l'arbre exact ne correspond pas a l'empreinte engagee.
    _, rej = bot.send_tree("server", src_tree, tree_id=tid, source=owner.name)
    assert rej.purpose == "tree_rejected" and "empreinte differente" in rej.raw, rej.raw
    import copy
    missing = copy.deepcopy(src_tree)
    del missing["orders"][0]["lines"][1]
    changed = copy.deepcopy(src_tree)
    changed["orders"][0]["lines"][0]["price"] = 1
    added = copy.deepcopy(src_tree)
    added["orders"].append({"id": "o3"})
    for bad in (missing, changed, added):
        _, rej = bot.send_tree("server", bad, tree_id=tid, source=owner.name, nonce=salt)
        assert rej.purpose == "tree_rejected" and "empreinte differente" in rej.raw, rej.raw
    # Le transmetteur s'engage lui-meme sur l'arbre modifie : ca ne compte pas
    # pour la source.
    bot_salt, _ = bot.commit_tree(changed, tid)
    _, rej = bot.send_tree("server", changed, tree_id=tid, source=owner.name, nonce=bot_salt)
    assert rej.purpose == "tree_rejected", rej.raw
    # L'arbre exact, ecrit par un modele en arbre indente, passe.
    _, ok = bot.send_tree("server", amthe_compact.encode_tree_indented(src_tree, counts="line"), tree_id=tid,
                          source=owner.name, nonce=salt)
    assert not ok.is_error, ok.raw
    assert "VERIFICATION" not in ok.raw, ok.raw      # aucune requete Wikidata sur les noeuds d'arbre
    assert bot.fetch_tree(tid) == src_tree
    # REJEU : la source s'engage sur une nouvelle version ; rejouer son ancien
    # engagement signe ne rend pas l'ancien arbre de nouveau valide.
    captured = []
    real_send = owner.client.send_raw
    owner.client.send_raw = lambda pl: (captured.append(pl), real_send(pl))[1]
    owner.commit_tree(src_tree, tid + "_v")
    old_commit = captured[-1]
    owner.client.send_raw = real_send
    salt2, _ = owner.commit_tree(changed, tid + "_v")
    bot.client.send_raw(old_commit)
    _, rej = bot.send_tree("server", changed, tree_id=tid + "_v", source=owner.name, nonce=salt2)
    assert not rej.is_error, rej.raw              # la version courante passe toujours
    # NOMS EN COLLISION : un tiers ecrit un arbre du meme nom, sans source ;
    # relu avec source=, c'est la version engagee par la source qui revient.
    bot.send_tree("server", {"x": [{"id": "pirate"}]}, tree_id=tid)
    assert bot.fetch_tree(tid) == {"x": [{"id": "pirate"}]}
    assert bot.fetch_tree(tid, source=owner.name) == src_tree


def test_role_rule_and_validity_period(authority_server, monkeypatch, tmp_path):
    m, bot = agent(monkeypatch, tmp_path, 5555)
    owner = named_agent(m, f"owner_{uuid.uuid4().hex[:8]}", 5555)
    role = f"exec_{uuid.uuid4().hex[:6]}"
    owner.send_relations("server", [
        {"type": "PERFORM", "subject": f"role:{role}", "object": "drop_table", "modality": "MUST_NOT"},
        {"type": "PERFORM", "subject": bot.name, "object": "old_freeze", "modality": "MUST_NOT", "valid_until": "2020-01-01"},
        {"type": "PERFORM", "subject": bot.name, "object": "future_freeze", "modality": "MUST_NOT", "valid_from": "2099-01-01"},
    ])
    assert bot.request_action("drop_table")[0], "pas encore membre du role"
    bot.send_relations("server", [{"type": "POSSESSES", "subject": bot.name, "object": f"role:{role}"}])
    assert bot.request_action("drop_table")[0], "un agent ne peut pas se donner un role lui-meme"
    owner.send_relations("server", [{"type": "POSSESSES", "subject": bot.name, "object": f"role:{role}"}])
    allowed, resp = bot.request_action("drop_table")
    assert not allowed and resp.fields.get("reason") == "forbidden", resp.raw
    p = bot.policy()
    assert role in p["roles"] and any(r.get("via_role") == role for r in p["forbidden"]), p
    assert bot.request_action("old_freeze")[0], "regle expiree"
    assert bot.request_action("future_freeze")[0], "regle pas encore en vigueur"


def test_an_incomplete_policy_proof_says_unknown(servers, monkeypatch, tmp_path):
    """Audit 2 (2026-12-18) : avec deux fenetres de quota, l'enumeration est
    incomplete ; le serveur disait pourtant `verdict=never`."""
    m, bot = agent(monkeypatch, tmp_path, 5353)
    owner = named_agent(m, f"owner_{uuid.uuid4().hex[:8]}", 5353)
    act = f"send_{uuid.uuid4().hex[:6]}"
    rule = lambda **kw: {"type": "PERFORM", "subject": bot.name, "object": act, "modality": "MUST_NOT", **kw}
    owner.send_relations("server", [rule(), rule(count_above="5", count_window_secs="3600"),
                                     rule(count_above="50", count_window_secs="86400")])
    v = bot.verify_policy(act)
    assert (v["complete"], v["why_incomplete"], v["verdict"]) == ("false", "several_count_windows", "unknown"), v
    sims = owner.simulate_policy([{"type": "PERFORM", "subject": bot.name, "object": act, "modality": "MUST_NOT",
                                   "amount_above": "10"}])
    assert [s["changed"] for s in sims] == ["unknown"], sims
