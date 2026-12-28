#!/usr/bin/env python3
"""
Plusieurs serveurs sur UNE base (2026-12-22), AMTHE_SHARED_DATABASE=1.

Deux vrais processus `amthe_parser`, sur la meme base :
- `sqlite` : le meme dossier, le meme fichier SQLite (une machine) ;
- `postgres` : deux dossiers distincts (deux "machines", la cle du serveur
  copiee de l'une a l'autre) et une base PostgreSQL commune
  (AMTHE_DATABASE_URL). Lance seulement si AMTHE_TEST_PG_URL est donnee et
  le serveur compile avec `--features postgres`.
Pour chacune :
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
import shutil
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
PG_URL = os.environ.get("AMTHE_TEST_PG_URL", "").strip()
BASE = {k: v for k, v in os.environ.items() if not k.startswith("AMTHE_")}
BASE.update(AMTHE_KB_VERIFY="off", AMTHE_POLICY_AUTHORS="owner_*", AMTHE_ACTION_DEFAULT="deny",
            AMTHE_PRINCIPALS="human_*", AMTHE_INTENT_ACTIONS="wire_*")


def free():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class Cluster:
    """Les serveurs d'un test, et ou est leur base."""

    def __init__(self, backend, root):
        self.backend, self.root = backend, root
        self.schema = f"amthe_live_{uuid.uuid4().hex[:10]}"

    def dir(self, machine="a"):
        if self.backend == "sqlite":
            return self.root
        d = self.root / machine
        d.mkdir(exist_ok=True)
        if machine == "b":
            # Deuxieme machine : la cle du serveur et son marqueur d'audit,
            # copies depuis la premiere (docs/MULTI_SERVER_PLAN.md).
            for f in (self.root / "a").glob("amthe_adn.db.server_key*"):
                if not (d / f.name).exists():
                    shutil.copy2(f, d / f.name)
        return d

    def start(self, machine="a", shared=True, **extra):
        port = free()
        env = dict(BASE, AMTHE_PORT=str(port), AMTHE_REST_PORT=str(free()), **extra)
        if shared:
            env["AMTHE_SHARED_DATABASE"] = "1"
        if self.backend == "postgres":
            env.update(AMTHE_DATABASE_URL=PG_URL, AMTHE_DATABASE_SCHEMA=self.schema)
        d = self.dir(machine)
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

    def public_key(self):
        return (self.dir("a") / "amthe_adn.db.server_key.pub").read_text()

    def chain(self):
        if self.backend == "sqlite":
            db = sqlite3.connect(self.root / "amthe_adn.db")
            rows = db.execute("SELECT seq, hash, parent_hash FROM audit_trail ORDER BY seq").fetchall()
            db.close()
            return rows
        psql = shutil.which("psql") or "/usr/lib/postgresql/16/bin/psql"
        out = subprocess.run([psql, PG_URL, "-At", "-F", "|", "-c",
                              f"SELECT seq, hash, parent_hash FROM {self.schema}.audit_trail ORDER BY seq"],
                             capture_output=True, text=True, check=True).stdout
        return [(int(a), b, c) for a, b, c in (line.split("|") for line in out.splitlines() if line)]


def stop(*procs):
    for p in procs:
        if p.poll() is None:
            p.terminate()
            p.wait(timeout=10)


@pytest.fixture(params=["sqlite", "postgres"])
def cl(request):
    if not BINARY.exists():
        pytest.skip("cargo build --bin amthe_parser requis")
    if request.param == "postgres" and not PG_URL:
        pytest.skip("AMTHE_TEST_PG_URL et un serveur compile avec --features postgres requis")
    return Cluster(request.param, Path(tempfile.mkdtemp(prefix="amthe_shared_")))


def agent(cl, name, port):
    from amthe_llm_agent import AmtheAgent
    return AmtheAgent(name, port=port, keyfile=str(cl.root / "keys" / f"{name}.key"))


