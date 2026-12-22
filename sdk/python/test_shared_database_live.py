#!/usr/bin/env python3
"""
Plusieurs serveurs sur UNE base (2026-12-22), AMTHE_SHARED_DATABASE=1.

Deux vrais processus `amthe_parser` dans le meme dossier :
- un agent enregistre sur A est reconnu sur B (registre relu depuis la base) ;
- 128 demandes de 16 processus, reparties sur A et B, sous un plafond cumule
  de 150 par tranches de 10 : exactement 15 jetons ;
- chaque decision est dans la chaine d'audit, une seule chaine continue
  (`seq` 0..n-1, chaque parent est le maillon precedent) ;
- un meme jeton presente en ligne a A et a B en meme temps : execute une fois ;
- sans AMTHE_SHARED_DATABASE, un second serveur refuse de demarrer, et un
  serveur partage refuse de demarrer a cote d'un serveur exclusif.
Saute si target/debug/amthe_parser n'est pas compile.
"""
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path

import pytest

SDK = Path(__file__).resolve().parent
BINARY = SDK.parent.parent / "target" / "debug" / "amthe_parser"
BASE = {k: v for k, v in os.environ.items() if not k.startswith("AMTHE_")}
BASE.update(AMTHE_KB_VERIFY="off", AMTHE_POLICY_AUTHORS="owner_*", AMTHE_ACTION_DEFAULT="deny",
            AMTHE_PRINCIPALS="human_*", AMTHE_INTENT_ACTIONS="wire_*")


def free():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def start(d, shared=True):
    port = free()
    env = dict(BASE, AMTHE_PORT=str(port), AMTHE_REST_PORT=str(free()))
    if shared:
        env["AMTHE_SHARED_DATABASE"] = "1"
    with open(d / f"server_{port}.log", "w") as log:
        p = subprocess.Popen([str(BINARY)], cwd=d, env=env, stdout=log, stderr=subprocess.STDOUT)
    for _ in range(200):
        if p.poll() is not None:
            return p, port, False
        try:
            socket.create_connection(("127.0.0.1", port), 0.2).close()
            return p, port, True
        except OSError:
            time.sleep(0.1)
    return p, port, False


def stop(*procs):
    for p in procs:
        if p.poll() is None:
            p.terminate()
            p.wait(timeout=10)


@pytest.fixture
def d():
    if not BINARY.exists():
        pytest.skip("cargo build --bin amthe_parser requis")
    return Path(tempfile.mkdtemp(prefix="amthe_shared_"))


def agent(d, name, port):
    from amthe_llm_agent import AmtheAgent
    return AmtheAgent(name, port=port, keyfile=str(d / "keys" / f"{name}.key"))


def chain(d):
    db = sqlite3.connect(d / "amthe_adn.db")
    rows = db.execute("SELECT seq, hash, parent_hash FROM audit_trail ORDER BY seq").fetchall()
    db.close()
    return rows


def test_two_shared_servers_keep_caps_single_use_and_one_chain(d):
    from amthe_guard import AmtheGuard, Unauthorized
    from amthe_llm_agent import ActionDenied
    a, pa, up_a = start(d)
    b, pb, up_b = start(d)
    try:
        assert up_a and up_b, "deux serveurs partages"
        bot_name = f"bot_{uuid.uuid4().hex[:6]}"
        owner = agent(d, "owner_s", pa)
        assert owner.register() and agent(d, bot_name, pa).register()
        owner.send_relations("server", [{"type": "PERFORM", "subject": bot_name, "object": "pay", "modality": "MAY",
                                         "amount_at_most": "100", "total_at_most": "150", "total_window_secs": "86400"}])
        # Enregistre sur A seulement : B le reconnait.
        assert agent(d, bot_name, pb).authorize("pay", amount="0", bind_key=False)
        # 16 processus, 8 demandes chacun, alternes entre A et B : une vraie
        # course entre serveurs. Sans la transaction d'ecriture autour des
        # totaux, 16 jetons passaient sur un plafond de 15 (vu le 2026-12-22).
        code = (
            "import sys; sys.path.insert(0, sys.argv[1])\n"
            "from amthe_llm_agent import AmtheAgent, ActionDenied\n"
            "a = AmtheAgent(sys.argv[2], port=int(sys.argv[3]), keyfile=sys.argv[4])\n"
            "for _ in range(8):\n"
            "    try:\n"
            "        print('allowed', a.authorize('pay', amount='10', bind_key=False).audit_hash, flush=True)\n"
            "    except ActionDenied as e:\n"
            "        print('denied', e.reason, flush=True)\n"
        )
        procs = [subprocess.Popen([sys.executable, "-c", code, str(SDK), bot_name, str((pa, pb)[i % 2]),
                                   str(d / "keys" / f"{bot_name}.key")],
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True) for i in range(16)]
        lines = []
        for p in procs:
            out, _ = p.communicate(timeout=120)
            lines += [l.split() for l in out.splitlines() if l.startswith(("allowed", "denied"))]
        allowed = [l[1] for l in lines if l[0] == "allowed"]
        reasons = sorted({l[1] for l in lines if l[0] == "denied"})
        assert len(lines) == 128, len(lines)
        assert len(allowed) == 15, (len(allowed), reasons)
        assert reasons == ["conditions_not_met"], reasons
        # Un jeton, deux serveurs, en meme temps : une seule execution.
        tok = agent(d, bot_name, pa).authorize("pay", amount="0", bind_key=False)
        runs, outcomes = [], []

        def present(port):
            g = AmtheGuard((d / "amthe_adn.db.server_key.pub").read_text(), online=("127.0.0.1", port),
                           require_proof=False, require_args=False)
            try:
                g.run(tok, "pay", lambda: runs.append(port), amount="0")
                outcomes.append("ran")
            except Unauthorized as e:
                outcomes.append(e.reason)

        ts = [threading.Thread(target=present, args=(p,)) for p in (pa, pb, pa, pb)]
        for t in ts:
            t.start()
        for t in ts:
            t.join(30)
        assert len(runs) == 1, outcomes
        assert sorted(outcomes) == ["already_used", "already_used", "already_used", "ran"], outcomes
    finally:
        stop(a, b)
    rows = chain(d)
    assert [r[0] for r in rows] == list(range(len(rows))), "seq continus"
    for i, (_, _, parent) in enumerate(rows):
        assert parent == ("root" if i == 0 else rows[i - 1][1]), f"lien casse a seq={i}"
    hashes = {r[1] for r in rows}
    missing = [h for h in allowed if h not in hashes]
    assert not missing, f"{len(missing)} decision(s) absente(s) de la chaine"
    # La chaine se reverifie entierement au redemarrage (exclusif cette fois).
    c, _, up = start(d, shared=False)
    stop(c)
    assert up, "redemarrage apres usage partage"


