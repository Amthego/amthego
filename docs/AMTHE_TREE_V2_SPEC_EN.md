# Amthe tree, version 2: specification

A JSON document in far fewer tokens, **without loss**, made to be **read** by a language model. A program writes it, the
model reads it.

Version 2.0, 2027-01-02. This page in French: [AMTHE_ARBRE_V2_SPEC.md](AMTHE_ARBRE_V2_SPEC.md). Measures:
[BENCHMARK_ARBRE_V2.md](BENCHMARK_ARBRE_V2.md) (in French). To write your own implementation: section 13 and the
[conformance vectors](../conformance/tree_v2/README.md).

The Python, TypeScript, Go, Java and Rust SDKs write exactly the same texts, and read and refuse exactly the same ones. If
this page and the vectors disagree, the vectors are right and this page has a bug. Each example below (an Amthe block, then
its JSON) is read by `sdk/python/test_amthe_tree2.py`.

To have a model **write**, keep JSON or the [tree, version 1](AMTHE_ARBRE_INDENTE_SPEC.md): they were measured for that, this
one was not. Keep JSON between two programs as well, and for a small model (4 billion parameters or fewer), which reads this
one less well.

## 1. At a glance

```amthe2
@ status=open
@orders[4] currency=CAD url=https://x.io/c/{id} id customer total ship{city zip}
@lines[3]^orders item qty
c1 "Anne Roy" 12.5 {Laval H7A}
 keyboard 2
 mouse 1
c2 Cote 8 {Levis G6V}
c3 Morin 4 -
 screen 9
c4 Gagnon 31 {Gaspe G4X} note="deliver before 5 pm"
```

```json
{"status": "open", "orders": [
  {"id": "c1", "customer": "Anne Roy", "total": 12.5, "ship": {"city": "Laval", "zip": "H7A"}, "currency": "CAD",
   "url": "https://x.io/c/c1", "lines": [{"item": "keyboard", "qty": 2}, {"item": "mouse", "qty": 1}]},
  {"id": "c2", "customer": "Cote", "total": 8, "ship": {"city": "Levis", "zip": "G6V"}, "currency": "CAD",
   "url": "https://x.io/c/c2"},
  {"id": "c3", "customer": "Morin", "total": 4, "currency": "CAD", "url": "https://x.io/c/c3",
   "lines": [{"item": "screen", "qty": 9}]},
  {"id": "c4", "customer": "Gagnon", "total": 31, "ship": {"city": "Gaspe", "zip": "G4X"}, "currency": "CAD",
   "url": "https://x.io/c/c4", "note": "deliver before 5 pm"}]}
```

One idea: **what is the same for every row is written once, in front**. In a header, `name=value` holds for every row; a name
alone is a column, and each row gives its cells in that order. At the end of a row, `name=value` holds for that row only.

## 2. Grammar

```ebnf
document = ( "@= " value | { root NL } { section } ) [ end ] ;
root     = "@" " " name "=" value { " " name "=" value } ;
section  = header NL { header NL } { row NL } ;                (* the table, its child lists, then the rows *)
header   = "@" [ path ] size [ "^" parent { "," parent } ] { " " rule } { " " column } ;
size     = "[" [ N ] "]" | "{" [ K ] "}" | "{" [ K ] "}" "[" [ N ] "]" ;
parent   = path | "@" | "." ;                                  (* "@": the unnamed root list; ".": the root *)
column   = name [ "{" column { " " column } "}" ] ;
rule     = path "=" ( value | model ) ;
row      = { " " } [ path "> " ] ( "." | word { " " word } ) ; (* one space per level *)
word     = cell | path "=" ( value | "-" ) ;                   (* the cells first; "-": no such field *)
cell     = value | "-" | "{" word { " " word } "}" ;           (* braces: an object in columns *)
value    = "null" | "true" | "false" | number | text | list | object | "?" [ object ] ;
list     = "[" [ value { " " value } ] "]" ;
object   = "{" [ name "=" value { " " name "=" value } ] "}" ;
text     = bare_word | json_string ;
path     = name { "." name } ;
name     = bare_name | json_string ;
end      = "@end" { " " path "=" N } ;                         (* the last line, section 7; N: the rows of the table *)
```

- Lines end with LF. The words of a line are separated by spaces, tabs or CR. A blank line does not count.
- A word goes on to the end of its quotes, and to the end of a bracket that opens at its start or after `=` or `?`.
- `number` is exactly a JSON number. `1`, `1.0` and `true` are three different values; so are `0.0` and `-0.0` (except in
  JavaScript, which never writes the sign of zero). `-0` is the integer `0`.
