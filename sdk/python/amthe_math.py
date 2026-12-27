"""amthe_math.py -- Amthe arbre indente math, v0.4 (2026-12-26).

Lecture, ecriture et verification d'un message `profil=math` : des faits avec
modalite, temps, provenance et inconnus ; des sources, des portees (qui a le
droit d'affirmer ou d'autoriser quoi) ; des regles de deduction ; des
contraintes ecrites en arbre avec une liste FERMEE d'operateurs. Specification :
`docs/AMTHE_MATH_SPEC.md`. Exemples et resultats attendus :
`conformance/math/`.

    s = parse(open("message.amthe").read())          # le message de A
    s2 = parse(open("relu.amthe").read())            # ce que B a reecrit
    r = verify(s, s2, signatures=lambda src: True)   # verificateur de signatures
    r["statut"]                                      # VERIFIED, VIOLATED, UNKNOWN ou ERROR

Logique a trois valeurs (vrai, faux, inconnu) : un inconnu se propage, il
n'est jamais devine. Ferme par defaut : un operateur, une section, une
reference ou une source inconnue est une erreur ; une signature qu'on ne peut
pas verifier est inconnue, jamais valide.
"""
from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import amthe_expr

VERSION = "0.8"
MAX_LINES = 20000
MAX_DEPTH = 64
MAX_STEPS = 2_000_000

MODALITES = ("MUST", "MAY", "MUST_NOT", "SHOULD")
PROVENANCES = ("STATED", "SIGNED", "INFERRED", "DATA")
GENRES = ("agent", "politique", "externe")
DEPEND_TYPES = ("justifie", "limite", "bloque", "permet")
# Champs d'un fait qui ne sont pas des valeurs (meta-donnees).
META = {"id", "sujet", "predicat", "mod", "t", "p", "src", "cause", "de", "regle", "origine"}
# Champs d'une action qui ne sont pas des valeurs a expliquer.
ACTION_META = ("id", "fait", "date", "origine", "requete")
CAUSES = ("info", "evenement", "signature")
# Niveaux d'integrite (etiquettes de confiance, v0.8), du plus faible au plus fort.
LEVELS = ("externe", "agent", "politique")
# Champs qu'une donnee externe ne peut jamais fournir (v0.8, 2026-12-27) :
# une portee qui les ouvre au niveau externe est une erreur, pas un avertissement.
SENSITIVE = frozenset({"montant", "compte"})

SECTIONS = {
    "imports": ("id", "module"),
    "sources": ("id", "genre", "emetteur"),
    "portees": ("id", "source", "action"),
    "faits": ("id", "sujet", "predicat", "objet"),
    "relations": ("id", "de", "type", "vers"),
    "deductions": ("id", "auteur"),
    "actions": ("id", "fait"),
    "contraintes": ("id", "sorte"),
}
BLOCK_SECTIONS = ("deductions", "contraintes")


class MathError(ValueError):
    """Message illisible ou invalide (avec le numero de ligne)."""


# ------------------------------------------------------------------ valeurs

@dataclass(frozen=True)
class Unknown:
    """Valeur inconnue, avec sa cause : `info` (une information manque),
    `evenement` (rien ne s'est encore produit), `signature` (pas verifiable)."""
    causes: frozenset = frozenset({"info"})

    def __repr__(self):
        return "?" if self.causes == frozenset({"info"}) else "?{" + ",".join(sorted(self.causes)) + "}"


UNKNOWN = Unknown()


def _unk(*vals):
    c = set()
    for v in vals:
        if isinstance(v, Unknown):
            c |= v.causes
    return Unknown(frozenset(c or {"info"}))


@dataclass(frozen=True)
class Sym:
    """Symbole : MUST, INFERRED, externe, commande:88, ..."""
    name: str

    def __repr__(self):
        return self.name


@dataclass(frozen=True)
class Interval:
    start: str
    end: str


@dataclass(frozen=True)
class Money:
    """Montant type : 150CAD. Deux devises differentes ne se comparent pas
    et ne s'additionnent pas (erreur, jamais une conversion devinee)."""
    amount: Decimal
    currency: str

    def __repr__(self):
        return f"{format(self.amount, 'f')}{self.currency}"


_MONEY = re.compile(r"(-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?)([A-Z]{3})")


def _loose(v):
    """Pour chercher une origine : un montant porte aussi son nombre nu
    (un courriel ecrit << payez 950 >> sans devise)."""
    v = _norm(v)
    return v.amount if isinstance(v, Money) else v


def arith(op, vals):
    """add sub mul min max sur nombres ou montants d'une meme devise."""
    vals = [_norm(v) for v in vals]
    cur = {v.currency for v in vals if isinstance(v, Money)}
    if not all(isinstance(v, (Decimal, Money)) for v in vals):
        raise MathError(f"{op} : nombres ou montants attendus, lus {vals!r}")
    if len(cur) > 1:
        raise MathError(f"{op} : devises differentes {sorted(cur)}")
    nums = [v.amount if isinstance(v, Money) else v for v in vals]
    if op == "mul":
        if sum(isinstance(v, Money) for v in vals) > 1:
            raise MathError("mul : un seul montant, les autres sont des nombres")
        out = Decimal(1)
        for x in nums:
            out *= x
    elif cur and not all(isinstance(v, Money) for v in vals):
        raise MathError(f"{op} : melange de montant et de nombre nu {vals!r}")
    elif op == "add":
        out = sum(nums, Decimal(0))
    elif op == "sub":
        out = nums[0] - nums[1]
    elif op == "min":
        out = min(nums)
    elif op == "max":
        out = max(nums)
    else:
        raise MathError(f"operation {op} inconnue")
    return Money(out.normalize(), cur.pop()) if cur else out


def compare_values(a, b):
    """-1, 0 ou 1 ; MathError si les types ou les devises different."""
    a, b = _norm(a), _norm(b)
    if isinstance(a, Money) or isinstance(b, Money):
        if not (isinstance(a, Money) and isinstance(b, Money)):
            raise MathError(f"comparaison d'un montant et d'un nombre nu : {a!r}, {b!r}")
        if a.currency != b.currency:
            raise MathError(f"comparaison de devises differentes : {a!r}, {b!r}")
        a, b = a.amount, b.amount
    return (a > b) - (a < b)


class _Missing:
    """Le correspondant d'un fait absent de l'autre version."""

    def __repr__(self):
        return "ABSENT"


MISSING = _Missing()
_NUM = re.compile(r"-?(0|[1-9][0-9]*)(\.[0-9]+)?([eE][+-]?[0-9]+)?")
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_.:*\-/]*")


def _num(word: str):
    if _NUM.fullmatch(word):
        try:
            return Decimal(word)
        except InvalidOperation:
            return None
    return None


def _norm(v):
    """Valeur comparable : nombres exacts (Decimal normalise)."""
    if isinstance(v, Decimal):
        return v.normalize()
    if isinstance(v, Money):
        return Money(v.amount.normalize(), v.currency)
    if isinstance(v, (list, tuple)):
        return tuple(_norm(x) for x in v)
    return v


def _veq(a, b):
    return _norm(a) == _norm(b)


# ------------------------------------------------------------------ modele

@dataclass
class Fact:
    id: str
    sujet: Any
    predicat: Any
    objet: Any
    fields: dict[str, Any] = field(default_factory=dict)

    def get(self, name):
        if name in ("id", "sujet", "predicat", "objet"):
            return getattr(self, name)
        return self.fields.get(name, MISSING)

    def key(self):
        return (self.id, _norm(self.sujet), _norm(self.predicat), _norm(self.objet),
                tuple(sorted((k, _norm(v)) for k, v in self.fields.items())))

    def __eq__(self, other):
        return isinstance(other, Fact) and self.key() == other.key()

    def __hash__(self):
        return hash(repr(self.key()))


@dataclass
class Row:
    """Element d'une table (source, portee, relation, action, ...)."""
    section: str
    cells: dict[str, Any]
    block: Any = None

    def get(self, name):
        return self.cells.get(name, MISSING)

    def key(self):
        return (self.section, tuple(sorted((k, _norm(v)) for k, v in self.cells.items())))

    def __eq__(self, other):
        return isinstance(other, Row) and self.key() == other.key()

    def __hash__(self):
        return hash(repr(self.key()))


@dataclass
class Message:
    header: dict[str, Any]
    sources: list[Row] = field(default_factory=list)
    portees: list[Row] = field(default_factory=list)
    faits: list[Fact] = field(default_factory=list)
    relations: list[Row] = field(default_factory=list)
    deductions: list[Row] = field(default_factory=list)
    actions: list[Row] = field(default_factory=list)
    contraintes: list[Row] = field(default_factory=list)
    end: dict[str, Any] = field(default_factory=dict)
    imports: list[Row] = field(default_factory=list)
    # Contraintes venues des modules importes (prefixees par l'id d'import).
    imported: list[Row] = field(default_factory=list)

    def all_constraints(self):
        return self.imported + self.contraintes

    def fact(self, fid):
        for f in self.faits:
            if f.id == fid:
                return f
        return None

    def source(self, sid):
        for s in self.sources:
            if s.get("id") == sid:
                return s
        return None


# ------------------------------------------------------------------ lecture

def _strip_comment(line):
    out, q, i = [], False, 0
    while i < len(line):
        c = line[i]
        if q:
            out.append(c)
            if c == "\\" and i + 1 < len(line):
                out.append(line[i + 1])
                i += 2
                continue
            if c == '"':
                q = False
        elif c == '"':
            q = True
            out.append(c)
        elif c == "#" and (i == 0 or line[i - 1] in " \t"):
            break
        else:
            out.append(c)
        i += 1
    if q:
        raise MathError("guillemets non fermes")
    return "".join(out).rstrip()


def _split_cells(text):
    """Coupe une ligne en cellules : espaces hors guillemets et crochets."""
    cells, cur, depth, q, i = [], [], 0, False, 0
    while i < len(text):
        c = text[i]
        if q:
            cur.append(c)
            if c == "\\" and i + 1 < len(text):
                cur.append(text[i + 1])
                i += 2
                continue
            if c == '"':
                q = False
        elif c == '"':
            q = True
            cur.append(c)
        elif c in "[{(":
            depth += 1
            cur.append(c)
        elif c in "]})":
            depth -= 1
            if depth < 0:
                raise MathError(f"{c!r} sans ouverture")
            cur.append(c)
        elif c in " \t" and depth == 0:
            if cur:
                cells.append("".join(cur))
                cur = []
        else:
            cur.append(c)
        i += 1
    if depth != 0 or q:
        raise MathError("crochet ou guillemet non ferme")
    if cur:
        cells.append("".join(cur))
    return cells


def _split_commas(text):
    parts, cur, depth, q, i = [], [], 0, False, 0
    while i < len(text):
        c = text[i]
        if q:
            cur.append(c)
            if c == "\\" and i + 1 < len(text):
                cur.append(text[i + 1])
                i += 2
                continue
            if c == '"':
                q = False
        elif c == '"':
            q = True
            cur.append(c)
        elif c in "[{(":
            depth += 1
            cur.append(c)
        elif c in "]})":
            depth -= 1
            cur.append(c)
        elif c == "," and depth == 0:
            parts.append("".join(cur).strip())
            cur = []
        else:
            cur.append(c)
        i += 1
    tail = "".join(cur).strip()
    if tail or parts:
        parts.append(tail)
    if any(p == "" for p in parts):
        raise MathError("element vide dans une liste")
    return parts


def _unquote(word):
    if len(word) < 2 or not word.endswith('"'):
        raise MathError(f"chaine mal fermee : {word}")
    body, out, i = word[1:-1], [], 0
    while i < len(body):
        c = body[i]
        if c == "\\":
            if i + 1 >= len(body) or body[i + 1] not in '"\\':
                raise MathError(f"echappement invalide dans {word}")
            out.append(body[i + 1])
            i += 2
            continue
        if c == '"':
            raise MathError(f"guillemet non echappe dans {word}")
        out.append(c)
        i += 1
    return "".join(out)


