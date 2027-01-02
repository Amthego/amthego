"""Taille de chaque format, en tokens, sur de vraies donnees.

    npm install --prefix scripts/tree_v2_bench
    python3 scripts/tree_v2_bench/sizes.py design      # ou held_out  -> sizes_<jeu>.json

Chaque texte Amthe est relu et doit redonner exactement le document. Les autres formats sont ecrits et relus par leur
propre bibliotheque (rivals.mjs). Un nombre de tokens n'est compare qu'au JSON compact du meme document."""
import base64
import gzip
import json
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import corpus  # noqa: E402
import amthe_compact  # noqa: E402
import amthe_tree2  # noqa: E402

TOKENIZERS = ("o200k", "claude_old", "gemini", "llama3", "qwen3", "deepseek_v3", "mistral_nemo")
TOON_GUIDE = "Data is in TOON format (2-space indent, arrays show length and fields)."     # celle que TOON conseille


def guide(f, text):
    """Ce qu'on dit au modele avant le texte ; None : rien de publie ou rien a dire."""
    if f in amthe_tree2.LEVELS:
        return amthe_tree2.tree_v2_guide(text)
    return {"toon": TOON_GUIDE, "v1": amthe_compact.tree_guide()}.get(f)


class Tokens:
    """Un processus Node par tokenizer, hors ligne."""
    def __init__(self, names=TOKENIZERS):
        self.names = names
        self.p = {n: subprocess.Popen(["node", "--max-old-space-size=1500", str(HERE / "tokens.mjs"), n],
                                      stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8")
                  for n in names}
        for n, p in self.p.items():
            assert p.stdout.readline().strip() == "ready", n

    def count(self, texts):
        out = {}

        def one(n):
            self.p[n].stdin.write(json.dumps({"t": texts}) + "\n")
            self.p[n].stdin.flush()
            out[n] = json.loads(self.p[n].stdout.readline())
        threads = [threading.Thread(target=one, args=(n,)) for n in self.names]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        return out

    def close(self):
        for p in self.p.values():
            p.stdin.close()
            p.wait(timeout=20)


def octets(f, text):
    """[octets, octets apres gzip] ; un format binaire compte pour ce qu'il est, pas pour son base64."""
    raw = base64.b64decode(text) if f in ("msgpack", "cbor") else text.encode()
    return [len(raw), len(gzip.compress(raw, 9, mtime=0))]


def strict(v):
    return json.dumps(v, sort_keys=True)


def texts(docs):
    """{document: {format: texte}}, et {format: documents relus a l'identique}."""
    with tempfile.TemporaryDirectory() as d:
        src, dst = Path(d, "docs.json"), Path(d, "out.json")
        src.write_text(json.dumps(docs), encoding="utf-8")
        subprocess.run(["node", str(HERE / "rivals.mjs"), str(src), str(dst)], check=True)
        rivals = json.loads(dst.read_text(encoding="utf-8"))
    out, exact = {}, {}
    for name, x in docs.items():
        t = out[name] = {"json": json.dumps(x, ensure_ascii=False, separators=(",", ":")),
                         "json_indent": json.dumps(x, ensure_ascii=False, indent=2)}
        t |= {f: r["t"] for f, r in rivals[name].items() if r["t"] is not None}
        t["v1"] = amthe_compact.encode_tree_indented(x)
        assert strict(amthe_compact.decode_tree_indented(t["v1"])) == strict(x), name
        for level in amthe_tree2.LEVELS:
            t[level] = amthe_tree2.encode_tree_v2(x, level)
            assert strict(amthe_tree2.decode_tree_v2(t[level])) == strict(x), (name, level)
        for f in t:
            exact[f] = exact.get(f, 0) + (rivals[name][f]["ok"] if f in rivals[name] else 1)
    return out, exact


def average(sizes, f, k, guided=False):
    """Moyenne par document, en % du JSON compact du meme document ; guided : consigne comprise."""
    part = [100 * (s[f][k] + (s[f + " consigne"][k] if guided else 0)) / s["json"][k] for s in sizes.values() if f in s]
    return sum(part) / len(part)


def main():
    part = sys.argv[1]
    docs = corpus.PARTS[part]()
    all_texts, exact = texts(docs)
    flat = [(n, f, t) for n, by in all_texts.items() for f, t in by.items()]
    flat += [(n, f + " consigne", g) for n, f, t in flat if (g := guide(f, t))]
    tok = Tokens()
    counts = tok.count([t for _, _, t in flat])
    tok.close()
    sizes = {}
    for i, (n, f, _) in enumerate(flat):
        sizes.setdefault(n, {})[f] = [counts[k][i] for k in TOKENIZERS]
    rows = ",\n".join(f"  {json.dumps(n, ensure_ascii=False)}: {json.dumps(s)}" for n, s in sizes.items())
    space = ",\n".join(f"  {json.dumps(n, ensure_ascii=False)}: {json.dumps({f: octets(f, t) for f, t in by.items()})}"
                       for n, by in all_texts.items())
    (HERE / f"sizes_{part}.json").write_text(
        f'{{"tokenizers": {json.dumps(TOKENIZERS)},\n "exact": {json.dumps(exact)},\n "sizes": {{\n{rows}}},\n "octets": {{\n{space}}}}}\n',
        encoding="utf-8")
    formats = list(exact)
    print(f"{part} : {len(docs)} documents, moyenne par document en % du JSON compact")
    print(" " * 13, *(f"{f:>11}" for f in formats))
    for k, name in enumerate(TOKENIZERS):
        print(f"{name:13}", *(f"{average(sizes, f, k):11.1f}" for f in formats))
    print(f"{'relus':13}", *(f"{exact[f]:>8}/{sum(f in s for s in sizes.values())}" for f in formats))
    print("avec consigne (o200k) :", *(f"{f} {average(sizes, f, 0, True):.1f} %," for f in formats if f + " consigne" in next(iter(sizes.values()))))


if __name__ == "__main__":
    main()
