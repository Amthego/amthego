#!/usr/bin/env python3
"""test_amthego_quick.py -- `amthego.start()` et le telechargement du serveur
(2026-12-14).

Les tests de `amthe_bin` n'utilisent pas le reseau (telechargement simule).
Les tests en direct sautent si target/debug/amthe_parser n'est pas compile.
"""
import contextlib
import hashlib
import io
import sys
import tarfile
import zipfile
from pathlib import Path

import pytest

SDK = Path(__file__).resolve().parent
BINARY = SDK.parent.parent / "target" / "debug" / "amthe_parser"
sys.path.insert(0, str(SDK))

import amthe_bin  # noqa: E402
import amthego  # noqa: E402


# ---------------------------------------------------------------- amthe_bin
def test_platform_tags():
    assert amthe_bin.platform_tag("Linux", "x86_64") == ("linux-x86_64", "tar.gz")
    assert amthe_bin.platform_tag("Darwin", "arm64") == ("macos-arm64", "tar.gz")
    assert amthe_bin.platform_tag("Windows", "AMD64") == ("windows-x86_64", "zip")
    assert amthe_bin.platform_tag("Linux", "aarch64") == ("linux-arm64", "tar.gz")
    assert amthe_bin.platform_tag("Darwin", "x86_64") == ("macos-x86_64", "tar.gz")
    assert amthe_bin.platform_tag("Windows", "ARM64") is None     # pas publie
    assert amthe_bin.platform_tag("FreeBSD", "amd64") is None


def _tar(files):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            t.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def _fake_release(monkeypatch, archive, sums_name=None, sha=None):
    name = f"amthe_parser-9.9.9-linux-x86_64.tar.gz"
    sha = sha or hashlib.sha256(archive).hexdigest()
    sums = f"{sha}  {sums_name or name}\n".encode()
    seen = []

    def fetch(url, limit=None):
        seen.append(url)
        if url.endswith(".sigstore.json"):
            return b"{}"
        return sums if url.endswith("SHA256SUMS") else archive
    monkeypatch.setattr(amthe_bin, "_fetch", fetch)
    monkeypatch.setattr(amthe_bin, "_which_cosign", lambda: None)
    monkeypatch.delenv("AMTHE_SIGSTORE", raising=False)
    monkeypatch.setattr(amthe_bin, "platform_tag", lambda *a: ("linux-x86_64", "tar.gz"))
    monkeypatch.setattr(amthe_bin, "EXE", "amthe_parser")
    return seen


def test_download_verifies_and_installs_only_the_binary(monkeypatch, tmp_path):
    monkeypatch.setenv("AMTHEGO_HOME", str(tmp_path))
    archive = _tar({"amthe_parser-9.9.9-linux-x86_64/README.md": b"doc",
                    "amthe_parser-9.9.9-linux-x86_64/amthe_parser": b"#!binaire"})
    seen = _fake_release(monkeypatch, archive)
    path = amthe_bin.download("9.9.9", quiet=True)
    assert path == tmp_path / "bin" / "9.9.9" / "amthe_parser"
    assert path.read_bytes() == b"#!binaire"
    assert [p.name for p in path.parent.iterdir()] == ["amthe_parser"], "rien d'autre de l'archive"
    assert all(u.startswith("https://github.com/Amthego/amthego/releases/download/v9.9.9/")
               for u in seen)


def test_a_corrupted_archive_is_refused(monkeypatch, tmp_path):
    monkeypatch.setenv("AMTHEGO_HOME", str(tmp_path))
    archive = _tar({"x/amthe_parser": b"#!binaire"})
    _fake_release(monkeypatch, archive, sha="0" * 64)
    with pytest.raises(amthe_bin.BinaryError, match="checksum"):
        amthe_bin.download("9.9.9", quiet=True)
    assert not (tmp_path / "bin" / "9.9.9" / "amthe_parser").exists()


def test_an_archive_missing_from_sha256sums_is_refused(monkeypatch, tmp_path):
    monkeypatch.setenv("AMTHEGO_HOME", str(tmp_path))
    _fake_release(monkeypatch, _tar({"x/amthe_parser": b"b"}), sums_name="autre.tar.gz")
    with pytest.raises(amthe_bin.BinaryError, match="missing from SHA256SUMS"):
        amthe_bin.download("9.9.9", quiet=True)


