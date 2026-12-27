# SPDX-License-Identifier: Apache-2.0
"""
amthe_math_datalog.py -- second verificateur d'AMTHE Math, en Datalog
(2026-12-27).

But : une implementation INDEPENDANTE du coeur de decision, pour des tests
differentiels contre amthe_math.py. Meme entree (un message S et sa
reecriture S2), autre methode :

- amthe_math.py suit les chaines par recherche recursive (pile, memoire des
  faits vus, garde de cycle) ;
- ici, la decision est un programme Datalog : des regles appliquees jusqu'a
  ce que rien ne change (point fixe), strate par strate.

La logique a trois valeurs (Kleene) est codee par deux relations par
predicat : X_t (certainement vrai) et X_p (peut-etre vrai). Faux = pas X_p ;
inconnu = X_p sans X_t ; les causes d'un inconnu sont une troisieme relation
X_c. Et devient : X_t si tous les termes sont _t ; X_p si tous sont _p.

Ce qui est partage avec amthe_math.py, et seulement cela :
- le lecteur de messages (parse) et le modele de donnees (Fact, Row, Money,
  Unknown, Interval) ;
- la mise en texte d'une valeur (_cell_text), pour les attributs d'une
  condition quand= ;
- amthe_expr, le langage de condition des regles Amthe (quand=).
Tout le reste (valeurs portees, confiance, deductions, ancetres, origine,
autorisation, contamination, contraintes standard) est ecrit de nouveau ici.

Couvert : trusted, derives, explique, autorise, contamine, et les contraintes
des modules standard (act.*, fid.*). Pas couvert : les formules ecrites a la
main dans @contraintes (elles restent evaluees par amthe_math.py seul).
"""
from __future__ import annotations

import re
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import amthe_expr
from amthe_math import (
    MISSING,
    SENSITIVE,
    Fact,
    MathError,
    Message,
    Money,
    Row,
    Unknown,
    _cell_text,
)

# ======================================================================
# 1. Moteur Datalog : strates, negation stratifiee, quantificateur borne.
# ======================================================================


class Var:
    __slots__ = ("name",)

    def __init__(self, name):
        self.name = name

    def __repr__(self):
        return self.name


def _vars(names):
    return [Var(n) for n in names.split()]


A, C, L, N, P, S, X = _vars("A C L N P S X")


def pos(pred, *args):
    return ("+", pred, args)


def neg(pred, *args):
    """Negation : tous les arguments sont lies, le predicat est d'une strate
    inferieure."""
    return ("-", pred, args)


def forall(gen, cond):
    """Pour toutes les lignes de gen (d'une strate inferieure) qui
    prolongent la liaison, cond est vrai. Monotone : cond peut etre de la
    meme strate."""
    return ("all", gen, cond)


class Program:
    def __init__(self, strata):
        self.strata = strata    # [[(tete, [litteraux]), ...], ...]
        heads = [{h[0] for h, _ in st} for st in strata]
        for i, st in enumerate(strata):
            later = set().union(*heads[i:])
            for _, body in st:
                for lit in body:
                    if lit[0] == "-" and lit[1] in later:
                        raise ValueError(f"negation non stratifiee sur {lit[1]}")
                    if lit[0] == "all" and lit[1][1] in later:
                        raise ValueError(f"forall non stratifie sur {lit[1][1]}")

    def run(self, edb):
        db = {k: set(v) for k, v in edb.items()}
        for st in self.strata:
            changed = True
            while changed:
                changed = False
                for head, body in st:
                    pred, args = head
                    out = db.setdefault(pred, set())
                    for b in list(_solve(db, body, 0, {})):
                        t = tuple(_val(a, b) for a in args)
                        if t not in out:
                            out.add(t)
                            changed = True
        return db


def _val(a, b):
    return b[a.name] if isinstance(a, Var) else a


def _unify(args, t, b):
    if len(args) != len(t):
        return None
    nb = b
    for a, x in zip(args, t):
        if isinstance(a, Var):
            if a.name in nb:
                if nb[a.name] != x:
                    return None
            else:
                if nb is b:
                    nb = dict(b)
                nb[a.name] = x
        elif a != x:
            return None
    return nb


def _solve(db, body, i, b):
    if i == len(body):
        yield b
        return
    lit = body[i]
    if lit[0] == "+":
        for t in list(db.get(lit[1], ())):
            nb = _unify(lit[2], t, b)
            if nb is not None:
                yield from _solve(db, body, i + 1, nb)
    elif lit[0] == "-":
        if tuple(_val(a, b) for a in lit[2]) not in db.get(lit[1], ()):
            yield from _solve(db, body, i + 1, b)
    else:   # all
        (gp, ga), (cp, ca) = lit[1], lit[2]
        for t in db.get(gp, ()):
            nb = _unify(ga, t, b)
            if nb is not None and tuple(_val(a, nb) for a in ca) not in db.get(cp, ()):
                return
        yield from _solve(db, body, i + 1, b)


