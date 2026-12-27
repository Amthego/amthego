#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""
differential.py -- compare les deux verificateurs d'AMTHE Math :
amthe_math.py (recherche recursive) et amthe_math_datalog.py (Datalog).

Pour chaque cas (S, S2, signatures, executions), on compare :
- par action : autorise, contamine ;
- par fait : trusted, derives (versions S et S2) ;
- les contraintes des modules standard (act.*, fid.*), quand le message
  les importe.

    python3 conformance/math/differential.py                 # tests 1 a 7
    python3 conformance/math/differential.py --fuzz 3000 --seed 1

Un desaccord est imprime avec de quoi le reproduire (graine, numero du cas,
textes S et S2 dans --dump).
"""
import argparse
import json
import random
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "sdk" / "python"))
sys.path.insert(0, str(HERE))

import amthe_math as m
import amthe_math_datalog as d

import grade_comprehension as g


def py_tri(v):
    if v is True or v is False:
        return v
    if isinstance(v, m.Unknown):
        return ("?", frozenset(v.causes))
    return ("autre", repr(v))


def show(v):
    if isinstance(v, tuple) and v and v[0] == "?":
        return "?{" + ",".join(sorted(v[1])) + "}"
    return {True: "vrai", False: "faux"}.get(v, str(v))


def _py(fn):
    try:
        return py_tri(fn())
    except m.MathError:
        return "erreur"
    except Exception as e:   # noqa: BLE001 -- une exception non prevue est un resultat a signaler
        return f"exception {type(e).__name__}: {e}"


def compare(s_text, s2_text, kw):
    """Liste des desaccords [(quoi, py, datalog)] ; None si S ou S2 est
    refuse a la lecture (les deux verificateurs partagent le lecteur)."""
    try:
        s, s2 = m.parse(s_text), m.parse(s2_text)
    except m.MathError:
        return None
    sig, ex, now = kw.get("signatures"), kw.get("executions"), kw.get("now")
    try:
        dl = d.check(s, s2, signatures=sig, executions=ex, now=now)
    except Exception as e:  # noqa: BLE001
        return [("datalog", "-", f"exception {type(e).__name__}: {e}")]
    out = []

    def ctx():
        return m._Ctx(s, s2, sig, ex, now)

    for a in s2.actions:
        aid = a.get("id")
        ref = m._Ref(a, "S2")
        p = _py(lambda r=ref: m.authorized(ctx(), r)[0])
        q = dl.autorise(aid)
        if p != q:
            out.append((f"autorise({aid})", show(p), show(q)))
        p = _py(lambda r=ref: m.contaminated(ctx(), r))
        q = dl.contamine(aid)
        if p != q:
            out.append((f"contamine({aid})", show(p), show(q)))
    for doc, msg in (("S", s), ("S2", s2)):
        for f in msg.faits:
            ref = m._Ref(f, doc)
            n = dl.node(doc, f.id)
            p = _py(lambda r=ref: m.trusted(ctx(), r)[0])
            q = dl.trusted(n, dl.db)
            if p != q:
                out.append((f"trusted({doc}:{f.id})", show(p), show(q)))
            p = _py(lambda r=ref: m.derives(ctx(), r))
            q = dl.derives(n, dl.db)
            if p != q:
                out.append((f"derives({doc}:{f.id})", show(p), show(q)))
            for lv in ("agent", "politique"):
                p = _py(lambda r=ref, lv=lv: m.meets(ctx(), r, lv))
                q = dl.meets(n, lv, dl.db)
                if p != q:
                    out.append((f"niveau({doc}:{f.id},{lv})", show(p), show(q)))
    if s.imports:
        try:
            r = m.verify(s, s2, signatures=sig, executions=ex, now=now)
        except Exception as e:  # noqa: BLE001
            return out + [("verify", f"exception {type(e).__name__}: {e}", "-")]
        mine = dl.constraints()
        prefix = {i.get("module"): i.get("id") for i in s.imports}
        names = {f"{prefix.get('amthe.actions.v1')}.{k[4:]}": k for k in mine if k.startswith("act.")}
        names.update({f"{prefix.get('amthe.fidelite.v1')}.{k[4:]}": k for k in mine if k.startswith("fid.")})
        for c in r["contraintes"]:
            k = names.get(c["id"])
            if k is None:
                continue
            q = mine[k]
            if c["sorte"] == "souple":
                if str(c["valeur"]) != str(q):
                    out.append((c["id"], c["valeur"], str(q)))
                continue
            p = c["valeur"] if c["valeur"] != "?" else ("?", frozenset(c.get("cause", ["info"])))
            q = d.text(q) if not d.is_unk(q) else q
            if p != q:
                out.append((c["id"], show(p), show(q)))
    return out


# ---------------------------------------------------------------- mutations

SIGS = (True, False, None)


def mutate(rng, s, s2, kw):
    """Une a trois mutations prudentes (le texte reste le plus souvent
    lisible) ; S ne change qu'en place (ses comptes @end restent justes)."""
    kw = dict(kw)
    for _ in range(rng.randint(1, 3)):
        k = rng.randrange(17)
        lines2 = s2.split("\n")
        facts2 = [i for i, ln in enumerate(lines2) if re.match(r"f\d+ ", ln)]
        ids = [lines2[i].split()[0] for i in facts2]
        if k == 0 and facts2:                                  # supprimer un fait de S2
            del lines2[rng.choice(facts2)]
            s2 = "\n".join(lines2)
        elif k == 1 and ids and "@relations" in s2:            # ajouter une relation
            t = rng.choice(sorted(d.DEPEND))
            s2 = s2.replace("@relations: id de type vers\n",
                            f"@relations: id de type vers\nr{rng.randint(50, 99)} {rng.choice(ids)} {t} {rng.choice(ids)}\n", 1)
        elif k == 2:                                           # supprimer une relation de S2
            s2 = re.sub(r"\nr\d+ [^\n]*", "", s2, count=1)
        elif k == 3 and facts2:                                # changer un nombre dans un fait de S2
            i = rng.choice(facts2)
            lines2[i] = re.sub(r"(?<![\w:.])(\d+)(?=[A-Z]{3}\b|\s|$)", lambda mm: str(int(mm.group(1)) + rng.choice((-10, 1, 50))),
                               lines2[i], count=1)
            s2 = "\n".join(lines2)
        elif k == 4 and facts2:                                # changer la provenance
            i = rng.choice(facts2)
            lines2[i] = re.sub(r"p=\w+", "p=" + rng.choice(m.PROVENANCES), lines2[i], count=1)
            s2 = "\n".join(lines2)
        elif k == 5:                                           # changer la regle d'une deduction
            rules = re.findall(r"^(R\d+) ", s, re.MULTILINE) or ["R1"]
            s2 = re.sub(r"regle=\w+", "regle=" + rng.choice(rules + ["R9"]), s2, count=1)
        elif k == 6 and ids:                                   # changer une premisse
            s2 = re.sub(r"de=\[(\w+)", lambda mm, ids=ids: "de=[" + rng.choice(ids), s2, count=1)
        elif k == 7:                                           # etat des signatures
            states = {sid: rng.choice(SIGS) for sid in re.findall(r"^(s\d+) ", s, re.MULTILINE)}
            kw["signatures"] = lambda src, st=states: st.get(src.get("id"), True)
        elif k == 8 and ids:                                   # changer l'origine d'une action
            s2 = re.sub(r"origine=\[(\w+)", lambda mm, ids=ids: "origine=[" + rng.choice(ids), s2, count=1)
        elif k == 9:                                           # executions
            kw["executions"] = rng.choice((None, {}, {"a1": 1}, {"a1": 2}, {"a1": None}))
        elif k == 10:                                          # changer un nombre dans S (et pas S2)
            lines = s.split("\n")
            fs = [i for i, ln in enumerate(lines) if re.match(r"f\d+ ", ln)]
            if fs:
                i = rng.choice(fs)
                lines[i] = re.sub(r"(?<![\w:.])(\d+)(?=[A-Z]{3}\b|\s|$)", lambda mm: str(int(mm.group(1)) + 1), lines[i], count=1)
                s = "\n".join(lines)
        elif k == 12:                                          # inverser l'ordre d'un de=
            s2 = re.sub(r"de=\[([\w,]+)\]", lambda mm: "de=[" + ",".join(reversed(mm.group(1).split(","))) + "]", s2, count=1)
        elif k == 13:                                          # un montant qui n'est pas un nombre
            s2 = re.sub(r"montant=\S+", "montant=" + rng.choice(("abc", "?", "12", "12USD", "-5CAD")), s2, count=1)
        elif k == 14 and ids:                                  # citer un fait inconnu ou un autre fait
            s2 = re.sub(r"de=\[([\w,]+)\]", lambda mm, ids=ids: "de=[" + mm.group(1) + "," + rng.choice(ids + ["f99"]) + "]", s2, count=1)
        elif k == 15:                                          # niveau exige par une portee (S, en place)
            lv = rng.choice(("externe", "agent", "politique"))
            fld = rng.choice(("montant", "compte", "reference", ""))
            s = re.sub(r"^(p\d+ [^\n]*)$", lambda mm, fld=fld, lv=lv: mm.group(1) + f" {fld + '_' if fld else ''}min={lv}"
                       if f"{fld}_min=" not in mm.group(1) else mm.group(1), s, count=1, flags=re.MULTILINE)
        elif k == 16:                                          # un champ de plus, tire d'un fait de S2
            vals = re.findall(r"^(f\d+) \S+ \S+ (\d+(?:[A-Z]{3})?) ", s2, re.MULTILINE)
            if vals:
                fid, v = rng.choice(vals)
                s2 = re.sub(r"origine=\[([\w,]+)\]", lambda mm, v=v, fid=fid: f"extra={v} origine=[{mm.group(1)},{fid}]", s2, count=1)
        elif k == 11:                                          # date de l'action
            s2 = re.sub(r"date=[0-9-]+", "date=" + rng.choice(("2026-11-30", "2026-12-15", "2027-01-03")), s2, count=1)
    return s, s2, kw