def test_two_shared_servers_keep_caps_single_use_and_one_chain(cl):
    from amthe_guard import AmtheGuard, Unauthorized
    a, pa, up_a = cl.start("a")
    b, pb, up_b = cl.start("b")
    try:
        assert up_a and up_b, "deux serveurs partages"
        bot_name = f"bot_{uuid.uuid4().hex[:6]}"
        owner = agent(cl, "owner_s", pa)
        assert owner.register() and agent(cl, bot_name, pa).register()
        owner.send_relations("server", [{"type": "PERFORM", "subject": bot_name, "object": "pay", "modality": "MAY",
                                         "amount_at_most": "100", "total_at_most": "150", "total_window_secs": "86400"}])
        # Enregistre sur A seulement : B le reconnait.
        assert agent(cl, bot_name, pb).authorize("pay", amount="0", bind_key=False)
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
            "        print('denied', e.reason or '-', flush=True)\n"
            "    except Exception as e:\n"
            "        print('error', type(e).__name__, flush=True)\n"
        )
        procs = [subprocess.Popen([sys.executable, "-c", code, str(SDK), bot_name, str((pa, pb)[i % 2]),
                                   str(cl.root / "keys" / f"{bot_name}.key")],
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True) for i in range(16)]
        lines = []
        for p in procs:
            out, _ = p.communicate(timeout=120)
            lines += [l.split() for l in out.splitlines() if l.startswith(("allowed", "denied", "error"))]
        allowed = [l[1] for l in lines if l[0] == "allowed"]
        reasons = sorted({" ".join(l) for l in lines if l[0] != "allowed"})
        assert len(lines) == 128, len(lines)
        assert len(allowed) == 15, (len(allowed), reasons)
        assert reasons == ["denied conditions_not_met"], reasons
        # Un jeton, deux serveurs, en meme temps : une seule execution.
        tok = agent(cl, bot_name, pa).authorize("pay", amount="0", bind_key=False)
        runs, outcomes = [], []

        def present(port):
            g = AmtheGuard(cl.public_key(), online=("127.0.0.1", port),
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
    rows = cl.chain()
    assert [r[0] for r in rows] == list(range(len(rows))), "seq continus"
    for i, (_, _, parent) in enumerate(rows):
        assert parent == ("root" if i == 0 else rows[i - 1][1]), f"lien casse a seq={i}"
    hashes = {r[1] for r in rows}
    missing = [h for h in allowed if h not in hashes]
    assert not missing, f"{len(missing)} decision(s) absente(s) de la chaine"
    # La chaine se reverifie entierement au redemarrage (exclusif cette fois).
    c, _, up = cl.start("a", shared=False)
    stop(c)
    assert up, "redemarrage apres usage partage"


def test_exclusive_and_shared_servers_never_mix(cl):
    a, _, up = cl.start("a", shared=False)
    try:
        assert up
        b, _, up_b = cl.start("b", shared=True)
        stop(b)
        assert not up_b, "partage a cote d'un exclusif"
        c, _, up_c = cl.start("b", shared=False)
        stop(c)
        assert not up_c, "deux exclusifs"
    finally:
        stop(a)
    s1, _, u1 = cl.start("a")
    try:
        assert u1
        e, _, ue = cl.start("b", shared=False)
        stop(e)
        assert not ue, "exclusif a cote d'un partage"
    finally:
        stop(s1)


def test_a_key_changed_on_one_server_is_enforced_on_the_other(cl):
    """Cle d'un agent revoquee et remplacee sur A : B refuse l'ancienne et
    accepte la nouvelle aussitot. Avant, B gardait l'ancienne cle en memoire."""
    from amthe_llm_agent import AmtheAgent, ActionDenied
    a, pa, up_a = cl.start("a")
    b, pb, up_b = cl.start("b")
    try:
        assert up_a and up_b
        name = f"bot_{uuid.uuid4().hex[:6]}"
        owner = agent(cl, "owner_k", pa)
        assert owner.register() and agent(cl, name, pa).register()
        owner.send_relations("server", [{"type": "PERFORM", "subject": name, "object": "read", "modality": "MAY"}])
        old_on_b = agent(cl, name, pb)
        assert old_on_b.authorize("read", bind_key=False)  # B connait la cle
        new = AmtheAgent(name, port=pa, keyfile=str(cl.root / "keys" / f"{name}.new.key"))
        owner.revoke_key(agent=name, reason="cle volee")
        owner.enroll_key(name, new.pub_key)
        assert new.register(), "nouvelle cle inscrite sur A"
        with pytest.raises(ActionDenied):
            agent(cl, name, pb).authorize("read", bind_key=False)
        new_on_b = AmtheAgent(name, port=pb, keyfile=str(cl.root / "keys" / f"{name}.new.key"))
        new_on_b.registered = True
        assert new_on_b.authorize("read", bind_key=False), "B voit la nouvelle cle"
    finally:
        stop(a, b)


def test_a_rule_written_on_one_server_is_enforced_at_once_on_the_other(cl):
    """Regles, cles revoquees et arrets gardes en memoire (2026-12-25) : une
    interdiction posee sur A vaut sur B a la demande suivante, meme si B vient
    de lire les regles ; une cle revoquee sur A est refusee sur B aussitot."""
    from amthe_llm_agent import ActionDenied
    a, pa, up_a = cl.start("a")
    b, pb, up_b = cl.start("b")
    try:
        assert up_a and up_b
        name = f"bot_{uuid.uuid4().hex[:6]}"
        owner = agent(cl, "owner_r", pa)
        assert owner.register() and agent(cl, name, pa).register()
        owner.send_relations("server", [{"type": "PERFORM", "subject": name, "object": "read", "modality": "MAY"}])
        on_b = agent(cl, name, pb)
        for _ in range(5):  # B lit et garde les regles
            assert on_b.authorize("read", bind_key=False)
        owner.send_relations("server", [{"type": "PERFORM", "subject": name, "object": "read", "modality": "MUST_NOT"}])
        with pytest.raises(ActionDenied) as e:
            agent(cl, name, pb).authorize("read", bind_key=False)
        assert e.value.reason == "forbidden", e.value.reason
        # Cle revoquee sur A, juste apres une demande acceptee sur B.
        other = f"bot_{uuid.uuid4().hex[:6]}"
        assert agent(cl, other, pa).register()
        owner.send_relations("server", [{"type": "PERFORM", "subject": other, "object": "read", "modality": "MAY"}])
        assert agent(cl, other, pb).authorize("read", bind_key=False)
        owner.revoke_key(agent=other, reason="cle volee")
        with pytest.raises(ActionDenied):
            agent(cl, other, pb).authorize("read", bind_key=False)
    finally:
        stop(a, b)


def test_writes_on_one_server_beat_a_hot_cache_on_the_other(cl):
    """Red team 4 (2026-12-28) : B sert ses demandes sans arret (cache des
    regles, cles et arrets toujours chaud, `ReadCache` 250 ms, lectures
    pre-chargees 100 ms) pendant qu'on ecrit sur A. Chaque interdiction, arret
    d'urgence ou revocation ecrit sur A vaut a la demande SUIVANTE sur B,
    vingt fois de suite."""
    import threading
    from amthe_llm_agent import ActionDenied
    fast = {"AMTHE_RATE_LIMIT_PER_IP_PER_MIN": "100000"}
    a, pa, up_a = cl.start("a", **fast)
    b, pb, up_b = cl.start("b", **fast)
    stop_flag = threading.Event()
    try:
        assert up_a and up_b
        owner = agent(cl, "owner_h", pa)
        assert owner.register()
        warm = f"bot_{uuid.uuid4().hex[:6]}"
        assert agent(cl, warm, pa).register()
        owner.send_relations("server", [{"type": "PERFORM", "subject": warm, "object": "read", "modality": "MAY"}])

        def hammer():
            w = agent(cl, warm, pb)
            while not stop_flag.is_set():
                try:
                    w.authorize("read", bind_key=False)
                except Exception:
                    pass
        threads = [threading.Thread(target=hammer, daemon=True) for _ in range(3)]
        for t in threads:
            t.start()
        late = []
        for i in range(20):
            name = f"bot_{uuid.uuid4().hex[:6]}"
            assert agent(cl, name, pa).register()
            owner.send_relations("server", [{"type": "PERFORM", "subject": name, "object": "read", "modality": "MAY"}])
            on_b = agent(cl, name, pb)
            assert on_b.authorize("read", bind_key=False)
            kind = ("rule", "stop", "revoke")[i % 3]
            if kind == "rule":
                owner.send_relations("server", [{"type": "PERFORM", "subject": name, "object": "read", "modality": "MUST_NOT"}])
            elif kind == "stop":
                owner.emergency_stop(f"agent:{name}", reason="rt4")
            else:
                owner.revoke_key(agent=name, reason="rt4")
            try:
                agent(cl, name, pb).authorize("read", bind_key=False)
                late.append((i, kind))
            except ActionDenied:
                pass
        assert late == [], late
    finally:
        stop_flag.set()
        stop(a, b)


def test_stop_and_single_use_mandate_hold_across_servers(cl):
    """Red team (2026-12-22) : un arret d'urgence pose sur A vaut sur B tout de
    suite ; un mandat a usage unique, presente a A et B en meme temps par
    plusieurs processus, ne donne qu'un jeton."""
    from amthe_llm_agent import ActionDenied
    a, pa, up_a = cl.start("a")
    b, pb, up_b = cl.start("b")
    try:
        assert up_a and up_b
        name = f"bot_{uuid.uuid4().hex[:6]}"
        owner, human = agent(cl, "owner_m", pa), agent(cl, "human_m", pa)
        assert owner.register() and human.register() and agent(cl, name, pa).register()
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
                                   str(cl.root / "keys" / f"{name}.key"), mid], stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, text=True) for i in range(12)]
        outs = [p.communicate(timeout=120)[0].strip() for p in procs]
        assert outs.count("allowed") == 1, outs
        assert set(outs) - {"allowed"} == {"denied mandate_used_up"}, outs
        # Arret d'urgence pose sur A : B refuse aussitot.
        assert agent(cl, name, pb).authorize("read", bind_key=False)
        owner.emergency_stop(f"agent:{name}", reason="test")
        with pytest.raises(ActionDenied) as e:
            agent(cl, name, pb).authorize("read", bind_key=False)
        assert "stop" in e.value.reason, e.value.reason
    finally:
        stop(a, b)


