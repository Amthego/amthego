//! Same text, same reading, same refusals and same guide as the Python SDK: scripts/make_tree_v2_vectors.py.

mod common;

use amthe_tree::{decode, decode_with, encode, full_guide, guide, is_tree, Level, Options, Value};
use common::sha256;

fn vectors() -> Value {
    let file = std::env::var("AMTHE_TREE_V2_VECTORS").unwrap_or_else(|_| {
        concat!(
            env!("CARGO_MANIFEST_DIR"),
            "/../../conformance/tree_v2/vectors.json"
        )
        .to_string()
    });
    Value::parse(&std::fs::read_to_string(&file).expect(&file)).expect("JSON")
}

fn list<'a>(v: &'a Value, name: &str) -> &'a [Value] {
    v.get(name).and_then(Value::as_array).expect("a list")
}

fn text<'a>(v: &'a Value, name: &str) -> &'a str {
    v.get(name).and_then(Value::as_str).expect("a text")
}

#[test]
fn writes_what_python_writes_and_reads_it_back() {
    let v = vectors();
    let docs = list(&v, "encode");
    assert!(docs.len() >= 200);
    for c in docs {
        let data = c.get("data").expect("data");
        for (level, name) in [
            (Level::Names, "names"),
            (Level::Columns, "columns"),
            (Level::Max, "max"),
        ] {
            let tree = encode(data, level).expect("a document");
            assert_eq!(tree, text(c, name), "{name} of {data}");
            assert_eq!(&decode(&tree).expect(&tree), data, "{tree}");
            assert!(is_tree(&tree), "{tree}");
            let same = decode(&tree).expect(&tree).canonical().expect(&tree);
            assert_eq!(sha256(&same), text(c, "sha256"), "{tree}"); // one fingerprint, whatever the text
        }
    }
}

#[test]
fn reads_and_refuses_like_python() {
    let v = vectors();
    let texts = list(&v, "decode");
    assert!(texts.len() >= 400);
    for c in texts {
        let tree = text(c, "text");
        for (lenient, name) in [(false, "data"), (true, "lenient")] {
            let got = decode_with(
                tree,
                Options {
                    lenient,
                    ..Options::default()
                },
            );
            match (c.get(name), got) {
                (None, Err(_)) => {}
                (None, Ok((got, _))) => panic!("accepted ({name}): {tree}\n{got}"),
                (Some(want), got) => {
                    let (got, warnings) =
                        got.unwrap_or_else(|e| panic!("refused ({name}): {e}\n{tree}"));
                    assert_eq!(&got, want, "{name}: {tree}");
                    let n = c
                        .get("warnings")
                        .and_then(Value::as_number)
                        .and_then(|n| n.as_i64());
                    assert!(
                        !lenient || n == Some(warnings.len() as i64),
                        "{warnings:?}\n{tree}"
                    );
                }
            }
        }
    }
}

/// With the last line `@end`, a text cut anywhere is refused.
#[test]
fn end_turns_any_cut_into_an_error() {
    let whole_only = Options {
        end: true,
        ..Options::default()
    };
    for c in list(&vectors(), "encode") {
        let tree = text(c, "columns");
        let whole = format!("{tree}\n@end");
        let (got, _) = decode_with(&whole, whole_only).expect(&whole);
        assert_eq!(Some(&got), c.get("data"), "{whole}");
        assert_eq!(guide(&whole), guide(tree));
        for (i, ch) in whole.char_indices() {
            if i % 7 > 0 && i + 9 < whole.len() && ch != '\n' {
                continue;
            }
            let cut = decode_with(&whole[..i], whole_only).expect_err(&whole[..i]);
            assert!(cut.to_string().contains("may be cut"), "{cut}");
        }
    }
}

#[test]
fn explains_what_python_explains() {
    for c in list(&vectors(), "guide") {
        match c.get("text").and_then(Value::as_str) {
            Some(tree) => assert_eq!(guide(tree).expect(tree), text(c, "guide"), "{tree}"),
            None => assert_eq!(full_guide(), text(c, "guide")),
        }
    }
}

/// The canonical JSON is the one of the arguments of an action: same bodies, same fingerprints, same refusals.
#[test]
fn canonical_json_is_the_one_of_the_other_sdks() {
    assert_eq!(
        sha256("abc"),
        "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    );
    let file = concat!(
        env!("CARGO_MANIFEST_DIR"),
        "/../../conformance/vectors.json"
    );
    let v = Value::parse(&std::fs::read_to_string(file).expect(file)).expect("JSON");
    let cases = list(&v, "args");
    assert!(cases.len() >= 90);
    let mut twice = Vec::new();
    for c in cases {
        let body = text(c, "body");
        let got = Value::parse(body).and_then(|v| v.canonical());
        match (c.get("sha256").and_then(Value::as_str), got) {
            (Some(want), got) => assert_eq!(sha256(&got.expect(body)), want, "{body}"),
            (None, Ok(_)) => twice.push(body),
            (None, Err(_)) => {}
        }
    }
    // A guard also refuses a field written twice; here the last one counts, as in most readers of JSON.
    assert_eq!(
        twice,
        [
            r#"{"a":1,"a":2}"#,
            r#"{"a":1,"\u0061":2}"#,
            r#"{"a":{"b":1,"b":1}}"#,
            r#"[{"a":1,"a":1}]"#
        ]
    );
}
