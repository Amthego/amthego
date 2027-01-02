"""AMTHE compact, arbre v2 : un document JSON en bien moins de tokens, sans perte.

    @ statut=actif
    @commandes[3] id client total livraison{ville code} devise=CAD url=https://x.io/c/{id}
    c1 "Anne Roy" 12.5 {Laval H7A}
    c2 Cote 8 {Levis G6V} devise=USD
    c3 Morin 4 -

Un en-tete a la meme forme que ses lignes : d'abord les cases, puis des « nom=valeur ». Une colonne nomme la
case de chaque ligne ; un « nom=valeur » d'en-tete vaut pour toutes les lignes (`{id}` y reprend une valeur de
la ligne), sauf si la ligne dit autre chose. `-` : champ absent. Regles completes : docs/AMTHE_ARBRE_V2_SPEC.md.
"""
import json
import re

from amthe_compact import UNKNOWN, CompactError, is_unknown

LEVELS = ("names", "columns", "max")
MAX_EXPANDED = 50_000_000     # caracteres que les regles d'un texte peuvent produire (contre les textes pieges)
MAX_REFS = 8                  # renvois dans un modele
MAX_DEPTH = 100               # niveaux d'imbrication
MAX_DIGITS = 4300             # chiffres d'un entier (limite de Python)
FEW = 3                       # cases d'une ligne au niveau « names »


class _Mark:
    def __init__(self, name):
        self.name = name

    def __repr__(self):
        return self.name


MISS = _Mark("-")             # champ absent
_KID = _Mark("liste fille")   # valeur ecrite sur les lignes du dessous

# --- texte -----------------------------------------------------------------
_SP = " \t\r"                                              # separent les mots ; \n finit la ligne
_GAP = "\x00-\x20\x7f-\xa0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"    # espaces et controles : jamais nus
_COST = re.compile(" ?[A-Za-z]+| ?[0-9]{1,3}|[^ A-Za-z0-9]+| +")
_NUM = re.compile(r"-?(0|[1-9][0-9]*)(\.[0-9]+)?([eE][+-]?[0-9]+)?")
_NUMLIKE = re.compile(r"[+-]?([0-9]+(\.[0-9]*)?|\.[0-9]+)([eE][+-]?[0-9]+)?")
_INT_KEY = re.compile("0|-?[1-9][0-9]{0,14}")
_COUNT = re.compile("[0-9]{0,15}")
_WORDS = frozenset(("", "-", ".", "?", "null", "true", "false"))
_STOP = _SP + '"[]{}^=,:>.'                                # finit un nom nu
_BAD_NAME = re.compile(rf'[{_GAP}"\[\]{{}}^=,:>.]|^@')      # jamais nu dans un nom
_BAD_CELL = re.compile(rf'[{_GAP}"]|^[\[{{@]|[=?][\[{{]')   # jamais nu dans une case
_BAD_IN = re.compile(rf'[{_GAP}"\[\]{{}},]')                # jamais nu entre crochets
_BAD_RULE = re.compile(rf'[{_GAP}"]|^[\[?]|{{{{|}}}}')       # jamais nu dans une regle
_NAMED = re.compile(rf'[^{_GAP}"\[\]{{}}^=,:>]+=')          # « nom=... »


def cost(s):
    """Nombre de tokens estime."""
    return len(_COST.findall(s))


def _q(s):
    return json.dumps(s, ensure_ascii=False)


def _name(k):
    return _q(k) if k in _WORDS or _BAD_NAME.search(k) else k


def _path(p):
    return ".".join(map(_name, p))


def _title(p):
    """Nom d'une table en tete de ligne. Entre guillemets s'il commence comme @end : un texte coupe la aurait l'air entier."""
    return re.sub("^end[^.]*", r'"\g<0>"', _path(p))


def _plain(v):
    """Texte d'un nombre, d'un booleen ou de null ; None pour le reste."""
    if v is None:
        return "null"
    if v is True or v is False:
        return "true" if v else "false"
    return json.dumps(v) if isinstance(v, (int, float)) else None


def _inline(v):
    """Valeur entre crochets : [a b c], {nom=valeur nom2=valeur2}, ?{...}."""
    out = _plain(v)
    if out is not None:
        return out
    if isinstance(v, (list, tuple)):
        return "[" + " ".join(map(_inline, v)) + "]"
    if isinstance(v, dict):
        head = ""
        if is_unknown(v):
            head, v = "?", v[UNKNOWN]
            if not v:
                return head
        return head + "{" + " ".join(_name(k) + "=" + _inline(x) for k, x in v.items()) + "}"
    return _q(v) if v in _WORDS or v[0] == "?" or _NUMLIKE.fullmatch(v) or _BAD_IN.search(v) else v


def _bare(s, inside=False):
    """Un texte peut-il etre une case sans guillemets ?"""
    return not (s in _WORDS or _BAD_CELL.search(s) or _NAMED.match(s) or inside and _BAD_IN.search(s))


def _cell(v, inside=False):
    if isinstance(v, str):
        return v if _bare(v, inside) and not _NUMLIKE.fullmatch(v) else _q(v)
    return _inline(v)


def _word(s, inside=False):
    """Case toujours lue comme du texte (cle, partie variable d'un texte) : 007 reste nu."""
    return s if _bare(s, inside) else _q(s)


def _esc(s):
    return s.replace("{", "{{").replace("}", "}}")


def _rule(text):
    """Texte d'une regle « nom=texte » : nu si possible."""
    return _q(text) if text in _WORDS or _BAD_RULE.search(text) or _NUMLIKE.fullmatch(text) else text


def _number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _text(v):
    """Texte d'une valeur citee par un modele : un texte, ou un nombre comme il est ecrit ; None pour le reste."""
    return v if isinstance(v, str) else json.dumps(v) if _number(v) else None


def _key_value(k):
    """Valeur de {key} seul : un entier si la cle en est un, sinon la cle."""
    return int(k) if _INT_KEY.fullmatch(k) else k


# --- forme des donnees -----------------------------------------------------
_TOO_LONG = 10 ** MAX_DIGITS


def _check(v, depth=1):
    """Refuse ce qui n'est pas du JSON, ou qui est trop imbrique."""
    if isinstance(v, (dict, list, tuple)):
        if depth > MAX_DEPTH:
            raise CompactError(f"nested deeper than {MAX_DEPTH} levels")
        if isinstance(v, dict):
            for k in v:
                if not isinstance(k, str):
                    raise CompactError(f"field name is not a text: {k!r}")
            v = v.values()
        for x in v:
            if not isinstance(x, str):
                _check(x, depth + 1)
    elif isinstance(v, int) and abs(v) >= _TOO_LONG:
        raise CompactError(f"value JSON cannot represent: an integer of more than {MAX_DIGITS} digits")
    elif not (v is None or isinstance(v, (str, int)) or isinstance(v, float) and v - v == 0):
        raise CompactError(f"value JSON cannot represent: {v!r}")


def _rows(v):
    return isinstance(v, (list, tuple)) and len(v) > 0 and all(isinstance(x, dict) and not is_unknown(x) for x in v)