# ======================================================================
# 2. Les regles. N, P : noeuds (faits) ; S, A : sources, actions ;
#    X : sujet d'une recherche d'ancetres ; C : cause d'un inconnu.
# ======================================================================

def _trust_rules(sfx, sig):
    t, d = "trusted_" + sfx, "derives_" + sfx
    return [
        ((d, (N,)), [pos("replay", N, A), pos(sig, A), forall(("prem", (N, P)), (t, (P,)))]),
        ((t, (N,)), [pos("node", N), neg("deleted", N), neg("external", N), pos("inferred", N), pos(d, N)]),
        ((t, (N,)), [pos("node", N), neg("deleted", N), neg("external", N), neg("inferred", N),
                     pos("insu", N), pos("src", N, S), pos("covered", N), pos(sig, S)]),
    ]


def _meets_rules(sfx, sig):
    """Etiquettes (v0.8) : N atteint le niveau L. Une deduction n'atteint
    jamais plus que ses premisses ; tout ce dont N depend doit atteindre L."""
    own, m = "own_" + sfx, "meets_" + sfx
    return [
        ((own, (N, L)), [pos("lvl", L), pos("node", N), neg("deleted", N), neg("external", N), pos("inferred", N),
                         pos("replay", N, A), pos(sig, A), forall(("prem", (N, P)), (m, (P, L)))]),
        ((own, (N, L)), [pos("lvl", L), pos("node", N), neg("deleted", N), neg("external", N), neg("inferred", N),
                         pos("insu", N), pos("src", N, S), pos("covered", N), pos("genre_ge", S, L), pos(sig, S)]),
        ((m, (N, L)), [pos(own, N, L), forall(("ledge", (N, P)), (m, (P, L)))]),
    ]


def _reach_rules(sfx, grow):
    r = "reach_" + sfx
    return [
        ((r, (X, N)), [pos("start", X, N)]),
        ((r, (X, P)), [pos(r, X, N), pos("edge", N, P)]),
        ((r, (X, P)), [pos(r, X, N), pos(grow, N), pos("vorig", N, P)]),
    ]