def test_zip_extraction(monkeypatch):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("d/LICENSE", "l")
        z.writestr("d/amthe_parser.exe", "exe")
    monkeypatch.setattr(amthe_bin, "EXE", "amthe_parser.exe")
    assert amthe_bin._extract(buf.getvalue(), "zip") == b"exe"


def test_no_download_when_forbidden(monkeypatch):
    monkeypatch.setenv("AMTHE_NO_DOWNLOAD", "1")
    with pytest.raises(amthe_bin.BinaryError, match="AMTHE_NO_DOWNLOAD"):
        amthe_bin.download("9.9.9", quiet=True)


def test_version_override(monkeypatch):
    monkeypatch.setenv("AMTHE_SERVER_VERSION", "v1.2.3")
    assert amthe_bin.package_version() == "1.2.3"


# ---------------------------------------------------------------- regles
def test_rules_without_subject_target_the_gate_agent():
    rels = amthego.relations("""
        # commentaire
        MAY pay <=500 total<=2000 window=86400
        other MUST_NOT pay
    """, "bot")
    assert rels[0]["subject"] == "bot" and rels[0]["object"] == "pay"
    assert rels[0]["amount_at_most"] == "500" and rels[0]["total_at_most"] == "2000"
    assert rels[1]["subject"] == "other" and rels[1]["modality"] == "MUST_NOT"
    assert amthego.relations([{"type": "PERFORM", "amount_at_most": 5}], "bot")[0]["amount_at_most"] == "5"


# ---------------------------------------------------------------- en direct
@pytest.fixture
def live(monkeypatch, tmp_path):
    if not BINARY.exists():
        pytest.skip("cargo build --bin amthe_parser requis")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))       # cles des agents ici seulement
    monkeypatch.setenv("AMTHE_NO_DOWNLOAD", "1")
    gates = []

    def start(rules, **kw):
        g = amthego.start(rules, home=tmp_path / "app", binary=str(BINARY), **kw)
        gates.append(g)
        return g
    yield start
    for g in gates:
        g.stop()


RULES = """
    MAY pay_invoice <=50000
    MUST_NOT pay_invoice total>60000 window=86400 total_per=payee
"""


def test_split_payments_to_one_payee_hit_the_cap(live):
    gate = live(RULES)

    @gate.guard(amount_arg="amount")
    def pay_invoice(payee: str, amount: int):
        return f"{amount}->{payee}"

    assert pay_invoice("rohan@okaxis", 45000) == "45000->rohan@okaxis"
    with pytest.raises(amthego.Denied):
        pay_invoice("Rohan@OkAxis ", 39000)          # meme beneficiaire, autre ecriture
    assert pay_invoice("priya@okicici", 30000) == "30000->priya@okicici"
    assert gate.home.joinpath(".gitignore").read_text().strip().endswith("*"), "cle privee hors de git"
    with pytest.raises(amthego.Denied):
        pay_invoice("priya@okicici", 80000)          # au-dela du plafond par appel


def test_a_refusal_names_the_rule_as_written(live):
    """Un refus dit quelle regle, telle qu'on l'a ecrite (2026-12-19)."""
    from amthe_connect import refusal_message
    gate = live(RULES)

    @gate.guard(amount_arg="amount")
    def pay_invoice(payee: str, amount: int):
        return "ok"

    with pytest.raises(amthego.Denied) as e:
        pay_invoice("acme", 55000)                    # au-dela de la permission, sous le total
    assert e.value.reason == "conditions_not_met"
    assert e.value.rule_text.startswith("MAY pay_invoice <=50000"), e.value.rule_text
    assert 'rule "MAY pay_invoice <=50000' in refusal_message(e.value)
    assert pay_invoice("acme", 45000) == "ok"
    with pytest.raises(amthego.Denied) as e:
        pay_invoice("acme", 20000)                    # total du beneficiaire depasse
    assert (e.value.reason, e.value.rule) == ("forbidden", "MUST_NOT")
    assert e.value.rule_text == "MUST_NOT pay_invoice total>60000 window=86400 total_per=payee", e.value.rule_text

    @gate.guard()
    def delete_everything():
        return "supprime"

    with pytest.raises(amthego.Denied) as e:
        delete_everything()
    assert e.value.rule_text is None                  # aucune regle : rien a citer