def _obj(v):
    return isinstance(v, dict) and len(v) > 0 and not is_unknown(v)


def _alike(objs):
    """Les objets partagent-ils l'essentiel (70 %) de leurs champs ?"""
    n = {}
    for o in objs:
        for k in o:
            n[k] = n.get(k, 0) + 1
    return 10 * sum(n.values()) >= 7 * len(n) * len(objs)


def _kind(v):
    """Ce qui s'ecrit en table. "list" : une liste d'objets ; "map" : un objet d'objets semblables ;
    "lists" : un objet de listes d'objets semblables. None sinon."""
    if _rows(v):
        return "list"
    if _obj(v):
        vals = list(v.values())
        if len(vals) > 2 and all(map(_obj, vals)) and _alike(vals):
            return "map"
        if len(vals) > 1 and all(map(_rows, vals)):
            flat = [o for x in vals for o in x]
            if all(flat) and len(flat) < len(vals) * len({k for o in flat for k in o}) and _alike(flat):
                return "lists"
    return None


def _same(a, b):
    """Egalite JSON : 1, 1.0 et true sont trois valeurs differentes, 0.0 et -0.0 aussi."""
    if a is b:
        return True
    if isinstance(a, (list, tuple)):
        return isinstance(b, (list, tuple)) and len(a) == len(b) and all(map(_same, a, b))
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return len(a) == len(b) and all(k in b and _same(x, b[k]) for k, x in a.items())
    return a == b and (a != 0 or str(a) == str(b))


# --- tables ----------------------------------------------------------------
class _Table:
    """rows : objets ; keys : leurs cles (None dans une liste) ; ups : numeros de leurs lignes parentes ;
    parents : tables parentes (None : la racine) ; count : nombre de cles ; whole : chaque ligne dit tout, rien dans
    l'en-tete."""
    __slots__ = ("path", "kind", "rows", "keys", "ups", "parents", "kids", "count", "cols", "solid", "whole")

    def __init__(self, path, kind):
        self.path, self.kind, self.count = path, kind, 0
        self.rows, self.keys, self.ups, self.parents, self.kids = [], [], [], [], []
        self.cols, self.solid, self.whole = {}, [], False


def _kids(o, path=()):
    """Listes filles d'un objet, dans l'ordre de ses champs : (chemin, valeur, sorte)."""
    for k, v in o.items():
        if v and isinstance(v, (list, tuple, dict)):
            kind = _kind(v)
            if kind:
                yield path + (k,), v, kind
            elif _obj(v):
                yield from _kids(v, path + (k,))


def _gather(root, value, kind, level):
    """Tables d'une section, et toutes ses lignes dans l'ordre : (profondeur, table, numero, table parente).
    Au niveau « names », pas de table fille : un petit modele lit mieux une liste ecrite dans la ligne de son parent, et
    cette ligne dit alors tout (docs/BENCHMARK_ARBRE_V2.md)."""
    tabs, order = {}, []

    def add(path, v, kind, up, at, depth):
        t = tabs.get(path)
        if t is None:
            t = tabs[path] = _Table(path, kind)
        if t.kind != kind:
            return                                     # reste en ligne dans son parent
        if up not in t.parents:
            t.parents.append(up)
            if up is not None:
                up.kids.append(t)
        t.count += len(v)
        for key, o in ([(None, o) for o in v] if kind == "list" else v.items() if kind == "map" else
                       [(k, o) for k, x in v.items() for o in x]):
            i = len(t.rows)
            t.rows.append(o)
            t.keys.append(key)
            t.ups.append(at)
            order.append((depth, t, i, up))
            for p, x, k in _kids(o):
                if level:
                    add(p, x, k, t, i, depth + 1)
                else:
                    t.whole = True

    add(root, value, kind, None, 0, 0)
    return tabs, order


def _strip(v, path, tabs):
    """Valeur sans ses listes filles ; MISS pour un objet qui n'avait qu'elles."""
    if not v or not isinstance(v, (list, tuple, dict)):
        return v
    kind = _kind(v)
    if kind:
        return _KID if tabs and tabs[path].kind == kind else v
    if not _obj(v):
        return v
    out = {}
    for k, x in v.items():
        x = _strip(x, path + (k,), tabs)
        if x is not _KID and x is not MISS:
            out[k] = x
    return out or MISS


# --- colonnes --------------------------------------------------------------
class _Col:
    """Un champ d'une table. vals : {ligne: valeur} ; alive : les lignes ou son objet existe ; cells : {ligne: texte
    de sa case}. Un objet mis en colonnes a ses champs dans kids. mode :
      opt   nom=valeur, sur la ligne           def   valeur commune, dans l'en-tete
      pos   une case                           tpl   modele fait d'autres valeurs, dans l'en-tete
      part  une case, partie variable d'un texte dont le debut et la fin sont dans l'en-tete
      in    dans un objet ecrit en ligne"""
    __slots__ = ("path", "alive", "vals", "cells", "kids", "solid", "mode", "rule", "want", "price", "cited")

    def __init__(self, path, alive, vals):
        self.path, self.alive, self.vals = path, alive, vals
        self.cells, self.kids, self.solid, self.mode, self.rule = {}, None, [], "opt", None
        self.want, self.price, self.cited = {}, 0, False


def _fields(objs, path, tabs, flat):
    """Champs d'une serie d'objets {ligne: objet}. Un objet present dans au moins la moitie des lignes, avec presque
    toujours les memes champs, est mis en colonnes."""
    found, cols = {}, {}
    for i, o in objs.items():
        for k, v in o.items():
            found.setdefault(k, {})[i] = v
    for k, vals in found.items():
        c = cols[k] = _Col(path + (k,), objs, vals)
        subs = {i: v for i, v in vals.items() if _obj(v)}
        if (len(objs) > 1 and 2 * len(subs) >= len(objs) and all(v is None or i in subs for i, v in vals.items())
                and not any(map(_kind, subs.values())) and _alike(subs.values())):
            c.kids = _fields(subs, c.path, tabs, flat)
        else:
            _leaf(c, tabs)
            flat.append(c)
    return cols


def _leaf(c, tabs):
    vals = {i: _strip(v, c.path, tabs) for i, v in c.vals.items()}
    c.kids, c.vals = None, {i: v for i, v in vals.items() if v is not MISS}
    c.cells = {i: _cell(v, len(c.path) > 1) for i, v in c.vals.items() if v is not _KID}


def _affix(vs):
    """Debut et fin communs a tous les textes, jamais coupes dans un mot (12px : deux mots)."""
    lo, hi, short = min(vs), max(vs), min(map(len, vs))
    i = 0
    while i < short and lo[i] == hi[i]:
        i += 1
    while i and _in_word(lo[i - 1]):
        i -= 1
    j = 0
    while i + j < short and len({v[len(v) - 1 - j] for v in vs}) == 1:
        j += 1
    while j and _in_word(lo[len(lo) - j]) and not _unit(vs, j):
        j -= 1
    return lo[:i], lo[len(lo) - j:]


def _in_word(ch):
    return ch > "\x7f" or ch.isalnum()


