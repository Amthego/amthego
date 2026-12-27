"""Second lecteur du format AMTHE Math (2026-12-27).

Ecrit a part du lecteur de reference (`amthe_math.parse`), sans partager son
code de lecture : un analyseur de ligne a pile (au lieu de compteurs de
profondeur), des valeurs lues par une petite grammaire, et les regles telles
que la spec les VEUT (docs/AMTHE_MATH_SPEC.md, section « Grammaire »), pas
forcement telles que le premier lecteur les applique. Il ne sert qu'a
controler le premier : `canon(text)` donne une forme canonique du message
(ou leve ReadError), et `amthe_math_reader_diff.canon_ref` donne celle du
premier lecteur ; tests : sdk/python/test_amthe_math_reader2.py.

Partages assumes : les constantes du format (sections, colonnes, valeurs
permises), le texte des modules de la bibliotheque standard, et le langage
`quand=` (amthe_expr, controle a part contre le moteur Rust du serveur,
test_amthe_expr_rust.py).
"""
from __future__ import annotations

import hashlib
from decimal import Decimal, InvalidOperation

import amthe_expr
from amthe_math import (
    CAUSES,
    GENRES,
    MAX_DEPTH,
    MAX_LINES,
    MODALITES,
    OPERATORS,
    PROVENANCES,
    REFS,
    SECTIONS,
    module_text,
)

BLOCKS = {"deductions", "contraintes"}
CALC = {"add", "sub", "mul", "min", "max"}
END_KEYS = {"imports", "sources", "portees", "faits", "relations", "deductions", "actions", "contraintes"}
MAX_INLINE = 64
OPEN = {"[": "]", "{": "}", "(": ")"}
CLOSE = {v: k for k, v in OPEN.items()}
FORBIDDEN = set('"[]{}(),=')


class ReadError(ValueError):
    pass


# ------------------------------------------------------------------ caracteres

def _is_ident(s: str, first_lower=False) -> bool:
    if not s:
        return False
    c0 = s[0]
    ok0 = ("a" <= c0 <= "z") if first_lower else (c0 == "_" or c0.isascii() and c0.isalpha())
    rest = all(c == "_" or (c.isascii() and c.isalnum()) and (not first_lower or not c.isupper()) for c in s[1:])
    return ok0 and rest


def _digits(s: str) -> bool:
    return s != "" and all("0" <= c <= "9" for c in s)


def _skip_string(s: str, i: int) -> int:
    """s[i] == '"' : indice juste apres la fin de la chaine, ou -1."""
    i += 1
    while i < len(s):
        if s[i] == "\\":
            i += 2
            continue
        if s[i] == '"':
            return i + 1
        i += 1
    return -1


def _strip_comment(line: str) -> str:
    i = 0
    while i < len(line):
        c = line[i]
        if c == '"':
            j = _skip_string(line, i)
            if j < 0:
                raise ReadError("guillemets non fermes")
            i = j
            continue
        if c == "#" and (i == 0 or line[i - 1] in " \t"):
            return line[:i].rstrip()
        i += 1
    return line.rstrip()


def _cells(text: str) -> list[str]:
    """Cellules separees par des espaces hors chaines et groupes. Pile : un
    groupe se ferme par SON caractere."""
    out, start, stack, i = [], None, [], 0
    while i < len(text):
        c = text[i]
        if c == '"':
            j = _skip_string(text, i)
            if j < 0:
                raise ReadError("guillemet non ferme")
            start = i if start is None else start
            i = j
            continue
        if c in OPEN:
            stack.append(OPEN[c])
            start = i if start is None else start
        elif c in CLOSE:
            if not stack or stack.pop() != c:
                raise ReadError(f"{c!r} sans ouverture correspondante")
            start = i if start is None else start
        elif c in " \t" and not stack:
            if start is not None:
                out.append(text[start:i])
                start = None
        else:
            start = i if start is None else start
        i += 1
    if stack:
        raise ReadError("groupe non ferme")
    if start is not None:
        out.append(text[start:])
    return out