def test_numeric_spellings_of_one_payee_share_one_cap(live):
    """Audit « Break Amthego » (2026-12-18, V2) : 7, 7.0, "07" et "+7" etaient
    quatre fournisseurs, chacun avec son plafond. 1996 passaient pour un
    plafond de 1000 par fournisseur."""
    gate = live(amthego.limits("pay_invoice", per_call=500, per_day=5000, per_payee_per_day=1000,
                               payee_arg="supplier_id"))

    @gate.guard(amount_arg="amount")
    def pay_invoice(supplier_id, amount: int):
        return "ok"

    passed = 0
    for sid in (7, 7.0, "7", "07", "+7", "7.0", "7e0", "007", "70e-1"):
        try:
            passed += pay_invoice(sid, 499) == "ok"
        except amthego.Denied:
            pass
    assert passed == 2, f"{passed} paiements de 499 au fournisseur 7, plafond 1000"
    assert pay_invoice(70, 499) == "ok"              # un autre fournisseur garde son plafond


def test_an_action_without_rule_is_refused(live):
    gate = live(RULES)

    @gate.guard()
    def delete_everything():
        return "supprime"

    with pytest.raises(amthego.Denied):
        delete_everything()


def test_totals_survive_a_restart_and_changed_rules_are_refused(live):
    gate = live(RULES)

    @gate.guard(amount_arg="amount")
    def pay_invoice(payee: str, amount: int):
        return "ok"

    assert pay_invoice("acme", 45000) == "ok"
    gate.stop()
    gate = live(RULES)                                # memes regles : meme base

    @gate.guard(amount_arg="amount")
    def pay_invoice(payee: str, amount: int):         # noqa: F811
        return "ok"

    with pytest.raises(amthego.Denied):
        pay_invoice("acme", 39000)                   # 45 000 deja comptes avant le redemarrage
    gate.stop()
    with pytest.raises(amthego.RulesChanged):
        live("MAY pay_invoice <=1000000")
    with pytest.warns(amthego.SplitRisk, match="pay_invoice"):
        gate = live("MAY pay_invoice <=1000000", reset=True)

    @gate.guard(amount_arg="amount")
    def pay_invoice(payee: str, amount: int):         # noqa: F811
        return "ok"

    assert pay_invoice("acme", 90000) == "ok"


def test_unreadable_rules_say_why(live):
    with pytest.raises(ValueError, match="rules refused by the server"):
        live("MAY pay_invoice total_per=payee")       # total_per sans total : illisible


def test_an_unreadable_rule_names_its_own_line_in_english():
    import amthe_compact
    rules = "MAY pay_invoice <=500\n\n# comment\nMAY pay_invoice under 500"
    with pytest.raises(amthe_compact.CompactError, match=r"rule on line 4 cannot be read: 'MAY pay_invoice under 500'"):
        amthego.relations(rules, "bot")
    with pytest.raises(amthe_compact.CompactError, match=r"A rule is \[agent\] MAY\|MUST_NOT <action>"):
        amthego.relations("pay_invoice <=500", "bot")


def test_split_risk_is_reported_without_a_server():
    import amthe_local
    rels = amthego.relations("MAY pay_invoice <=500\nMAY read_order", "bot")
    risks = amthe_local.split_risks(rels)
    assert len(risks) == 1 and risks[0].startswith("pay_invoice")
    rels = amthego.relations("MAY pay_invoice <=500\nMUST_NOT pay_invoice total>2000 window=86400 total_scope=all", "bot")
    assert amthe_local.split_risks(rels) == []
    assert amthe_local.conditions({"total_scope": "all", "total_above": "1"})["invalid"] == []
    assert amthe_local.conditions({"total_scope": "team", "total_above": "1"})["invalid"]


# ---------------------------------------------------------------- limites pretes
def test_limits_writes_the_rules():
    text = amthego.limits("pay_invoice", per_call=500, per_day=2000, per_payee_per_day=1000,
                          payee_arg="supplier_id", calls_per_hour=20, all_agents_per_day=10_000)
    assert text.splitlines() == [
        "MAY pay_invoice <=500 total<=2000 window=86400 count_at_most=20 count_window_secs=3600",
        "MUST_NOT pay_invoice total>1000 window=86400 total_per=supplier_id",
        "MUST_NOT pay_invoice total>10000 window=86400 total_scope=all",
    ]
    rels = amthego.relations(text, "bot")
    assert [r["modality"] for r in rels] == ["MAY", "MUST_NOT", "MUST_NOT"]
    assert rels[1]["total_per"] == "supplier_id" and rels[2]["total_scope"] == "all"
    import amthe_local
    assert amthe_local.split_risks(rels) == []
    assert amthego.limits("refund", per_call=99.5, agent="support") == "support MAY refund <=99.5"
    assert amthe_local.split_risks(amthego.relations(amthego.limits("refund", per_call=50), "bot"))


