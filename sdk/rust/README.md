# amthe-tree

The Amthe tree, version 2: a JSON document in far fewer tokens, without loss. For data a language model will read.

```text
@orders[2] url=https://x.io/{id} id client total
o1 "Anne Roy" 12.5
o2 Cote 8
```

is exactly

```json
{"orders": [{"id": "o1", "client": "Anne Roy", "total": 12.5, "url": "https://x.io/o1"},
            {"id": "o2", "client": "Cote", "total": 8, "url": "https://x.io/o2"}]}
```

## Use

Not on crates.io yet:

```toml
[dependencies]
amthe-tree = { git = "https://github.com/Amthego/amthego" }
```

```rust
use amthe_tree::{decode_to_json, encode_json, guide, Level};

let tree = encode_json(&json, Level::Columns)?;          // any JSON text, e.g. serde_json::to_string(&data)?
let prompt = format!("{}\n\n{tree}\n\n{question}", guide(&tree)?);
let same = decode_to_json(&tree)?;                       // the same document
```

| | |
|---|---|
| `encode(&Value, Level)`, `encode_json(&str, Level)` | write; `Names` for small models, `Columns` by default, `Max` for the fewest tokens |
| `decode(&str)`, `decode_to_json(&str)` | read; any deviation from the rules is an error |
| `decode_with(&str, Options)` | read a text a model wrote: `lenient` accepts wrong counts and missing last cells, with a warning for each; `end` demands the last line `@end`, so that a text cut anywhere is refused |
| `guide(&str)` | the sentence to put before a tree: only the rules this text needs |
| `is_tree(&str)` | is it a tree of version 2? |
| `value.canonical()` | canonical JSON (RFC 8785): the bytes to hash or sign, never the text of a tree |

`Value` keeps a document exactly: `1` apart from `1.0`, integers up to 4300 digits, fields in order.

## What is checked

- Same text, same reading and same refusals as the Python, TypeScript, Go and Java SDKs, on the same vectors
  ([`conformance/tree_v2`](../../conformance/tree_v2/README.md)).
- Damaged texts are refused or read, never a panic; what the rules of a text can produce is bounded.
- No dependency, no `unsafe`. Rust 1.70 or later.

Rules of the format: [docs/AMTHE_TREE_V2_SPEC_EN.md](../../docs/AMTHE_TREE_V2_SPEC_EN.md).
Measures, against JSON, TOON, TRON, CSV, MessagePack, CBOR and others: [docs/BENCHMARK_ARBRE_V2.md](../../docs/BENCHMARK_ARBRE_V2.md).
