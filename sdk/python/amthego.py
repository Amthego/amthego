#!/usr/bin/env python3
"""
amthego.py -- Amthego en trois lignes (2026-12-14).

    pip install amthego

    import amthego

    gate = amthego.start('''
        MAY pay_invoice <=500 total<=2000 window=86400
        MUST_NOT pay_invoice total>1000 window=86400 total_per=supplier_id
    ''')

    @gate.guard(amount_arg="amount")
    def pay_invoice(supplier_id: str, amount: float):
        ...                                   # ne s'execute qu'avec un jeton valide

    pay_invoice("acme", 450)                  # ok
    pay_invoice("acme", 600)                  # amthego.Denied : au-dela de 500

`start()` fait ce qui demandait avant cinq etapes a la main :
  1. trouve le serveur, ou le telecharge une fois (amthe_bin.py) ;
  2. le demarre en local (127.0.0.1, ports libres), avec sa base dans
     `./.amthego/` : les totaux survivent a un redemarrage de l'application ;
  3. cree les cles de l'auteur des regles et de l'agent ;
  4. publie les regles, signees par l'auteur, avec recu du serveur verifie ;
  5. rend une porte (`Gate`) dont `guard` protege une fonction : avant chaque
     appel, un jeton signe par le serveur, lie aux arguments exacts, verifie
     et consomme ici meme, a usage unique.

Reglages surs par defaut : une action sans regle est REFUSEE
(AMTHE_ACTION_DEFAULT=deny), et seul l'auteur de `start()` fait les regles
(AMTHE_POLICY_AUTHORS). Toute erreur refuse (serveur arrete, jeton invalide).

Regles : une par ligne, en AMTHE compact. Une ligne qui commence par la
modalite (`MAY`, `MUST_NOT`...) vise l'agent de la porte ; sinon le premier
mot nomme l'agent. Conditions : `<=X`, `>X` (montant de l'appel),
`total<=X`, `total>X`, `window=N` (total sur N secondes), `total_per=<arg>`
(total par valeur d'un argument, tous agents), `count_at_most=N`,
`count_window_secs=N`... (docs/PLAFONDS_CUMULES_SPEC.md). Une liste de
relations (dictionnaires) est aussi acceptee.

Changer les regles : `start()` refuse de demarrer si elles different de
celles de la base (RulesChanged). D'anciennes regles resteraient en
vigueur a cote des nouvelles. `start(..., reset=True)` repart d'une base
vide (les totaux aussi) ; pour un serveur partage et durable, utilisez
`amthe serve` et `amthe policy apply`.

Ce que ce mode ne fait pas : le serveur tourne dans le meme compte que
l'application. Il protege contre un modele manipule (injection), pas contre
un code qui aurait les droits de modifier `./.amthego/`. Pour une vraie
separation : `amthe serve` sous un autre utilisateur, ou sur une autre
machine.
"""
import atexit
import contextlib
import hashlib
import io
import json
import os
import secrets
import re
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

SDK = Path(__file__).resolve().parent
sys.path.insert(0, str(SDK))

from amthe_llm_agent import ActionDenied, ApprovalRequired  # noqa: E402

Denied = ActionDenied
__all__ = ["start", "limits", "Gate", "Denied", "ApprovalRequired", "RulesChanged"]

OWNER = "amthego_owner"
MODALITIES = ("MUST", "MUST_NOT", "MAY", "REQUIRE", "FORBID", "PERMIT")