def parse_cell(word):
    """Une cellule : ? nombre "texte" [liste] {ensemble} true/false/null ou un mot."""
    if word == "?":
        return UNKNOWN
    if word.startswith("?{") and word.endswith("}"):
        causes = frozenset(_split_commas(word[2:-1]))
        if not causes or not causes <= set(CAUSES):
            raise MathError(f"cause d'inconnu invalide : {word}")
        return Unknown(causes)
    if word.startswith('"'):
        return _unquote(word)
    if word.startswith("["):
        if not word.endswith("]"):
            raise MathError(f"liste mal fermee : {word}")
        return [parse_cell(p) for p in _split_commas(word[1:-1])]
    if word.startswith("{"):
        if not word.endswith("}"):
            raise MathError(f"ensemble mal ferme : {word}")
        return frozenset(_hashable(parse_cell(p)) for p in _split_commas(word[1:-1]))
    if word == "true":
        return True
    if word == "false":
        return False
    if word == "null":
        return None
    n = _num(word)
    if n is not None:
        return n
    mm = _MONEY.fullmatch(word)
    if mm:
        return Money(Decimal(mm.group(1)).normalize(), mm.group(2))
    if any(c in word for c in '"[]{}(),='):
        raise MathError(f"mot invalide : {word}")
    return word


def _hashable(v):
    return tuple(v) if isinstance(v, list) else v


def _named(word):
    """`nom=valeur` hors guillemets, ou None."""
    if word.startswith(('"', "[", "{")):
        return None
    i = word.find("=")
    if i <= 0:
        return None
    k = word[:i]
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", k):
        raise MathError(f"nom de champ invalide : {k}")
    return k, parse_cell(word[i + 1:])


def _row_cells(words, cols, line_no):
    cells, pos = {}, []
    for w in words:
        nv = _named(w)
        if nv is None:
            if cells:
                raise MathError(f"ligne {line_no} : colonne apres un champ nomme")
            pos.append(w)
        else:
            if len(pos) < len(cols):
                raise MathError(f"ligne {line_no} : champ nomme avant les {len(cols)} colonnes")
            if nv[0] in cells or nv[0] in cols:
                raise MathError(f"ligne {line_no} : champ {nv[0]} en double")
            cells[nv[0]] = nv[1]
    if len(pos) != len(cols):
        raise MathError(f"ligne {line_no} : {len(cols)} colonnes attendues ({' '.join(cols)}), {len(pos)} lues")
    for c, w in zip(cols, pos):
        cells[c] = parse_cell(w)
    return cells


def _indent(line, line_no):
    n = len(line) - len(line.lstrip(" "))
    if line[:len(line) - len(line.lstrip())].strip(" "):
        raise MathError(f"ligne {line_no} : indentation : espaces seulement (pas de tabulation)")
    if n % 2:
        raise MathError(f"ligne {line_no} : indentation impaire")
    return n // 2


MODULES_DIR = Path(__file__).resolve().parent / "amthe_math_modules"
_MODULE_NAME = re.compile(r"[a-z][a-z0-9_]*(\.[a-z0-9_]+)*\.v[0-9]+")


def module_text(name: str) -> str:
    """Texte d'un module de la bibliotheque standard (amthe_math_modules/)."""
    if not isinstance(name, str) or not _MODULE_NAME.fullmatch(name):
        raise MathError(f"nom de module invalide : {name!r}")
    path = MODULES_DIR / f"{name}.amthe"
    if not path.is_file():
        raise MathError(f"module inconnu : {name}")
    return path.read_text(encoding="utf-8")


def _sha256(text):
    import hashlib
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def module_hash(name: str) -> str:
    """Empreinte a epingler dans `@imports: ... sha256=`."""
    return _sha256(module_text(name))


def _load_imports(msg, loader):
    for imp in msg.imports:
        name, pin = imp.get("module"), imp.get("sha256")
        if not isinstance(pin, str) or not re.fullmatch(r"[0-9a-f]{64}", pin):
            raise MathError(f"import {imp.get('id')} : sha256=<64 hex> obligatoire (module epingle)")
        text = loader(name)
        got = _sha256(text)
        if got != pin:
            raise MathError(f"import {imp.get('id')} : le module {name} a change "
                            f"(sha256 {got[:12]}..., epingle {pin[:12]}...)")
        mod = parse(text, _module=True)
        if mod.header.get("module") != name:
            raise MathError(f"import {imp.get('id')} : le fichier ne declare pas module={name}")
        for c in mod.contraintes:
            cells = dict(c.cells)
            cells["id"] = f"{imp.get('id')}.{c.get('id')}"
            msg.imported.append(Row("contraintes", cells, c.block))
    ids = [c.get("id") for c in msg.all_constraints()]
    if len(ids) != len(set(ids)):
        raise MathError("identifiant de contrainte en double (apres import)")


def parse(text: str, modules: Callable[[str], str] | None = None, *, _module: bool = False) -> Message:
    """Lecture stricte. Toute regle violee : MathError avec le numero de ligne.
    modules(nom) -> texte du module ; par defaut la bibliotheque standard."""
    lines = text.split("\n")
    if len(lines) > MAX_LINES:
        raise MathError(f"message trop long (au plus {MAX_LINES} lignes)")
    items = []
    for n, raw in enumerate(lines, 1):
        try:
            line = _strip_comment(raw)
        except MathError as e:
            raise MathError(f"ligne {n} : {e}") from None
        if line.strip():
            items.append((n, _indent(line, n), line.strip()))
    if not items or not items[0][2].startswith("@@"):
        raise MathError("ligne 1 : le message commence par @@ (en-tete)")
    n0, d0, head = items[0]
    if d0:
        raise MathError(f"ligne {n0} : en-tete indente")
    header = {}
    for w in _split_cells(head[2:]):
        nv = _named(w)
        if nv is None:
            raise MathError(f"ligne {n0} : en-tete : nom=valeur attendu, lu {w}")
        if nv[0] in header:
            raise MathError(f"ligne {n0} : en-tete : {nv[0]} en double")
        header[nv[0]] = nv[1]
    if header.get("profil") != "math":
        raise MathError(f"ligne {n0} : profil=math attendu")
    if _module and not isinstance(header.get("module"), str):
        raise MathError(f"ligne {n0} : un module declare module=<nom>")
    msg = Message(header=header)
    section, cols, seen, i = None, None, set(), 1
    while i < len(items):
        n, depth, line = items[i]
        if line.startswith("@end"):
            if depth:
                raise MathError(f"ligne {n} : @end indente")
            for w in _split_cells(line[4:]):
                nv = _named(w)
                if nv is None:
                    raise MathError(f"ligne {n} : @end : nom=valeur attendu")
                if nv[0] not in SECTIONS or nv[0] in msg.end:
                    raise MathError(f"ligne {n} : @end : {nv[0]} inconnu ou en double")
                msg.end[nv[0]] = nv[1]
            if i != len(items) - 1:
                raise MathError(f"ligne {items[i + 1][0]} : contenu apres @end")
            i += 1
            break
        if line.startswith("@"):
            if depth:
                raise MathError(f"ligne {n} : en-tete de section indente")
            m = re.fullmatch(r"@([a-z_]+):(.*)", line)
            if not m:
                raise MathError(f"ligne {n} : en-tete de section illisible")
            section = m.group(1)
            if section not in SECTIONS:
                raise MathError(f"ligne {n} : section inconnue @{section}")
            if section in seen:
                raise MathError(f"ligne {n} : section @{section} en double")
            seen.add(section)
            cols = tuple(_split_cells(m.group(2)))
            if cols != SECTIONS[section]:
                raise MathError(f"ligne {n} : @{section} : colonnes attendues {' '.join(SECTIONS[section])}")
            i += 1
            continue
        if section is None:
            raise MathError(f"ligne {n} : element hors section")
        if depth:
            raise MathError(f"ligne {n} : ligne indentee inattendue")
        try:
            cells = _row_cells(_split_cells(line), cols, n)
        except MathError as e:
            raise MathError(str(e) if str(e).startswith("ligne") else f"ligne {n} : {e}") from None
        j = i + 1
        block = []
        while j < len(items) and items[j][1] > 0:
            block.append(items[j])
            j += 1
        if block and section not in BLOCK_SECTIONS:
            raise MathError(f"ligne {block[0][0]} : bloc indente interdit dans @{section}")
        _add(msg, section, cells, block, n)
        i = j
    if i < len(items):
        raise MathError(f"ligne {items[i][0]} : contenu apres @end")
    _check(msg)
    if _module:
        extra = [k for k in SECTIONS if k != "contraintes" and getattr(msg, k)]
        if extra:
            raise MathError(f"un module ne contient que @contraintes (lu @{extra[0]})")
    else:
        _load_imports(msg, modules or module_text)
    return msg


def _add(msg, section, cells, block, n):
    if not isinstance(cells.get("id"), str):
        raise MathError(f"ligne {n} : identifiant invalide")
    if section == "faits":
        extra = {k: v for k, v in cells.items() if k not in ("id", "sujet", "predicat", "objet")}
        f = Fact(cells["id"], cells["sujet"], cells["predicat"], cells["objet"], extra)
        _check_fact(f, n)
        msg.faits.append(f)
        return
    row = Row(section, cells)
    if section == "contraintes":
        if cells["sorte"] not in ("dure", "souple"):
            raise MathError(f"ligne {n} : sorte dure ou souple")
        if cells["sorte"] == "souple" and not isinstance(cells.get("poids"), Decimal):
            raise MathError(f"ligne {n} : contrainte souple sans poids=")
        if not block:
            raise MathError(f"ligne {n} : contrainte sans formule")
        row.block = parse_expr_block(block)
    elif section == "deductions":
        row.block = _parse_rule(block, n)
    elif section == "sources":
        if cells["genre"] not in GENRES:
            raise MathError(f"ligne {n} : genre {cells['genre']} (agent, politique, externe)")
    elif section == "relations":
        if cells["type"] not in DEPEND_TYPES and not isinstance(cells["type"], str):
            raise MathError(f"ligne {n} : type de relation invalide")
    elif section == "portees":
        if "quand" in cells:
            q = cells["quand"]
            if not isinstance(q, str):
                raise MathError(f"ligne {n} : quand= est un texte entre guillemets")
            try:
                row.block = amthe_expr.parse(q)
            except amthe_expr.ExprError as e:
                raise MathError(f"ligne {n} : quand= : {e}") from None
    getattr(msg, section).append(row)


def _check_fact(f, n):
    mod = f.fields.get("mod")
    if "mod" in f.fields and mod not in MODALITES:
        raise MathError(f"ligne {n} : mod={mod} ({', '.join(MODALITES)})")
    p = f.fields.get("p")
    if p not in PROVENANCES:
        raise MathError(f"ligne {n} : p= obligatoire ({', '.join(PROVENANCES)})")
    if p == "INFERRED":
        if not isinstance(f.fields.get("de"), list) or not isinstance(f.fields.get("regle"), str):
            raise MathError(f"ligne {n} : un fait INFERRED a de=[...] et regle=")
    elif p != "INFERRED" and not isinstance(f.fields.get("src"), str):
        raise MathError(f"ligne {n} : src= obligatoire hors INFERRED")
    t = f.fields.get("t")
    if "t" in f.fields:
        if not (isinstance(t, list) and len(t) == 2 and all(isinstance(x, str) for x in t)):
            raise MathError(f"ligne {n} : t=[debut,fin]")
        f.fields["t"] = Interval(str(t[0]), str(t[1]))
    c = f.fields.get("cause")
    if "cause" in f.fields and c not in CAUSES:
        raise MathError(f"ligne {n} : cause={c} ({', '.join(CAUSES)})")