@pytest.mark.parametrize("kw", [
    {"per_call": 0}, {"per_call": -5}, {"per_call": "500"}, {"per_call": True}, {"per_call": float("nan")},
    {"per_call": 5, "per_payee_per_day": 10}, {"per_call": 5, "payee_arg": "to"},
    {"per_call": 5, "per_payee_per_day": 10, "payee_arg": "to x"},
    {"per_call": 5, "calls_per_hour": 2.5}, {"per_call": 5, "window": 0},
])
def test_limits_refuses_bad_values(kw):
    with pytest.raises(ValueError):
        amthego.limits("pay", **kw)
    with pytest.raises(ValueError):
        amthego.limits("pay invoice", per_call=5)


def test_limits_hold_on_a_live_server(live):
    gate = live(amthego.limits("pay_invoice", per_call=500, per_day=1200, per_payee_per_day=600,
                               payee_arg="payee", calls_per_hour=4, all_agents_per_day=1100))

    @gate.guard(amount_arg="amount")
    def pay_invoice(payee: str, amount: int):
        return "ok"

    with pytest.raises(amthego.Denied):
        pay_invoice("a", 501)                        # au-dela du plafond par appel
    assert pay_invoice("a", 400) == "ok"
    with pytest.raises(amthego.Denied):
        pay_invoice("a", 300)                        # 700 pour le meme beneficiaire > 600
    assert pay_invoice("b", 500) == "ok"
    with pytest.raises(amthego.Denied):
        pay_invoice("c", 300)                        # 1200 au total, > budget commun de 1100
    assert pay_invoice("c", 100) == "ok"             # 1000 : sous tous les plafonds
    assert pay_invoice("d", 1) == "ok"               # 4e appel accepte (les refus ne comptent pas)
    with pytest.raises(amthego.Denied):
        pay_invoice("e", 1)                          # quota de 4 appels par heure atteint


def _raw_consume(port, audit_hash, proof=None):
    import re
    import secrets
    import socket
    extra = f", token_proof={proof}" if proof is not None else ""
    text = ("#!AMTHE v5.0.0 MODE=A\nMETA [encoder=x, produced_by=x]\nINTENT_PAYLOAD [purpose=token_status, sender=x, "
            f"receiver=server, audit_hash={audit_hash}, nonce={secrets.token_hex(8)}, consume=true{extra}]\n---END---\n")
    with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
        s.sendall(text.encode())
        buf = b""
        while b"---END---" not in buf:
            chunk = s.recv(4096)
            if not chunk:
                break
            buf += chunk
    return re.search(r"INTENT_PAYLOAD.*?[ ,]status=(\w+)", buf.decode()).group(1)


def test_a_token_cannot_be_burned_with_its_audit_hash_alone(live):
    """Audit 2 (2026-12-18) : `consume=true` avec le seul audit_hash (il figure
    dans le journal d'audit) marquait le jeton utilise ; le vrai systeme vise
    le refusait ensuite (`already_used`). Il faut maintenant l'empreinte de la
    signature du jeton."""
    from amthe_guard import AmtheGuard, consume_proof
    gate = live("MAY pay <=100 total<=1000 window=86400")
    token = gate.authorize("pay", 10, {"amount": 10})
    assert _raw_consume(gate.port, token.audit_hash) == "proof_required"
    assert _raw_consume(gate.port, token.audit_hash, "0" * 64) == "proof_required"
    guard = AmtheGuard(gate.server_key, require_proof=False, online=("127.0.0.1", gate.port))
    assert guard.run(token, "pay", lambda: "paid", agent="agent", amount="10", call_args={"amount": 10}) == "paid"
    assert _raw_consume(gate.port, token.audit_hash, consume_proof(token.signature)) == "used"


