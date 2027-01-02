"""Un texte abime ou coupe est-il refuse, ou donne-t-il en silence d'autres donnees ?  Amthe v2 `columns` et JSON compact.

    damage.py       chaque faute possible, une a la fois, sur les donnees du test dur d'ia.py -> damage.json (10 s)
"""
import json, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1] / "sdk/python")]
import amthe_tree2 as t2
import ia


def try_all(read, texts, want):
    """[refuses, donnees fausses sans alerte, memes donnees]"""
    out = [0, 0, 0]
    for t in texts:
        try:
            got = json.dumps(read(t), sort_keys=True)
        except ValueError:                                 # CompactError et JSONDecodeError
            out[0] += 1
        else:
            out[2 if got == want else 1] += 1
    return out


def main():
    data = ia.le_test(True)[0]
    want = json.dumps(data, sort_keys=True)
    amthe, compact = t2.encode_tree_v2(data).rstrip("\n"), json.dumps(data, separators=(",", ":"), ensure_ascii=False)
    lines, closed = amthe.split("\n"), amthe + "\n@end"
    body = [i for i, l in enumerate(lines) if not l.startswith("@")]
    swap = lambda i, new: "\n".join(lines[:i] + new + lines[i + 1:])
    erase = lambda t: (t[:i] + t[i + 1:] for i in range(len(t)))
    cut = lambda t: (t[:i] for i in range(1, len(t)))
    strict = lambda t: t2.decode_tree_v2(t, end=True)
    assert all(json.dumps(x, sort_keys=True) == want for x in (t2.decode_tree_v2(amthe), strict(closed), json.loads(compact)))
    out = {
        "un espace de retrait en moins": {"columns": try_all(t2.decode_tree_v2, (swap(i, [lines[i][1:]]) for i in body if lines[i][0] == " "), want)},
        "un espace de retrait en trop": {"columns": try_all(t2.decode_tree_v2, (swap(i, [" " + lines[i]]) for i in body), want)},
        "une ligne perdue": {"columns": try_all(t2.decode_tree_v2, (swap(i, []) for i in body), want)},
        "texte coupé": {"columns": try_all(t2.decode_tree_v2, cut(amthe), want), "columns avec @end exigé": try_all(strict, cut(closed), want),
                        "json": try_all(json.loads, cut(compact), want)},
        "un caractère effacé": {"columns": try_all(t2.decode_tree_v2, erase(amthe), want), "json": try_all(json.loads, erase(compact), want)},
    }
    (HERE / "damage.json").write_text("{\n" + ",\n".join(f" {json.dumps(k, ensure_ascii=False)}: {json.dumps(v, ensure_ascii=False)}"
                                                       for k, v in out.items()) + "\n}\n", encoding="utf-8")
    for k, by in out.items():
        for f, (no, wrong, same) in by.items():
            print(f"{k:32} {f:26} refuses {no:5}   faux sans alerte {wrong:5}   memes donnees {same}")


if __name__ == "__main__":
    main()