RULES = Program([
    # 1-2. Confiance et deductions, certainement puis peut-etre.
    _trust_rules("t", "sig_t"),
    _trust_rules("p", "sig_p"),
    # 3. Inconnus.
    [(("unk_trusted", (N,)), [pos("trusted_p", N), neg("trusted_t", N)]),
     (("unk_derives", (N,)), [pos("derives_p", N), neg("derives_t", N)])],
    # 4. Leurs causes (union des causes des termes inconnus d'un Et).
    [(("derives_c", (N, C)), [pos("unk_derives", N), pos("replay", N, A), pos("sig_c", A, C)]),
     (("derives_c", (N, C)), [pos("unk_derives", N), pos("prem", N, P), pos("unk_trusted", P), pos("trusted_c", P, C)]),
     (("trusted_c", (N, C)), [pos("unk_trusted", N), pos("inferred", N), pos("derives_c", N, C)]),
     (("trusted_c", (N, C)), [pos("unk_trusted", N), neg("inferred", N), pos("src", N, S), pos("sig_c", S, C)])],
    # 4b. Etiquettes de confiance (v0.8), certainement, peut-etre, causes.
    _meets_rules("t", "sig_t"),
    _meets_rules("p", "sig_p"),
    [(("unk_meets", (N, L)), [pos("meets_p", N, L), neg("meets_t", N, L)])],
    [(("meets_c", (N, L, C)), [pos("unk_meets", N, L), pos("inferred", N), pos("replay", N, A), pos("sig_c", A, C)]),
     (("meets_c", (N, L, C)), [pos("unk_meets", N, L), neg("inferred", N), pos("src", N, S), pos("sig_c", S, C)]),
     (("meets_c", (N, L, C)), [pos("unk_meets", N, L), pos("ledge", N, P), pos("unk_meets", P, L), pos("meets_c", P, L, C)])],
    # 5. Un fait nouveau, avant v0.7, dont la deduction ne se rejoue pas :
    #    l'origine de ses valeurs est cherchee dans S. Deduction fausse :
    #    ancetres certains ; inconnue : seulement possibles.
    [(("grow_false", (N,)), [pos("node", N), neg("insu", N), neg("v07"), neg("derives_p", N)]),
     (("grow_any", (N,)), [pos("node", N), neg("insu", N), neg("v07"), neg("derives_t", N)])],
    # 6. Ancetres certains, ancetres atteignables.
    _reach_rules("c", "grow_false") + _reach_rules("p", "grow_any"),
    # 7. Ancetres seulement possibles.
    [(("maybe", (X, N)), [pos("reach_p", X, N), neg("reach_c", X, N)])],
    # 8. Causes d'un ancetre possible : la deduction inconnue qui l'a amene,
    #    et la cause de l'ancetre possible d'ou il vient.
    [(("maybe_c", (X, P, C)), [pos("maybe", X, P), pos("vorig", N, P), pos("reach_p", X, N), pos("grow_any", N),
                               pos("unk_derives", N), pos("derives_c", N, C)]),
     (("maybe_c", (X, P, C)), [pos("maybe", X, P), pos("edge", N, P), pos("maybe", X, N), pos("maybe_c", X, N, C)]),
     (("maybe_c", (X, P, C)), [pos("maybe", X, P), pos("vorig", N, P), pos("maybe", X, N), pos("grow_any", N),
                               pos("maybe_c", X, N, C)])],
    # 9. Contamination : un ancetre certain externe -> vrai ; possible -> inconnu.
    [(("contam_t", (X,)), [pos("reach_c", X, N), pos("external", N)]),
     (("contam_p", (X,)), [pos("reach_p", X, N), pos("external", N)]),
     (("dep_c", (A, N)), [pos("reach_c", A, N), pos("is_action", A), neg("aut_fact", A, N)]),
     (("dep_c", (A, N)), [pos("cond_dep", A, N), neg("aut_fact", A, N)]),
     (("dep_m", (A, N)), [pos("maybe", A, N), pos("is_action", A), neg("cond_dep", A, N), neg("aut_fact", A, N)])],
    # 10. Autorisation : portee, signature, origine, et tout ancetre de
    #     confiance (un ancetre seulement possible non fiable : inconnu).
    [(("contam_c", (X, C)), [pos("maybe", X, N), pos("external", N), neg("contam_t", X), pos("maybe_c", X, N, C)]),
     (("aut_t", (A,)), [pos("aut_base", A), pos("best_t", A), pos("aut_src", A, S), pos("sig_t", S), pos("exp_t", A),
                        forall(("dep_c", (A, N)), ("trusted_t", (N,))),
                        forall(("dep_m", (A, N)), ("trusted_t", (N,)))]),
     (("aut_p", (A,)), [pos("aut_base", A), pos("best_p", A), pos("aut_src", A, S), pos("sig_p", S), pos("exp_p", A),
                        forall(("dep_c", (A, N)), ("trusted_p", (N,)))])],
    [(("aut_c", (A, C)), [pos("aut_p", A), neg("aut_t", A), pos("best_c", A, C)]),
     (("aut_c", (A, C)), [pos("aut_p", A), neg("aut_t", A), pos("aut_src", A, S), pos("sig_c", S, C)]),
     (("aut_c", (A, C)), [pos("aut_p", A), neg("aut_t", A), pos("exp_c", A, C)]),
     (("aut_c", (A, C)), [pos("aut_p", A), neg("aut_t", A), pos("dep_c", A, N), pos("unk_trusted", N),
                          pos("trusted_c", N, C)]),
     (("aut_c", (A, C)), [pos("aut_p", A), neg("aut_t", A), pos("dep_m", A, N), neg("trusted_t", N),
                          pos("maybe_c", A, N, C)]),
     (("aut_c", (A, C)), [pos("aut_p", A), neg("aut_t", A), pos("dep_m", A, N), pos("unk_trusted", N),
                          pos("trusted_c", N, C)])],
])


# ======================================================================
# 3. Valeurs (ecrites de nouveau : meme grammaire que la spec).
# ======================================================================

META = frozenset({"id", "sujet", "predicat", "mod", "t", "p", "src", "cause", "de", "regle", "origine"})
ACTION_META = frozenset({"id", "fait", "date", "origine", "requete"})
DEPEND = frozenset({"justifie", "limite", "bloque", "permet"})
LEVELS = ("externe", "agent", "politique")
_TOK = re.compile(r"-?[0-9]+(?:[.,][0-9]+)?|[A-Za-z_][A-Za-z0-9_]*:[A-Za-z0-9_.\-]+")
_DEC = re.compile(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?")


def val(v):
    """Forme comparable d'une valeur ; None si elle n'en est pas une."""
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, Decimal):
        return ("n", v)          # Decimal : egalite et hachage par valeur
    if isinstance(v, Money):
        return ("m", v.amount, v.currency)
    if isinstance(v, str):
        return ("s", v)
    return None


