"""Compare les sorties des lecteurs a celles de Python. Usage :
compare.py CORPUS SORTIE_PY SORTIE_X... (noms tires des fichiers). Code 1 s'il y a un ecart."""
import json
import os
import sys

corpus = [json.loads(line) for line in open(sys.argv[1])]
ref = open(sys.argv[2]).read().split("\n")
# Ecart connu et voulu : serde_json donne un sens aux cles "$serde_json::private::..."
# (RawValue), donc le SDK Rust les refuse ; les autres SDK les lisent comme des cles.
KNOWN = {"rust": lambda body, got: got == "ERR" and "$serde_json::private::" in body}

bad_total = 0
for path in sys.argv[3:]:
    got = open(path).read().split("\n")
    sdk = os.path.basename(path).split(".")[1]
    known = KNOWN.get(sdk) if os.path.basename(path).startswith(("args.", "amt.")) else None
    bad = [i for i in range(len(corpus)) if got[i] != ref[i]
           and not (known and isinstance(corpus[i], str) and known(corpus[i], got[i]))]
    bad_total += len(bad)
    print(f"{os.path.basename(path)}: {len(bad)} ecart(s) sur {len(corpus)}")
    for i in bad[:5]:
        print(f"   {str(corpus[i])[:90]!r}  python={ref[i][:12]}  ici={got[i][:12]}")
sys.exit(1 if bad_total else 0)