def _items(inner: str) -> list[str]:
    """Elements d'une liste : virgules hors chaines et groupes ; aucun vide."""
    parts, start, stack, i = [], 0, [], 0
    while i < len(inner):
        c = inner[i]
        if c == '"':
            j = _skip_string(inner, i)
            if j < 0:
                raise ReadError("guillemet non ferme dans une liste")
            i = j
            continue
        if c in OPEN:
            stack.append(OPEN[c])
        elif c in CLOSE:
            if not stack or stack.pop() != c:
                raise ReadError("groupe mal ferme dans une liste")
        elif c == "," and not stack:
            parts.append(inner[start:i].strip())
            start = i + 1
        i += 1
    last = inner[start:].strip()
    if not parts and last == "":
        return []
    parts.append(last)
    if "" in parts:
        raise ReadError("element vide dans une liste")
    return parts


# ------------------------------------------------------------------ valeurs
# Formes canoniques : ("?", causes) ("s", texte) ("n", Decimal) ("m", Decimal,
# devise) ("b", bool) ("null",) ("l", [..]) ("set", (..)) ("t", debut, fin)

def _number(w: str):
    """-?(0|[1-9][0-9]*)(.[0-9]+)?([eE][+-]?[0-9]+)? -> (Decimal, reste) ou None."""
    i = 1 if w.startswith("-") else 0
    j = i
    while j < len(w) and "0" <= w[j] <= "9":
        j += 1
    whole = w[i:j]
    if whole == "" or (len(whole) > 1 and whole[0] == "0"):
        return None
    if j < len(w) and w[j] == ".":
        k = j + 1
        while k < len(w) and "0" <= w[k] <= "9":
            k += 1
        if k == j + 1:
            return None
        j = k
    mant_end = j
    if j < len(w) and w[j] in "eE":
        k = j + 1
        if k < len(w) and w[k] in "+-":
            k += 1
        e0 = k
        while k < len(w) and "0" <= w[k] <= "9":
            k += 1
        if k > e0:
            j = k
    return w[:j], w[j:], mant_end


def value(w: str):
    if w == "?":
        return ("?", ("info",))
    if w.startswith("?{") and w.endswith("}"):
        causes = [c.strip() for c in _items(w[2:-1])]
        if not causes or any(c not in CAUSES for c in causes):
            raise ReadError(f"cause d'inconnu invalide : {w}")
        return ("?", tuple(sorted(set(causes))))
    if w.startswith('"'):
        if len(w) < 2 or _skip_string(w, 0) != len(w):
            raise ReadError(f"chaine mal formee : {w}")
        body, out, i = w[1:-1], [], 0
        while i < len(body):
            if body[i] == "\\":
                if i + 1 >= len(body) or body[i + 1] not in '"\\':
                    raise ReadError(f"echappement invalide : {w}")
                out.append(body[i + 1])
                i += 2
            else:
                out.append(body[i])
                i += 1
        return ("s", "".join(out))
    if w.startswith("["):
        if not w.endswith("]"):
            raise ReadError(f"liste mal fermee : {w}")
        return ("l", tuple(value(p) for p in _items(w[1:-1])))
    if w.startswith("{"):
        if not w.endswith("}"):
            raise ReadError(f"ensemble mal ferme : {w}")
        return ("set", tuple(sorted({value(p) for p in _items(w[1:-1])}, key=repr)))
    if w in ("true", "false"):
        return ("b", w == "true")
    if w == "null":
        return ("null",)
    num = _number(w)
    if num is not None:
        text, rest, mant_end = num
        if rest == "":
            try:
                return ("n", Decimal(text))
            except InvalidOperation:
                pass
        elif (len(rest) == 3 and all("A" <= c <= "Z" for c in rest) and text == w[:mant_end]):
            return ("m", Decimal(text).normalize(), rest)
    if any(c in FORBIDDEN for c in w):
        raise ReadError(f"mot invalide : {w}")
    return ("s", w)


def _named(w: str):
    """(cle, valeur) si `cle=valeur` (hors chaine, liste, ensemble), sinon None."""
    if w[:1] in ('"', "[", "{"):
        return None
    i = w.find("=")
    if i <= 0:
        return None
    key = w[:i]
    if not _is_ident(key):
        raise ReadError(f"nom de champ invalide : {key}")
    return key, value(w[i + 1:])