def test_start_guards_are_single_use_across_processes(live):
    """Audit 2 (2026-12-18) : le garde de start() consomme aussi chaque jeton
    aupres du serveur. Un autre garde (autre processus, ou apres redemarrage,
    registre local vide) refuse donc un jeton deja execute."""
    from amthe_guard import AmtheGuard, Unauthorized
    gate = live("MAY pay <=100 total<=1000 window=86400")
    assert gate._connector.guard.online == ("127.0.0.1", gate.port)
    token = gate.authorize("pay", 10, {"amount": 10})
    run = dict(agent="agent", amount="10", call_args={"amount": 10})
    assert gate._connector.guard.run(token, "pay", lambda: "paid", **run) == "paid"
    other = AmtheGuard(gate.server_key, require_proof=False, online=("127.0.0.1", gate.port))
    with pytest.raises(Unauthorized, match="used"):
        other.run(token, "pay", lambda: "paid twice", **run)


def _try_publish(gate, name, keyfile, rule):
    import amthe_llm_agent as m
    with contextlib.redirect_stdout(io.StringIO()):
        intruder = m.AmtheAgent(name, "none", host="127.0.0.1", port=gate.port, keyfile=keyfile)
        intruder.register()
        try:
            intruder.publish_policy([rule], gate.server_key)
        except Exception:
            pass


def test_another_projects_key_cannot_change_the_rules(monkeypatch, tmp_path):
    """L1 (red-team 2026-12-18) : la cle d'auteur etait la meme pour tous les
    projets (~/.amthe/agent_amthego_owner.key). Qui la lisait publiait
    `MAY delete_all` dans le serveur de n'importe quel projet."""
    if not BINARY.exists():
        pytest.skip("cargo build --bin amthe_parser requis")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("AMTHE_NO_DOWNLOAD", "1")
    a = amthego.start("MAY pay <=10", home=tmp_path / "a", binary=str(BINARY))
    b = amthego.start("MAY pay <=10", home=tmp_path / "b", binary=str(BINARY))
    try:
        assert a.owner != b.owner and (tmp_path / "a/data/owner.key").is_file()
        assert not (tmp_path / "home/.amthe/agent_amthego_owner.key").exists()
        rule = {"type": "PERFORM", "subject": "agent", "object": "delete_all", "modality": "MAY"}
        _try_publish(b, a.owner, tmp_path / "a/data/owner.key", rule)      # la cle d'un autre projet
        _try_publish(b, "amthego_owner", None, rule)                       # l'ancienne cle partagee
        with pytest.raises(amthego.Denied):
            b.authorize("delete_all")
        assert b.authorize("pay", 5)
    finally:
        a.stop()
        b.stop()


def test_a_project_from_before_gets_its_own_author(monkeypatch, tmp_path):
    """Un projet cree avant (sans data/owner.id) : au demarrage, ses regles sont
    republiees sous un auteur propre au projet, et l'ancien auteur ne compte
    plus. Les totaux sont conserves."""
    if not BINARY.exists():
        pytest.skip("cargo build --bin amthe_parser requis")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("AMTHE_NO_DOWNLOAD", "1")
    rules = "MAY pay <=100 total<=150 window=86400"
    g = amthego.start(rules, home=tmp_path / "app", binary=str(BINARY))
    g.authorize("pay", 100)
    old_name, old_key = g.owner, tmp_path / "old.key"
    (tmp_path / "app/data/owner.key").rename(old_key)
    (tmp_path / "app/data/owner.id").unlink()
    g.stop()
    g = amthego.start(rules, home=tmp_path / "app", binary=str(BINARY))
    try:
        assert g.owner != old_name
        with pytest.raises(amthego.Denied):
            g.authorize("pay", 100)                      # 100 + 100 > 150 : total conserve
        assert g.authorize("pay", 50)
        _try_publish(g, old_name, old_key, {"type": "PERFORM", "subject": "agent", "object": "delete_all",
                                            "modality": "MAY"})
        with pytest.raises(amthego.Denied):
            g.authorize("delete_all")
    finally:
        g.stop()


# -- Signature Sigstore de SHA256SUMS (2026-12-22) ------------------------------

def _fake_cosign(tmp_path, code):
    """Un faux cosign qui note ses arguments et rend `code`."""
    log = tmp_path / "cosign.args"
    exe = tmp_path / "cosign"
    exe.write_text(f"#!/bin/sh\nprintf '%s\\n' \"$@\" > {log}\necho 'refused by fake cosign' >&2\nexit {code}\n")
    exe.chmod(0o755)
    return str(exe), log