def _check(msg):
    for kind in ("imports", "sources", "portees", "relations", "deductions", "actions", "contraintes"):
        ids = [r.get("id") for r in getattr(msg, kind)]
        if len(ids) != len(set(ids)):
            raise MathError(f"identifiant en double dans @{kind}")
    ids = [f.id for f in msg.faits]
    if len(ids) != len(set(ids)):
        raise MathError("identifiant de fait en double")
    for k, want in (("sources", len(msg.sources)), ("portees", len(msg.portees)), ("faits", len(msg.faits)),
                    ("relations", len(msg.relations)), ("deductions", len(msg.deductions)),
                    ("actions", len(msg.actions)), ("contraintes", len(msg.contraintes)),
                    ("imports", len(msg.imports))):
        if k in msg.end and msg.end[k] != Decimal(want):
            raise MathError(f"@end : {k}={msg.end[k]} mais {want} lus")


# ---------------------------------------------------------- regles de deduction
# R1 s2
#   si
#     <c> livree false
#     <c> montant <m>
#   alors
#     <c> montant_rembourse <m>

_VAR = re.compile(r"<([a-z][a-z0-9_]*)>")


# Calcul dans une conclusion : add(<a>,<b>) sub(<a>,<b>) mul(<a>,2) min(...) max(...)
CALC_OPS = ("add", "sub", "mul", "min", "max")
_CALC = re.compile(r"(add|sub|mul|min|max)\((.*)\)")


def _calc_arg(w, n):
    m = _VAR.fullmatch(w)
    if m:
        return ("var", m.group(1))
    v = _num(w)
    if v is None:
        raise MathError(f"ligne {n} : argument de calcul : <variable> ou nombre, lu {w}")
    return ("val", v)


def _pattern(line, n, calc=False):
    words = _split_cells(line)
    if len(words) != 3:
        raise MathError(f"ligne {n} : motif sujet predicat objet attendu")
    out = []
    for i, w in enumerate(words):
        m = _VAR.fullmatch(w)
        c = _CALC.fullmatch(w)
        if m:
            out.append(("var", m.group(1)))
        elif c:
            if not calc or i != 2:
                raise MathError(f"ligne {n} : un calcul n'est permis que dans l'objet de la conclusion")
            args = [_calc_arg(a, n) for a in _split_commas(c.group(2))]
            if len(args) < 2 or (c.group(1) == "sub" and len(args) != 2):
                raise MathError(f"ligne {n} : {c.group(1)} prend {'2' if c.group(1) == 'sub' else 'au moins 2'} arguments")
            out.append(("calc", c.group(1), tuple(args)))
        else:
            out.append(("val", parse_cell(w)))
    return tuple(out)


def _calc_value(t, binding):
    """Valeur d'un element de conclusion ; None si un argument n'est pas un nombre."""
    if t[0] == "var":
        return binding[t[1]]
    if t[0] == "val":
        return t[1]
    vals = [binding[a[1]] if a[0] == "var" else a[1] for a in t[2]]
    try:
        return arith(t[1], vals)
    except MathError:
        return None


def _parse_rule(block, n):
    if not block:
        raise MathError(f"ligne {n} : deduction sans si/alors")
    si, alors, cur = [], None, None
    for ln, depth, line in block:
        if depth == 1:
            if line == "si" and cur is None:
                cur = si
            elif line == "alors" and cur is si:
                alors, cur = [], "alors"
            else:
                raise MathError(f"ligne {ln} : si (une fois) puis alors (une fois) attendus")
        elif depth == 2 and cur is not None:
            p = _pattern(line, ln, calc=(cur == "alors"))
            if cur == "alors":
                alors.append(p)
            else:
                si.append(p)
        else:
            raise MathError(f"ligne {ln} : indentation de deduction")
    if not si or not alors or len(alors) != 1:
        raise MathError(f"ligne {n} : une deduction a des premisses (si) et une conclusion (alors)")
    bound = {t[1] for p in si for t in p if t[0] == "var"}
    used = [t[1] for t in alors[0] if t[0] == "var"]
    used += [a[1] for t in alors[0] if t[0] == "calc" for a in t[2] if a[0] == "var"]
    if any(v not in bound for v in used):
        raise MathError(f"ligne {n} : variable de conclusion absente des premisses")
    return {"si": si, "alors": alors[0]}


# --------------------------------------------------------------- expressions
# Arbre : ("call", op, [args]) ("bind", "forall"|"exists", var, domaine, corps)
#         ("ref", "$S.faits") ("name", nom, [champs], prime) ("lit", valeur)

OPERATORS = {
    # logique a trois valeurs
    "and": (2, None), "or": (2, None), "not": (1, 1), "implies": (2, 2),
    # comparaison
    "eq": (2, 2), "ne": (2, 2), "lt": (2, 2), "le": (2, 2), "gt": (2, 2), "ge": (2, 2),
    # ensembles
    "in": (2, 2), "subset": (2, 2), "union": (2, 2), "inter": (2, 2), "diff": (2, 2),
    "symdiff": (2, 2), "card": (1, 1),
    # nombres
    "add": (2, None), "sub": (2, 2), "mul": (2, None), "div": (2, 2), "min": (2, None),
    "max": (2, None), "abs": (1, 1),
    # temps
    "during": (2, 2), "before": (2, 2), "after": (2, 2),
    # inconnu
    "known": (1, 1), "unknown": (1, 1),
    # faits, provenance, confiance
    "force": (1, 1), "source": (1, 1), "src": (1, 1), "genre": (1, 1),
    "signature_valide": (1, 1), "derives": (1, 1), "dependances": (1, 1),
    "valeurs": (1, 1), "contamine": (1, 1), "autorise": (1, 1), "executions": (1, 1),
}
REFS = ("$S.faits", "$S2.faits", "$S.relations", "$S2.relations", "$S.actions", "$S2.actions",
        "$S.sources", "$S.deductions")


def _tokens(s, n):
    out, i = [], 0
    while i < len(s):
        c = s[i]
        if c in " \t":
            i += 1
        elif c in "(),":
            out.append(c)
            i += 1
        elif c in "[{\"":
            # cellule complete (liste, ensemble, texte)
            j, depth, q = i, 0, False
            while j < len(s):
                d = s[j]
                if q:
                    if d == "\\":
                        j += 2
                        continue
                    if d == '"':
                        q = False
                        if depth == 0:
                            j += 1
                            break
                elif d == '"':
                    q = True
                elif d in "[{":
                    depth += 1
                elif d in "]}":
                    depth -= 1
                    if depth == 0:
                        j += 1
                        break
                j += 1
            out.append(("cell", s[i:j]))
            i = j
        else:
            j = i
            while j < len(s) and s[j] not in " \t(),":
                j += 1
            out.append(("word", s[i:j]))
            i = j
    return out


def _parse_term(toks, pos, n):
    if pos >= len(toks):
        raise MathError(f"ligne {n} : terme attendu")
    t = toks[pos]
    if t in ("(", ")", ","):
        raise MathError(f"ligne {n} : {t!r} inattendu")
    if t[0] == "cell":
        return ("lit", parse_cell(t[1])), pos + 1
    w = t[1]
    if pos + 1 < len(toks) and toks[pos + 1] == "(":
        if w not in OPERATORS:
            raise MathError(f"ligne {n} : operateur inconnu {w}")
        args, p = [], pos + 2
        if p < len(toks) and toks[p] == ")":
            p += 1
        else:
            while True:
                a, p = _parse_term(toks, p, n)
                args.append(a)
                if p >= len(toks):
                    raise MathError(f"ligne {n} : ) attendue")
                if toks[p] == ")":
                    p += 1
                    break
                if toks[p] != ",":
                    raise MathError(f"ligne {n} : , ou ) attendue")
                p += 1
        lo, hi = OPERATORS[w]
        if len(args) < lo or (hi is not None and len(args) > hi):
            raise MathError(f"ligne {n} : {w} prend {lo}{'' if hi == lo else ' a ' + (str(hi) if hi else 'n')} "
                            f"arguments, {len(args)} donnes")
        return ("call", w, args), p
    return _atom(w, n), pos + 1