class RulesChanged(RuntimeError):
    pass


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def relations(rules, agent):
    """Les regles en relations AMTHE (liste de dictionnaires de chaines)."""
    if rules is None:
        return []
    if isinstance(rules, (list, tuple)):
        if not all(isinstance(r, dict) for r in rules):
            raise ValueError("rules: a text, or a list of relations (dicts)")
        return [{k: str(v) for k, v in r.items()} for r in rules]
    import amthe_compact
    lines = []
    for n, raw in enumerate(str(rules).splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.split()[0] in MODALITIES:
            line = f"{agent} {line}"
        lines.append((n, raw.strip(), line))
    if not lines:
        return []
    try:
        return amthe_compact.decode("\n".join(line for _, _, line in lines))
    except amthe_compact.CompactError as e:
        # Dire QUELLE ligne de l'utilisateur, en anglais, avec la forme attendue
        # (le detail du module compact reste tel quel).
        for n, shown, line in lines:
            try:
                amthe_compact.decode(line)
            except amthe_compact.CompactError as one:
                raise amthe_compact.CompactError(
                    f"rule on line {n} cannot be read: {shown!r} ({_detail(one)}). {RULE_FORM}") from None
        raise amthe_compact.CompactError(f"rules cannot be read ({_detail(e)}). {RULE_FORM}") from None


RULE_FORM = ("A rule is [agent] MAY|MUST_NOT <action> followed by conditions such as <=500, >100, "
             "total<=2000 window=86400, total_per=<argument>, count_at_most=20 count_window_secs=3600 "
             "(docs/PLAFONDS_CUMULES_SPEC.md).")


def _detail(e):
    return re.sub(r"^line \d+: ", "", str(e))


def _fingerprint(rels):
    canon = json.dumps(rels, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canon.encode()).hexdigest()


class Gate:
    """Un serveur AMTHE local et l'agent qui lui demande ses autorisations."""

    def __init__(self, home, agent, binary, rels, reset=False):
        self.home = Path(home).resolve()
        self.agent = agent
        self.data = self.home / "data"
        stamp = self.home / "rules.sha256"
        want = _fingerprint(rels)
        if reset and self.home.exists():
            shutil.rmtree(self.data, ignore_errors=True)
            stamp.unlink(missing_ok=True)
        have = stamp.read_text().strip() if stamp.is_file() else None
        if have is not None and have != want:
            raise RulesChanged(
                f"the rules differ from those already in {self.data}: the old rules would stay in force next to the new ones. "
                "amthego.start(..., reset=True) starts from an empty database (totals included).")
        self.data.mkdir(parents=True, exist_ok=True)
        # Auteur des regles PROPRE A CE PROJET (L1, red-team 2026-12-18) : avant,
        # tous les projets partageaient `amthego_owner` et sa cle dans
        # ~/.amthe ; qui la lisait pouvait publier des regles dans le serveur
        # de n'importe quel projet. Le nom et la cle vivent maintenant dans
        # data/, et seul ce nom est auteur pour ce serveur. Un projet cree
        # avant : ses regles sont republiees sous le nouvel auteur (celles de
        # l'ancien ne comptent plus), totaux conserves.
        id_file = self.data / "owner.id"
        migrate = have is not None and not id_file.is_file()
        if not id_file.is_file():
            id_file.write_text(secrets.token_hex(8) + "\n")
        self.owner = f"{OWNER}_{id_file.read_text().strip()}"
        self._owner_key = self.data / "owner.key"
        # La base contient la cle PRIVEE du serveur : jamais dans git.
        ignore = self.home / ".gitignore"
        if not ignore.exists():
            ignore.write_text("# cree par amthego : cle privee du serveur et base, a ne pas versionner\n*\n")
        self.port, self.rest_port = _free_port(), _free_port()
        self._start_server(binary)
        try:
            self.server_key = (self.data / "amthe_adn.db.server_key.pub").read_text().strip()
            if have is None or migrate:
                if rels:
                    self._publish(rels)
                stamp.write_text(want + "\n")
            from amthe_connect import Connector
            # En ligne par defaut (audit 2, 2026-12-18) : chaque jeton est aussi
            # consomme aupres du serveur, donc a usage unique entre processus et
            # apres un redemarrage, et un arret d'urgence vaut aussi pour les
            # jetons deja emis. Le serveur est local : c'est un aller-retour.
            self._connector = Connector(agent=agent, server_key=self.server_key, host="127.0.0.1", port=self.port,
                                        online=("127.0.0.1", self.port))
        except BaseException:
            self.stop()
            raise
        atexit.register(self.stop)

    # -- serveur ----------------------------------------------------------
    def _start_server(self, binary):
        env = {k: v for k, v in os.environ.items() if not k.startswith("AMTHE_")}
        env.update({
            "AMTHE_PORT": str(self.port), "AMTHE_REST_PORT": str(self.rest_port),
            "AMTHE_BIND_HOST": "127.0.0.1",
            "AMTHE_POLICY_AUTHORS": self.owner,     # seul l'auteur de CE projet fait les regles
            "AMTHE_ACTION_DEFAULT": "deny",         # une action sans regle est refusee
            "AMTHE_KB_VERIFY": "off",
        })
        self._log = open(self.home / "server.log", "a")
        self._proc = subprocess.Popen([str(binary)], cwd=self.data, env=env,
                                      stdout=self._log, stderr=subprocess.STDOUT)
        for _ in range(240):
            if self._proc.poll() is not None:
                self._log.close()
                raise RuntimeError(f"the AMTHE server stopped (code {self._proc.returncode}); "
                                   f"see {self.home / 'server.log'}")
            try:
                socket.create_connection(("127.0.0.1", self.port), timeout=0.5).close()
                return
            except OSError:
                time.sleep(0.25)
        self.stop()
        raise RuntimeError(f"the AMTHE server does not answer; see {self.home / 'server.log'}")

    def _publish(self, rels):
        import warnings
        import amthe_llm_agent as m
        import amthe_local
        for w in amthe_local.split_risks(rels):
            warnings.warn("amthego: " + w, SplitRisk, stacklevel=4)
        with contextlib.redirect_stdout(io.StringIO()):
            owner = m.AmtheAgent(self.owner, "none", host="127.0.0.1", port=self.port, keyfile=self._owner_key)
            if not owner.register():
                raise RuntimeError("the rules author could not register with the server")
            try:
                owner.publish_policy(rels, self.server_key)
            except m.PolicyNotConfirmed:
                # La raison precise est dans le journal du serveur : la remonter.
                self._log.flush()
                why = [re.sub(r"^.*Policy rejected for '[^']*': ", "", ln).strip()
                       for ln in (self.home / "server.log").read_text(errors="replace").splitlines()
                       if "Policy rejected" in ln]
                raise ValueError("rules refused by the server: "
                                 + (why[-1] if why else f"see {self.home / 'server.log'}")) from None

    def dashboard(self, port: int = 0) -> str:
        """Tableau de bord local en lecture seule (amthe_dashboard) : rend son
        adresse, jeton compris. Il vit tant que le programme tourne."""
        import amthe_dashboard
        if getattr(self, "_dash", None) is None:
            import amthe_llm_agent as m
            # L'auteur des regles signe les rejeux de decisions (lecture seule).
            owner = m.AmtheAgent(self.owner, "none", host="127.0.0.1", port=self.port, keyfile=self._owner_key)
            self._dash = amthe_dashboard.serve(self.data / "amthe_adn.db", port=port, replayer=owner)
        return self._dash[1]

    def stop(self):
        """Arrete le serveur (aussi fait a la sortie du programme)."""
        proc = getattr(self, "_proc", None)
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                proc.kill()
        log = getattr(self, "_log", None)
        if log is not None and not log.closed:
            log.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.stop()

    # -- protection -------------------------------------------------------
    def guard(self, action=None, *, amount_arg=None, on_deny="raise", resolve=None):
        """Decorateur : la fonction ne s'execute qu'avec un jeton AMTHE valide
        pour CET appel (action = nom de la fonction par defaut). Refus :
        `amthego.Denied` (raison et regle dans `.reason`, `.rule`), ou le
        texte du refus avec `on_deny="message"`. Fonctions synchrones et
        `async def`. Voir amthe_connect.Connector.guarded."""
        return self._connector.guarded(action, amount_arg=amount_arg, on_deny=on_deny, resolve=resolve)

    @property
    def connector(self):
        """Le amthe_connect.Connector de ce gate (pour amthe_frameworks,
        A2AGuard...)."""
        return self._connector

    def authorize(self, action, amount=None, args=None):
        """Jeton signe pour une action, sans decorateur (ou Denied)."""
        return self._connector.authorize(action, None if amount is None else str(amount), args)


def _num(x, name):
    if isinstance(x, bool) or not isinstance(x, (int, float)) or x != x or x <= 0 or x == float("inf"):
        raise ValueError(f"{name}: a positive number is required, got {x!r}")
    return str(int(x)) if float(x).is_integer() else repr(float(x))


def limits(action, *, per_call, per_day=None, per_payee_per_day=None, payee_arg=None,
           calls_per_hour=None, all_agents_per_day=None, agent=None, window=86400):
    """Ready-made spending limits for one action, as rule text for `start()`.

        rules = amthego.limits("pay_invoice", per_call=500, per_day=2000,
                               per_payee_per_day=1000, payee_arg="supplier_id",
                               all_agents_per_day=10_000)
        gate = amthego.start(rules)

    per_call            the most one call may move;
    per_day             the most this agent may move over `window` seconds;
    per_payee_per_day   the most one payee may receive over `window`, all
                        agents together (needs `payee_arg`, the argument
                        that names the payee);
    calls_per_hour      the most calls this agent may make in an hour;
    all_agents_per_day  one budget over `window` for every agent together.

    Without per_day, per_payee_per_day or all_agents_per_day, repeated calls
    under per_call would all pass: `start()` warns (SplitRisk). Concatenate
    several `limits(...)` with "\\n" for several actions."""
    if not isinstance(action, str) or not action.strip() or any(c.isspace() for c in action):
        raise ValueError(f"action: one word, got {action!r}")
    if (per_payee_per_day is None) != (payee_arg is None):
        raise ValueError("per_payee_per_day and payee_arg go together")
    if payee_arg is not None and (not isinstance(payee_arg, str) or not payee_arg.isidentifier()):
        raise ValueError(f"payee_arg: an argument name, got {payee_arg!r}")
    if not isinstance(window, int) or isinstance(window, bool) or window <= 0:
        raise ValueError(f"window: a positive number of seconds, got {window!r}")
    lead = f"{agent} " if agent else ""
    may = [f"{lead}MAY {action}", "<=" + _num(per_call, "per_call")]
    if per_day is not None:
        may += ["total<=" + _num(per_day, "per_day"), f"window={window}"]
    if calls_per_hour is not None:
        if isinstance(calls_per_hour, bool) or not isinstance(calls_per_hour, int) or calls_per_hour <= 0:
            raise ValueError(f"calls_per_hour: a positive whole number, got {calls_per_hour!r}")
        may += [f"count_at_most={calls_per_hour}", "count_window_secs=3600"]
    lines = [" ".join(may)]
    if per_payee_per_day is not None:
        lines.append(f"{lead}MUST_NOT {action} total>{_num(per_payee_per_day, 'per_payee_per_day')} "
                     f"window={window} total_per={payee_arg}")
    if all_agents_per_day is not None:
        lines.append(f"{lead}MUST_NOT {action} total>{_num(all_agents_per_day, 'all_agents_per_day')} "
                     f"window={window} total_scope=all")
    return "\n".join(lines)


class SplitRisk(UserWarning):
    """Une permission a un plafond par appel mais aucun plafond cumule."""


def start(rules=None, *, agent="agent", home=".amthego", reset=False, binary=None):
    """Demarre un serveur AMTHE local avec ces regles et rend la porte (`Gate`).
    Voir l'en-tete du module."""
    import amthe_bin
    path = amthe_bin.server_binary(binary)
    return Gate(home, agent, path, relations(rules, agent), reset=reset)