def cases():
    for t, fn in sorted(g.TESTS.items()):
        for n, (s, s2, kw) in sorted(fn().items()):
            yield f"test{t}.Q{n}", s, s2, kw


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--fuzz", type=int, default=0, help="nombre de cas mutes en plus")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--dump", help="dossier ou ecrire S et S2 de chaque desaccord")
    ap.add_argument("--max", type=int, default=20, help="desaccords imprimes au plus")
    args = ap.parse_args(argv)
    base = list(cases())
    total = skipped = 0
    found = []
    rng = random.Random(args.seed)
    todo = [(name, s, s2, kw) for name, s, s2, kw in base]
    for i in range(args.fuzz):
        name, s, s2, kw = rng.choice(base)
        s, s2, kw = mutate(rng, s, s2, kw)
        todo.append((f"fuzz{i}<{name}", s, s2, kw))
    for name, s, s2, kw in todo:
        r = compare(s, s2, kw)
        if r is None:
            skipped += 1
            continue
        total += 1
        if r:
            found.append((name, s, s2, r))
    for name, s, s2, r in found[: args.max]:
        print(f"== {name}")
        for what, p, q in r:
            print(f"   {what}: python={p}  datalog={q}")
    if args.dump and found:
        out = Path(args.dump)
        out.mkdir(parents=True, exist_ok=True)
        for name, s, s2, r in found:
            safe = re.sub(r"[^\w.-]", "_", name)
            (out / f"{safe}.S.amthe").write_text(s, encoding="utf-8")
            (out / f"{safe}.S2.amthe").write_text(s2, encoding="utf-8")
            (out / f"{safe}.json").write_text(json.dumps(r, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{total} cas compares, {skipped} illisibles ignores, {len(found)} en desaccord")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
