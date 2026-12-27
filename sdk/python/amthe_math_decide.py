"""Decideur AMTHE Math du serveur Amthego (2026-12-27).

Le serveur (``AMTHE_DECIDER=math``, src/server/external_decider.rs) lance ce
programme pour chaque demande d'action confiee au decideur. Il recoit sur
stdin un objet JSON :

    {"agent": "paiement", "action": "payer", "amount": "1192",
     "resource": "fournisseur:gamma", "args": {"compte": "5520", ...},
     "request_id": "req-42", "now": "2026-12-20",
     "s": "<message S>", "s2": "<reecriture S2>",
     "executions": {"req-42": {"paiement": 1}, ...}}

et ecrit sur stdout ``{"allow": true|false, "raison": "...", "statut": "..."}``.

Il permet SEULEMENT si tout ceci tient (ferme par defaut, sinon refus) :

1. S et S2 se lisent, S2 est en v0.8 ou plus et importe ``amthe.actions``
   (v1 ou v2) : ``act.autorise`` et ``act.une_fois`` sont verifies.
2. Exactement une action de S2 porte ``requete=<request_id>`` de la demande
   (l'action liee).
3. Le fait d'autorisation de l'action liee nomme l'agent qui demande
   (``agent:paiement`` -> ``paiement``), l'action demandee (son predicat) et,
   si la demande nomme une ressource, cette ressource (son objet).
4. Le montant de la demande est exactement le ``montant=`` de l'action (meme
   nombre ; la devise, si la demande en porte une dans ``args.devise``, est
   celle du montant). Pas de montant d'un cote sans l'autre.
5. Les arguments de la demande sont EXACTEMENT les autres champs de
   l'action (memes cles, memes valeurs) : rien n'est execute qui n'a pas ete
   verifie, et rien de verifie n'est laisse de cote.
6. ``verify(S, S2)`` rend VERIFIED, avec les signatures verifiees par les cles
   connues du serveur (``--keys``, jamais une cle lue dans le message), les
   executions tirees des recus du serveur (l'action liee compte en plus
   l'execution demandee) et la date du serveur ; et
   ``act.autorise`` et ``act.une_fois`` sont vrais.

``--selftest`` : verifie que le module et la cryptographie se chargent.
"""
from __future__ import annotations

import json
import os
import sys
from decimal import Decimal, InvalidOperation

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import amthe_math as m

MIN_VERSION = Decimal("0.8")
REQUIRED = ("act.autorise", "act.une_fois")
# Champs d'une action qui ne sont pas des arguments de l'execution.
NOT_ARGS = frozenset({"id", "fait", "date", "origine", "requete", "montant"})


def refuse(raison: str, statut: str | None = None) -> dict:
    out = {"allow": False, "raison": raison}
    if statut:
        out["statut"] = statut
    return out


def _agent(subject) -> str | None:
    s = str(subject)
    return s.split(":", 1)[1] if s.startswith("agent:") else None


def _same(cell, value) -> bool:
    """Une valeur de l'action (cellule lue) egale a un argument JSON."""
    if isinstance(cell, m.Unknown) or cell is m.MISSING or value is None:
        return False
    if isinstance(value, bool) or isinstance(cell, bool):
        return cell is value
    if isinstance(value, str):
        # Texte exact : un compte 05520 n'est pas le compte 5520.
        return m._cell_text(cell) == value
    if isinstance(value, (int, float)) and isinstance(cell, Decimal):
        try:
            return Decimal(str(value)) == cell
        except InvalidOperation:
            return False
    return False


def _amount_ok(cell, amount: str | None, devise) -> str | None:
    """None si le montant concorde, sinon la raison du refus."""
    if cell is m.MISSING and amount is None:
        return None
    if cell is m.MISSING or amount is None:
        return "montant_absent_d_un_cote"
    try:
        want = Decimal(amount)
    except InvalidOperation:
        return "montant_illisible"
    if isinstance(cell, m.Money):
        if cell.amount != want:
            return "montant_different"
        if devise is not None and devise != cell.currency:
            return "devise_differente"
        return None
    if isinstance(cell, Decimal):
        return None if cell == want and devise is None else "montant_different"
    return "montant_illisible"


def executions_from_server(s, s2, table: dict, bound: str | None = None) -> dict:
    """Comme amthe_math.executions_from_store, a partir de ce que le serveur
    a lu dans ses propres tables : {request_id: {agent: 1 | null}}. Un agent
    absent pour un request_id lu : 0. Un request_id non lu : inconnu.

    L'action liee (`bound`) compte en plus l'execution demandee : le serveur
    juge le monde APRES l'execution qu'il autoriserait (une_fois : deja
    executee une fois -> 2 -> refus)."""
    out = {}
    for a in s2.actions:
        aid, rid = a.get("id"), a.get("requete")
        f = s2.fact(a.get("fait")) or s.fact(a.get("fait"))
        agent = _agent(f.sujet) if f is not None else None
        if not isinstance(rid, str) or agent is None or rid not in table:
            out[aid] = None
            continue
        v = table[rid].get(agent, 0)
        v = v if v in (0, 1) and not isinstance(v, bool) else None
        out[aid] = v + 1 if v is not None and aid == bound else v
    return out