def test_one_request_id_sent_to_two_servers_at_once_gets_one_token(cl):
    """Red team 4 (2026-12-28) : le meme request_id envoye en meme temps a A
    et a B par douze processus. L'etape est prise sous le verrou d'ecriture
    de la base (`claim_step`) : un seul jeton, les autres `token_outstanding`."""
    a, pa, up_a = cl.start("a")
    b, pb, up_b = cl.start("b")
    try:
        assert up_a and up_b
        name = f"bot_{uuid.uuid4().hex[:6]}"
        owner = agent(cl, "owner_r", pa)
        assert owner.register() and agent(cl, name, pa).register()
        owner.send_relations("server", [{"type": "PERFORM", "subject": name, "object": "pay_invoice", "modality": "MAY"}])
        code = (
            "import sys; sys.path.insert(0, sys.argv[1])\n"
            "from amthe_llm_agent import AmtheAgent, ActionDenied\n"
            "a = AmtheAgent(sys.argv[2], port=int(sys.argv[3]), keyfile=sys.argv[4])\n"
            "try:\n"
            "    a.authorize('pay_invoice', amount=499, request_id='INV-RACE', bind_key=False); print('allowed')\n"
            "except ActionDenied as e:\n"
            "    print('denied', e.reason)\n"
        )
        procs = [subprocess.Popen([sys.executable, "-c", code, str(SDK), name, str((pa, pb)[i % 2]),
                                   str(cl.root / "keys" / f"{name}.key")], stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, text=True) for i in range(12)]
        outs = [p.communicate(timeout=120)[0].strip() for p in procs]
        assert outs.count("allowed") == 1, outs
        assert set(outs) - {"allowed"} == {"denied token_outstanding"}, outs
    finally:
        stop(a, b)