def _row(words: list[str], cols: tuple, n: int) -> dict:
    """Colonnes d'abord (exactement), puis des champs nommes uniques qui ne
    reprennent pas un nom de colonne."""
    cells, k = {}, 0
    for w in words:
        nv = _named(w)
        if nv is None:
            if len(cells) > k:
                raise ReadError(f"ligne {n} : colonne apres un champ nomme")
            if k >= len(cols):
                raise ReadError(f"ligne {n} : colonne en trop")
            cells[cols[k]] = value(w)
            k += 1
        else:
            if k < len(cols):
                raise ReadError(f"ligne {n} : champ nomme avant les colonnes")
            if nv[0] in cells:
                raise ReadError(f"ligne {n} : champ {nv[0]} en double ou nom de colonne")
            cells[nv[0]] = nv[1]
    if k != len(cols):
        raise ReadError(f"ligne {n} : {len(cols)} colonnes attendues, {k} lues")
    return cells


def _text(v) -> str | None:
    return v[1] if v[0] == "s" else None


# ------------------------------------------------------------------ lignes

def _lines(text: str):
    raw = text.split("\n")
    if len(raw) > MAX_LINES:
        raise ReadError("message trop long")
    out = []
    for n, line in enumerate(raw, 1):
        try:
            line = _strip_comment(line)
        except ReadError as e:
            raise ReadError(f"ligne {n} : {e}") from None
        if not line.strip():
            continue
        lead = line[: len(line) - len(line.lstrip())]
        if lead.strip(" "):
            raise ReadError(f"ligne {n} : indentation : espaces seulement")
        if len(lead) % 2:
            raise ReadError(f"ligne {n} : indentation impaire")
        out.append((n, len(lead) // 2, line.strip()))
    return out


# ------------------------------------------------------------------ regles

def _var(w: str):
    if len(w) >= 3 and w[0] == "<" and w[-1] == ">" and _is_ident(w[1:-1], first_lower=True):
        return w[1:-1]
    return None


def _pattern(line: str, n: int, conclusion: bool):
    words = _cells(line)
    if len(words) != 3:
        raise ReadError(f"ligne {n} : motif sujet predicat objet attendu")
    out = []
    for i, w in enumerate(words):
        v = _var(w)
        op = w.split("(", 1)[0]
        if v is not None:
            out.append(("var", v))
        elif op in CALC and w.endswith(")") and "(" in w:
            if not conclusion or i != 2:
                raise ReadError(f"ligne {n} : calcul hors de l'objet de la conclusion")
            args = []
            for a in _items(w[len(op) + 1:-1]):
                av = _var(a)
                if av is not None:
                    args.append(("var", av))
                    continue
                num = value(a)
                if num[0] != "n":
                    raise ReadError(f"ligne {n} : argument de calcul : variable ou nombre")
                args.append(("val", num))
            if len(args) < 2 or (op == "sub" and len(args) != 2):
                raise ReadError(f"ligne {n} : {op} : mauvais nombre d'arguments")
            out.append(("calc", op, tuple(args)))
        else:
            out.append(("val", value(w)))
    return tuple(out)


def _rule(block, n):
    if not block:
        raise ReadError(f"ligne {n} : deduction sans si/alors")
    state, si, alors = None, [], []
    for ln, d, line in block:
        if d == 1:
            if line == "si" and state is None:
                state = "si"
            elif line == "alors" and state == "si":
                state = "alors"
            else:
                raise ReadError(f"ligne {ln} : si puis alors attendus")
        elif d == 2 and state is not None:
            (si if state == "si" else alors).append(_pattern(line, ln, state == "alors"))
        else:
            raise ReadError(f"ligne {ln} : indentation de deduction")
    if not si or len(alors) != 1:
        raise ReadError(f"ligne {n} : des premisses et une seule conclusion")
    bound = {t[1] for p in si for t in p if t[0] == "var"}
    used = {t[1] for t in alors[0] if t[0] == "var"}
    used |= {a[1] for t in alors[0] if t[0] == "calc" for a in t[2] if a[0] == "var"}
    if not used <= bound:
        raise ReadError(f"ligne {n} : variable de conclusion absente des premisses")
    return ("rule", tuple(si), alors[0])


# ------------------------------------------------------------------ formules

def _toks(s: str, n: int):
    out, i = [], 0
    while i < len(s):
        c = s[i]
        if c in " \t":
            i += 1
        elif c in "(),":
            out.append(("p", c))
            i += 1
        elif c in '[{"':
            j, stack = i, []
            while j < len(s):
                d = s[j]
                if d == '"':
                    k = _skip_string(s, j)
                    if k < 0:
                        raise ReadError(f"ligne {n} : guillemet non ferme")
                    j = k
                    if not stack:
                        break
                    continue
                if d in "[{":
                    stack.append(d)
                elif d in "]}":
                    if not stack:
                        raise ReadError(f"ligne {n} : groupe mal ferme")
                    stack.pop()
                    if not stack:
                        j += 1
                        break
                j += 1
            else:
                if stack:
                    raise ReadError(f"ligne {n} : groupe non ferme")
            out.append(("c", s[i:j]))
            i = j
        else:
            j = i
            while j < len(s) and s[j] not in " \t(),":
                j += 1
            out.append(("w", s[i:j]))
            i = j
    return out


def _arity(op: str, k: int, n: int):
    lo, hi = OPERATORS[op]
    if k < lo or (hi is not None and k > hi):
        raise ReadError(f"ligne {n} : {op} : {k} arguments")


class _Terms:
    def __init__(self, toks, n):
        self.t, self.i, self.n = toks, 0, n

    def term(self, depth=0):
        if depth > MAX_INLINE:
            raise ReadError(f"ligne {self.n} : formule trop imbriquee")
        if self.i >= len(self.t):
            raise ReadError(f"ligne {self.n} : terme attendu")
        kind, w = self.t[self.i]
        if kind == "p":
            raise ReadError(f"ligne {self.n} : {w!r} inattendu")
        self.i += 1
        if kind == "c":
            return ("lit", value(w))
        if self.i < len(self.t) and self.t[self.i] == ("p", "("):
            if w not in OPERATORS:
                raise ReadError(f"ligne {self.n} : operateur inconnu {w}")
            self.i += 1
            args = []
            if self.i < len(self.t) and self.t[self.i] == ("p", ")"):
                self.i += 1
            else:
                while True:
                    args.append(self.term(depth + 1))
                    if self.i >= len(self.t):
                        raise ReadError(f"ligne {self.n} : ) attendue")
                    nxt = self.t[self.i]
                    self.i += 1
                    if nxt == ("p", ")"):
                        break
                    if nxt != ("p", ","):
                        raise ReadError(f"ligne {self.n} : , ou ) attendue")
            _arity(w, len(args), self.n)
            return ("call", w, tuple(args))
        return _atom(w, self.n)


def _atom(w: str, n: int):
    if w.startswith("$"):
        if w not in REFS:
            raise ReadError(f"ligne {n} : reference inconnue {w}")
        return ("ref", w)
    if w in OPERATORS:
        raise ReadError(f"ligne {n} : operateur {w} sans arguments")
    if w == "?":
        return ("lit", ("?", ("info",)))
    num = _number(w)
    if num is not None and num[1] == "":
        return ("lit", value(w))
    if num is not None and value(w)[0] == "m":
        return ("lit", value(w))
    if w in ("true", "false"):
        return ("lit", ("b", w == "true"))
    base, _, rest = w.partition(".")
    prime = base.endswith("'")
    base = base[:-1] if prime else base
    fields = rest.split(".") if rest else []
    ok_base = base != "" and (base[0] == "_" or base[0].isascii() and base[0].isalpha()) and all(
        c.isascii() and (c.isalnum() or c in "_.:*-/") for c in base[1:])
    if not ok_base or not all(_is_ident(f) for f in fields):
        raise ReadError(f"ligne {n} : nom invalide {w}")
    return ("name", base, tuple(fields), prime)


def _head(line: str, n: int):
    words = line.split()
    if len(words) >= 4 and words[0] in ("forall", "exists") and words[2] == "in" and _is_ident(
            words[1], first_lower=True):
        dom_text = line.split(None, 3)[3]
        p = _Terms(_toks(dom_text, n), n)
        dom = p.term()
        if p.i != len(p.t):
            raise ReadError(f"ligne {n} : texte en trop apres le domaine")
        return ("binder", words[0], words[1], dom)
    toks = _toks(line, n)
    if len(toks) == 1 and toks[0][0] == "w" and toks[0][1] in OPERATORS:
        return ("open", toks[0][1])
    p = _Terms(toks, n)
    t = p.term()
    if p.i != len(toks):
        raise ReadError(f"ligne {n} : texte en trop")
    return ("term", t)


def _formula(block, n):
    if not block:
        raise ReadError(f"ligne {n} : contrainte sans formule")
    if block[0][1] != 1:
        raise ReadError(f"ligne {block[0][0]} : la formule commence a un niveau")
    pos = 0

    def node(depth, level):
        nonlocal pos
        if level > MAX_DEPTH:
            raise ReadError(f"ligne {block[pos][0]} : formule trop profonde")
        ln, _d, line = block[pos]
        head = _head(line, ln)
        pos += 1
        kids = []
        while pos < len(block) and block[pos][1] > depth:
            if block[pos][1] != depth + 1:
                raise ReadError(f"ligne {block[pos][0]} : un niveau de plus a la fois")
            kids.append(node(depth + 1, level + 1))
        if head[0] == "binder":
            if len(kids) != 1:
                raise ReadError(f"ligne {ln} : un seul corps")
            return ("bind", head[1], head[2], head[3], kids[0])
        if head[0] == "open":
            _arity(head[1], len(kids), ln)
            return ("call", head[1], tuple(kids))
        t = head[1]
        if kids:
            if t[0] != "call":
                raise ReadError(f"ligne {ln} : seul un operateur a des enfants")
            t = ("call", t[1], t[2] + tuple(kids))
            _arity(t[1], len(t[2]), ln)
        return t

    tree = node(1, 0)
    if pos != len(block):
        raise ReadError(f"ligne {block[pos][0]} : une seule formule racine")
    return tree


# ------------------------------------------------------------------ message

def _check_row(section, cells, block, n):
    ident = cells.get("id")
    if ident is None or ident[0] != "s":
        raise ReadError(f"ligne {n} : identifiant invalide")
    if block and section not in BLOCKS:
        raise ReadError(f"ligne {block[0][0]} : bloc interdit dans @{section}")
    if section == "faits":
        mod = cells.get("mod")
        if mod is not None and _text(mod) not in MODALITES:
            raise ReadError(f"ligne {n} : mod=")
        p = _text(cells.get("p", ("null",)))
        if p not in PROVENANCES:
            raise ReadError(f"ligne {n} : p=")
        if p == "INFERRED":
            if cells.get("de", ("null",))[0] != "l" or _text(cells.get("regle", ("null",))) is None:
                raise ReadError(f"ligne {n} : INFERRED : de= et regle=")
        elif _text(cells.get("src", ("null",))) is None:
            raise ReadError(f"ligne {n} : src=")
        t = cells.get("t")
        if t is not None:
            if t[0] != "l" or len(t[1]) != 2 or any(x[0] != "s" for x in t[1]):
                raise ReadError(f"ligne {n} : t=[debut,fin]")
            cells["t"] = ("t", t[1][0][1], t[1][1][1])
        c = cells.get("cause")
        if c is not None and _text(c) not in CAUSES:
            raise ReadError(f"ligne {n} : cause=")
        return None
    if section == "contraintes":
        sorte = _text(cells["sorte"])
        if sorte not in ("dure", "souple"):
            raise ReadError(f"ligne {n} : sorte")
        if sorte == "souple" and cells.get("poids", ("null",))[0] != "n":
            raise ReadError(f"ligne {n} : poids=")
        return _formula(block, n)
    if section == "deductions":
        return _rule(block, n)
    if section == "sources" and _text(cells["genre"]) not in GENRES:
        raise ReadError(f"ligne {n} : genre")
    if section == "relations" and _text(cells["type"]) is None:
        raise ReadError(f"ligne {n} : type de relation")
    if section == "portees" and "quand" in cells:
        q = _text(cells["quand"])
        if q is None:
            raise ReadError(f"ligne {n} : quand= est un texte")
        try:
            amthe_expr.parse(q)
        except amthe_expr.ExprError as e:
            raise ReadError(f"ligne {n} : quand= : {e}") from None
    return None


def _read(text: str, module: bool = False) -> dict:
    items = _lines(text)
    if not items or not items[0][2].startswith("@@") or items[0][1]:
        raise ReadError("ligne 1 : en-tete @@ attendu")
    header = {}
    for w in _cells(items[0][2][2:]):
        nv = _named(w)
        if nv is None or nv[0] in header:
            raise ReadError("en-tete : nom=valeur, chaque nom une fois")
        header[nv[0]] = nv[1]
    if header.get("profil") != ("s", "math"):
        raise ReadError("profil=math attendu")
    if module and _text(header.get("module", ("null",))) is None:
        raise ReadError("un module declare module=<nom>")
    rows = {k: [] for k in SECTIONS}
    end, section, seen, i = None, None, set(), 1
    while i < len(items):
        n, d, line = items[i]
        if end is not None:
            raise ReadError(f"ligne {n} : contenu apres @end")
        if line == "@end" or line.startswith(("@end ", "@end\t")):
            if d:
                raise ReadError(f"ligne {n} : @end indente")
            end = {}
            for w in _cells(line[4:]):
                nv = _named(w)
                if nv is None or nv[0] in end or nv[0] not in END_KEYS:
                    raise ReadError(f"ligne {n} : @end : compte inconnu ou en double")
                end[nv[0]] = nv[1]
            i += 1
            continue
        if line.startswith("@"):
            if d:
                raise ReadError(f"ligne {n} : section indentee")
            name, colon, rest = line[1:].partition(":")
            if not colon or not name or not all(c == "_" or "a" <= c <= "z" for c in name):
                raise ReadError(f"ligne {n} : en-tete de section illisible")
            if name not in SECTIONS or name in seen:
                raise ReadError(f"ligne {n} : section inconnue ou en double")
            if tuple(_cells(rest)) != SECTIONS[name]:
                raise ReadError(f"ligne {n} : colonnes de @{name}")
            seen.add(name)
            section = name
            i += 1
            continue
        if section is None or d:
            raise ReadError(f"ligne {n} : element hors section ou indente")
        try:
            cells = _row(_cells(line), SECTIONS[section], n)
        except ReadError as e:
            raise ReadError(str(e) if str(e).startswith("ligne") else f"ligne {n} : {e}") from None
        j = i + 1
        while j < len(items) and items[j][1] > 0:
            j += 1
        block = items[i + 1:j]
        tree = _check_row(section, cells, block, n)
        rows[section].append((cells, tree))
        i = j
    for k, lst in rows.items():
        ids = [c["id"] for c, _ in lst]
        if len(ids) != len(set(ids)):
            raise ReadError(f"identifiant en double dans @{k}")
    for k, v in (end or {}).items():
        if v != ("n", Decimal(len(rows[k]))) and not (v[0] == "n" and v[1] == len(rows[k])):
            raise ReadError(f"@end : {k}")
    if module and any(rows[k] for k in SECTIONS if k != "contraintes"):
        raise ReadError("un module ne contient que @contraintes")
    return {"header": header, "end": end or {}, "rows": rows}


def _imports(msg: dict) -> list:
    out = []
    for cells, _ in msg["rows"]["imports"]:
        name, pin = _text(cells["module"]), _text(cells.get("sha256", ("null",)))
        if pin is None or len(pin) != 64 or any(c not in "0123456789abcdef" for c in pin):
            raise ReadError("import : sha256=<64 hex>")
        try:
            text = module_text(name)
        except ValueError as e:
            raise ReadError(str(e)) from None
        if hashlib.sha256(text.encode("utf-8")).hexdigest() != pin:
            raise ReadError("import : module change")
        mod = _read(text, module=True)
        if _text(mod["header"]["module"]) != name:
            raise ReadError("import : module= different")
        for c, tree in mod["rows"]["contraintes"]:
            c = dict(c)
            c["id"] = ("s", f"{_text(cells['id'])}.{_text(c['id'])}")
            out.append((c, tree))
    ids = [c["id"] for c, _ in out] + [c["id"] for c, _ in msg["rows"]["contraintes"]]
    if len(ids) != len(set(ids)):
        raise ReadError("contrainte en double apres import")
    return out


def canon(text: str):
    """Forme canonique du message (comparable a celle du premier lecteur)."""
    msg = _read(text)
    imported = _imports(msg)

    def row(cells, tree):
        return (tuple(sorted(cells.items())), tree)
    out = {"header": tuple(sorted(msg["header"].items())), "end": tuple(sorted(msg["end"].items()))}
    for k in SECTIONS:
        out[k] = tuple(row(c, t) for c, t in msg["rows"][k])
    out["imported"] = tuple(row(c, t) for c, t in imported)
    return out