def decide(req: dict, keyring: m.Keyring) -> dict:
    s_text, s2_text = req.get("s"), req.get("s2")
    if not isinstance(s_text, str) or not isinstance(s2_text, str):
        return refuse("message_absent")
    try:
        s, s2 = m.parse(s_text), m.parse(s2_text)
    except m.MathError as e:
        return refuse(f"message_illisible: {e}")
    for msg in (s, s2):
        v = msg.header.get("v")
        if not isinstance(v, Decimal) or v < MIN_VERSION:
            return refuse("version_trop_ancienne")
    mods = {str(i.get("module")) for i in s.imports}
    if not mods & {"amthe.actions.v1", "amthe.actions.v2"}:
        return refuse("module_actions_absent")

    rid = req.get("request_id")
    bound = [a for a in s2.actions if isinstance(rid, str) and a.get("requete") == rid]
    if len(bound) != 1:
        return refuse("aucune_action_liee" if not bound else "plusieurs_actions_liees")
    a = bound[0]
    f = s2.fact(a.get("fait")) or s.fact(a.get("fait"))
    if f is None:
        return refuse("fait_d_autorisation_absent")
    if _agent(f.sujet) != req.get("agent"):
        return refuse("agent_different")
    if str(f.predicat) != req.get("action"):
        return refuse("action_differente")
    if req.get("resource") is not None and str(f.objet) != req.get("resource"):
        return refuse("ressource_differente")

    args = req.get("args")
    args = {} if args is None else args
    if not isinstance(args, dict):
        return refuse("arguments_illisibles")
    devise = args.get("devise")
    why = _amount_ok(a.get("montant"), req.get("amount"), devise)
    if why:
        return refuse(why)
    fields = {k for k in a.cells if k not in NOT_ARGS}
    given = {k for k in args if k != "devise"}
    if fields != given:
        return refuse("arguments_differents_de_l_action")
    for k in fields:
        if not _same(a.get(k), args[k]):
            return refuse(f"argument_different: {k}")

    executions = executions_from_server(s, s2, req.get("executions") or {}, bound=a.get("id"))
    try:
        r = m.verify(s, s2, signatures=lambda row: keyring.verify_source(s, row),
                     executions=executions, now=req.get("now"))
    except m.MathError as e:
        return refuse(f"erreur: {e}", "ERROR")
    vals = {c["id"]: c["valeur"] for c in r["contraintes"]}
    if r["statut"] != "VERIFIED":
        bad = sorted(k for k, v in vals.items() if v != "vrai")
        return refuse(f"{r['statut'].lower()}: {','.join(bad) or '-'}", r["statut"])
    alias = sorted(_alias(s))
    if len(alias) != 1:
        return refuse("module_actions_ambigu", r["statut"])
    for c in REQUIRED:
        if vals.get(f"{alias[0]}.{c.split('.', 1)[1]}") != "vrai":
            return refuse(f"contrainte_requise_absente: {c}", r["statut"])
    return {"allow": True, "raison": "verified", "statut": "VERIFIED", "action": a.get("id")}


def _alias(s) -> set:
    """Alias d'import du module amthe.actions (act par convention)."""
    return {str(i.get("id")) for i in s.imports if str(i.get("module")).startswith("amthe.actions.")}


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if "--selftest" in argv:
        from cryptography.hazmat.primitives.asymmetric import ed25519  # noqa: F401
        print(json.dumps({"ok": True, "version": m.VERSION}))
        return 0
    keys = {}
    if "--keys" in argv:
        i = argv.index("--keys")
        try:
            with open(argv[i + 1], encoding="utf-8") as fh:
                keys = json.load(fh)
        except (OSError, IndexError, ValueError) as e:
            print(json.dumps(refuse(f"cles_illisibles: {e}")))
            return 0
        if not isinstance(keys, dict) or not all(isinstance(k, str) and isinstance(v, str)
                                                 for k, v in keys.items()):
            print(json.dumps(refuse("cles_illisibles")))
            return 0
    try:
        req = json.loads(sys.stdin.read())
    except ValueError:
        print(json.dumps(refuse("entree_illisible")))
        return 0
    if not isinstance(req, dict):
        print(json.dumps(refuse("entree_illisible")))
        return 0
    try:
        out = decide(req, m.Keyring(keys))
    except Exception as e:  # noqa: BLE001 -- ferme : une exception est un refus
        out = refuse(f"exception: {type(e).__name__}")
    print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