- `N` and `K`: 15 digits at most, optional (`[]`, `{}`), checked when present. The brackets themselves are required.
- A writer puts the rules before the columns; a reader accepts them in any order.
- A reader also accepts the inline values of version 1: `[a,b]`, `{name:value}`.
- A line whose first character is `@` is a header, the root or the end. Every other line is a row.
- Several root lines in a row add up; they come before any header. A writer writes only one.

## 3. Texts and quotes

A text is written bare whenever that is unambiguous, and as a JSON string otherwise.

| Where | Quoted if the text… |
|---|---|
| everywhere | is empty, is `-` `.` `?` `null` `true` `false`, contains `"`, a space (of any kind) or a control character |
| as a value | looks like a number: `007`, `+1`, `.5`, `1e5` |
| in a cell | starts with `[` `{` `@` or with `name=`; contains `=[` `={` `?[` `?{` |
| inside brackets or braces | contains `[` `]` `{` `}` `,`; starts with `?` |
| as a name | starts with `@`; contains `[` `]` `{` `}` `^` `=` `,` `:` `>` `.` |
| in a rule | starts with `[` `?`; contains a doubled brace (section 6) |

Two places are always read as text, so `007` stays bare there: the key of a row (`{N}`), and the variable part of a text
(section 6). A bare text has no escapes: `C:\temp` is written as it is.

Nothing may touch a quoted value or a bracket: `"a"b` and `[1]x` are errors.

## 4. Tables

**List of objects**, `[N]`:

```amthe2
@[3] id ok
1 true
2 false
3 -
```

```json
[{"id": 1, "ok": true}, {"id": 2, "ok": false}, {"id": 3}]
```

**Object of similar objects**, `{N}`. The first column is always called `key`: it is the key in the object.

```amthe2
@rates{3} key rate name
CAD 1 "Canadian dollar"
USD 1.37 "US dollar"
EUR 1.6 euro
```

```json
{"rates": {"CAD": {"rate": 1, "name": "Canadian dollar"}, "USD": {"rate": 1.37, "name": "US dollar"},
           "EUR": {"rate": 1.6, "name": "euro"}}}
```

**Object of lists of objects**, `{K}[N]`: K keys, N rows in all.

```amthe2
@sales{3}[4] key sku qty
monday A7 2
monday B1 5
tuesday A7 1
friday C3 4
```

```json
{"sales": {"monday": [{"sku": "A7", "qty": 2}, {"sku": "B1", "qty": 5}], "tuesday": [{"sku": "A7", "qty": 1}],
           "friday": [{"sku": "C3", "qty": 4}]}}
```

**Object in columns**, `ship{city zip}`: the cell of the row gives its values between braces, in that order, then other
fields as `name=value`. `-`: the object is missing; `null`; `{}`: the object is there, empty. Any other value is read as it is.

**Child list**, `@lines[3]^orders`: its rows come under their parent, one space further. N counts all its rows, whatever
their parent. If several child lists are possible in the same place, each row says which one it belongs to:

```amthe2
@repos[2] name
@tags[2]^repos v
@bugs[3]^repos n state
amthego
 tags> v1
 tags> v2
 bugs> 7 open
 bugs> 9 closed
castle
 bugs> 3 closed
```

```json
{"repos": [{"name": "amthego", "tags": [{"v": "v1"}, {"v": "v2"}],
            "bugs": [{"n": 7, "state": "open"}, {"n": 9, "state": "closed"}]},
           {"name": "castle", "bugs": [{"n": 3, "state": "closed"}]}]}
```

**Recursive tree**: a table may be its own parent, and be at the root too (`.`).

```amthe2
@menu[6]^.,menu name
File
 Recent
  a.txt
  b.txt
 Quit
Help
```

```json
{"menu": [{"name": "File", "menu": [{"name": "Recent", "menu": [{"name": "a.txt"}, {"name": "b.txt"}]},
                                    {"name": "Quit"}]}, {"name": "Help"}]}
```

**Root.** `@ name=value …`: the plain fields of the document, always first. A list kept inside an object is named by its path
(`@api.routes[2]`), here as in a child list. A document that is neither a table nor an object with fields is a single value:

```amthe2
@= [a 1 null]
```

```json
["a", 1, null]
```

An element of a list with nothing to write is `.`. An empty list is a value (`lines=[]`), not a table.

**Which row belongs where.** A header without `^`, or with `.` among its parents, starts a section: the tables of the previous
section are closed, and their counts are checked. The level of a row is the number of spaces in front of it. Level 0: a row of
the table that starts the section. Level n: a child of the last row of level n − 1, in the child list that names that row's
table after its `^`. Under the unnamed root list `@[N]`, a child list is written `^@`.

## 5. Unknown

As in version 1, "unknown" is neither `null` nor a missing field. In JSON it is `{"$unknown": {…}}`.

```amthe2
@patients[4] id pulse
p1 72
p2 null
p3 ?
p4 ?{sigma=0.3}
```