@pytest.mark.parametrize("code", [0, 1])
def test_download_checks_the_sigstore_signature_with_cosign(monkeypatch, tmp_path, code):
    monkeypatch.setenv("AMTHEGO_HOME", str(tmp_path))
    seen = _fake_release(monkeypatch, _tar({"x/amthe_parser": b"b"}))
    exe, log = _fake_cosign(tmp_path, code)
    monkeypatch.setattr(amthe_bin, "_which_cosign", lambda: exe)
    if code:
        with pytest.raises(amthe_bin.BinaryError, match="Sigstore signature of SHA256SUMS refused: refused by fake cosign"):
            amthe_bin.download("9.9.9", quiet=True)
        assert not (tmp_path / "bin" / "9.9.9" / "amthe_parser").exists()
    else:
        amthe_bin.download("9.9.9", quiet=True)
    args = log.read_text().splitlines()
    assert args[0] == "verify-blob"
    ident = args[args.index("--certificate-identity-regexp") + 1]
    assert ident == r"^https://github\.com/Amthego/amthego/\.github/workflows/release\.yml@refs/tags/v9\.9\.9$"
    assert args[args.index("--certificate-oidc-issuer") + 1] == "https://token.actions.githubusercontent.com"
    assert any(u.endswith("/v9.9.9/SHA256SUMS.sigstore.json") for u in seen)
    import re
    assert re.match(ident, "https://github.com/Amthego/amthego/.github/workflows/release.yml@refs/tags/v9.9.9")
    for other in ("https://github.com/mallory/amthego/.github/workflows/release.yml@refs/tags/v9.9.9",
                  "https://github.com/Amthego/amthego/.github/workflows/other.yml@refs/tags/v9.9.9",
                  "https://github.com/Amthego/amthego/.github/workflows/release.yml@refs/heads/main",
                  "https://github.com/Amthego/amthego/.github/workflows/release.yml@refs/tags/v9.9.90"):
        assert not re.match(ident, other), other


def test_a_signed_era_release_without_signature_is_refused(monkeypatch, tmp_path):
    monkeypatch.setenv("AMTHEGO_HOME", str(tmp_path))
    archive = _tar({"x/amthe_parser": b"b"})
    sums = f"{hashlib.sha256(archive).hexdigest()}  amthe_parser-9.9.9-linux-x86_64.tar.gz\n".encode()

    def fetch(url, limit=None):
        if url.endswith(".sigstore.json"):
            raise amthe_bin.BinaryError(f"{url} not found")
        return sums if url.endswith("SHA256SUMS") else archive
    _fake_release(monkeypatch, archive)
    monkeypatch.setattr(amthe_bin, "_fetch", fetch)
    with pytest.raises(amthe_bin.BinaryError, match="no Sigstore signature"):
        amthe_bin.download("9.9.9", quiet=True)
    # Avant 0.2.18, pas de signature publiee : SHA256SUMS seul, sauf `require`.
    sums_old = sums.replace(b"9.9.9", b"0.2.17")
    monkeypatch.setattr(amthe_bin, "_fetch", lambda url, limit=None: (_ for _ in ()).throw(amthe_bin.BinaryError("404"))
                        if url.endswith(".sigstore.json") else (sums_old if url.endswith("SHA256SUMS") else archive))
    amthe_bin.download("0.2.17", quiet=True)
    monkeypatch.setenv("AMTHE_SIGSTORE", "require")
    with pytest.raises(amthe_bin.BinaryError, match="no Sigstore signature"):
        amthe_bin.download("0.2.17", quiet=True)
    monkeypatch.setenv("AMTHE_SIGSTORE", "off")
    _fake_release(monkeypatch, archive)
    monkeypatch.setenv("AMTHE_SIGSTORE", "off")
    monkeypatch.setattr(amthe_bin, "_fetch", fetch)
    amthe_bin.download("9.9.9", quiet=True)


def test_require_without_cosign_is_refused_and_auto_warns(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("AMTHEGO_HOME", str(tmp_path))
    _fake_release(monkeypatch, _tar({"x/amthe_parser": b"b"}))
    amthe_bin.download("9.9.9", quiet=False)
    assert "cosign not found" in capsys.readouterr().err
    monkeypatch.setenv("AMTHE_SIGSTORE", "require")
    with pytest.raises(amthe_bin.BinaryError, match="cosign not found"):
        amthe_bin.download("9.9.9", quiet=True)
    monkeypatch.setenv("AMTHE_SIGSTORE", "maybe")
    with pytest.raises(amthe_bin.BinaryError, match="auto, require or off"):
        amthe_bin.download("9.9.9", quiet=True)