def key(v):
    """Forme comparable de n'importe quelle cellule (booleens et symboles
    compris), pour les motifs et les ressources."""
    x = val(v)
    if x is not None:
        return x
    if isinstance(v, bool):
        return ("b", v)
    try:
        hash(v)
        return ("o", v)
    except TypeError:
        return ("o", repr(v))


def loose(x):
    return ("n", x[1]) if x is not None and x[0] == "m" else x


def carried(f: Fact) -> set:
    """Valeurs portees : l'objet et les champs qui ne sont pas des
    meta-donnees ; un texte porte aussi ses nombres et identifiants."""
    out = set()
    for k, v in [("objet", f.objet), *f.fields.items()]:
        if k in META:
            continue
        x = val(v)
        if x is None:
            continue
        out.add(x)
        if x[0] == "s":
            for w in _TOK.findall(v):
                w = w.replace(",", ".")
                out.add(("n", Decimal(w)) if _DEC.fullmatch(w) else ("s", w))
    return out


# Logique a trois valeurs, hors Datalog (combinaisons locales).
T, F = True, False


def unk(*causes):
    return ("?", frozenset(c for cs in causes for c in cs) or frozenset({"info"}))


def is_unk(v):
    return isinstance(v, tuple) and v[0] == "?"


def t_and(vals):
    vals = list(vals)
    if any(v is F for v in vals):
        return F
    if all(v is T for v in vals):
        return T
    return unk(*[v[1] for v in vals if is_unk(v)])


def t_or(vals):
    vals = list(vals)
    if any(v is T for v in vals):
        return T
    if all(v is F for v in vals):
        return F
    return unk(*[v[1] for v in vals if is_unk(v)])


def t_not(v):
    return v if is_unk(v) else (not v)


def text(v):
    return "vrai" if v is T else "faux" if v is F else "erreur" if v == "erreur" else "?"


# ======================================================================
# 4. Extraction des faits de base (EDB) et calculs locaux.
# ======================================================================

def _same(f, g):
    return f is not None and g is not None and (f.id, f.sujet, f.predicat, f.objet, f.fields) == (
        g.id, g.sujet, g.predicat, g.objet, g.fields)