```json
{"patients": [{"id": "p1", "pulse": 72}, {"id": "p2", "pulse": null}, {"id": "p3", "pulse": {"$unknown": {}}},
              {"id": "p4", "pulse": {"$unknown": {"sigma": 0.3}}}]}
```

## 6. Rules of a header

`path=text` in a header gives a field to every row. Three kinds:

| Rule | Meaning |
|---|---|
| `currency=CAD` | common value: every row has it (any value, even `tags=[a b]`) |
| `url=https://x.io/{id}` | model: `{id}` is the value of `id` on the row, `{^id}` that of its parent row, `{key}` the key |
| `day=2026-11-{}T00:00:00Z` | part: the field is **also** a column, and its cell holds only what `{}` stands for |

```amthe2
@repos[2] name
@files[3]^repos link=https://x.io/{^name}/{path} day=2026-11-{}T00:00:00Z path day
amthego
 a.py 03
 b.py 08
castle
 c.rs 15 link=null
```

```json
{"repos": [{"name": "amthego", "files": [
              {"path": "a.py", "day": "2026-11-03T00:00:00Z", "link": "https://x.io/amthego/a.py"},
              {"path": "b.py", "day": "2026-11-08T00:00:00Z", "link": "https://x.io/amthego/b.py"}]},
           {"name": "castle", "files": [{"path": "c.rs", "day": "2026-11-15T00:00:00Z", "link": null}]}]}
```

1. **The row always wins.** A rule only fills what the row did not say. `currency=USD` on a row changes the value,
   `currency=-` removes the field. An object written `-`, `null` or `{}` is closed: no rule adds a field to it.
2. **A model only cites what is visible**: a text or a number written on the row, in a cell or after `name=`. Citing a field
   given by another rule is an error. A field inside an object written inline does not count. If the cited value is missing, or
   is `true`, `null`, a list or an object, the rule says nothing for that row.
3. **A number is cited as it is written**: `1.0` gives `1.0`, not `1`. A part is cited whole, with its beginning and end.
4. **Alone and bare, `{id}` is the same value**, with its type (`code={id}`: the number 7 stays a number). In quotes, `"{id}"`
   is its text. `{key}` alone is an integer if the key is one (15 digits at most, no leading zero), the text of the key
   otherwise.
5. `{{` and `}}` are braces. A model has at most 8 references. `{}` stands alone in its rule.
6. Common values are applied first, then models, then the rows of the child lists: if a rule gave a value to the field of a
   child list (`lines=[]`), the first child row replaces it.

## 7. Strict and lenient reading

**Strict** (default): any deviation is an error, with its line number. For instance: wrong number of rows, cell missing or in
excess, field written twice, quotes or brackets not closed, indentation without a parent, impossible rule.

**The end line.** Each table announces its rows, but nothing announces the tables: cut just between two tables, a text is
accepted, and a table is missing. A last line `@end` settles this, for one or two tokens: `encode_tree_v2(data) + "\n@end"`. A
reader always accepts it; with the option `end`, it demands it, and no cut can then lose data silently. It may say again the
number of rows of its tables, as in version 1: `@end orders=4 lines=3`. Each number given is checked; a table that does not
exist has zero.

**Lenient** only relaxes this, with a warning (none for indentation):

| Deviation | Effect |
|---|---|
| wrong number of rows or keys, in a header or after `@end` | read anyway |
| last cells missing | these fields are missing |
| `name=` with nothing after it | empty text |
| width of indentation | accepted if it is consistent |

**What strict reading does not see**, as with JSON: a character changed inside a value. And, without the option `end`, a text
cut between two tables or in the middle of its very last cell. Measured without it on 143,384 texts damaged at random: 97 % of
cuts, 97 % of lost lines, 100 % of doubled lines and 99.9 % of wrong indentations are refused, but only half of changed
characters. If the text goes through an unsafe place, sign the data (section 12).

## 8. Limits against hostile texts

| Limit | Value |
|---|---|
| nesting (values, paths, rows) | 100 levels |
| digits of an integer | 4,300 (JavaScript: what a `double` holds) |
| a number with a fraction or an exponent | what a `double` holds: `1e999` is an error |
| what the rules may produce | 50 million characters per text (`max_expanded`) |
| references in a model | 8 |

Without the fourth limit, a rule of one MB and 100,000 short rows would produce 100 GB. The count adds 16 per name of the path
for each rule looked at, and the size of the value for each rule applied.

## 9. What the writer chooses

A reader reads everything, without any setting. The writer has three levels, to choose by the model that will read.

| Level | What it writes | For |
|---|---|---|
| `names` | at most three cells per row (the key counts), then each field with its name; no common value in the header; no child table: a list stays on the row of its parent | small models: they lose count of the columns of a wide table, and the parent of a child row |
| `columns` (default) | every useful column; common values in the header; one table per child list | other models |
| `max` | parts `{}` too | the fewest tokens; a small model sometimes answers the piece instead of the whole text |

