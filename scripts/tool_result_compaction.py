#!/usr/bin/env python3
"""
scripts/tool_result_compaction.py -- combien `amthe mcp-proxy --compact-results`
economise sur des resultats d'outils (2026-11-27).

Les documents : les 12 vraies reponses d'API de scripts/real_data/ (PyPI, npm,
crates.io, Wikidata), et les 12 jeux imbriques de nested_benchmark.py. Chaque
document est presente comme un serveur MCP le renverrait : en JSON compact, ou
en JSON indente (2 espaces, frequent). On passe le resultat dans la vraie
fonction du proxy (`compact_result`), legende comprise, et on compte les
caracteres. Les tokens ont ete mesures a part, par les tokenizers des
fournisseurs (ROADMAP : -39 % sur l'imbrique, -8 a -13 % sur le reel riche en
objets) ; ici, aucun tokenizer n'est disponible hors ligne.

2027-01-02 : aussi l'arbre v2 (`--compact-level columns` et `max`), dont la
legende ne dit que les regles qui ne se devinent pas. Tokens : scripts/tree_v2_bench.

  python3 scripts/tool_result_compaction.py
"""
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(REPO / "sdk" / "python"))
import amthe_mcp_proxy as proxy  # noqa: E402
import nested_benchmark as nb  # noqa: E402


FORMS = {"": None, "_v2": "columns", "_v2_max": "max"}


def docs():
    for p in sorted((REPO / "scripts" / "real_data").glob("*.json")):
        yield "reel", p.stem, json.loads(p.read_text())
    for kind in nb.KINDS:
        for n in nb.SIZES:
            for seed in nb.SEEDS:
                yield "imbrique", f"{kind}_{n}_{seed}", nb.gen(kind, n, seed)


def measure():
    rows = []
    for group, name, d in docs():
        for style, text in (("compact", json.dumps(d, ensure_ascii=False, separators=(",", ":"))),
                            ("indente", json.dumps(d, ensure_ascii=False, indent=2))):
            row = {"group": group, "doc": name, "style": style, "before": len(text)}
            for form, level in FORMS.items():
                res, saved = proxy.compact_result({"content": [{"type": "text", "text": text}]}, level=level)
                row |= {f"after{form}": len(res["content"][0]["text"]), f"converted{form}": saved > 0}
            rows.append(row)
    return rows


def main():
    rows = measure()
    out = REPO / "scripts" / "tool_result_compaction.json"
    out.write_text(json.dumps(rows, indent=1, ensure_ascii=False) + "\n")
    print(f"{'jeu':10} {'JSON de depart':14} {'avant':>8} | " + " | ".join(f"{n:>25}" for n in ("arbre v1", "v2 columns", "v2 max")))
    for group in ("reel", "imbrique"):
        for style in ("compact", "indente"):
            sel = [r for r in rows if r["group"] == group and r["style"] == style]
            b, cells = sum(r["before"] for r in sel), []
            for form in FORMS:
                a = sum(r[f"after{form}"] for r in sel)
                cells.append(f"{a:>8} {100 * (a / b - 1):>4.0f} % ({sum(r[f'converted{form}'] for r in sel)}/{len(sel)})".rjust(25))
            print(f"{group:10} {style:14} {b:>8} | " + " | ".join(cells))
    print(f"\nResultats : {out.relative_to(REPO)}")


if __name__ == "__main__":
    main()