def test_a_crashed_server_frees_the_database(cl):
    """Red team (2026-12-22) : un serveur tue net (kill -9) ne garde pas la
    base : son verrou (fichier, ou session PostgreSQL) part avec lui."""
    a, _, up = cl.start("a", shared=False)
    assert up
    a.kill()
    a.wait(timeout=10)
    b, _, up_b = cl.start("b", shared=False)
    stop(b)
    assert up_b, "base liberee apres la mort du premier serveur"


def test_postgres_busy_writer_is_refused_not_waited_for(cl):
    """Red team (2026-12-22, PostgreSQL) : quelqu'un tient le verrou
    d'ecriture des serveurs plus longtemps que le delai (5 s). Une demande
    sous plafond est refusee (aucun jeton), pas mise en attente sans fin ; puis
    tout repart quand le verrou est rendu."""
    if cl.backend != "postgres":
        pytest.skip("PostgreSQL seulement")
    from amthe_llm_agent import ActionDenied
    a, pa, up = cl.start("a")
    try:
        assert up
        name = f"bot_{uuid.uuid4().hex[:6]}"
        owner = agent(cl, "owner_w", pa)
        assert owner.register() and agent(cl, name, pa).register()
        owner.send_relations("server", [{"type": "PERFORM", "subject": name, "object": "pay", "modality": "MAY",
                                         "amount_at_most": "100", "total_at_most": "150", "total_window_secs": "86400"}])
        psql = shutil.which("psql") or "/usr/lib/postgresql/16/bin/psql"
        holder = subprocess.Popen(
            [psql, PG_URL, "-q", "-c",
             f"BEGIN; SELECT pg_advisory_xact_lock(hashtext('{cl.schema}' || ':amthe_write')); "
             "SELECT pg_sleep(9); COMMIT;"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(1)
        t = time.time()
        outcome = None
        try:
            agent(cl, name, pa).authorize("pay", amount="10", bind_key=False)
            outcome = "allowed"
        except ActionDenied as e:
            outcome = e.reason
        except Exception as e:  # noqa: BLE001 -- connexion fermee : refus aussi
            outcome = type(e).__name__
        waited = time.time() - t
        holder.wait(timeout=30)
        assert outcome != "allowed", "jeton delivre sans le verrou d'ecriture"
        assert waited < 8.5, f"attente {waited:.1f}s : le delai de 5 s n'a pas joue"
        assert agent(cl, name, pa).authorize("pay", amount="10", bind_key=False), "repart apres"
    finally:
        stop(a)


def test_postgres_second_machine_with_its_own_key_refuses_to_start(cl):
    """Red team (2026-12-22, PostgreSQL) : une deuxieme machine sans la cle du
    serveur (elle en cree une autre) ne doit pas ecrire dans la chaine signee
    par la premiere : elle refuse de demarrer."""
    if cl.backend != "postgres":
        pytest.skip("PostgreSQL seulement")
    a, pa, up = cl.start("a")
    try:
        assert up
        owner = agent(cl, "owner_x", pa)
        assert owner.register()
        owner.send_relations("server", [{"type": "PERFORM", "subject": "x", "object": "read", "modality": "MAY"}])
    finally:
        stop(a)
    # Ni cle ni marqueur ; puis le marqueur copie, mais pas la cle.
    for machine, copy in (("c", []), ("d", ["amthe_adn.db.server_key.audit_since"])):
        other = cl.root / machine
        other.mkdir()
        for f in copy:
            shutil.copy2(cl.root / "a" / f, other / f)
        b, _, up_b = cl.start(machine)
        stop(b)
        log = "".join(p.read_text() for p in other.glob("server_*.log"))
        assert not up_b, f"machine {machine} sans la cle du serveur demarree"
        assert "demarrage refuse" in log or "Demarrage impossible" in log, log[-500:]


def test_postgres_tls_with_the_right_authority_only(cl):
    """TLS vers PostgreSQL (2026-12-22) : avec AMTHE_DATABASE_CA, la connexion
    est chiffree (vu par PostgreSQL, `pg_stat_ssl`) ; avec une autre autorite,
    le serveur refuse de demarrer. Lance seulement si AMTHE_TEST_PG_TLS_CA (et
    AMTHE_TEST_PG_OTHER_CA) designent les autorites d'un PostgreSQL en TLS."""
    ca, other = os.environ.get("AMTHE_TEST_PG_TLS_CA"), os.environ.get("AMTHE_TEST_PG_OTHER_CA")
    if cl.backend != "postgres" or not ca or not other:
        pytest.skip("PostgreSQL en TLS : AMTHE_TEST_PG_TLS_CA et AMTHE_TEST_PG_OTHER_CA requis")
    BASE["AMTHE_DATABASE_CA"] = ca
    try:
        a, pa, up = cl.start("a")
        try:
            assert up, "demarrage avec la bonne autorite"
            psql = shutil.which("psql") or "/usr/lib/postgresql/16/bin/psql"
            out = subprocess.run([psql, PG_URL, "-At", "-c",
                                  "SELECT s.ssl FROM pg_stat_ssl s JOIN pg_stat_activity a ON a.pid = s.pid "
                                  "WHERE a.application_name = '' AND a.backend_type = 'client backend' "
                                  "AND a.pid <> pg_backend_pid()"],
                                 capture_output=True, text=True, check=True).stdout.split()
            assert out and all(v == "t" for v in out), out
        finally:
            stop(a)
        BASE["AMTHE_DATABASE_CA"] = other
        b, _, up_b = cl.start("a")
        stop(b)
        assert not up_b, "demarrage avec une autre autorite"
    finally:
        BASE.pop("AMTHE_DATABASE_CA", None)


def test_per_minute_limits_count_across_servers(cl):
    """Compteurs par minute (2026-12-23) : un agent qui alterne entre A et B
    est arrete des que le TOTAL depasse AMTHE_ANOMALY_MAX_PER_MIN, et une
    rafale de refus repartie sur A et B donne UNE alerte, pas une par serveur.
    Avant, chaque serveur comptait seul : 2 fois la limite passait."""
    from amthe_llm_agent import ActionDenied
    limits = dict(AMTHE_ANOMALY_MAX_PER_MIN="6", AMTHE_ALERT_DENIALS_PER_MIN="4")
    a, pa, up_a = cl.start("a", **limits)
    b, pb, up_b = cl.start("b", **limits)
    try:
        assert up_a and up_b
        name = f"bot_{uuid.uuid4().hex[:6]}"
        owner = agent(cl, "owner_r", pa)
        assert owner.register() and agent(cl, name, pa).register()
        owner.send_relations("server", [{"type": "PERFORM", "subject": name, "object": "read", "modality": "MAY"}])
        outcomes = []
        for i in range(8):
            try:
                agent(cl, name, (pa, pb)[i % 2]).authorize("read", bind_key=False)
                outcomes.append("allowed")
            except ActionDenied as e:
                outcomes.append(e.reason)
        # 6 permises (3 par serveur), la 7e arrete l'agent sur les deux.
        assert outcomes[:6] == ["allowed"] * 6, outcomes
        assert all(o != "allowed" for o in outcomes[6:]), outcomes
        assert any("stop" in o for o in outcomes[6:]), outcomes
        # Rafale de refus d'un autre agent, sur A et B : une seule alerte.
        other = f"bot_{uuid.uuid4().hex[:6]}"
        assert agent(cl, other, pa).register()
        for i in range(10):
            with pytest.raises(ActionDenied):
                agent(cl, other, (pa, pb)[i % 2]).authorize("wipe_disk", bind_key=False)
    finally:
        stop(a, b)
    logs = "".join(p.read_text() for p in cl.root.rglob("server_*.log"))
    assert logs.count("denial spike") == 1, logs.count("denial spike")


def test_postgres_busy_database_does_not_stop_an_innocent_agent(cl):
    """Red team 3 (2026-12-23) : les compteurs par minute sont dans la base.
    Si elle est occupee (verrou d'ecriture tenu plus de 5 s), la demande est
    refusee, mais l'agent ne doit PAS etre arrete pour autant : un arret
    d'urgence est persistant et seul un auteur le leve. Une base lente ne
    doit pas permettre d'arreter n'importe quel agent."""
    if cl.backend != "postgres":
        pytest.skip("PostgreSQL seulement")
    from amthe_llm_agent import ActionDenied
    a, pa, up = cl.start("a", AMTHE_ANOMALY_MAX_PER_MIN="50")
    try:
        assert up
        name = f"bot_{uuid.uuid4().hex[:6]}"
        owner = agent(cl, "owner_x", pa)
        assert owner.register() and agent(cl, name, pa).register()
        owner.send_relations("server", [{"type": "PERFORM", "subject": name, "object": "read", "modality": "MAY"}])
        assert agent(cl, name, pa).authorize("read", bind_key=False)
        psql = shutil.which("psql") or "/usr/lib/postgresql/16/bin/psql"
        holder = subprocess.Popen(
            [psql, PG_URL, "-q", "-c",
             f"BEGIN; SELECT pg_advisory_xact_lock(hashtext('{cl.schema}' || ':amthe_write')); "
             "SELECT pg_sleep(8); COMMIT;"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(1)
        try:
            agent(cl, name, pa).authorize("read", bind_key=False)
            outcome = "allowed"
        except ActionDenied as e:
            outcome = e.reason
        except Exception as e:  # noqa: BLE001
            outcome = type(e).__name__
        holder.wait(timeout=30)
        assert outcome != "allowed", "decision sans le verrou d'ecriture"
        stops = subprocess.run([psql, PG_URL, "-At", "-c",
                                f"SELECT scope FROM {cl.schema}.emergency_stops"],
                               capture_output=True, text=True).stdout.split()
        assert f"agent:{name}" not in stops, f"agent arrete par une base occupee ({outcome})"
        assert agent(cl, name, pa).authorize("read", bind_key=False), "repart apres"
    finally:
        stop(a)


def _pg_restart():
    subprocess.run(os.environ["AMTHE_TEST_PG_RESTART"], shell=True, check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120)
    psql = shutil.which("psql") or "/usr/lib/postgresql/16/bin/psql"
    for _ in range(120):
        if subprocess.run([psql, PG_URL, "-Atc", "select 1"], capture_output=True).returncode == 0:
            return
        time.sleep(0.5)
    raise AssertionError("PostgreSQL ne repart pas")


def test_postgres_restart_recovers_and_keeps_the_lock(cl):
    """Panne de PostgreSQL (2026-12-23) : la base redemarre pendant que des
    agents demandent des autorisations.
    - aucune autorisation donnee sans son entree dans la chaine d'audit ;
    - le serveur repart tout seul (reconnexion), sans redemarrage ;
    - un serveur exclusif reprend son verrou : un second serveur exclusif
      ne peut pas demarrer apres la panne (le verrou PostgreSQL disparait
      avec la session). AMTHE_TEST_PG_RESTART : la commande qui redemarre
      la base de AMTHE_TEST_PG_URL."""
    if cl.backend != "postgres" or not os.environ.get("AMTHE_TEST_PG_RESTART"):
        pytest.skip("PostgreSQL et AMTHE_TEST_PG_RESTART requis")
    from amthe_llm_agent import ActionDenied
    a, pa, up = cl.start("a", shared=False)
    allowed, stop_flag = [], threading.Event()
    try:
        assert up
        name = f"bot_{uuid.uuid4().hex[:6]}"
        owner = agent(cl, "owner_p", pa)
        assert owner.register() and agent(cl, name, pa).register()
        owner.send_relations("server", [{"type": "PERFORM", "subject": name, "object": "read", "modality": "MAY"}])

        def load():
            while not stop_flag.is_set():
                try:
                    allowed.append(agent(cl, name, pa).authorize("read", bind_key=False).audit_hash)
                except (ActionDenied, OSError, ValueError, RuntimeError, ConnectionError):
                    time.sleep(0.05)
                except Exception:  # noqa: BLE001 -- refus sous toutes ses formes
                    time.sleep(0.05)

        ts = [threading.Thread(target=load) for _ in range(4)]
        for t in ts:
            t.start()
        time.sleep(1.5)
        before = len(allowed)
        _pg_restart()
        # Le serveur repart sans redemarrage.
        deadline, after = time.time() + 30, None
        while time.time() < deadline:
            if len(allowed) > before + 5:
                after = len(allowed)
                break
            time.sleep(0.5)
        stop_flag.set()
        for t in ts:
            t.join(30)
        assert after, f"aucune autorisation apres la panne ({len(allowed)} en tout, {before} avant)"
        # Un seul serveur exclusif apres la panne : soit A a repris son
        # verrou et B est refuse, soit B l'a pris avant lui (A reprend son
        # verrou au plus tard 2 s apres la panne) et A s'arrete (code 3).
        b, _, up_b = cl.start("b", shared=False)
        time.sleep(4)
        a_alive, b_alive = a.poll() is None, b.poll() is None
        stop(b)
        assert not (a_alive and b_alive), "deux serveurs exclusifs sur la meme base apres la panne"
        if up_b:
            assert a.returncode == 3, f"A devait s'arreter (code 3), code {a.returncode}"
    finally:
        stop_flag.set()
        stop(a)
    rows = cl.chain()
    assert [r[0] for r in rows] == list(range(len(rows))), "seq continus"
    for i, (_, _, parent) in enumerate(rows):
        assert parent == ("root" if i == 0 else rows[i - 1][1]), f"lien casse a seq={i}"
    hashes = {r[1] for r in rows}
    missing = [h for h in allowed if h not in hashes]
    assert not missing, f"{len(missing)} autorisation(s) sans entree d'audit"


def test_postgres_restart_during_a_cap_race_keeps_the_cap(cl):
    """Panne de PostgreSQL pendant une course sur un plafond cumule
    (2026-12-23) : deux serveurs partages, 16 processus, plafond de 150 par
    tranches de 10, la base redemarre au milieu. Au plus 15 jetons, chacun
    avec son entree dans une chaine d'audit continue."""
    if cl.backend != "postgres" or not os.environ.get("AMTHE_TEST_PG_RESTART"):
        pytest.skip("PostgreSQL et AMTHE_TEST_PG_RESTART requis")
    a, pa, up_a = cl.start("a")
    b, pb, up_b = cl.start("b")
    try:
        assert up_a and up_b
        name = f"bot_{uuid.uuid4().hex[:6]}"
        owner = agent(cl, "owner_q", pa)
        assert owner.register() and agent(cl, name, pa).register()
        owner.send_relations("server", [{"type": "PERFORM", "subject": name, "object": "pay", "modality": "MAY",
                                         "amount_at_most": "100", "total_at_most": "150", "total_window_secs": "86400"}])
        code = (
            "import sys, time; sys.path.insert(0, sys.argv[1])\n"
            "from amthe_llm_agent import AmtheAgent\n"
            "a = AmtheAgent(sys.argv[2], port=int(sys.argv[3]), keyfile=sys.argv[4])\n"
            "end = time.time() + 12\n"
            "while time.time() < end:\n"
            "    try:\n"
            "        print('allowed', a.authorize('pay', amount='10', bind_key=False).audit_hash, flush=True)\n"
            "    except Exception:\n"
            "        time.sleep(0.2)\n"
        )
        procs = [subprocess.Popen([sys.executable, "-c", code, str(SDK), name, str((pa, pb)[i % 2]),
                                   str(cl.root / "keys" / f"{name}.key")],
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True) for i in range(16)]
        time.sleep(0.3)
        _pg_restart()
        allowed = []
        for p in procs:
            out, _ = p.communicate(timeout=120)
            allowed += [l.split()[1] for l in out.splitlines() if l.startswith("allowed")]
        assert len(allowed) <= 15, f"{len(allowed)} jetons sur un plafond de 15"
    finally:
        stop(a, b)
    rows = cl.chain()
    assert [r[0] for r in rows] == list(range(len(rows))), "seq continus"
    for i, (_, _, parent) in enumerate(rows):
        assert parent == ("root" if i == 0 else rows[i - 1][1]), f"lien casse a seq={i}"
    hashes = {r[1] for r in rows}
    assert not [h for h in allowed if h not in hashes], "jeton sans entree d'audit"