For each field, the writer compares the cost of each form (`name=` on each row, column, common value, model, part) with an
estimate of tokens that does not depend on the model, and keeps the cheapest.
- **A common value is in front of the columns, and true for every row.** The format allows exceptions (`currency=USD` on one
  row), but the writer makes none: small models then answer the exception for the other rows (52 right answers of 144, against
  134 when each row carries its value).
- A model `{id}` must be true for at least three rows out of four; the others carry their value. At the level `names`, a
  table with a list of objects on one of its rows has none: each row says everything.
- An object becomes columns if it is there on at least half of the rows, with nearly always the same fields.
- A table whose name begins with `end` is written in quotes (`@"endpoints"[2]`): cut there, the text does not look complete.
- A common beginning or end is never cut inside a word; a unit stuck to a number (`12px`, `00Z`) is a word of its own.

Any other writer is free to choose: a text is valid as soon as strict reading accepts it.

**Guide.** `tree_v2_guide(text)` gives one sentence, and only the rules of this text that cannot be guessed: 9 to 115 tokens, to
put before the data.

## 10. With version 1

The first line in `@` tells the two versions apart, with nothing added to the text: a header of version 1 always has a `:`, a
header of version 2 never does; the root of version 1 is `@@`, that of version 2 is `@` followed by a space or `=`. A reader
that only knows version 1 **refuses** a text of version 2; it never misreads it.

**Stability.** What a text of version 2 means does not change. A new rule would need a new version, with a first line this
version refuses. What a writer chooses may change from one release to the next: compare and sign the data, not the texts.

The order of the fields of an object is not guaranteed, as in JSON. The order of a list is.

## 11. In each language

| | Write | Read | Guide |
|---|---|---|---|
| Python | `encode_tree_v2(data, level="columns")` | `decode_tree_v2(text, lenient=False, warnings=None, end=False)` | `tree_v2_guide(text)` |
| TypeScript | `encodeTreeV2(data, level)` | `decodeTreeV2(text, { lenient, warnings, end })` | `treeV2Guide(text)` |
| Go | `EncodeTreeV2(data, level)` | `DecodeTreeV2(text, TreeV2Options{...})` | `TreeV2Guide(text)` |
| Java | `TreeV2.encode(data, level)` | `TreeV2.decode(text, lenient, warnings[, maxExpanded, end])` | `TreeV2.guide(text)` |
| Rust ([`sdk/rust`](../sdk/rust/README.md)) | `encode(&data, level)`, `encode_json(json, level)` | `decode(text)`, `decode_with(text, options)` | `guide(text)` |
| Command line | `amthe tree encode --v2 [--level …]` | `amthe tree decode [--end]` | `amthe tree guide --v2` |

## 12. Canonical form: sign, hash, compare

The same document has many valid texts: three levels, and any other writer. So **never sign or compare the text of a tree**;
sign its data:

1. read the text, in strict mode;
2. write the result as canonical JSON, [RFC 8785](https://www.rfc-editor.org/rfc/rfc8785): keys sorted by UTF-16 code units,
   no space, numbers as ECMAScript writes them, UTF-8;
3. hash or sign these bytes.

A tree, its JSON, and the same tree at another level then have the same fingerprint, in every language.

| | Canonical JSON | SHA-256 |
|---|---|---|
| Python | `amthe_guard.canonical_args(data)` | `amthe_guard.args_sha256(data)` |
| TypeScript | `canonicalArgs(data)` | `argsSha256(data)` |
| Go | `CanonicalArgs(data)` | `ArgsSHA256(data)` |
| Java | `Json.canonicalArgs(data)` | `Json.argsSha256(data)` |
| Rust | `data.canonical()` | with the library of your choice |
| Command line | | `amthe tree hash file` (a tree or JSON) |

These are the functions that already sign the arguments of an action
([control specification](AMTHE_CONTROL_SPEC_v1_EN.md), section 7.8). Two limits come from RFC 8785, where numbers are doubles:
- `1` and `1.0` have the same fingerprint, and so do `0.0` and `-0.0`;
- a number beyond 2^53 has no canonical form: an error, never a rounded value. Write such an identifier as a text.

## 13. Conformance

[`conformance/tree_v2`](../conformance/tree_v2/README.md) holds the vectors, and a program that checks an implementation in any
language, as a black box.

- **Reader**: reads every text of the vectors to the same data, and refuses those that are refused.
- **Writer**: a strict reader gives exactly the same data back from its texts. It does not have to write the texts of the
  vectors: these are the choices of section 9.
- An implementation that writes the same texts as the SDKs, at the three levels, may say so: the vectors check it too.