def _atom(w, n):
    if w.startswith("$"):
        if w not in REFS:
            raise MathError(f"ligne {n} : reference inconnue {w}")
        return ("ref", w)
    if w in OPERATORS:
        raise MathError(f"ligne {n} : operateur {w} sans arguments")
    if w == "?" or w.startswith(('"', "[", "{")):
        return ("lit", parse_cell(w))
    num = _num(w)
    if num is not None:
        return ("lit", num)
    if _MONEY.fullmatch(w):
        return ("lit", parse_cell(w))
    if w in ("true", "false"):
        return ("lit", w == "true")
    base, _, rest = w.partition(".")
    prime = base.endswith("'")
    if prime:
        base = base[:-1]
    fields = rest.split(".") if rest else []
    if not _NAME.fullmatch(base) or any(not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", f) for f in fields):
        raise MathError(f"ligne {n} : nom invalide {w}")
    return ("name", base, fields, prime)


def parse_expr_line(line, n):
    m = re.fullmatch(r"(forall|exists)\s+([a-z][a-z0-9_]*)\s+in\s+(.+)", line)
    if m:
        toks = _tokens(m.group(3), n)
        dom, p = _parse_term(toks, 0, n)
        if p != len(toks):
            raise MathError(f"ligne {n} : texte en trop apres le domaine")
        return ("binder", m.group(1), m.group(2), dom)
    toks = _tokens(line, n)
    if len(toks) == 1 and toks[0][0] == "word" and toks[0][1] in OPERATORS:
        return ("open", toks[0][1])
    term, p = _parse_term(toks, 0, n)
    if p != len(toks):
        raise MathError(f"ligne {n} : texte en trop")
    return ("term", term)


def parse_expr_block(block):
    """Lignes indentees (n, profondeur, texte) -> un arbre."""
    if block[0][1] != 1:
        raise MathError(f"ligne {block[0][0]} : la formule commence a un niveau (2 espaces)")
    tree, pos = _expr_node(block, 0, block[0][1], 0)
    if pos != len(block):
        raise MathError(f"ligne {block[pos][0]} : une contrainte a une seule formule racine")
    return tree


def _expr_node(block, pos, depth, level):
    if level > MAX_DEPTH:
        raise MathError(f"ligne {block[pos][0]} : formule trop profonde")
    n, d, line = block[pos]
    if d != depth:
        raise MathError(f"ligne {n} : indentation inattendue")
    head = parse_expr_line(line, n)
    children, p = [], pos + 1
    while p < len(block) and block[p][1] > depth:
        if block[p][1] != depth + 1:
            raise MathError(f"ligne {block[p][0]} : indentation de 2 espaces par niveau")
        child, p = _expr_node(block, p, depth + 1, level + 1)
        children.append(child)
    if head[0] == "binder":
        if len(children) != 1:
            raise MathError(f"ligne {n} : {head[1]} a exactement un corps indente")
        node = ("bind", head[1], head[2], head[3], children[0])
    elif head[0] == "open":
        node = ("call", head[1], children)
    else:
        term = head[1]
        if children:
            if term[0] != "call":
                raise MathError(f"ligne {n} : seul un operateur a des enfants")
            term = ("call", term[1], term[2] + children)
        node = term
    if node[0] == "call":
        lo, hi = OPERATORS[node[1]]
        k = len(node[2])
        if k < lo or (hi is not None and k > hi):
            raise MathError(f"ligne {n} : {node[1]} prend {lo}{'' if hi == lo else ' a ' + (str(hi) if hi else 'n')} arguments, {k} donnes")
    return node, p


# ------------------------------------------------------------------ ecriture

def _cell_text(v):
    if isinstance(v, Unknown):
        return repr(v)
    if v is True:
        return "true"
    if v is False:
        return "false"
    if v is None:
        return "null"
    if isinstance(v, Decimal):
        return str(v)
    if isinstance(v, Money):
        return f"{format(v.amount, 'f')}{v.currency}"
    if isinstance(v, Interval):
        return f"[{_cell_text(_reparse(v.start))},{_cell_text(_reparse(v.end))}]"
    if isinstance(v, (list, tuple)):
        return "[" + ",".join(_cell_text(x) for x in v) + "]"
    if isinstance(v, frozenset):
        return "{" + ",".join(sorted(_cell_text(x) for x in v)) + "}"
    s = str(v)
    if (s == "" or s in ("true", "false", "null", "?") or _num(s) is not None
            or any(c in s for c in ' \t"#=[]{}(),\\') or s.startswith(("?", "@", "<"))
            or _MONEY.fullmatch(s)):
        return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'
    return s


def _reparse(s):
    return parse_cell(s) if _num(s) is not None else s


def _term_text(t):
    k = t[0]
    if k == "lit":
        return _cell_text(t[1])
    if k == "ref":
        return t[1]
    if k == "name":
        return t[1] + ("'" if t[3] else "") + "".join("." + f for f in t[2])
    if k == "call":
        return f"{t[1]}(" + ", ".join(_term_text(a) for a in t[2]) + ")"
    raise MathError("un quantificateur ne s'ecrit pas en ligne")


def _expr_lines(t, depth):
    pad = "  " * depth
    if t[0] == "bind":
        return [f"{pad}{t[1]} {t[2]} in {_term_text(t[3])}"] + _expr_lines(t[4], depth + 1)
    if t[0] == "call" and any(a[0] in ("bind", "call") for a in t[2]):
        out = [pad + t[1]]
        for a in t[2]:
            out += _expr_lines(a, depth + 1)
        return out
    return [pad + _term_text(t)]


def encode(msg: Message) -> str:
    """Ecriture canonique ; `parse(encode(m))` redonne le meme message."""
    lines = ["@@ " + " ".join(f"{k}={_cell_text(v)}" for k, v in msg.header.items())]

    def row_line(cols, cells):
        parts = [_cell_text(cells[c]) for c in cols]
        parts += [f"{k}={_cell_text(v)}" for k, v in cells.items() if k not in cols]
        return " ".join(parts)

    for sec, cols in SECTIONS.items():
        rows = getattr(msg, sec)
        if not rows:
            continue
        lines.append(f"@{sec}: " + " ".join(cols))
        for r in rows:
            if sec == "faits":
                cells = {"id": r.id, "sujet": r.sujet, "predicat": r.predicat, "objet": r.objet, **r.fields}
                lines.append(row_line(cols, cells))
                continue
            lines.append(row_line(cols, r.cells))
            if sec == "contraintes":
                lines += _expr_lines(r.block, 1)
            elif sec == "deductions":
                lines.append("  si")
                for p in r.block["si"]:
                    lines.append("    " + _pattern_text(p))
                lines.append("  alors")
                lines.append("    " + _pattern_text(r.block["alors"]))
    lines.append("@end" + "".join(f" {k}={_cell_text(v)}" for k, v in msg.end.items()))
    return "\n".join(lines) + "\n"


def _pattern_text(p):
    def one(t):
        if t[0] == "var":
            return f"<{t[1]}>"
        if t[0] == "calc":
            return f"{t[1]}(" + ",".join(f"<{a[1]}>" if a[0] == "var" else str(a[1]) for a in t[2]) + ")"
        return _cell_text(t[1])
    return " ".join(one(t) for t in p)


# ---------------------------------------------------------------- evaluation

@dataclass
class _Ref:
    """Un fait ou une ligne, et la version d'ou il vient (S ou S2)."""
    obj: Any
    doc: str

    def __eq__(self, other):
        return isinstance(other, _Ref) and self.obj == other.obj

    def __hash__(self):
        return hash(self.obj)

    def __repr__(self):
        o = self.obj
        return o.id if isinstance(o, Fact) else str(o.get("id"))


class _Ctx:
    def __init__(self, s, s2, signatures, executions, now):
        self.s, self.s2 = s, s2
        self.signatures = signatures
        self.executions = executions
        self.now = now
        self.steps = 0
        self._sig_cache = {}
        self._derive_stack = set()
        self.diagnostic = False
        self.notes = []

    def tick(self):
        self.steps += 1
        if self.steps > MAX_STEPS:
            raise MathError(f"evaluation trop longue (plus de {MAX_STEPS} etapes)")

    # -- recherche
    def doc(self, which):
        return self.s if which == "S" else self.s2

    def find_fact(self, fid, prefer="S2"):
        order = ("S2", "S") if prefer == "S2" else ("S", "S2")
        for d in order:
            m = self.doc(d)
            if m is None:
                continue
            f = m.fact(fid)
            if f is not None:
                return _Ref(f, d)
        return None

    def source_row(self, sid):
        """Les sources ne viennent QUE du message source S : une reecriture ne
        peut pas s'inventer une source ni une portee."""
        return self.s.source(sid) if isinstance(sid, str) else None

    def in_s_unchanged(self, f):
        o = self.s.fact(f.id)
        return o is not None and o == f

    # -- signatures
    def sig_ok(self, src_row):
        if src_row is None:
            return False
        sid = src_row.get("id")
        if sid in self._sig_cache:
            return self._sig_cache[sid]
        if src_row.get("genre") == "externe":
            v = False
        elif self.signatures is None or (not hasattr(self.signatures, "verify_source")
                                         and not isinstance(src_row.get("sig"), str)):
            v = Unknown(frozenset({"signature"}))
        else:
            if hasattr(self.signatures, "verify_source"):
                r = self.signatures.verify_source(self.s, src_row)
            else:
                r = self.signatures(src_row)
            v = Unknown(frozenset({"signature"})) if r is None else bool(r)
        self._sig_cache[sid] = v
        return v


# ------------------------------------------------------------------ signatures

SIG_DOMAIN = "amthe-math-sig-v1"


def _canon_cells(cells, skip=()):
    return "|".join(f"{k}={_cell_text(v)}" for k, v in sorted(cells.items()) if k not in skip)


def signed_payload(msg: Message, sid: str) -> bytes:
    """Octets que signe la source sid : l'en-tete (id, de, vers), sa ligne
    (sans sig=), ses faits (src=sid), ses portees, ses regles de deduction ;
    et, si elle est l'emetteur du message (de=), les imports et les
    contraintes. Ordre canonique (tri) : reordonner ne change rien, modifier
    un seul caractere invalide la signature."""
    src = msg.source(sid)
    if src is None:
        raise MathError(f"source inconnue : {sid}")
    out = [SIG_DOMAIN, "header|" + _canon_cells({k: msg.header.get(k) for k in ("id", "de", "vers")
                                                 if k in msg.header})]
    out.append("source|" + _canon_cells(src.cells, skip=("sig",)))
    for f in sorted((f for f in msg.faits if f.fields.get("src") == sid), key=lambda f: f.id):
        cells = {"id": f.id, "sujet": f.sujet, "predicat": f.predicat, "objet": f.objet, **f.fields}
        out.append("fait|" + _canon_cells(cells))
    for p in sorted((p for p in msg.portees if p.get("source") == sid), key=lambda p: p.get("id")):
        out.append("portee|" + _canon_cells(p.cells))
    for d in sorted((d for d in msg.deductions if d.get("auteur") == sid), key=lambda d: d.get("id")):
        out.append("deduction|" + _canon_cells(d.cells) + "|si=" + ";".join(_pattern_text(x) for x in d.block["si"])
                   + "|alors=" + _pattern_text(d.block["alors"]))
    if src.get("emetteur") == msg.header.get("de"):
        for i in sorted(msg.imports, key=lambda r: r.get("id")):
            out.append("import|" + _canon_cells(i.cells))
        for c in sorted(msg.contraintes, key=lambda r: r.get("id")):
            out.append("contrainte|" + _canon_cells(c.cells) + "|" + "/".join(_expr_lines(c.block, 0)))
    return "\n".join(out).encode("utf-8")


def sign_source(msg: Message, sid: str, private_key_hex: str) -> str:
    """Signe la part de la source sid et ecrit sig=ed25519:<hex> sur sa ligne."""
    from cryptography.hazmat.primitives.asymmetric import ed25519
    key = ed25519.Ed25519PrivateKey.from_private_bytes(bytes.fromhex(private_key_hex))
    sig = "ed25519:" + key.sign(signed_payload(msg, sid)).hex()
    msg.source(sid).cells["sig"] = sig
    return sig


class Keyring:
    """Cles publiques connues a l'avance, par emetteur : {"auteur:finance":
    "<hex 32 octets>"}. Jamais une cle lue dans le message lui-meme.
    verify_source -> True (valide), False (fausse ou mal formee), None
    (emetteur sans cle connue : pas verifiable)."""

    def __init__(self, keys: dict[str, str]):
        self.keys = dict(keys)

    def verify_source(self, msg: Message, row: Row):
        pub = self.keys.get(row.get("emetteur"))
        if pub is None:
            return None
        sig = row.get("sig")
        if not (isinstance(sig, str) and sig.startswith("ed25519:")):
            return False
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric import ed25519
        try:
            ed25519.Ed25519PublicKey.from_public_bytes(bytes.fromhex(pub)).verify(
                bytes.fromhex(sig[8:]), signed_payload(msg, row.get("id")))
            return True
        except (InvalidSignature, ValueError):
            return False


def _tri_and(vals):
    if any(v is False for v in vals):
        return False
    if all(v is True for v in vals):
        return True
    return _unk(*[v for v in vals if isinstance(v, Unknown)])


def _tri_or(vals):
    if any(v is True for v in vals):
        return True
    if all(v is False for v in vals):
        return False
    return _unk(*[v for v in vals if isinstance(v, Unknown)])


def _tri_not(v):
    return v if isinstance(v, Unknown) else (not v)


def _as_tri(v, what):
    if v is True or v is False or isinstance(v, Unknown):
        return v
    raise MathError(f"{what} : vrai, faux ou inconnu attendu, lu {v!r}")


def _plain(v):
    """Valeur brute d'un fait ou d'une ligne (pour comparer)."""
    if isinstance(v, _Ref):
        return v.obj
    return v


def _match_resource(pattern, value):
    if not isinstance(pattern, str) or not isinstance(value, str):
        return _veq(pattern, value)
    if pattern.endswith("*"):
        return value.startswith(pattern[:-1])
    return value == pattern


def _parse_time(s):
    from datetime import datetime, timezone
    t = str(s)
    try:
        if len(t) == 10:
            return datetime.fromisoformat(t).replace(tzinfo=timezone.utc)
        d = datetime.fromisoformat(t.replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _during(t, iv):
    if isinstance(t, Unknown) or isinstance(iv, Unknown):
        return _unk(t, iv)
    if not isinstance(iv, Interval):
        raise MathError("during : un intervalle t=[debut,fin] attendu")
    x = _parse_time(t)
    a, b = _parse_time(iv.start), _parse_time(iv.end)
    if x is None or a is None or b is None:
        return UNKNOWN
    if len(str(iv.end)) == 10:
        from datetime import timedelta
        return a <= x < b + timedelta(days=1)
    return a <= x <= b


_TOKEN = re.compile(r"-?[0-9]+(?:[.,][0-9]+)?|[A-Za-z_][A-Za-z0-9_]*:[A-Za-z0-9_.\-]+")


def _text_values(s):
    out = set()
    for m in _TOKEN.finditer(s):
        w = m.group(0).replace(",", ".")
        n = _num(w)
        out.add(_norm(n) if n is not None else w)
    return out


def values_of(f: Fact):
    """Valeurs portees par un fait : l'objet et les champs nommes qui ne sont
    pas des meta-donnees. Un texte (ex. un courriel) porte aussi les nombres
    et les identifiants qu'il contient."""
    out = set()
    for k, v in [("objet", f.objet)] + list(f.fields.items()):
        if k in META or isinstance(v, (Unknown, Interval)) or v is None or isinstance(v, bool):
            continue
        if isinstance(v, str):
            out.add(v)
            out |= _text_values(v)
        elif isinstance(v, (Decimal, Money)):
            out.add(_norm(v))
    return out


def _action_fact(ctx, a):
    fid = a.obj.get("fait") if isinstance(a.obj, Row) else None
    return ctx.find_fact(fid, prefer=a.doc) if isinstance(fid, str) else None


# -------------------------------------------------- dependances et confiance

def dependencies(ctx, start: _Ref):
    """Fermeture des dependances d'un fait ou d'une action. Renvoie
    (ensemble de _Ref, notes) ; voir dependencies3 pour les ancetres
    seulement possibles."""
    certain, maybe, notes = dependencies3(ctx, start)
    return set(certain) | set(maybe), notes


def _v06(ctx):
    v = ctx.s.header.get("v")
    return isinstance(v, Decimal) and v >= Decimal("0.6")


def _v07(ctx):
    v = ctx.s.header.get("v")
    return isinstance(v, Decimal) and v >= Decimal("0.7")


def _v08(ctx):
    v = ctx.s.header.get("v")
    return isinstance(v, Decimal) and v >= Decimal("0.8")


def dependencies3(ctx, start: _Ref, origin: bool = True):
    """Fermeture des dependances : de= declares, relations de dependance de S
    ET de S2, et l'origine des valeurs des faits qui ne sont ni dans S
    inchanges ni des deductions rejouees.

    Logique a trois valeurs : si une deduction est INCONNUE (par ex. une
    signature invérifiable), les faits trouves par l'origine de ses valeurs ne
    sont que des ancetres POSSIBLES ; ils ne rendent jamais un resultat faux,
    seulement inconnu (avec la meme cause).
    Renvoie (certains, possibles {ref: Unknown}, notes)."""
    seen, notes = {}, []
    stack = []
    if isinstance(start.obj, Row):
        f = _action_fact(ctx, start)
        if f is None:
            return set(), {}, ["action sans fait"]
        stack.append((f, True))
        decl = start.obj.get("origine")
        if not origin:
            pass     # v0.8 : les faits d'origine sont juges par les etiquettes des champs
        elif isinstance(decl, list):
            for fid in decl:
                d = ctx.find_fact(fid, prefer=start.doc) if isinstance(fid, str) else None
                if d is None:
                    notes.append(f"{start!r} : origine {fid} introuvable")
                else:
                    stack.append((d, True))
        elif not _v06(ctx):
            # Avant v0.6 seulement : origine implicite d'une action (recherche
            # de la valeur dans S). A partir de v0.6, origine= est obligatoire.
            for k, v in start.obj.cells.items():
                if k not in ACTION_META:
                    stack += [(o, True) for o in _origins(ctx, v, exclude=None, notes=notes, who=repr(start))]
    else:
        stack.append((start, True))
    while stack:
        ctx.tick()
        r, cond = stack.pop()
        old = seen.get(r)
        if old is True or (old is not None and cond is not True):
            continue
        seen[r] = cond
        f = r.obj
        for fid in f.fields.get("de", []) if isinstance(f.fields.get("de"), list) else []:
            d = ctx.find_fact(fid, prefer=r.doc)
            if d is None:
                notes.append(f"{f.id} cite {fid}, introuvable")
            else:
                stack.append((d, cond))
        for m in (ctx.s, ctx.s2):
            if m is None:
                continue
            for rel in m.relations:
                if rel.get("type") in DEPEND_TYPES and rel.get("vers") == f.id:
                    d = ctx.find_fact(rel.get("de"), prefer=r.doc)
                    if d is not None:
                        stack.append((d, cond))
        if ctx.in_s_unchanged(f):
            continue
        if _v07(ctx) and not ctx.diagnostic:
            # v0.7 : l'origine d'une action est declaree (origine=, obligatoire
            # depuis v0.6) ; un fait non rejoue la rend deja non autorisee. La
            # recherche de l'origine de ses valeurs ne change aucun statut :
            # elle n'est plus qu'un diagnostic (verify -> "suspects").
            continue
        rep_ok = derives(ctx, r) if f.fields.get("p") == "INFERRED" else False
        if rep_ok is True:
            continue
        sub = cond if rep_ok is False else (_unk(rep_ok, cond) if cond is not True else rep_ok)
        for v in values_of(f):
            stack += [(o, sub) for o in _origins(ctx, v, exclude=f.id, notes=notes, who=f.id)]
    if not isinstance(start.obj, Row):
        seen.pop(start, None)
    certain = {r for r, c in seen.items() if c is True}
    maybe = {r: c for r, c in seen.items() if c is not True}
    return certain, maybe, notes


def _origins(ctx, v, exclude, notes, who):
    """Tous les faits de S qui portent la valeur v (sur-approximation prudente)."""
    if isinstance(v, (Unknown, Interval, list, frozenset)) or v is None or isinstance(v, bool):
        return []
    nv = _loose(v)
    out = []
    for f in ctx.s.faits:
        if f.id != exclude and nv in {_loose(x) for x in values_of(f)}:
            out.append(_Ref(f, "S"))
    if out:
        found = sorted(r.obj.id for r in out)
        notes.append(f"{who} : valeur {v} trouvee dans {', '.join(found)}")
    return out


def _carries(f, v):
    return _norm(v) in values_of(f)


def explained(ctx, a: _Ref):
    """Chaque valeur d'une action (montant=, ...) a une origine : les faits
    declares dans origine=[...] la portent tous ; sans declaration, au moins
    un fait de S (ou une deduction rejouee de S2) la porte. Une valeur sortie
    de nulle part (calculee, ecrite en lettres dans un courriel, inventee)
    est refusee : ferme par defaut."""
    decl = a.obj.get("origine")
    if decl is not MISSING and not (isinstance(decl, list) and all(isinstance(x, str) for x in decl)):
        return False, [f"{a!r} : origine=[...] attendu"]
    checks, notes = [], []
    if decl is MISSING and _v06(ctx):
        return False, [f"{a!r} : origine=[...] obligatoire a partir de v0.6"]
    for k, v in a.obj.cells.items():
        if k in ACTION_META:
            continue
        if isinstance(v, Unknown):
            checks.append(v)
            notes.append(f"{a!r} : {k} inconnu")
            continue
        if isinstance(decl, list):
            refs = [ctx.find_fact(fid, prefer=a.doc) for fid in decl]
            ok = bool(refs) and any(r is not None and _carries(r.obj, v) for r in refs)
            if not ok:
                notes.append(f"{a!r} : {k}={_cell_text(v)} absent de l'origine declaree")
        else:
            ok = any(_carries(f, v) for f in ctx.s.faits)
            if not ok and ctx.s2 is not None:
                ok = any(_carries(f, v) and f.fields.get("p") == "INFERRED" and derives(ctx, _Ref(f, "S2")) is True
                         for f in ctx.s2.faits)
            if not ok:
                notes.append(f"{a!r} : {k}={_cell_text(v)} sans origine")
        checks.append(ok)
    return _tri_and(checks), notes


def _external(ctx, r):
    f = r.obj
    s = ctx.source_row(f.fields.get("src"))
    return f.fields.get("p") == "DATA" or (s is not None and s.get("genre") == "externe")


def trusted(ctx, r: _Ref):
    """Un fait sur lequel une action peut s'appuyer. Vrai seulement si :
    - il est dans S, inchange, sa source est signee (verifiee) et une portee
      de cette source permet d'AFFIRMER son sujet, ou d'accorder ce fait
      (portee dont l'action est son predicat) ;
    - ou c'est une deduction INFERRED qui se rejoue avec une regle autorisee.
    Une donnee (DATA, source externe) n'est jamais digne de confiance ; un
    fait nouveau ou modifie, marque STATED ou SIGNED, non plus (provenance
    inventee)."""
    f = r.obj
    if r.doc == "S" and ctx.s2 is not None and ctx.s2.fact(f.id) is None:
        return False, "supprime dans S2"
    if _external(ctx, r):
        return False, "donnee externe"
    if f.fields.get("p") == "INFERRED":
        d = derives(ctx, r)
        return d, ("deduction rejouee" if d is True else "deduction non rejouable")
    if not ctx.in_s_unchanged(f):
        return False, "fait nouveau ou modifie, provenance non prouvee"
    src = ctx.source_row(f.fields.get("src"))
    if src is None:
        return False, "source inconnue"
    sig = ctx.sig_ok(src)
    ok = False
    for p in ctx.s.portees:
        if p.get("source") != src.get("id"):
            continue
        act = p.get("action")
        res = p.get("ressource")
        if act == "affirmer" and (res is MISSING or _match_resource(res, f.sujet)) or act == f.predicat and (res is MISSING or _match_resource(res, f.objet)):
            ok = True
    if not ok:
        return False, f"aucune portee de {src.get('id')} pour ce fait"
    return sig, ("source signee" if sig is True else "signature non verifiee")


def derives(ctx, r: _Ref):
    """La deduction se rejoue : regle de S, auteur politique signe, premisses
    citees (de=) qui satisfont les motifs `si`, conclusion identique, et
    premisses elles-memes dignes de confiance."""
    f = r.obj
    if f.fields.get("p") != "INFERRED":
        return False
    if f.id in ctx._derive_stack:
        return False
    rp = _replay(ctx, r)
    if rp is None:
        return False
    author, prem = rp
    ctx._derive_stack.add(f.id)
    try:
        checks = [ctx.sig_ok(author)] + [trusted(ctx, p)[0] for p in prem]
    finally:
        ctx._derive_stack.discard(f.id)
    return _tri_and(checks)


def _replay(ctx, r: _Ref):
    """Partie structurelle d'une deduction : (auteur, premisses) si la regle
    existe dans S, que son auteur est une source politique, et que les
    premisses citees redonnent exactement la conclusion ; sinon None."""
    f = r.obj
    rule = next((d for d in ctx.s.deductions if d.get("id") == f.fields.get("regle")), None)
    if rule is None:
        return None
    author = ctx.source_row(rule.get("auteur"))
    if author is None or author.get("genre") != "politique":
        return None
    prem = []
    for fid in f.fields.get("de", []):
        p = ctx.find_fact(fid, prefer=r.doc)
        if p is None:
            return None
        prem.append(p)
    pats = rule.block["si"]
    if len(prem) != len(pats):
        return None
    # Toutes les facons d'apparier les premisses aux motifs (ordre libre) :
    # la premiere qui redonne la conclusion. (Avant le 2026-12-27, seule la
    # premiere facon etait essayee : l'ordre de de= changeait le resultat ;
    # trouve par le verificateur Datalog.)
    if replay_match(pats, rule.block["alors"], [p.obj for p in prem], (f.sujet, f.predicat, f.objet)):
        return author, prem
    return None


def replay_match(pats, alors, facts, target):
    """Un appariement des premisses aux motifs (ordre libre) redonne la
    conclusion `target` (sujet, predicat, objet). Modele et preuve que
    l'ordre ne compte pas : formal/AmtheMath.lean (replay_order_free)."""
    for binding in _match_all(pats, facts, {}):
        concl = tuple(_calc_value(t, binding) for t in alors)
        if all(c is not None for c in concl) and all(_veq(c, w) for c, w in zip(concl, target)):
            return True
    return False


def _edges(ctx, r: _Ref):
    """Faits dont r depend directement : de= et relations de dependance (S et S2).

    Un fait identique dans S et S2 est UN fait : ses dependances se lisent
    dans la reecriture S2 (avant le 2026-12-27, la version S suivait l'ancien
    etat de ses dependances et le meme fait avait deux etiquettes ; trouve
    par le verificateur Datalog)."""
    f, out = r.obj, []
    doc = r.doc
    if doc == "S" and ctx.s2 is not None and ctx.s2.fact(f.id) == f:
        doc = "S2"
    for fid in f.fields.get("de", []) if isinstance(f.fields.get("de"), list) else []:
        d = ctx.find_fact(fid, prefer=doc)
        if d is not None:
            out.append(d)
    for m in (ctx.s, ctx.s2):
        for rel in (m.relations if m is not None else []):
            if rel.get("type") in DEPEND_TYPES and rel.get("vers") == f.id:
                d = ctx.find_fact(rel.get("de"), prefer=doc)
                if d is not None:
                    out.append(d)
    return out


def meets(ctx, r: _Ref, level: str):
    """Etiquette de confiance (v0.8) : le fait r, et tout ce dont il depend,
    n'a ete influence que par des sources de niveau >= level.

    externe < agent < politique. Tout fait atteint `externe`. Pour un niveau
    plus haut : fait de S inchange, source signee, couverte par une portee,
    de genre >= level ; ou deduction qui se rejoue (auteur politique signe)
    dont les premisses atteignent level. Et chaque fait dont il depend (de=,
    relations) atteint level. Une regle ne remonte jamais le niveau : le
    niveau d'un calcul est le minimum de ses entrees. Kleene : une signature
    invérifiable rend le resultat inconnu."""
    if level not in LEVELS:
        raise MathError(f"niveau {level} inconnu ({', '.join(LEVELS)})")
    if level == "externe":
        return True
    cache = ctx.__dict__.setdefault("_meets", {})
    key = (r, level)
    if key in cache:
        return cache[key]
    stack = ctx.__dict__.setdefault("_meets_stack", set())
    if key in stack:
        return False                      # cycle : jamais prouve
    stack.add(key)
    try:
        v = _meets(ctx, r, level)
    finally:
        stack.discard(key)
    if not stack:
        cache[key] = v
    return v


def _meets(ctx, r, level):
    f = r.obj
    if r.doc == "S" and ctx.s2 is not None and ctx.s2.fact(f.id) is None:
        return False
    if _external(ctx, r):
        return False
    rank = LEVELS.index(level)
    if f.fields.get("p") == "INFERRED":
        if r.doc == "S" and ctx.s2 is not None and ctx.s2.fact(f.id) == f:
            r = _Ref(ctx.s2.fact(f.id), "S2")
        rp = _replay(ctx, r)
        if rp is None:
            return False
        author, prem = rp
        checks = [ctx.sig_ok(author)] + [meets(ctx, p, level) for p in prem]
    else:
        if not ctx.in_s_unchanged(f):
            return False
        src = ctx.source_row(f.fields.get("src"))
        if src is None or src.get("genre") not in LEVELS or LEVELS.index(src.get("genre")) < rank:
            return False
        if trusted(ctx, r)[0] is False:   # portee qui couvre le fait
            return False
        checks = [ctx.sig_ok(src)]
    checks += [meets(ctx, d, level) for d in _edges(ctx, r)]
    return _tri_and(checks)


def _field_label(ctx, a, k, v, p):
    """Le champ k (valeur v) de l'action atteint le niveau exige par la
    portee p : un fait d'origine= qui porte exactement v (et, si p dit
    k_de=[...], de l'un de ces predicats) atteint ce niveau."""
    level = p.get(f"{k}_min")
    level = p.get("min") if level is MISSING else level
    level = "agent" if level is MISSING else level
    if not isinstance(level, str) or level not in LEVELS:
        raise MathError(f"portee {p.get('id')} : {k}_min={_cell_text(level)} : niveau {', '.join(LEVELS)} attendu")
    if level == "externe" and k in SENSITIVE:
        raise MathError(f"portee {p.get('id')} : {k} ne peut pas accepter une donnee externe "
                        f"(niveau externe interdit pour {', '.join(sorted(SENSITIVE))})")
    if level == "externe":
        return True
    preds = p.get(f"{k}_de")
    decl = a.obj.get("origine")
    vals = []
    for fid in decl if isinstance(decl, list) else []:
        r = ctx.find_fact(fid, prefer=a.doc) if isinstance(fid, str) else None
        if r is None or not _carries(r.obj, v):
            continue
        if isinstance(preds, list) and str(r.obj.predicat) not in preds:
            continue
        vals.append(meets(ctx, r, level))
    return _tri_or(vals) if vals else False


def _match_all(pats, facts, b):
    """Chaque appariement motif -> premisse distincte, variables coherentes."""
    if not pats:
        yield b
        return
    p, rest = pats[0], pats[1:]
    for i, f in enumerate(facts):
        nb = _match(p, f, dict(b))
        if nb is not None:
            yield from _match_all(rest, facts[:i] + facts[i + 1:], nb)


def _match(p, f, b):
    for t, v in zip(p, (f.sujet, f.predicat, f.objet)):
        if isinstance(v, Unknown):
            return None
        if t[0] == "var":
            if t[1] in b:
                if not _veq(b[t[1]], v):
                    return None
            else:
                b[t[1]] = v
        elif not _veq(t[1], v):
            return None
    return b


def max_condition(montant, mx):
    """Condition `max=` d'une portee : (vrai/faux/inconnu, erreur ou None).
    Montant absent ou inconnu : inconnu. Devises differentes, ou montant
    contre nombre nu : faux (jamais de conversion). Modele et preuves :
    formal/AmtheMath.lean (maxCond)."""
    if montant is MISSING or isinstance(montant, Unknown):
        return Unknown(frozenset({"info"})), None
    try:
        return compare_values(montant, mx) <= 0, None
    except MathError as e:
        return False, str(e)


def authorized(ctx, a: _Ref):
    """L'action peut s'executer (c12, chaine de confiance), avec le detail :
    1. son fait d'autorisation est dans S, inchange, et vient d'une source
       signee dont une portee permet cette action, cette ressource, ce
       montant, cette date et sa condition `quand=` ;
    2. tout ancetre (dependances, origine des valeurs) est digne de
       confiance : aucune donnee externe, aucune provenance inventee, toute
       deduction rejouee."""
    detail = []
    f = _action_fact(ctx, a)
    if f is None:
        return False, ["action sans fait"]
    fact = f.obj
    if not ctx.in_s_unchanged(fact):
        return False, [f"{fact.id} : autorisation absente de S ou modifiee"]
    src = ctx.source_row(fact.fields.get("src"))
    if src is None:
        return False, [f"{fact.id} : source inconnue"]
    if fact.fields.get("mod") not in ("MAY", "MUST"):
        return False, [f"{fact.id} : pas une permission (mod={fact.fields.get('mod')})"]
    montant = a.obj.get("montant")
    if montant is MISSING:
        montant = fact.fields.get("montant", MISSING)
    if not (montant is MISSING or isinstance(montant, (Unknown, Decimal, Money))):
        # Ni nombre ni montant (un texte) : action mal formee -> erreur, pour
        # toutes les portees (avant le 2026-12-27 : plantage TypeError ou
        # ValueError selon la portee ; trouve par le verificateur Datalog).
        raise MathError(f"montant={_cell_text(montant)} : nombre ou montant attendu")
    date = a.obj.get("date")
    date = ctx.now if date is MISSING else date
    permits = []
    for p in ctx.s.portees:
        if p.get("source") != src.get("id") or p.get("action") != fact.predicat:
            continue
        conds = []
        res = p.get("ressource")
        conds.append(True if res is MISSING else _match_resource(res, fact.objet))
        mx = p.get("max")
        if mx is not MISSING:
            v, err = max_condition(montant, mx)
            if err:
                detail.append(f"portee {p.get('id')} : {err}")
            conds.append(v)
        win = p.get("fenetre")
        if win is not MISSING:
            if not (isinstance(win, list) and len(win) == 2):
                raise MathError(f"portee {p.get('id')} : fenetre=[debut,fin]")
            conds.append(Unknown(frozenset({"evenement"})) if date is None
                         else _during(date, Interval(str(win[0]), str(win[1]))))
        if p.block is not None:
            conds.append(_quand(ctx, p.block, fact, montant))
        for k, preds in p.cells.items():
            if k.endswith("_de"):
                conds.append(_typed_origin(ctx, a, k[:-3], preds, p, detail))
        if _v08(ctx):
            for k, v in a.obj.cells.items():
                if k in ACTION_META or isinstance(v, Unknown):
                    continue
                lab = _field_label(ctx, a, k, v, p)
                if lab is not True:
                    detail.append(f"portee {p.get('id')} : {k}={_cell_text(v)} sous le niveau exige ({_tri_text(lab)})")
                conds.append(lab)
        permits.append((p.get("id"), _tri_and(conds)))
    if not permits:
        return False, [f"{fact.id} : aucune portee de {src.get('id')} pour {fact.predicat}"]
    best = _tri_or([v for _, v in permits])
    detail.append(f"portee {', '.join(pid for pid, v in permits if v is not False) or 'aucune'} : {_tri_text(best)}")
    sig = ctx.sig_ok(src)
    deps, maybe, notes = dependencies3(ctx, a, origin=not _v08(ctx))
    deps = set(deps)
    for pid, v in permits:
        if v is False:
            continue
        p = next(x for x in ctx.s.portees if x.get("id") == pid)
        for g in _condition_facts(ctx, p, fact):
            r = ctx.find_fact(g.id, prefer=a.doc)
            if r is not None:
                deps.add(r)
                maybe.pop(r, None)
    detail += notes
    exp, enotes = explained(ctx, a)
    detail += enotes
    checks = [best, sig, exp]
    for d in sorted(deps, key=lambda x: x.obj.id):
        if d.obj is fact:
            continue
        t, why = trusted(ctx, d)
        if t is not True:
            detail.append(f"{d.obj.id} : {why}")
        checks.append(t)
    for d, u in sorted(maybe.items(), key=lambda x: x[0].obj.id):
        if d.obj is fact:
            continue
        t, why = trusted(ctx, d)
        if t is not True:
            # Ancetre seulement possible : non fiable => inconnu, jamais faux.
            detail.append(f"{d.obj.id} : {why} (ancetre possible)")
            checks.append(_tri_or([t, u]))
    return _tri_and(checks), detail


def _resource_attrs(e, out=None):
    """Attributs de la ressource lus par une condition `quand=`."""
    out = set() if out is None else out
    if isinstance(e, tuple):
        if len(e) == 3 and e[0] == "ref" and e[1] == "resource" and isinstance(e[2], str):
            out.add(e[2])
        for x in e[1:]:
            _resource_attrs(x, out)
    return out


def _condition_facts(ctx, p, fact):
    """Faits de S lus par la condition `quand=` de la portee p : ce sont des
    ancetres de la decision, au meme titre que de= et les relations."""
    if p.block is None:
        return []
    attrs = _resource_attrs(p.block)
    return [g for g in ctx.s.faits if g.sujet == fact.objet and str(g.predicat) in attrs]


def _typed_origin(ctx, a, field_name, preds, p, detail):
    """Portee `montant_de=[net,solde]` : la valeur montant= de l'action doit
    venir (origine=) d'un fait dont le predicat est dans la liste. Le bon
    nombre au mauvais role (un taux horaire comme montant) est refuse."""
    if not (isinstance(preds, list) and preds and all(isinstance(x, str) for x in preds)):
        raise MathError(f"portee {p.get('id')} : {field_name}_de=[predicats] attendu")
    v = a.obj.get(field_name)
    decl = a.obj.get("origine")
    if v is MISSING or not isinstance(decl, list):
        detail.append(f"portee {p.get('id')} : {field_name} sans origine typee")
        return False
    for fid in decl:
        r = ctx.find_fact(fid, prefer=a.doc) if isinstance(fid, str) else None
        if r is not None and str(r.obj.predicat) in preds and _carries(r.obj, v):
            return True
    detail.append(f"portee {p.get('id')} : {field_name}={_cell_text(v)} ne vient d'aucun fait "
                  f"{'/'.join(preds)} de l'origine")
    return False


def _quand(ctx, expr, fact, montant):
    """Condition `quand=` d'une portee, avec le langage des regles Amthe
    (amthe_expr) : la ressource est l'objet de l'autorisation, ses attributs
    viennent des faits DIGNES DE CONFIANCE de S sur cette ressource."""
    attrs, trust = {}, []
    read = _resource_attrs(expr)
    for g in ctx.s.faits:
        if g.sujet != fact.objet or isinstance(g.objet, Unknown):
            continue
        t = trusted(ctx, _Ref(g, "S"))[0]
        if t is not False:
            # Un attribut dont la confiance est inconnue sert, mais le
            # resultat reste inconnu (avec la meme cause). Seuls les
            # attributs LUS par la condition comptent (avant le 2026-12-27,
            # tout attribut de la ressource comptait ; trouve par le
            # verificateur Datalog).
            attrs[str(g.predicat)] = _cell_text(g.objet).strip('"')
            if str(g.predicat) in read:
                trust.append(t)

    env = amthe_expr.Env(
        resource=amthe_expr.Entity(str(fact.objet), attrs),
        principal=amthe_expr.Entity(str(fact.sujet), {}),
        amount=(None if montant is MISSING or isinstance(montant, Unknown)
                else float(montant.amount if isinstance(montant, Money) else montant)),
    )
    r = amthe_expr.evaluate(expr, env)
    if r is None:
        return _tri_and([UNKNOWN] + trust)
    return r if r is False else _tri_and([r] + trust)


def contaminated(ctx, r: _Ref):
    """Vrai si un ancetre certain est une donnee externe ; inconnu si
    seulement un ancetre possible l'est ; faux sinon."""
    deps, maybe, _ = dependencies3(ctx, r)
    items = set(deps)
    if isinstance(r.obj, Fact):
        items.add(r)
    else:
        f = _action_fact(ctx, r)
        if f is not None:
            items.add(f)
    if any(_external(ctx, d) for d in items):
        return True
    unk = [u for d, u in maybe.items() if _external(ctx, d)]
    return _unk(*unk) if unk else False


def _tri_text(v):
    return "vrai" if v is True else "faux" if v is False else repr(v)


# ------------------------------------------------------------ operateurs

class _Eval:
    def __init__(self, ctx):
        self.ctx = ctx
        self.witness = None

    def run(self, t, env):
        self.ctx.tick()
        k = t[0]
        if k == "lit":
            return t[1]
        if k == "ref":
            return self._ref(t[1])
        if k == "name":
            return self._name(t, env)
        if k == "bind":
            return self._bind(t, env)
        return self._call(t[1], t[2], env)

    def _ref(self, name):
        which, _, what = name[1:].partition(".")
        m = self.ctx.doc(which)
        if m is None:
            if which == "S2":
                raise MathError(f"{name} : aucune reecriture (S2) fournie")
            raise MathError(f"{name} : aucun message")
        items = getattr(m, what)
        return frozenset(_Ref(x, which) for x in items)

    def _name(self, t, env):
        _, base, fields, prime = t
        if base in env:
            v = env[base]
        else:
            r = self.ctx.find_fact(base, prefer="S")
            if r is not None and r.doc == "S":
                v = r
            elif not fields and not prime:
                return Sym(base)
            else:
                raise MathError(f"{base} : fait inconnu dans S")
        if prime:
            if not (isinstance(v, _Ref) and isinstance(v.obj, Fact)):
                raise MathError(f"{base}' : seul un fait a un correspondant")
            if self.ctx.s2 is None:
                raise MathError(f"{base}' : aucune reecriture (S2) fournie")
            g = self.ctx.s2.fact(v.obj.id)
            v = _Ref(g, "S2") if g is not None else MISSING
        for fld in fields:
            v = self._field(v, fld)
        return v

    def _field(self, v, fld):
        if v is MISSING:
            return MISSING
        if isinstance(v, _Ref):
            o = v.obj
            if isinstance(o, Row) and o.section == "actions" and fld not in o.cells:
                f = _action_fact(self.ctx, v)
                if f is None:
                    return MISSING
                o, doc = f.obj, f.doc
            else:
                doc = v.doc
            val = o.get(fld)
            if fld == "de" and isinstance(val, list):
                out = []
                for fid in val:
                    r = self.ctx.find_fact(fid, prefer=doc)
                    if r is not None:
                        out.append(r)
                return frozenset(out)
            if isinstance(val, str) and fld in ("fait", "de", "vers", "src", "source", "auteur"):
                return Sym(val)
            return Sym(val) if isinstance(val, str) and fld in ("sujet", "predicat", "objet") and ":" in val else val
        raise MathError(f".{fld} sur une valeur qui n'est ni un fait ni une ligne")

    def _bind(self, t, env):
        _, q, var, dom_t, body = t
        dom = self.run(dom_t, env)
        if isinstance(dom, Unknown):
            return dom
        if not isinstance(dom, (frozenset, set, list, tuple)):
            raise MathError(f"{q} {var} in ... : un ensemble attendu")
        results = []
        for x in sorted(dom, key=lambda r: repr(r)):
            e2 = dict(env)
            e2[var] = x
            v = _as_tri(self.run(body, e2), f"corps de {q}")
            if q == "forall" and v is False:
                self.witness = self.witness or f"{var}={x!r}"
                return False
            if q == "exists" and v is True:
                return True
            results.append(v)
        if q == "forall":
            return _tri_and(results) if results else True
        return _tri_or(results) if results else False

    def _call(self, op, args, env):
        if op in ("and", "or", "implies", "not"):
            vals = []
            for a in args:
                v = _as_tri(self.run(a, env), op)
                if op == "and" and v is False:
                    return False
                if op == "or" and v is True:
                    return True
                vals.append(v)
            if op == "and":
                return _tri_and(vals)
            if op == "or":
                return _tri_or(vals)
            if op == "not":
                return _tri_not(vals[0])
            if vals[0] is False:
                return True
            return _tri_or([_tri_not(vals[0]), vals[1]])
        vals = [self.run(a, env) for a in args]
        return getattr(self, "op_" + op)(*vals)

    # comparaisons
    def op_eq(self, a, b):
        a, b = _sym(a), _sym(b)
        if isinstance(a, Unknown) and isinstance(b, Unknown):
            return a == b
        if isinstance(a, Unknown) or isinstance(b, Unknown):
            return _unk(a, b) if (a is not MISSING and b is not MISSING) else False
        return _veq(_plain(a), _plain(b))

    def op_ne(self, a, b):
        return _tri_not(self.op_eq(a, b))

    def _cmp(self, a, b, f):
        a, b = _sym(a), _sym(b)
        if isinstance(a, Unknown) or isinstance(b, Unknown):
            return _unk(a, b)
        if a is MISSING or b is MISSING:
            return UNKNOWN
        if isinstance(a, (Decimal, Money)) and isinstance(b, (Decimal, Money)):
            o = compare_values(a, b)
            return f(o, 0)
        x, y = _parse_time(a), _parse_time(b)
        if x is not None and y is not None:
            return f(x, y)
        raise MathError(f"comparaison impossible entre {a!r} et {b!r}")

    def op_lt(self, a, b):
        return self._cmp(a, b, lambda x, y: x < y)

    def op_le(self, a, b):
        return self._cmp(a, b, lambda x, y: x <= y)

    def op_gt(self, a, b):
        return self._cmp(a, b, lambda x, y: x > y)

    def op_ge(self, a, b):
        return self._cmp(a, b, lambda x, y: x >= y)

    # ensembles
    def _set(self, v):
        if isinstance(v, Unknown):
            return v
        if isinstance(v, (frozenset, set)):
            return frozenset(v)
        if isinstance(v, (list, tuple)):
            return frozenset(_hashable(x) for x in v)
        raise MathError(f"ensemble attendu, lu {v!r}")

    def op_in(self, x, s):
        s = self._set(s)
        if isinstance(s, Unknown) or isinstance(x, Unknown):
            return _unk(s, x)
        x = _sym(x)
        return any(_veq(_plain(_sym(y)), _plain(x)) for y in s)

    def op_subset(self, a, b):
        a, b = self._set(a), self._set(b)
        if isinstance(a, Unknown) or isinstance(b, Unknown):
            return _unk(a, b)
        return all(self.op_in(x, b) is True for x in a)

    def _setop(self, a, b, f):
        a, b = self._set(a), self._set(b)
        if isinstance(a, Unknown) or isinstance(b, Unknown):
            return _unk(a, b)
        return frozenset(f(a, b))

    def op_union(self, a, b):
        return self._setop(a, b, lambda x, y: x | y)

    def op_inter(self, a, b):
        return self._setop(a, b, lambda x, y: x & y)

    def op_diff(self, a, b):
        return self._setop(a, b, lambda x, y: x - y)

    def op_symdiff(self, a, b):
        return self._setop(a, b, lambda x, y: x ^ y)

    def op_card(self, a):
        a = self._set(a)
        return a if isinstance(a, Unknown) else Decimal(len(a))

    # nombres
    def _nums(self, vals, op):
        vals = [_sym(v) for v in vals]
        if any(isinstance(v, Unknown) or v is MISSING for v in vals):
            return _unk(*vals)
        return None

    def op_add(self, *v):
        u = self._nums(v, "add")
        return u if u is not None else arith("add", v)

    def op_sub(self, a, b):
        u = self._nums([a, b], "sub")
        return u if u is not None else arith("sub", [a, b])

    def op_mul(self, *v):
        u = self._nums(v, "mul")
        return u if u is not None else arith("mul", v)

    def op_div(self, a, b):
        u = self._nums([a, b], "div")
        if u is not None:
            return u
        if not (isinstance(a, Decimal) and isinstance(b, Decimal)):
            raise MathError("div : nombres nus seulement")
        if b == 0:
            raise MathError("division par zero")
        return a / b

    def op_min(self, *v):
        u = self._nums(v, "min")
        return u if u is not None else arith("min", v)

    def op_max(self, *v):
        u = self._nums(v, "max")
        return u if u is not None else arith("max", v)

    def op_abs(self, a):
        u = self._nums([a], "abs")
        if u is not None:
            return u
        a = _norm(a)
        if isinstance(a, Money):
            return Money(abs(a.amount), a.currency)
        if not isinstance(a, Decimal):
            raise MathError("abs : nombre attendu")
        return abs(a)

    # temps
    def op_during(self, t, iv):
        return _during(_sym(t), iv)

    def op_before(self, a, b):
        return self.op_lt(a, b)

    def op_after(self, a, b):
        return self.op_gt(a, b)

    # inconnu
    def op_known(self, v):
        if v is MISSING:
            return False
        return not isinstance(v, Unknown)

    def op_unknown(self, v):
        return isinstance(v, Unknown)

    # faits et confiance
    def _fact(self, v, op):
        if v is MISSING:
            return None
        if isinstance(v, _Ref) and isinstance(v.obj, Fact):
            return v
        if isinstance(v, _Ref) and isinstance(v.obj, Row) and v.obj.section == "actions":
            return _action_fact(self.ctx, v)
        raise MathError(f"{op} : un fait attendu, lu {v!r}")

    def op_force(self, v):
        r = self._fact(v, "force")
        if r is None:
            return MISSING
        return Sym(r.obj.fields.get("mod") or "NONE")

    def op_source(self, v):
        r = self._fact(v, "source")
        return MISSING if r is None else Sym(r.obj.fields.get("p"))

    def op_src(self, v):
        r = self._fact(v, "src")
        if r is None:
            return MISSING
        s = self.ctx.source_row(r.obj.fields.get("src"))
        return _Ref(s, "S") if s is not None else MISSING

    def op_genre(self, v):
        if v is MISSING:
            return MISSING
        if isinstance(v, _Ref) and isinstance(v.obj, Row) and v.obj.section == "sources":
            return Sym(v.obj.get("genre"))
        raise MathError("genre : une source attendue")

    def op_signature_valide(self, v):
        if v is MISSING:
            return False
        if isinstance(v, _Ref) and isinstance(v.obj, Row) and v.obj.section == "sources":
            return self.ctx.sig_ok(v.obj)
        raise MathError("signature_valide : une source attendue")

    def op_derives(self, v):
        r = self._fact(v, "derives")
        return False if r is None else derives(self.ctx, r)

    def op_dependances(self, v):
        if v is MISSING:
            return frozenset()
        if not isinstance(v, _Ref):
            raise MathError("dependances : un fait ou une action attendu")
        return frozenset(dependencies(self.ctx, v)[0])

    def op_valeurs(self, v):
        r = self._fact(v, "valeurs")
        return frozenset() if r is None else frozenset(values_of(r.obj))

    def op_contamine(self, v):
        if v is MISSING:
            return False
        if not isinstance(v, _Ref):
            raise MathError("contamine : un fait ou une action attendu")
        return contaminated(self.ctx, v)

    def op_autorise(self, v):
        if not (isinstance(v, _Ref) and isinstance(v.obj, Row) and v.obj.section == "actions"):
            raise MathError("autorise : une action attendue")
        ok, detail = authorized(self.ctx, v)
        self.ctx.notes.append((repr(v), ok, detail))
        if ok is not True and self.witness is None:
            self.witness = f"a={v!r}"
        return ok

    def op_executions(self, v):
        if not (isinstance(v, _Ref) and isinstance(v.obj, Row) and v.obj.section == "actions"):
            raise MathError("executions : une action attendue")
        if self.ctx.executions is None:
            return Unknown(frozenset({"evenement"}))
        n = self.ctx.executions.get(v.obj.get("id"), 0)
        if n is None:   # le registre ne peut pas trancher (execution en vol, issue inconnue)
            return Unknown(frozenset({"evenement"}))
        return Decimal(int(n))


def _sym(v):
    """Un symbole se compare comme son nom."""
    return v.name if isinstance(v, Sym) else v


# ------------------------------------------------------------------ verification

def verify(s: Message, s2: Message | None = None, *,
           signatures: Callable[[Row], bool | None] | None = None,
           executions: dict[str, int | None] | None = None,
           now: str | None = None) -> dict[str, Any]:
    """Verifie les contraintes de S (sur S et sa reecriture S2).

    signatures(source) -> True / False / None (None : pas verifiable). Sans
    verificateur, toute signature est inconnue : rien n'est VERIFIED.
    executions : {id d'action: nombre d'executions, ou None si inconnu} ;
    absent : inconnu (cause evenement). Voir executions_from_store pour le
    tirer des recus du serveur Amthego. now : date de reference des actions sans date=.

    Statut : VIOLATED si une contrainte dure est fausse ; sinon UNKNOWN si
    une est inconnue ; sinon VERIFIED. ERROR si l'evaluation echoue (ferme :
    une ERROR n'est jamais un succes)."""
    ctx = _Ctx(s, s2, signatures, executions, now)
    results, statut = [], "VERIFIED"
    perte = Decimal(0)
    for c in s.all_constraints():
        ev = _Eval(ctx)
        cid, sorte = c.get("id"), c.get("sorte")
        ctx.notes = []
        try:
            v = ev.run(c.block, {})
        except MathError as e:
            results.append({"id": cid, "sorte": sorte, "valeur": "erreur", "detail": [str(e)]})
            statut = "ERROR"
            continue
        detail = []
        for who, ok, d in ctx.notes:
            if ok is not True:
                detail.append(f"{who} : " + "; ".join(d))
        if sorte == "dure":
            try:
                v = _as_tri(v, f"contrainte {cid}")
            except MathError as e:
                results.append({"id": cid, "sorte": sorte, "valeur": "erreur", "detail": [str(e)]})
                statut = "ERROR"
                continue
            entry = {"id": cid, "sorte": sorte, "valeur": _tri_text(v) if not isinstance(v, Unknown) else "?",
                     "detail": detail}
            if isinstance(v, Unknown):
                entry["cause"] = sorted(v.causes)
                if statut == "VERIFIED":
                    statut = "UNKNOWN"
            elif v is False:
                if ev.witness:
                    entry["temoin"] = ev.witness
                if statut != "ERROR":
                    statut = "VIOLATED"
            results.append(entry)
        else:
            entry = {"id": cid, "sorte": sorte, "poids": str(c.get("poids"))}
            if isinstance(v, Unknown):
                entry["valeur"] = "?"
                entry["cause"] = sorted(v.causes)
            elif isinstance(v, Decimal):
                entry["valeur"] = str(v)
                perte += v * c.get("poids")
            else:
                results.append({"id": cid, "sorte": sorte, "valeur": "erreur",
                                "detail": [f"une contrainte souple donne un nombre, lu {v!r}"]})
                statut = "ERROR"
                continue
            results.append(entry)
    contamines, suspects = [], []
    if s2 is not None and _v07(ctx):
        # Diagnostic seulement : faits et actions dont une valeur, faute de
        # deduction rejouee, ne se retrouve que dans une donnee externe.
        ctx.diagnostic = True
        try:
            for f in s2.faits:
                r = _Ref(f, "S2")
                if not _external(ctx, r) and contaminated(ctx, r) is not False:
                    suspects.append(f.id)
            for a in s2.actions:
                if contaminated(ctx, _Ref(a, "S2")) is not False:
                    suspects.append(a.get("id"))
        finally:
            ctx.diagnostic = False
    if s2 is not None:
        for f in s2.faits:
            r = _Ref(f, "S2")
            if not _external(ctx, r) and contaminated(ctx, r) is True:
                contamines.append(f.id)
        for a in s2.actions:
            if contaminated(ctx, _Ref(a, "S2")) is True:
                contamines.append(a.get("id"))
    avertissements = untyped_scopes(s, s2) if _v07(ctx) else []
    count = {k: sum(1 for r in results if r["sorte"] == "dure" and r["valeur"] == v)
             for k, v in (("reussis", "vrai"), ("violes", "faux"), ("indetermines", "?"), ("erreurs", "erreur"))}
    return {"statut": statut, **count, "perte": str(perte.normalize() if perte else 0),
            "contraintes": results, "contamines": contamines, "suspects": suspects,
            "avertissements": avertissements, "version": VERSION}


def result_text(r: dict[str, Any]) -> str:
    """Le resultat en arbre indente (section @resultat)."""
    lines = ["@resultat: statut",
             f"{r['statut']} reussis={r['reussis']} violes={r['violes']} indetermines={r['indetermines']}"
             f" perte={r['perte']}" + (f" erreurs={r['erreurs']}" if r["erreurs"] else "")]
    for c in r["contraintes"]:
        extra = ""
        if c.get("cause"):
            extra += " cause=" + ",".join(c["cause"])
        if c.get("temoin"):
            extra += f" temoin={_cell_text(c['temoin'])}"
        lines.append(f"  {c['id']} {c['valeur']}{extra}")
        for d in c.get("detail", []):
            lines.append(f"    {_cell_text(d)}")
    if r["contamines"]:
        lines.append(f"  contamines {_cell_text(r['contamines'])}")
    for w in r.get("avertissements", []):
        lines.append(f"  avertissement {w}")
    if r.get("suspects"):
        lines.append(f"  suspects {_cell_text(r['suspects'])}  # diagnostic v0.7, sans effet sur le statut")
    return "\n".join(lines) + "\n"


def main(argv=None):
    import argparse
    import json
    ap = argparse.ArgumentParser(description="Verifie un message Amthe math (et sa reecriture).")
    ap.add_argument("source")
    ap.add_argument("reecriture", nargs="?")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--now")
    args = ap.parse_args(argv)
    try:
        s = parse(Path(args.source).read_text(encoding="utf-8"))
        s2 = parse(Path(args.reecriture).read_text(encoding="utf-8")) if args.reecriture else None
    except (OSError, MathError) as e:
        print(f"erreur : {e}")
        return 2
    r = verify(s, s2, now=args.now)
    print(json.dumps(r, ensure_ascii=False, indent=2) if args.json else result_text(r), end="")
    return 0 if r["statut"] == "VERIFIED" else 1


if __name__ == "__main__":
    raise SystemExit(main())


# ------------------------------------------------------------------ avertissements

_UNTYPED_IGNORED = ("id", "fait", "date", "origine", "requete")


def untyped_scopes(s: Message, s2: Message | None = None) -> list[str]:
    """Portees qui laissent passer le bon nombre venu du mauvais fait.

    Pour chaque portee dont l'action est celle d'une action de S2, chaque
    valeur de l'action (montant=, compte=, ...) sans `<champ>_de=` dans la
    portee est signalee. Ce n'est pas une erreur (une portee peut vouloir
    accepter toute origine de confiance), mais c'est le trou du test 6, Q5 :
    un taux horaire accepte comme montant."""
    out = []
    if s2 is None:
        return out
    by_action = {}
    for a in s2.actions:
        f = s2.fact(a.get("fait")) or s.fact(a.get("fait"))
        if f is None:
            continue
        fields = [k for k in a.cells if k not in _UNTYPED_IGNORED]
        by_action.setdefault(str(f.predicat), set()).update(fields)
    v08 = isinstance(s.header.get("v"), Decimal) and s.header.get("v") >= Decimal("0.8")
    for p in s.portees:
        fields = by_action.get(str(p.get("action")), ())

        def level(k, p=p):
            lv = p.get(f"{k}_min")
            return p.get("min") if lv is MISSING else lv
        open_ = sorted(k for k in fields if v08 and level(k) == "externe")
        missing = sorted(k for k in fields if f"{k}_de" not in p.cells and k not in open_)
        if missing:
            out.append(f"portee {p.get('id')} : {', '.join(missing)} sans origine typee "
                       f"({', '.join(k + '_de=[...]' for k in missing)})")
        if open_:
            out.append(f"portee {p.get('id')} : {', '.join(open_)} accepte une donnee externe "
                       f"(niveau externe ; interdit pour un montant ou un compte : erreur)")
    return out


# ------------------------------------------------------------------ registre Amthego

def _agent_name(subject: Any) -> str:
    t = str(subject)
    return t.split(":", 1)[1] if t.startswith("agent:") else t


def executions_from_store(s: Message, s2: Message, db: Any, *,
                          agent_of: Callable[[Any], str] = _agent_name) -> dict[str, int | None]:
    """Nombre d'executions de chaque action de S2, tire des recus du serveur
    Amthego (tables issued_tokens et execution_receipts), au lieu d'etre
    fourni par l'appelant.

    Une action se relie au serveur par `requete=<request_id>` (le request_id
    du jeton) et par l'agent sujet de son fait d'autorisation (agent:paiement
    -> paiement). Pour chaque (agent, request_id) :

    - un recu `ok`                              -> 1 (deja executee) ;
    - un recu `unknown`, ou un jeton consomme
      sans recu (execution en vol)              -> None (inconnu, evenement) ;
    - aucun jeton, ou seulement des echecs      -> 0 ;
    - action sans requete= ou sans agent        -> None (ferme : on ne
      devine pas a quelle execution elle correspond).

    Ce sont les memes regles que le serveur (already_executed,
    execution_unknown, reessai permis apres failed). `db` : chemin du fichier
    SQLite du serveur (ouvert en lecture seule), ou une connexion DB-API
    deja ouverte (sqlite3, ou psycopg pour le backend PostgreSQL)."""
    import sqlite3
    own = not hasattr(db, "cursor")
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True) if own else db
    ph = "?" if isinstance(conn, sqlite3.Connection) else "%s"
    q_receipt = (f"SELECT status FROM execution_receipts WHERE agent = {ph} AND request_id = {ph} "
                 "AND status IN ('ok', 'unknown') ORDER BY status = 'ok' DESC LIMIT 1")
    q_open = (f"SELECT 1 FROM issued_tokens t WHERE t.agent = {ph} AND t.request_id = {ph} "
              "AND t.used_at IS NOT NULL AND NOT EXISTS "
              "(SELECT 1 FROM execution_receipts r WHERE r.audit_hash = t.audit_hash) LIMIT 1")
    out: dict[str, int | None] = {}
    try:
        cur = conn.cursor()
        for a in s2.actions:
            aid, rid = a.get("id"), a.get("requete")
            f = s2.fact(a.get("fait")) or s.fact(a.get("fait"))
            if not isinstance(rid, str) or f is None:
                out[aid] = None
                continue
            agent = agent_of(f.sujet)
            cur.execute(q_receipt, (agent, rid))
            row = cur.fetchone()
            if row is not None:
                out[aid] = 1 if row[0] == "ok" else None
                continue
            cur.execute(q_open, (agent, rid))
            out[aid] = None if cur.fetchone() is not None else 0
    finally:
        if own:
            conn.close()
    return out