def test_exclusive_and_shared_servers_never_mix(d):
    a, _, up = start(d, shared=False)
    try:
        assert up
        b, _, up_b = start(d, shared=True)
        stop(b)
        assert not up_b, "partage a cote d'un exclusif"
        c, _, up_c = start(d, shared=False)
        stop(c)
        assert not up_c, "deux exclusifs"
    finally:
        stop(a)
    s1, _, u1 = start(d)
    try:
        assert u1
        e, _, ue = start(d, shared=False)
        stop(e)
        assert not ue, "exclusif a cote d'un partage"
    finally:
        stop(s1)


def test_a_key_changed_on_one_server_is_enforced_on_the_other(d):
    """Cle d'un agent revoquee et remplacee sur A : B refuse l'ancienne et
    accepte la nouvelle aussitot. Avant, B gardait l'ancienne cle en memoire."""
    from amthe_llm_agent import AmtheAgent, ActionDenied
    a, pa, up_a = start(d)
    b, pb, up_b = start(d)
    try:
        assert up_a and up_b
        name = f"bot_{uuid.uuid4().hex[:6]}"
        owner = agent(d, "owner_k", pa)
        assert owner.register() and agent(d, name, pa).register()
        owner.send_relations("server", [{"type": "PERFORM", "subject": name, "object": "read", "modality": "MAY"}])
        old_on_b = agent(d, name, pb)
        assert old_on_b.authorize("read", bind_key=False)  # B connait la cle
        new = AmtheAgent(name, port=pa, keyfile=str(d / "keys" / f"{name}.new.key"))
        owner.revoke_key(agent=name, reason="cle volee")
        owner.enroll_key(name, new.pub_key)
        assert new.register(), "nouvelle cle inscrite sur A"
        with pytest.raises(ActionDenied):
            agent(d, name, pb).authorize("read", bind_key=False)
        new_on_b = AmtheAgent(name, port=pb, keyfile=str(d / "keys" / f"{name}.new.key"))
        new_on_b.registered = True
        assert new_on_b.authorize("read", bind_key=False), "B voit la nouvelle cle"
    finally:
        stop(a, b)


def test_stop_and_single_use_mandate_hold_across_servers(d):
    """Red team (2026-12-22) : un arret d'urgence pose sur A vaut sur B tout de
    suite ; un mandat a usage unique, presente a A et B en meme temps par
    plusieurs processus, ne donne qu'un jeton."""
    from amthe_llm_agent import ActionDenied
    a, pa, up_a = start(d)
    b, pb, up_b = start(d)
    try:
        assert up_a and up_b
        name = f"bot_{uuid.uuid4().hex[:6]}"
        owner, human = agent(d, "owner_m", pa), agent(d, "human_m", pa)
        assert owner.register() and human.register() and agent(d, name, pa).register()
        owner.send_relations("server", [{"type": "PERFORM", "subject": name, "object": "wire_transfer", "modality": "MAY"},
                                        {"type": "PERFORM", "subject": name, "object": "read", "modality": "MAY"}])
        mid = human.grant_mandate(name, ["wire_transfer"], max_amount=500, uses=1, text="Paie la facture 7 de 500")
        code = (
            "import sys; sys.path.insert(0, sys.argv[1])\n"
            "from amthe_llm_agent import AmtheAgent, ActionDenied\n"
            "a = AmtheAgent(sys.argv[2], port=int(sys.argv[3]), keyfile=sys.argv[4])\n"
            "try:\n"
            "    a.authorize('wire_transfer', amount=500, mandate=sys.argv[5], bind_key=False); print('allowed')\n"
            "except ActionDenied as e:\n"
            "    print('denied', e.reason)\n"
        )
        procs = [subprocess.Popen([sys.executable, "-c", code, str(SDK), name, str((pa, pb)[i % 2]),
                                   str(d / "keys" / f"{name}.key"), mid], stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, text=True) for i in range(12)]
        outs = [p.communicate(timeout=120)[0].strip() for p in procs]
        assert outs.count("allowed") == 1, outs
        assert set(outs) - {"allowed"} == {"denied mandate_used_up"}, outs
        # Arret d'urgence pose sur A : B refuse aussitot.
        assert agent(d, name, pb).authorize("read", bind_key=False)
        owner.emergency_stop(f"agent:{name}", reason="test")
        with pytest.raises(ActionDenied) as e:
            agent(d, name, pb).authorize("read", bind_key=False)
        assert "stop" in e.value.reason, e.value.reason
    finally:
        stop(a, b)
