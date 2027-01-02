# Conformance of the Amthe tree, version 2

Everything needed to write an implementation in any language, and to check it without reading ours. License: Apache-2.0.

| File | |
|---|---|
| [`docs/AMTHE_TREE_V2_SPEC_EN.md`](../../docs/AMTHE_TREE_V2_SPEC_EN.md) | the specification ([in French](../../docs/AMTHE_ARBRE_V2_SPEC.md)) |
| `vectors.json` | the vectors: what each text means, what is refused |
| `check.py` | checks a program, as a black box |
| `adapter.py` | the few lines `check.py` needs around an implementation, here the Python SDK |
| [`ia/`](ia/README.md) | a reading test for large language models |

## Check an implementation

```
python3 conformance/tree_v2/check.py --write your-program
```

Your program reads one JSON object per line and answers each with one line of JSON:

| Question | Answer |
|---|---|
| `{"read": text}` | `{"data": …}`, or `{"error": "why"}` if the text is refused |
| `{"read": text, "lenient": true}` | the same, with the lenient reading (specification, section 7) |
| `{"write": data, "level": "columns"}` | `{"text": "…"}`, only with `--write` |

Python SDK: `python3 conformance/tree_v2/check.py --write python3 conformance/tree_v2/adapter.py`.

## `vectors.json`

- `encode`: a document (`data`), its text at each level (`names`, `columns`, `max`), and the SHA-256 of its canonical JSON
  (`sha256`; specification, section 12). Each of the three texts must be read back as `data`. Writing the same texts is not
  required: any text strict reading accepts is valid.
- `decode`: a text. With `data`, strict reading gives that; without, strict reading refuses it. The same for `lenient`, with
  the number of `warnings`. Most of these texts were damaged at random.
- `guide`: the sentence the SDKs put before a text. Optional.

The vectors hold no number JavaScript cannot hold. Ours are made by `python3 scripts/make_tree_v2_vectors.py`; with a number of
documents, a file and a seed, the same program makes as many others as you like:

```
python3 scripts/make_tree_v2_vectors.py 4000 /tmp/more.json 7
python3 conformance/tree_v2/check.py --vectors /tmp/more.json --write your-program
```
