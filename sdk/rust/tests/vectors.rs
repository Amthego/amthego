//! Same text, same reading, same refusals and same guide as the Python SDK: scripts/make_tree_v2_vectors.py.

use amthe_tree::{decode, decode_with, encode, full_guide, guide, is_tree, Level, Options, Value};

fn vectors() -> Value {
    let file = std::env::var("AMTHE_TREE_V2_VECTORS").unwrap_or_else(|_| {
        concat!(
            env!("CARGO_MANIFEST_DIR"),
            "/../typescript/test/tree_v2_vectors.json"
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

#[test]
fn explains_what_python_explains() {
    for c in list(&vectors(), "guide") {
        match c.get("text").and_then(Value::as_str) {
            Some(tree) => assert_eq!(guide(tree).expect(tree), text(c, "guide"), "{tree}"),
            None => assert_eq!(full_guide(), text(c, "guide")),
        }
    }
}