def _unit(vs, j):
    """Les j derniers caracteres sont-ils partout une unite collee a un nombre, comme 12px ou 00Z ?"""
    ch = vs[0][len(vs[0]) - j]
    return ch.isascii() and ch.isalpha() and all(len(v) > j and "0" <= v[len(v) - j - 1] <= "9" for v in vs)


def _holds(n, c):
    """Une regle doit etre vraie pour au moins trois lignes sur quatre."""
    return 4 * n >= 3 * len(c.alive)


def _exceptions(c, want):
    """Cout des lignes qui contredisent une regle."""
    named = cost(" " + _name(c.path[-1]) + "=")
    return (sum(named + cost(" " + x) for i, x in c.cells.items() if not _same(c.vals[i], want.get(i, MISS)))
            + sum(named + 1 for i in want if i not in c.vals))


def _choose(c, kinds):
    """Ecriture la moins chere d'un champ, sans modele. kinds : 0, nomme sur chaque ligne ; 1, ou une colonne ; 2, ou une
    fois dans l'en-tete, si toutes les lignes ont la meme valeur (avec des exceptions, un petit modele repond l'exception
    pour toutes) ; 3, ou une colonne sans son debut ni sa fin communs."""
    name, total = _name(c.path[-1]), sum(cost(" " + x) for x in c.cells.values())
    c.mode, c.rule, c.price = "opt", None, cost(" " + name + "=") * len(c.cells) + total
    gaps = len(c.alive) - len(c.cells)
    if kinds > 0 and cost(" " + name) + total + gaps <= c.price:
        c.mode, c.price = "pos", cost(" " + name) + total + gaps
    v = c.vals[next(iter(c.cells))] if c.cells else {}
    if kinds > 1 and len(c.cells) == len(c.alive) > 1 and v != {} and all(_same(v, x) for x in c.vals.values()):
        text = _rule(_esc(v)) if isinstance(v, str) else _inline(v)
        p = cost(" " + _path(c.path) + "=" + text)
        if p <= c.price:
            c.mode, c.price, c.rule, c.want = "def", p, text, dict.fromkeys(c.alive, v)
    if kinds > 2 and len(c.cells) > 2 and 2 * len(c.cells) > len(c.alive) and all(isinstance(v, str) for v in c.vals.values()):
        pre, post = _affix(list(c.vals.values()))
        core = {i: v[len(pre):len(v) - len(post)] for i, v in c.vals.items()}
        if all(core.values()):
            text, cells = _rule(_esc(pre) + "{}" + _esc(post)), {i: _word(x, len(c.path) > 1) for i, x in core.items()}
            p = cost(" " + name) + cost(" " + _path(c.path) + "=" + text) + gaps + sum(cost(" " + x) for x in cells.values())
            if p < c.price:
                c.mode, c.price, c.rule, c.cells = "part", p, text, cells


class _Ref:
    """Valeur qu'un modele peut citer : un champ de la ligne, sa cle, ou ceux de la ligne parente.
    vals : {ligne: valeur} ; texts : {ligne: son texte}."""
    __slots__ = ("name", "col", "vals", "texts")

    def __init__(self, name, col, vals, texts):
        self.name, self.col, self.vals, self.texts = name, col, vals, texts


def _own_refs(t, flat):
    """Champs d'une table qu'un modele peut citer, et sa cle."""
    out = []
    for c in flat:
        if c.mode not in ("def", "tpl") and (t.kind == "list" or c.path != ("key",)):
            texts = {i: _text(v) for i, v in c.vals.items()}
            out.append(_Ref(_path(c.path), c, c.vals, {i: x for i, x in texts.items() if x is not None}))
    if t.kind != "list":
        out.append(_Ref("key", None, {i: _key_value(k) for i, k in enumerate(t.keys)}, dict(enumerate(t.keys))))
    return out


def _refs(t, own):
    """Tout ce que les modeles de la table peuvent citer, avec les champs de la ligne parente."""
    refs, up = list(own[t.path]), t.parents[0]
    if len(t.parents) == 1 and up is not None:
        for r in own[up.path]:
            here = [(i, at) for i, at in enumerate(t.ups) if at in r.texts]
            refs.append(_Ref("^" + r.name, None, {i: r.vals[at] for i, at in here}, {i: r.texts[at] for i, at in here}))
    return [r for r in refs if len(set(r.texts.values())) > 1]