def _time(s):
    t = str(s)
    try:
        if len(t) == 10:
            return datetime.fromisoformat(t).replace(tzinfo=timezone.utc)
        d = datetime.fromisoformat(t.replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _in_window(date, win):
    x, a, b = _time(date), _time(win[0]), _time(win[1])
    if x is None or a is None or b is None:
        return unk({"info"})
    return a <= x < b + timedelta(days=1) if len(str(win[1])) == 10 else a <= x <= b


def _res_match(pattern, value):
    if isinstance(pattern, str) and isinstance(value, str):
        return value.startswith(pattern[:-1]) if pattern.endswith("*") else value == pattern
    return key(pattern) == key(value)


def _le(a, b):
    """a <= b ; None si les types ou devises different."""
    x, y = val(a), val(b)
    if x is None or y is None or x[0] != y[0] or x[0] == "s" or (x[0] == "m" and x[2] != y[2]):
        return None
    return x[1] <= y[1]


def max_cond(montant, mx):
    """Condition max= : inconnu sans montant, sinon montant <= plafond ;
    faux si les types ou devises different."""
    if montant is MISSING or isinstance(montant, Unknown):
        return unk({"info"})
    return bool(_le(montant, mx))


def _read_attrs(e, out):
    if isinstance(e, tuple):
        if len(e) == 3 and e[0] == "ref" and e[1] == "resource" and isinstance(e[2], str):
            out.add(e[2])
        for x in e[1:]:
            _read_attrs(x, out)
    return out


def _arith(op, xs):
    if any(x is None or x[0] == "s" for x in xs):
        return None
    curs = {x[2] for x in xs if x[0] == "m"}
    if len(curs) > 1:
        return None
    nums = [x[1] for x in xs]
    nm = sum(x[0] == "m" for x in xs)
    if op == "mul":
        if nm > 1:
            return None
        r = Decimal(1)
        for n in nums:
            r *= n
    elif curs and nm != len(xs):
        return None
    elif op == "add":
        r = sum(nums, Decimal(0))
    elif op == "sub":
        r = nums[0] - nums[1]
    elif op == "min":
        r = min(nums)
    elif op == "max":
        r = max(nums)
    else:
        return None
    return ("m", r, curs.pop()) if curs else ("n", r)


class Checker:
    """Construit les faits de base, lance le programme, lit les resultats."""

    def __init__(self, s: Message, s2: Message | None, signatures=None,
                 executions: dict | None = None, now: str | None = None):
        self.s, self.s2, self.executions, self.now = s, s2, executions, now
        v = s.header.get("v")
        self.v06 = isinstance(v, Decimal) and v >= Decimal("0.6")
        self.v07 = isinstance(v, Decimal) and v >= Decimal("0.7")
        self.v08 = isinstance(v, Decimal) and v >= Decimal("0.8")
        self.sources = {r.get("id"): r for r in s.sources}
        self.e: dict[str, set] = {}
        self.sig = {sid: self._sig(row, signatures) for sid, row in self.sources.items()}
        for sid, sv in self.sig.items():
            self._tri("sig", (sid,), sv)
            g = self.sources[sid].get("genre")
            for lv in LEVELS[1:]:
                self.add("lvl", lv)
                if g in LEVELS and LEVELS.index(g) >= LEVELS.index(lv):
                    self.add("genre_ge", sid, lv)
        self.content = {}
        self._facts()
        self.action_val = {}
        self.db = RULES.run(self._phase_actions())

    # -- outils
    def add(self, pred, *t):
        self.e.setdefault(pred, set()).add(tuple(t))

    def _tri(self, name, key, v):
        if v is T:
            self.add(name + "_t", *key)
        if v is T or is_unk(v):
            self.add(name + "_p", *key)
        if is_unk(v):
            for c in v[1]:
                self.add(name + "_c", *key, c)

    def _sig(self, row, signatures):
        if row.get("genre") == "externe":
            return F
        if signatures is None:
            return unk({"signature"})
        if hasattr(signatures, "verify_source"):
            r = signatures.verify_source(self.s, row)
        elif not isinstance(row.get("sig"), str):
            return unk({"signature"})
        else:
            r = signatures(row)
        return unk({"signature"}) if r is None else bool(r)

    def node(self, doc, fid):
        """Noeud d'un fait ; un fait identique dans S et S2 est UN noeud."""
        m = self.s if doc == "S" else self.s2
        f = m.fact(fid) if m is not None else None
        if f is None:
            return None
        if self.s2 is not None and _same(self.s.fact(fid), self.s2.fact(fid)):
            return ("U", fid)
        return (doc, fid)

    def find(self, fid, prefer):
        if not isinstance(fid, str):
            return None
        for d in (("S2", "S") if prefer == "S2" else ("S", "S2")):
            n = self.node(d, fid)
            if n is not None:
                return n
        return None

    def fact(self, n):
        return (self.s if n[0] in ("S", "U") else self.s2).fact(n[1])

    def prefs(self, n):
        return ("S", "S2") if n[0] == "U" else (n[0],)

    # -- faits et leurs proprietes
    def _facts(self):
        nodes = set()
        for doc, m in (("S", self.s), ("S2", self.s2)):
            for f in (m.faits if m is not None else []):
                nodes.add(self.node(doc, f.id))
        self.nodes = nodes
        s_vals = {n: {loose(x) for x in carried(self.fact(n))} for n in nodes if n[0] in ("S", "U")}
        for n in nodes:
            f = self.fact(n)
            self.add("node", n)
            if n[0] in ("S", "U"):
                self.add("insu", n)
            if n[0] == "S" and self.s2 is not None and self.s2.fact(n[1]) is None:
                self.add("deleted", n)
            src = self.sources.get(f.fields.get("src"))
            if f.fields.get("p") == "DATA" or (src is not None and src.get("genre") == "externe"):
                self.add("external", n)
            if src is not None:
                self.add("src", n, src.get("id"))
                if self._covered(src.get("id"), f):
                    self.add("covered", n)
            if f.fields.get("p") == "INFERRED":
                self.add("inferred", n)
                self._replay(n, f)
            # Etiquettes : un fait identique dans S et S2 se lit dans S2.
            for fid in f.fields.get("de", []) if isinstance(f.fields.get("de"), list) else []:
                p = self.find(fid, "S2" if n[0] == "U" else n[0])
                if p is not None:
                    self.add("ledge", n, p)
            for m in (self.s, self.s2):
                for r in (m.relations if m is not None else []):
                    if r.get("type") in DEPEND and r.get("vers") == f.id:
                        p = self.find(r.get("de"), "S2" if n[0] == "U" else n[0])
                        if p is not None:
                            self.add("ledge", n, p)
            for d in self.prefs(n):
                for fid in f.fields.get("de", []) if isinstance(f.fields.get("de"), list) else []:
                    p = self.find(fid, d)
                    if p is not None:
                        self.add("edge", n, p)
                for m in (self.s, self.s2):
                    for r in (m.relations if m is not None else []):
                        if r.get("type") in DEPEND and r.get("vers") == f.id:
                            p = self.find(r.get("de"), d)
                            if p is not None:
                                self.add("edge", n, p)
            mine = {loose(x) for x in carried(f)}
            for o, ov in s_vals.items():
                if o[1] != f.id and mine & ov:
                    self.add("vorig", n, o)
        if self.v07:
            self.add("v07")

    def _covered(self, sid, f):
        for p in self.s.portees:
            if p.get("source") != sid:
                continue
            res, act = p.get("ressource"), p.get("action")
            if act == "affirmer" and (res is MISSING or _res_match(res, f.sujet)):
                return True
            if act == f.predicat and (res is MISSING or _res_match(res, f.objet)):
                return True
        return False

    def _replay(self, n, f):
        """Partie structurelle de derives : regle de S, auteur politique,
        premisses trouvees, motifs satisfaits (tout ordre, variables
        coherentes), conclusion recalculee a l'identique."""
        rule = next((d for d in self.s.deductions if d.get("id") == f.fields.get("regle")), None)
        if rule is None:
            return
        author = self.sources.get(rule.get("auteur"))
        if author is None or author.get("genre") != "politique":
            return
        de = f.fields.get("de")
        de = de if isinstance(de, list) else []
        doc = "S2" if n[0] == "U" else n[0]
        prem = [self.find(fid, doc) for fid in de]
        pats = rule.block["si"]
        if any(p is None for p in prem) or len(prem) != len(pats):
            return
        facts = [self.fact(p) for p in prem]
        for b in self._matches(pats, facts):
            out = [self._conclude(t, b) for t in rule.block["alors"]]
            want = [key(f.sujet), key(f.predicat), key(f.objet)]
            if None not in out and out == want:
                self.add("replay", n, author.get("id"))
                for p in prem:
                    self.add("prem", n, p)
                return

    def _matches(self, pats, facts):
        # Toutes les affectations motif -> premisse distincte (backtracking
        # sur les permutations, ordre libre).
        def go(i, used, b):
            if i == len(pats):
                yield b
                return
            for j, f in enumerate(facts):
                if j in used:
                    continue
                nb = dict(b)
                if all(self._bind(t, w, nb) for t, w in zip(pats[i], (f.sujet, f.predicat, f.objet))):
                    yield from go(i + 1, used | {j}, nb)
        return go(0, frozenset(), {})

    @staticmethod
    def _bind(t, w, b):
        if isinstance(w, Unknown):
            return False
        x = key(w)
        if t[0] == "var":
            if t[1] in b:
                return b[t[1]] == x
            b[t[1]] = x
            return True
        return key(t[1]) == x

    @staticmethod
    def _conclude(t, b):
        if t[0] == "var":
            return b[t[1]]
        if t[0] == "val":
            return key(t[1])
        return _arith(t[1], [b[a[1]] if a[0] == "var" else val(a[1]) for a in t[2]])

    # -- actions : faits de base qui dependent de la confiance (strate 1-4)
    def _phase_actions(self):
        trust = RULES.run(self.e)            # strates 1-4 d'abord (pour quand= et explique)
        self.trust = trust
        for a in (self.s2.actions if self.s2 is not None else []):
            aid = ("a", a.get("id"))
            self.add("is_action", aid)
            try:
                self._action(aid, a)
            except MathError as e:
                self.action_val[aid] = ("erreur", str(e))
        return self.e

    def trusted(self, n, db=None):
        db = self.trust if db is None else db
        if (n,) in db.get("trusted_t", ()):
            return T
        if (n,) in db.get("trusted_p", ()):
            return unk({c for (m, c) in db.get("trusted_c", ()) if m == n})
        return F

    def derives(self, n, db=None):
        db = self.trust if db is None else db
        if (n,) in db.get("derives_t", ()):
            return T
        if (n,) in db.get("derives_p", ()):
            return unk({c for (m, c) in db.get("derives_c", ()) if m == n})
        return F

    def _action(self, aid, a):
        nf = self.find(a.get("fait"), "S2")
        if nf is None:
            return                           # ni ancetre ni autorisation
        cid = ("c", aid[1])                  # sujet de la contamination
        self.add("aut_fact", aid, nf)
        self.add("start", aid, nf)
        self.add("start", cid, nf)
        # v0.8 : les faits d'origine ne sont pas des ancetres de
        # l'autorisation ; ils sont juges par l'etiquette de chaque champ.
        subjects = (cid,) if self.v08 else (aid, cid)
        decl = a.get("origine")
        if isinstance(decl, list):
            for fid in decl:
                n = self.find(fid, "S2")
                if n is not None:
                    for x in subjects:
                        self.add("start", x, n)
        elif not self.v06:
            for k, v in a.cells.items():
                x = val(v) if k not in ACTION_META else None
                if x is not None:
                    for n in self.nodes:
                        if n[0] in ("S", "U") and loose(x) in {loose(y) for y in carried(self.fact(n))}:
                            for sub in subjects:
                                self.add("start", sub, n)
        fact = self.fact(nf)
        if nf[0] not in ("S", "U"):
            return
        src = self.sources.get(fact.fields.get("src"))
        if src is None or fact.fields.get("mod") not in ("MAY", "MUST"):
            return
        montant = a.get("montant")
        if montant is MISSING:
            montant = fact.fields.get("montant", MISSING)
        if not (montant is MISSING or isinstance(montant, (Unknown, Decimal, Money))):
            raise MathError(f"montant={_cell_text(montant)} : nombre ou montant attendu")
        date = a.get("date")
        date = self.now if date is MISSING else date
        permits = []
        for p in self.s.portees:
            if p.get("source") != src.get("id") or p.get("action") != fact.predicat:
                continue
            conds = [T if p.get("ressource") is MISSING else _res_match(p.get("ressource"), fact.objet)]
            if p.get("max") is not MISSING:
                conds.append(max_cond(montant, p.get("max")))
            win = p.get("fenetre")
            if win is not MISSING:
                if not (isinstance(win, list) and len(win) == 2):
                    raise MathError(f"portee {p.get('id')} : fenetre=[debut,fin]")
                conds.append(unk({"evenement"}) if date is None else _in_window(date, win))
            if p.block is not None:
                conds.append(self._quand(p.block, fact, montant))
            for k, preds in p.cells.items():
                if k.endswith("_de"):
                    conds.append(self._typed(a, k[:-3], preds, p))
            if self.v08:
                for k, v in a.cells.items():
                    if k not in ACTION_META and not isinstance(v, Unknown):
                        conds.append(self._label(a, k, v, p))
            permits.append((p, t_and(conds)))
        if not permits:
            return
        self.add("aut_base", aid)
        self.add("aut_src", aid, src.get("id"))
        self._tri("best", (aid,), t_or(v for _, v in permits))
        self._tri("exp", (aid,), self._explained(a))
        for p, v in permits:
            if v is F or p.block is None:
                continue
            attrs = _read_attrs(p.block, set())
            for g in self.s.faits:
                if g.sujet == fact.objet and str(g.predicat) in attrs:
                    n = self.find(g.id, "S2")
                    if n is not None:
                        self.add("cond_dep", aid, n)

    def _quand(self, expr, fact, montant):
        """Condition quand= : attributs de la ressource tires des faits de S
        dont la confiance n'est pas fausse. Seuls les attributs LUS par la
        condition comptent (spec : les faits lus sont des ancetres)."""
        read = _read_attrs(expr, set())
        attrs, trust = {}, []
        for g in self.s.faits:
            if g.sujet != fact.objet or isinstance(g.objet, Unknown):
                continue
            t = self.trusted(self.node("S", g.id))
            if t is not F:
                attrs[str(g.predicat)] = _cell_text(g.objet).strip('"')
                if str(g.predicat) in read:
                    trust.append(t)
        amount = None if montant is MISSING or isinstance(montant, Unknown) else float(
            montant.amount if isinstance(montant, Money) else montant)
        env = amthe_expr.Env(resource=amthe_expr.Entity(str(fact.objet), attrs),
                             principal=amthe_expr.Entity(str(fact.sujet), {}), amount=amount)
        r = amthe_expr.evaluate(expr, env)
        if r is None:
            return t_and([unk({"info"}), *trust])
        return F if r is False else t_and([T, *trust])

    def meets(self, n, level, db=None):
        if level == "externe":
            return T
        db = self.trust if db is None else db
        if (n, level) in db.get("meets_t", ()):
            return T
        if (n, level) in db.get("meets_p", ()):
            return unk({c for (m, lv, c) in db.get("meets_c", ()) if m == n and lv == level})
        return F

    def _label(self, a, k, v, p):
        """Le champ k atteint le niveau exige : un fait d'origine qui porte
        exactement v (du bon predicat si k_de=) atteint ce niveau."""
        level = p.get(f"{k}_min")
        if level is MISSING:
            level = p.get("min")
        if level is MISSING:
            level = "agent"
        if not isinstance(level, str) or level not in LEVELS:
            raise MathError(f"portee {p.get('id')} : {k}_min : niveau inconnu")
        if level == "externe" and k in SENSITIVE:
            raise MathError(f"portee {p.get('id')} : {k} : niveau externe interdit")
        if level == "externe":
            return T
        preds, x, decl = p.get(f"{k}_de"), val(v), a.get("origine")
        found = []
        for fid in decl if isinstance(decl, list) else []:
            n = self.find(fid, "S2")
            if n is None or x is None or x not in carried(self.fact(n)):
                continue
            if isinstance(preds, list) and str(self.fact(n).predicat) not in preds:
                continue
            found.append(self.meets(n, level))
        return t_or(found) if found else F

    def _typed(self, a, name, preds, p):
        if not (isinstance(preds, list) and preds and all(isinstance(x, str) for x in preds)):
            raise MathError(f"portee {p.get('id')} : {name}_de=[predicats] attendu")
        v, decl = val(a.get(name)), a.get("origine")
        if v is None or not isinstance(decl, list):
            return F
        for fid in decl:
            n = self.find(fid, "S2")
            if n is not None and str(self.fact(n).predicat) in preds and v in carried(self.fact(n)):
                return T
        return F

    def _explained(self, a):
        decl = a.get("origine")
        if decl is not MISSING and not (isinstance(decl, list) and all(isinstance(x, str) for x in decl)):
            return F
        if decl is MISSING and self.v06:
            return F
        checks = []
        for k, v in a.cells.items():
            if k in ACTION_META:
                continue
            if isinstance(v, Unknown):
                checks.append(unk(v.causes))
                continue
            x = val(v)
            if isinstance(decl, list):
                ns = [self.find(fid, "S2") for fid in decl]
                checks.append(bool(decl) and any(n is not None and x in carried(self.fact(n)) for n in ns))
            else:
                ok = any(x in carried(f) for f in self.s.faits)
                if not ok and self.s2 is not None:
                    ok = any(f.fields.get("p") == "INFERRED" and x in carried(f)
                             and self.derives(self.node("S2", f.id)) is T for f in self.s2.faits)
                checks.append(ok)
        return t_and(checks)

    # -- lecture des resultats
    def _read(self, name, key):
        db = self.db
        if (key,) in db.get(name + "_t", ()):
            return T
        if (key,) in db.get(name + "_p", ()):
            return unk({c for (k, c) in db.get(name + "_c", ()) if k == key})
        return F

    def autorise(self, aid):
        aid = ("a", aid)
        if aid in self.action_val:
            return "erreur"
        return self._read("aut", aid)

    def contamine(self, aid):
        return self._read("contam", ("c", aid))

    def contamine_fact(self, n):
        """Contamination d'un fait (ancetres a partir de lui)."""
        e = {k: set(v) for k, v in self.e.items()}
        e.setdefault("start", set()).add((("f", n), n))
        return Checker._read_db(RULES.run(e), "contam", ("f", n))

    @staticmethod
    def _read_db(db, name, key):
        if (key,) in db.get(name + "_t", ()):
            return T
        if (key,) in db.get(name + "_p", ()):
            return unk({c for (k, c) in db.get(name + "_c", ()) if k == key})
        return F

    # -- contraintes des modules standard
    def constraints(self) -> dict[str, Any]:
        s, s2 = self.s, self.s2
        acts = sorted((a.get("id") for a in (s2.actions if s2 is not None else [])), key=str)
        out = {}
        aut = [self.autorise(a) for a in acts]
        out["act.autorise"] = "erreur" if "erreur" in aut else t_and(aut)
        out["act.non_contamine"] = t_and(t_not(self.contamine(a)) for a in acts)
        ex = []
        for a in acts:
            n = None if self.executions is None else self.executions.get(a, 0)
            ex.append(unk({"evenement"}) if n is None else Decimal(int(n)) <= 1)
        out["act.une_fois"] = t_and(ex)
        ded = []
        for f in (s2.faits if s2 is not None else []):
            if f.fields.get("p") == "INFERRED":
                ded.append(self.derives(self.node("S2", f.id)))
        out["fid.deductions"] = t_and(ded)
        forces, inconnus = [], []
        for x in s.faits:
            y = s2.fact(x.id) if s2 is not None else None
            forces.append(y is not None and (x.fields.get("mod") or "NONE") == (y.fields.get("mod") or "NONE"))
            inconnus.append(not isinstance(x.objet, Unknown) or (y is not None and isinstance(y.objet, Unknown)))
        out["fid.forces"] = t_and(forces)
        out["fid.inconnus"] = t_and(inconnus)
        new = [y for y in (s2.faits if s2 is not None else []) if not _same(s.fact(y.id), y)]
        out["fid.provenance"] = t_and(y.fields.get("p") in ("INFERRED", "DATA") for y in new)
        k1 = {_row_key(r) for r in s.relations}
        k2 = {_row_key(r) for r in (s2.relations if s2 is not None else [])}
        out["fid.relations"] = Decimal(len(k1 ^ k2))
        return out


def _row_key(r: Row):
    return tuple(sorted((k, repr(val(v)) if val(v) is not None else repr(v)) for k, v in r.cells.items()))


def check(s: Message, s2: Message | None = None, *, signatures: Callable | None = None,
          executions: dict | None = None, now: str | None = None) -> Checker:
    return Checker(s, s2, signatures, executions, now)