def _template(c, refs):
    """Ecrit un champ avec d'autres valeurs de la ligne : (regle, predictions, renvois) ou None."""
    texts = {i: _text(v) for i, v in c.vals.items() if v is not _KID}
    idx = [i for i, x in texts.items() if x is not None and len(x) > 1]
    if len(idx) < 2 or not _holds(len(idx), c):
        return None
    some, best = idx[::max(1, len(idx) // 16)], None
    for p in dict.fromkeys((idx[0], idx[len(idx) // 2], idx[-1])):
        s, here, seen = texts[p], [], set()
        found = [(r, r.texts[p]) for r in refs if len(r.texts.get(p, "")) > 1 and r.texts[p] in s]
        for r, x in sorted(found, key=lambda rx: -len(rx[1])):
            if (x not in seen and r.col is not c and (r.col is None or r.col.mode != "tpl")
                    and 2 * sum(1 for i in some if r.texts.get(i) and r.texts[i] in texts[i]) >= len(some)):
                seen.add(x)
                here.append((r, x))
        for most in (1, 0):                            # chaque valeur citee une seule fois, puis partout
            parts = [s]
            for r, x in here[:4]:
                out, done = [], False
                for y in parts:
                    if not isinstance(y, str) or x not in y or done and most:
                        out.append(y)
                        continue
                    done = True
                    for k, b in enumerate(y.split(x, 1) if most else y.split(x)):
                        out += ([r] if k else []) + ([b] if b else [])
                parts = out
            used = [y for y in parts if not isinstance(y, str)]
            if not 0 < len(used) <= MAX_REFS:
                continue
            alias = len(parts) == 1 and _same(used[0].vals[p], c.vals[p])
            if not alias and not isinstance(c.vals[p], str):
                continue
            want = {}
            for i in c.alive:
                if all(i in r.texts for r in used):
                    want[i] = used[0].vals[i] if alias else "".join(y if isinstance(y, str) else y.texts[i] for y in parts)
            ok = sum(1 for i, v in want.items() if i in c.cells and _same(v, c.vals[i]))
            if _holds(ok, c) and (best is None or ok > best[0]):
                text = "".join(_esc(y) if isinstance(y, str) else "{" + y.name + "}" for y in parts)
                best = ok, text if alias else _q(text) if len(parts) == 1 else _rule(text), want, used
    return best and best[1:]


def _columns(t, tabs, own, level):
    """Colonnes d'une table, et l'ecriture la moins chere de chacune."""
    flat = []
    t.cols = _fields(dict(enumerate(t.rows)), (), tabs, flat)
    for c in flat:
        _choose(c, level and level + 1)
    some = flat if level else [c for c in flat if len(c.path) == 1]     # « names » : rien dans les objets
    own[t.path] = _own_refs(t, some)
    if len(t.rows) > 1 and not t.whole:
        refs = _refs(t, own)
        for c in reversed(some):
            f = None if c.cited else _template(c, refs)
            if f:
                p = cost(" " + _path(c.path) + "=" + f[0]) + _exceptions(c, f[1])
                if p < c.price:
                    if c.mode == "part":
                        c.cells = {i: _cell(v, len(c.path) > 1) for i, v in c.vals.items()}
                    c.mode, c.price, c.rule, c.want = "tpl", p, f[0], f[1]
                    for r in f[2]:
                        if r.col is not None:
                            r.col.cited = True
    if level == 0:                                     # trois cases au plus (cle comprise), de champs simples
        few = t.kind != "list"
        for c in some:
            if few < FEW and c.mode == "opt" and all(_plain(v) or isinstance(v, str) for v in c.vals.values()):
                _choose(c, 1)
                few += c.mode == "pos"

    def settle(cols):
        for c in cols.values():
            if c.kids is not None:
                c.solid = settle(c.kids)
                if not c.solid:                        # un champ cite par un modele reste visible sur la ligne
                    c.solid = [k for k in c.kids.values() if k.cited]
                    for k in c.solid:
                        k.mode = "pos"
                if c.solid:
                    c.mode = "pos" if any(k.mode in ("pos", "part") for k in c.solid) else "def"
                else:                                  # aucun champ en colonne : objet en ligne
                    for k in c.kids.values():
                        k.mode = "in"
                    _leaf(c, tabs)
                    _choose(c, 2 if level else 0)
        return [c for c in cols.values() if c.mode != "opt"]

    t.solid = settle(t.cols)
    own[t.path] = [r for r in own[t.path] if r.col is None or r.col.mode not in ("tpl", "in")]


# --- encodeur --------------------------------------------------------------
def _head(cols):
    """Colonnes et regles d'un en-tete."""
    names, rules = [], []
    for c in cols:
        if c.kids is not None:
            a, b = _head(c.solid)
            names += [_name(c.path[-1]) + "{" + " ".join(a) + "}"] if a else []
            rules += b
        elif c.mode in ("pos", "part"):
            names.append(_name(c.path[-1]))
        if c.rule is not None:
            rules.append(_path(c.path) + "=" + c.rule)
    return names, rules


def _row(cols, solid, o, i):
    """Cases, puis « nom=valeur », d'un objet de la i-eme ligne."""
    cells, named = [], []
    for c in solid:
        v, name = c.vals.get(i, MISS), _name(c.path[-1])
        if c.kids is not None:
            if c.mode == "pos":
                cells.append("{" + " ".join(_row(c.kids, c.solid, v, i)) + "}" if _obj(v) else "-" if v is MISS else "null")
            elif _obj(v):
                named += [name + "." + x for x in _row(c.kids, c.solid, v, i)]
            else:
                named.append(name + ("=-" if v is MISS else "=null"))
        elif c.mode in ("pos", "part"):
            cells.append(c.cells.get(i, "-"))
        elif v is MISS:
            if i in c.want:
                named.append(name + "=-")
        elif v is not _KID and not _same(v, c.want.get(i, MISS)):
            named.append(name + "=" + c.cells[i])
    for k in o:
        c = cols[k]
        if c.mode == "opt" and i in c.cells:
            named.append(_name(k) + "=" + c.cells[i])
    return cells + named


def _section(root, value, kind, level, lines):
    """Une table racine et ses listes filles : les en-tetes, puis les lignes."""
    tabs, order = _gather(root, value, kind, level)
    own = {}
    for t in tabs.values():
        _columns(t, tabs if level else {}, own, level)
        size = {"list": f"[{len(t.rows)}]", "map": f"{{{t.count}}}", "lists": f"{{{t.count}}}[{len(t.rows)}]"}[t.kind]
        up = "^" + ",".join("." if q is None else _path(q.path) or "@" for q in t.parents) if t.parents != [None] else ""
        names, rules = _head(t.solid)
        names = names if t.kind == "list" else ["key"] + names
        lines.append(" ".join(["@" + _title(t.path) + size + up] + rules + names))  # mieux lu que les regles a la fin
    for depth, t, i, up in order:
        words = ([] if t.kind == "list" else [_word(t.keys[i])]) + _row(t.cols, t.solid, t.rows[i], i)
        tag = _path(t.path) + "> " if up is not None and len(up.kids) > 1 else ""
        lines.append(" " * depth + tag + (" ".join(words) or "."))


def _split_root(o, path=()):
    """Racine : ses tables (meme dans des objets imbriques) et ses champs simples."""
    roots, rest = [], {}
    for k, v in o.items():
        kind = _kind(v)
        if kind:
            roots.append((path + (k,), v, kind))
        elif _obj(v):
            r, left = _split_root(v, path + (k,))
            roots += r
            if left or not r:
                rest[k] = left
        else:
            rest[k] = v
    return roots, rest


def encode_tree_v2(data, level="columns"):
    """Document JSON -> arbre v2. `decode_tree_v2` redonne exactement `data` (l'ordre des champs d'un objet n'est pas
    garanti, comme en JSON).

    level="names"   : trois cases au plus, puis chaque champ nomme sur sa ligne ; une liste reste sur la ligne de son
                      parent (pour les petits modeles) ;
    level="columns" : toutes les colonnes utiles, nommees une fois ; une table par liste fille ;
    level="max"     : plus les debuts et fins communs, date=2026-01-{}T00:00:00Z (le moins de tokens ; un petit modele
                      repond parfois le morceau au lieu du texte entier).
    L'en-tete porte aussi les valeurs communes (sauf au niveau « names ») et les champs faits d'autres champs,
    url=https://x.io/{id}."""
    if level not in LEVELS:
        raise CompactError(f"unknown level: {level!r}, one of {LEVELS}")
    _check(data)
    kind = _kind(data)
    if kind:
        roots, rest = [((), data, kind)], {}
    elif _obj(data):
        roots, rest = _split_root(data)
    else:
        return "@= " + _inline(data)
    lines = ["@ " + " ".join(_name(k) + "=" + _cell(v) for k, v in rest.items())] if rest else []
    for path, v, kind in roots:
        _section(path, v, kind, LEVELS.index(level), lines)
    return "\n".join(lines)


# --- decodeur --------------------------------------------------------------
def _string(s, i):
    """Texte entre guillemets qui commence en i -> (texte, suite)."""
    j = i + 1
    while j < len(s) and s[j] != '"':
        j += 2 if s[j] == "\\" else 1
    if j >= len(s):
        raise CompactError(f"unclosed quotes: {s[i:i + 60]!r}")
    try:
        return json.loads(s[i:j + 1]), j + 1
    except ValueError:
        raise CompactError(f"unreadable string: {s[i:j + 1][:80]!r}") from None


def _close(s, i):
    """Position apres le crochet qui ferme celui de s[i]."""
    want, j = [], i
    while j < len(s):
        c = s[j]
        if c == '"':
            j = _string(s, j)[1]
            continue
        if c in "[{":
            want.append("]" if c == "[" else "}")
        elif c in "]}":
            if want.pop() != c:
                break
            if not want:
                return j + 1
        j += 1
    raise CompactError(f"unbalanced brackets: {s[i:i + 60]!r}")


def _atom(w):
    if w == "null":
        return None
    if w in ("true", "false"):
        return w == "true"
    if not _NUM.fullmatch(w):
        return w
    digits = w.lstrip("-")
    if len(digits) <= MAX_DIGITS or not digits.isdigit():
        v = json.loads(w)
        if v - v == 0:
            return v
    raise CompactError(f"number too large: {w[:60]}")


def _bare_name(s, i):
    """Nom nu ou entre guillemets a partir de i -> (nom, suite)."""
    if s[i:i + 1] == '"':
        return _string(s, i)
    j = i
    while j < len(s) and s[j] not in _STOP:
        j += 1
    if j == i:
        raise CompactError(f"name expected: {s[i:i + 40]!r}")
    return s[i:j], j


def _read_path(s, i=0):
    p = []
    while True:
        k, i = _bare_name(s, i)
        p.append(k)
        if s[i:i + 1] != ".":
            return tuple(p), i
        i = _deeper(len(p)) and i + 1


def _deeper(depth):
    if depth >= MAX_DEPTH:
        raise CompactError(f"nested deeper than {MAX_DEPTH} levels")
    return depth + 1


def _value(s, i=0, depth=0):
    """Valeur en ligne a partir de i -> (valeur, suite). Lit aussi l'ecriture v1 : [a,b], {k:v}."""
    c = s[i:i + 1]
    if c == "?" and (i + 1 == len(s) or s[i + 1] in _SP + ",]}{"):
        if s[i + 1:i + 2] != "{":
            return {UNKNOWN: {}}, i + 1
        d, j = _value(s, i + 1, _deeper(depth))
        return {UNKNOWN: d}, j
    if c == '"':
        return _string(s, i)
    if c and c in "[{":
        end, out, i, depth = ("]", [], i + 1, _deeper(depth)) if c == "[" else ("}", {}, i + 1, _deeper(depth))
        while True:
            while i < len(s) and s[i] in _SP + ",":
                i += 1
            if s[i:i + 1] == end:
                return out, i + 1
            if i >= len(s):
                raise CompactError(f"'{end}' expected: {s[:80]!r}")
            if c == "[":
                v, i = _value(s, i, depth)
                out.append(v)
                continue
            if s[i] == '"':
                k, i = _string(s, i)
            else:
                j = i
                while j < len(s) and s[j] not in _SP + ',:="[]{}':
                    j += 1
                k, i = s[i:j], j
            if s[i:i + 1] not in ("=", ":"):
                raise CompactError(f"'name=value' expected: {s[:80]!r}")
            i += 1
            while i < len(s) and s[i] in _SP:
                i += 1
            if k in out:
                raise CompactError(f"field written twice: {k!r}")
            out[k], i = _value(s, i, depth)
    j = i
    while j < len(s) and s[j] not in _SP + ',]}"[{':
        j += 1
    if j == i:
        raise CompactError(f"value expected: {s[:80]!r}")
    return _atom(s[i:j]), j


def _read_cell(w):
    """Une case -> sa valeur ; MISS pour « - »."""
    if w == "-":
        return MISS
    if w[:1] in ('"', "[", "{") or w == "?" or w[:2] == "?{":
        v, j = _value(w)
        _ended(w, j)
        return v
    return _atom(_read_word(w))


def _read_word(w):
    """Une case toujours lue comme du texte."""
    if '"' not in w:
        return w
    v, j = _string(w, 0) if w[0] == '"' else ("", 0)
    _ended(w, j)
    return v


def _ended(w, j):
    if j != len(w):
        raise CompactError(f"unexpected text next to a value: {w[:80]!r}")


def _split(s, seps=_SP):
    """Mots d'une ligne ; "...", [...] et {...} gardent leurs espaces."""
    out, i, z = [], 0, len(s)
    while i < z:
        if s[i] in seps:
            i += 1
            continue
        a = i
        while i < z and s[i] not in seps:
            if s[i] == '"':
                i = _string(s, i)[1]
            elif s[i] in "[{" and (i == a or s[i - 1] in "=?"):
                i = _close(s, i)
            else:
                i += 1
        out.append(s[a:i])
    return out


def _read_named(w):
    """« nom=valeur » -> (chemin, texte de la valeur) ; None si ce n'en est pas un."""
    if "=" not in w:
        return None
    try:
        p, j = _read_path(w)
    except CompactError:
        return None
    return (p, w[j + 1:]) if w[j:j + 1] == "=" else None


def _read_model(s):
    """« a{b.c}d{^e} » -> ["a", (False, ("b", "c")), "d", (True, ("e",))] ; {} -> () ; {{ et }} : des accolades."""
    parts, buf, i = [], [], 0
    while i < len(s):
        if s[i:i + 2] in ("{{", "}}"):
            buf.append(s[i])
            i += 2
        elif s[i] == "{":
            x, j = (), i + 1
            if s[j:j + 1] != "}":
                up = s[j:j + 1] == "^"
                p, j = _read_path(s, j + up)
                x = (up, p)
            if s[j:j + 1] != "}":
                raise CompactError(f"'}}' expected in a rule: {s[:80]!r}")
            parts += (["".join(buf)] if buf else []) + [x]
            buf, i = [], j + 1
        elif s[i] == "}":
            raise CompactError(f"lone '}}' in a rule: {s[:80]!r}")
        else:
            buf.append(s[i])
            i += 1
    return parts + (["".join(buf)] if buf else [])


def _start(s):
    """Debut d'un en-tete, « @chemin{K}[N]^parents » -> (chemin, K, N, parents, suite) ; None si ce n'en est pas un.
    K et N : None, ou les chiffres ecrits ; un parent : un chemin, « @ » (la liste racine) ou « . » (la racine)."""
    try:
        path, i = ((), 1) if s[1:2] in ("{", "[") else _read_path(s, 1)
        sizes, ups = [], []
        for a, b in ("{}", "[]"):
            size = None
            if s[i:i + 1] == a:
                j = s.find(b, i)
                size, i = s[i + 1:j], j + 1
                if not i or not _COUNT.fullmatch(size):
                    return None
            sizes.append(size)
        while s[i:i + 1] == ("," if ups else "^"):
            i += 1
            up, i = (s[i], i + 1) if s[i:i + 1] in ("@", ".") else _read_path(s, i)
            ups.append(up)
    except CompactError:
        return None
    return None if sizes == [None, None] or s[i:i + 1] not in _SP else (path, *sizes, ups, i)


class _Head:
    """Un en-tete lu. cols : [(nom, None ou les colonnes de l'objet)] ; common, models : {chemin: regle} ;
    parts : {chemin: (debut, fin)} ; n, keys : nombres annonces."""
    __slots__ = ("path", "kind", "cols", "common", "models", "parts", "n", "keys", "seen", "seen_keys")


def _read_head(body, n):
    """En-tete -> (_Head, tables parentes)."""
    start = _start(body)
    if not start:
        raise CompactError(f"line {n}: unreadable header: {body[:80]!r}")
    h = _Head()
    h.path, keys, rows, ups, i = start
    h.kind = "list" if keys is None else "map" if rows is None else "lists"
    h.n, h.keys = (int(x) if x else None for x in ((keys, None) if h.kind == "map" else (rows, keys)))
    h.seen = h.seen_keys = 0
    h.cols, h.common, h.models, h.parts = [], {}, {}, {}
    _read_cols(body, i, h, h.cols, 0)
    if h.kind != "list":
        if h.cols[:1] != [("key", None)]:
            raise CompactError(f"line {n}: first column 'key' expected")
        del h.cols[0]
    _once(h.cols)
    for p in h.parts:
        cols = h.cols
        for k in p:
            cols = dict(cols).get(k, MISS) if isinstance(cols, list) else MISS
        if cols is not None:
            raise CompactError(f"line {n}: no cell for '{{}}': {_path(p)}")
    return h, ups


def _once(cols):
    if len(dict(cols)) < len(cols):
        raise CompactError(f"column declared twice: {[k for k, _ in cols]}")


def _read_cols(s, i, h, cols, depth):
    """Colonnes « nom » et « nom{...} », et regles « nom=texte », a partir de i -> suite."""
    while True:
        while i < len(s) and s[i] in _SP:
            i += 1
        if i >= len(s) or s[i] == "}":
            if (i < len(s)) != (depth > 0):
                raise CompactError(f"unbalanced '{{}}' in a header: {s[:80]!r}")
            return i + 1
        p, j = _read_path(s, i)
        end = s[j:j + 1]
        if end == "=" and not depth:
            i = _read_rule(s, j + 1, h, p)
            continue
        if len(p) > 1 or end not in _SP + "{}":
            raise CompactError(f"unreadable column: {s[i:i + 40]!r}")
        kids = None
        if end == "{":
            kids = []
            j = _read_cols(s, j + 1, h, kids, _deeper(depth))
            _once(kids)
            if not kids:
                raise CompactError(f"object without columns: {p[0]!r}")
        cols.append((p[0], kids))
        i = j


def _read_rule(s, i, h, p):
    """Regle du champ p, dont le texte commence en i -> suite."""
    if p in h.common or p in h.models or p in h.parts:
        raise CompactError(f"rule written twice: {_path(p)}")
    j = i + (s[i:i + 2] == "?{")
    if s[j:j + 1] == "[" or _is_object(s, j):
        j = _close(s, j)
    while j < len(s) and s[j] not in _SP:              # un modele nu peut contenir un nom entre guillemets
        j = _string(s, j)[1] if s[j] == '"' else j + 1
    w = s[i:j]
    if w in ("", "-"):
        raise CompactError(f"value expected: {_path(p)}=")
    if w[0] == "[" or w == "?" or w[:2] == "?{" or _is_object(w, 0):
        v = _read_cell(w)
        h.common[p] = v, _size(v)
        return j
    quoted = w[0] == '"'
    parts = _read_model(_read_word(w) if quoted else w)
    if not quoted and any('"' in x for x in parts if isinstance(x, str)):
        _ended(w, 0)
    refs = [x for x in parts if not isinstance(x, str)]
    if () in refs:
        if len(refs) > 1:
            raise CompactError(f"'{{}}' stands alone in a rule: {w[:80]!r}")
        a = parts.index(())
        h.parts[p] = "".join(parts[:a]), "".join(parts[a + 1:])
    elif refs:
        if len(refs) > MAX_REFS:
            raise CompactError(f"more than {MAX_REFS} references in a rule: {w[:80]!r}")
        h.models[p] = parts, len(parts) == 1 and not quoted
    else:
        v = "".join(parts)
        h.common[p] = v if quoted else _atom(v), 16 + len(v)
    return j


def _is_object(s, i):
    """« {nom=... » est un objet ; « {nom} », « {^nom} » et « {} » sont des renvois."""
    try:
        return s[i:i + 1] == "{" and s[_read_path(s, i + 1)[1]:][:1] in ("=", ":")
    except CompactError:
        return False


def _get(o, path):
    for k in path:
        if not isinstance(o, dict) or k not in o:
            return MISS
        o = o[k]
    return o


def _size(v):
    """Poids d'une valeur, pour borner ce que les regles produisent."""
    if isinstance(v, dict):
        return 16 + sum(len(k) + _size(x) for k, x in v.items())
    return 16 + (sum(map(_size, v)) if isinstance(v, list) else len(v) if isinstance(v, str) else 0)


def _copy(v):
    if isinstance(v, dict):
        return {k: _copy(x) for k, x in v.items()}
    return [_copy(x) for x in v] if isinstance(v, list) else v


class _Line:
    """Une ligne lue : son objet, les valeurs qu'un modele peut citer ({chemin: (valeur, texte)}), les champs fermes
    (« - » ou {}), ceux qu'une regle a remplis, et les listes filles deja commencees."""
    __slots__ = ("o", "head", "said", "closed", "filled", "lists")

    def __init__(self, head):
        self.o, self.head, self.said, self.closed, self.filled, self.lists = {}, head, {}, set(), set(), set()

    def say(self, path, v, w):
        """Note une valeur citee : un texte, ou un nombre comme il est ecrit."""
        if isinstance(v, str) or _number(v):
            self.said[path] = v, v if isinstance(v, str) else w


class _Reader:
    def __init__(self, lenient, warnings, limit):
        self.lenient, self.warnings, self.room = lenient, warnings, limit
        self.data, self.whole, self.root, self.rows = {}, None, None, {}     # rows : lignes lues par table, pour @end
        self.heads, self.kids, self.cited, self.stack, self.widths = {}, {}, set(), [], [0]

    def warn(self, msg):
        if not self.lenient:
            raise CompactError(msg)
        if self.warnings is not None:
            self.warnings.append(msg)

    def given(self, text, w, n):
        """Valeur de « nom=texte » ; rien apres le = : un texte coupe."""
        if not text:
            self.warn(f"line {n}: value expected: {w[:60]!r}")
        return _read_cell(text) if text else ""

    def pay(self, n):
        """Compte ce que les regles coutent : un texte d'un Mo ne doit pas pouvoir en produire des milliers."""
        self.room -= n
        if self.room < 0:
            raise CompactError("the rules of this text produce too much data")

    def free(self, line, path):
        """La ligne laisse-t-elle une regle donner ce champ ?"""
        self.pay(16 * len(path))
        o = line.o
        for k in range(len(path)):
            if line.closed and path[:k + 1] in line.closed or not isinstance(o, dict):
                return False
            o = o.get(path[k], {}) if k < len(path) - 1 else o
        return path[-1] not in o

    def fill(self, line, path, v):
        """Ecrit la valeur donnee par une regle."""
        o = line.o
        for k in path[:-1]:
            o = o.setdefault(k, {})
        o[path[-1]] = _copy(v)
        line.filled.add(path)

    def rules(self, line, up):
        """Valeurs communes, puis modeles."""
        for p, (v, size) in line.head.common.items():
            if self.free(line, p):
                self.pay(size)
                self.fill(line, p, v)
        for p, (parts, alias) in line.head.models.items():
            if not self.free(line, p):
                continue
            out = []
            for part in parts:
                if not isinstance(part, str):
                    row = up if part[0] else line
                    said = row.said.get(part[1]) if row else None
                    if said is None:                   # ni un texte ni un nombre : la regle ne dit rien
                        break
                    part = said[0 if alias else 1]
                out.append(part)
            else:
                v = out[0] if alias else "".join(out)
                self.pay(len(v) if isinstance(v, str) else 0)
                self.fill(line, p, v)

    def cells(self, cols, words, path, line, n):
        """Cases dans l'ordre des colonnes, puis nom=valeur -> objet."""
        o, at = {}, 0
        for k, sub in cols:
            p = path + (k,)
            if at == len(words) or _read_named(words[at]):
                self.warn(f"line {n}: value missing for {_path(p)}")
                break
            w, at = words[at], at + 1
            if sub is not None and w[0] == "{":
                _ended(w, _close(w, 0))
                inner = _split(w[1:-1], _SP + ",")
                v = self.cells(sub, inner, p, line, n) if inner else {}
                if not inner:
                    line.closed.add(p)
            elif p in line.head.parts:
                pre, post = line.head.parts[p]
                v = MISS if w == "-" else pre + _read_word(w) + post
            else:
                v = _read_cell(w)
            if v is MISS:
                line.closed.add(p)
            else:
                o[k] = v
                if p in self.cited:
                    line.say(p, v, w)
        for w in words[at:]:
            got = _read_named(w)
            if not got:
                raise CompactError(f"line {n}: 'name=value' expected: {w[:60]!r} (a text with a space needs quotes)")
            p, v = got[0], self.given(got[1], w, n)
            if path + p in line.closed or _get(o, p) is not MISS:
                raise CompactError(f"line {n}: field written twice: {_path(p)}")
            if v is MISS:
                line.closed.add(path + p)
            else:
                _put(o, p, v, n)
                if path + p in self.cited:
                    line.say(path + p, v, got[1])
        return o

    def header(self, body, n):
        h, ups = _read_head(body, n)
        if not ups or "." in ups:
            self.close()
            self.heads, self.kids, self.cited, self.root, self.stack, self.widths = {}, {}, set(), h, [], [0]
            box = [] if h.kind == "list" else {}
            if h.path:
                if self.whole is not None:
                    raise CompactError(f"line {n}: the root is already written")
                _put(self.data, h.path, box, n)
            elif self.data or self.whole is not None:
                raise CompactError(f"line {n}: the root is already written")
            else:
                self.whole = box
        elif self.root is None:
            raise CompactError(f"line {n}: child list without its parent list")
        if h.path in self.heads:
            raise CompactError(f"line {n}: list declared twice: {_path(h.path) or '@'}")
        ups = [() if q == "@" else q for q in ups if q != "."]
        for q in ups:
            self.kids.setdefault(q, {})[h.path] = h
        self.heads[h.path] = h
        for parts, _ in h.models.values():
            for up, p in (x for x in parts if not isinstance(x, str)):
                self.cited.add(p)
                for t in [self.heads[q] for q in ups if q in self.heads] if up else [h]:
                    if (p in t.common or p in t.models) and (t.kind == "list" or p != ("key",)):
                        raise CompactError(f"line {n}: a rule cites {_path(p)}, given by another rule")

    def close(self):
        """Fin d'une section : les nombres annonces sont-ils les bons ?"""
        for h in self.heads.values():
            self.rows[h.path] = self.rows.get(h.path, 0) + h.seen
            for said, seen, what in ((h.n, h.seen, "rows"), (h.keys, h.seen_keys, "keys")):
                if said is not None and said != seen:
                    self.warn(f"{_path(h.path) or '@'}: {said} {what} announced, {seen} written")

    def row(self, line, body, n):
        if self.root is None:
            raise CompactError(f"line {n}: no list declared before this row")
        depth = len(line) - len(line.lstrip(_SP))
        if self.lenient:
            while len(self.widths) > 1 and depth < self.widths[-1]:
                self.widths.pop()
            if depth > self.widths[-1]:
                self.widths.append(depth)
            depth = len(self.widths) - 1
        if depth > len(self.stack):
            raise CompactError(f"line {n}: element without a parent (indentation)")
        _deeper(depth)
        del self.stack[depth:]
        up = self.stack[-1] if self.stack else None
        words, heads = _split(body), self.kids.get(up.head.path, {}) if up else {(): self.root}
        if not heads:
            raise CompactError(f"line {n}: no child list declared here")
        h = next(iter(heads.values()))
        if len(heads) > 1:
            p, j = _read_path(words[0]) if words[0][-1] == ">" else ((), 0)
            h = heads.get(p) if words[0][j:] == ">" else None
            if h is None:
                raise CompactError(f"line {n}: 'name>' expected, one of {[_path(x) for x in heads][:9]}")
            del words[0]
        key = None
        if h.kind != "list":
            if not words:
                raise CompactError(f"line {n}: key expected")
            key = _read_word(words.pop(0))
        elif words == ["."]:
            words = []
        new = _Line(h)
        new.o = self.cells(h.cols, words, (), new, n)
        if key is not None:
            new.said[("key",)] = _key_value(key), key
        self.rules(new, up)
        self.store(h, key, new.o, up, n)
        self.stack.append(new)

    def store(self, h, key, o, up, n):
        """Range un element dans la liste (ou l'objet) qui le contient."""
        if up is None:
            box = _get(self.data, h.path) if h.path else self.whole
        else:
            box = up.o
            for k in h.path[:-1]:
                box = box.setdefault(k, {})
                if not isinstance(box, dict):
                    raise CompactError(f"line {n}: {k!r} is not an object")
            if h.path not in up.lists:
                if h.path[-1] in box and h.path not in up.filled:
                    raise CompactError(f"line {n}: field written twice: {_path(h.path)}")
                up.lists.add(h.path)
                box[h.path[-1]] = [] if h.kind == "list" else {}
            box = box[h.path[-1]]
        if h.kind == "list":
            box.append(o)
        elif h.kind == "map":
            if key in box:
                raise CompactError(f"line {n}: key written twice: {key!r}")
            box[key] = o
        else:
            h.seen_keys += key not in box
            box.setdefault(key, []).append(o)
        h.seen += 1


def _put(o, path, v, n):
    for k in path[:-1]:
        o = o.setdefault(k, {})
        if not isinstance(o, dict):
            raise CompactError(f"line {n}: {k!r} is not an object")
    if path[-1] in o:
        raise CompactError(f"line {n}: field written twice: {_path(path)}")
    o[path[-1]] = v


def _lines(text, end=False):
    """([(numero, ligne, ligne sans ses espaces)] sans les lignes vides, mots de la ligne @end qui finit le texte). end :
    cette ligne doit y etre."""
    lines = [(n, line, line.strip(_SP)) for n, line in enumerate(text.split("\n"), 1) if line.strip(_SP)]
    if lines and re.match("@end([" + _SP + "]|$)", lines[-1][1]):
        return lines[:-1], _split(lines[-1][2])[1:]
    if end:
        raise CompactError("no @end: this text may be cut")
    return lines, []


def decode_tree_v2(text, lenient=False, warnings=None, max_expanded=MAX_EXPANDED, end=False):
    """Arbre v2 -> document JSON. Strict : tout ecart leve CompactError. lenient=True accepte un nombre de lignes
    faux, des cases manquantes en fin de ligne et n'importe quelle largeur d'indentation ; chaque ecart est ajoute a
    `warnings`. max_expanded borne ce que les regles de l'en-tete peuvent produire. end=True exige la derniere ligne
    @end (`encode_tree_v2(data) + "\\n@end"`) : aucune coupure ne peut alors perdre des donnees en silence. Elle peut redire des
    comptes, `@end orders=8 lines=21` : ils sont verifies."""
    r = _Reader(lenient, warnings, max_expanded)
    lines, foot = _lines(text, end)
    for n, line, body in lines:
        if line.startswith("@="):
            v, j = _value(body, len(body) - len(body[2:].lstrip(_SP)))
            if j != len(body) or len(lines) > 1 or foot:
                raise CompactError(f"line {n}: a root value stands alone")
            return v
        if line[0] == "@" and line[1:2] in _SP:
            if r.root is not None:
                raise CompactError(f"line {n}: root fields come first")
            for w in _split(body[1:]) or [""]:
                got = _read_named(w)
                if not got or len(got[0]) != 1:
                    raise CompactError(f"line {n}: 'name=value' expected: {w[:60]!r}")
                v = r.given(got[1], w, n)
                if v is not MISS:
                    _put(r.data, got[0], v, n)
        elif line[0] == "@":
            r.header(body, n)
        else:
            r.row(line, body, n)
    r.close()
    for w in foot:
        p, said = _read_named(w) or ((), "")
        if not p:
            raise CompactError(f"@end: 'name=rows' expected: {w[:60]!r}")
        if said != str(r.rows.get(p, 0)):
            r.warn(f"@end: {_path(p)}: {said[:20]} rows announced, {r.rows.get(p, 0)} written")
    return r.whole if r.whole is not None else r.data


def is_tree_v2(text):
    """Le texte est-il un arbre v2 ? Sa premiere ligne en @ suffit : `@ nom=`, `@=`, ou un en-tete sans « : » (un
    en-tete v1 en a toujours un, et sa racine commence par @@)."""
    line = next((x.strip(_SP) for x in text.split("\n") if x[:1] == "@"), "")
    return line[:1] == "@" and (line[1:2] in _SP + "=" or _start(line) is not None)


# --- guide -----------------------------------------------------------------
TREE_V2_DEMO = {"status": "open", "orders": [
    {"id": "o1", "client": "Anne Roy", "total": 12.5, "ship": {"city": "Laval", "zip": "H7A"}, "currency": "CAD",
     "url": "https://x.io/o/o1", "lines": [{"sku": "A7", "qty": 2}, {"sku": "B1", "qty": 1}]},
    {"id": "o2", "client": "Cote", "total": 8, "ship": {"city": "Levis", "zip": "G6V"}, "currency": "CAD", "note": "gift",
     "url": "https://x.io/o/o2"},
    {"id": "o3", "client": "Morin", "total": 4, "currency": "CAD", "url": "https://x.io/o/o3",
     "lines": [{"sku": "A7", "qty": 9}]},
    {"id": "o4", "client": "Gagnon", "total": 31, "ship": {"city": "Gaspe", "zip": "G4X"}, "currency": "CAD",
     "url": "https://x.io/o/o4"}]}
_GUIDE = (
    ("", "AMTHE tree, same content as JSON:"),
    ("root", "`@ a=1`: document fields."),
    ("table", "`@name[N] a b`: N items, one per line, values in the order of columns a b."),
    ("missing", "`-`: no such field."),
    ("named", "`c=v` on a line: one more field."),
    ("object", "`o{x y}`: object o with fields x y, also in `{ }` on the lines."),
    ("map", "`@name{N} key a`: N entries, each line starts with its key."),
    ("child", "`@name[N]^parent`: child list, indented under its parent."),
    ("tag", "`name>`: line of the list name."),
    ("except", "`c=v` on an `@` line: every item has it, unless its line says `c=...`."),
    ("model", "`{id}` there: the item's id."),
    ("parent", "`{^id}` there: the parent's id."),
    ("part", "`{}` there: what the line gives; answer with the whole text."),
    ("inline", "`[a b]`: list. `{x=1}`: object."),
    ("unknown", "`?`: unknown."))


def _features(text):
    """Ecritures d'un arbre v2 qu'il faut expliquer. Les autres (colonnes, `nom=valeur`, listes...) se lisent mieux sans
    explication : mesure sur de petits modeles, docs/BENCHMARK_ARBRE_V2.md."""
    out, parents, given = {""}, set(), set()
    for n, line, body in _lines(text)[0]:
        row = line[:1] != "@"
        if not row and line[1:2] not in _SP + "=":
            h, ups = _read_head(body, n)
            ups = {q for q in ups if q != "."}
            out |= {"object"} if any(k for _, k in h.cols) else set()
            out |= ({"child"} if ups else set()) | ({"tag"} if parents & ups else set()) | ({"part"} if h.parts else set())
            parents |= ups
            for parts, _ in h.models.values():
                out |= {"parent" if x[0] else "model" for x in parts if not isinstance(x, str)}
            given |= {re.sub('^".*', '""', _name(p[-1])) for p in (*h.common, *h.models)}
            line = " ".join(_inline(v) for v, _ in h.common.values() if isinstance(v, (list, dict)))
        bare = re.sub(r'"(?:[^"\\]|\\.)*"', '""', line)
        out |= {"missing"} if row and re.search("(^|[ ={])-($|[ }])", bare) else set()
        out |= {"except"} if row and given & {x.split(".")[-1] for x in re.findall("(?:^| )([^ {}=]+)=", bare)} else set()
        out |= {"unknown"} if re.search("(^|[ =[{])\\?($|[] }{])", bare) else set()
    return out


def tree_v2_guide(text=None):
    """Consigne pour un modele qui LIT un arbre v2 : une phrase, et seulement les regles de `text` qui ne se devinent
    pas. Sans texte : toutes les regles, et une demonstration."""
    used = None if text is None else _features(text)
    out = [x for k, x in _GUIDE if used is None or k in used]
    if text is None:
        out.append("Example, " + json.dumps(TREE_V2_DEMO, separators=(",", ":")) + " is written:\n" + encode_tree_v2(TREE_V2_DEMO))
    return "\n".join(out)


# L'arbre v2 rejoint le AMTHE polymorphe sous le nom « arbre2 » : `encode_auto(data, forms=["arbre2"])`. Il n'est pas
# dans FORMS_DOCUMENT : un lecteur 0.2.19 ou plus ancien ne connait pas cette forme.
import amthe_compact as _cc  # noqa: E402

_cc._ENCODERS["arbre2"] = encode_tree_v2
_cc._DECODERS["arbre2"] = decode_tree_v2
