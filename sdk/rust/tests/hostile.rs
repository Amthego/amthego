//! Texts made to hurt: a clear refusal, in a short time, and never a panic.

use amthe_tree::{decode, decode_with, encode, guide, is_tree, Level, Options, Value};
use std::time::{Duration, Instant};

const LIMIT: Duration = Duration::from_secs(5);

fn letter(n: usize) -> char {
    char::from(b'a' + (n % 26) as u8)
}

/// `f` many times, `#` being another name each time.
fn join(n: usize, f: &str) -> String {
    (0..n)
        .map(|i| {
            f.replace(
                '#',
                &format!(
                    "{}{}{}",
                    letter(i),
                    "x".repeat(i / 26 % 40),
                    letter(i / 1040)
                ),
            ) + " "
        })
        .collect()
}

#[test]
fn rules_cannot_produce_much_more_than_the_text() {
    for text in [
        format!("@[] {}\n{}", join(6000, "#=1"), ".\n".repeat(25_000)),
        format!("@[] {}\n{}", join(5000, "a.#=1"), "a=-\n".repeat(12_000)),
        format!(
            "@[] z {}\n{}",
            join(1500, &format!("#={}", "{z}".repeat(8))),
            "x".repeat(50_000)
        ),
    ] {
        let start = Instant::now();
        let error = decode_with(
            &text,
            Options {
                max_expanded: 5_000_000,
                ..Options::default()
            },
        )
        .expect_err("accepted");
        assert!(error.to_string().contains("too much data"), "{error}");
        assert!(start.elapsed() < LIMIT);
    }
}

#[test]
fn hostile_texts_cost_little() {
    for text in [
        format!("@= {}", "[".repeat(200_000)),
        format!("@[] {}", "a{".repeat(200_000)),
        format!("@[] x={}", "{".repeat(500_001)),
        format!("@{}[1] x", "a.".repeat(200_000)),
        format!("@{}[1] x", "a,".repeat(200_000)),
        format!("@= \"{}", "\\".repeat(1_000_001)),
        format!("@[] {}", join(20_000, "#={a b=1}")),
        format!("@[1] {}\n{}", join(50_000, "#"), "1 ".repeat(49_999)),
        format!("@[1] a\n1 {}", join(50_000, "b.#=-") + "b.ab=1"),
    ] {
        let start = Instant::now();
        assert!(decode(&text).is_err(), "{}", &text[..40]);
        assert!(
            decode_with(
                &text,
                Options {
                    lenient: true,
                    ..Options::default()
                }
            )
            .is_err()
                || text.starts_with("@[1]")
        );
        assert!(start.elapsed() < LIMIT, "{}", &text[..40]);
    }
}

#[test]
fn large_documents_stay_fast() {
    let mut keys = "@{} key\n".to_string(); // an object of 200,000 keys
    for i in 0..200_000 {
        keys.extend([
            letter(i),
            letter(i / 26),
            letter(i / 676),
            letter(i / 17_576),
            '\n',
        ]);
    }
    let start = Instant::now();
    assert_eq!(
        decode(&keys)
            .expect("an object")
            .as_object()
            .map(|o| o.len()),
        Some(200_000)
    );
    // 20,000 rows that share few of their 20,000 fields, then 2,000 columns
    let rows: Vec<String> = (0..20_000)
        .map(|i| format!(r#"{{"id":{i},"a{i}":1,"b{}":"x{i}"}}"#, i / 2))
        .collect();
    let wide: Vec<String> = (0..3)
        .map(|i| {
            format!(
                "{{{}}}",
                join(2000, &format!("\"#\":{i}"))
                    .trim_end()
                    .replace(' ', ",")
            )
        })
        .collect();
    for json in [
        format!("[{}]", rows.join(",")),
        format!("[{}]", wide.join(",")),
    ] {
        let data = Value::parse(&json).expect("JSON");
        for level in [Level::Names, Level::Columns, Level::Max] {
            assert_eq!(
                decode(&encode(&data, level).expect("a tree")).as_ref(),
                Ok(&data)
            );
        }
    }
    assert!(start.elapsed() < 4 * LIMIT, "{:?}", start.elapsed());
}

/// Each number keeps its type: a common value never replaces 1 by 1.0, or 0.0 by -0.0.
#[test]
fn each_number_stays_itself() {
    for odd in [
        "1.0",
        "-0.0",
        "1e5",
        "12345678901234567890",
        "1e-7",
        "1.5e300",
    ] {
        for same in ["1", "0.0", "100000.0", "12345678901234567891", "0.00001"] {
            let json = format!(
                r#"[{{"a":{same}}},{{"a":{same}}},{{"a":{same}}},{{"a":{odd}}},{{"a":{same}}}]"#
            );
            let data = Value::parse(&json).expect("JSON");
            for level in [Level::Names, Level::Columns, Level::Max] {
                let tree = encode(&data, level).expect("a tree");
                assert_eq!(
                    decode(&tree).expect("a document").to_json(),
                    data.to_json(),
                    "{tree}"
                );
            }
        }
    }
    assert_eq!(
        Value::parse("[1e16,1e15,0.0001,0.00001,-0,1E2,123456.789]")
            .unwrap()
            .to_json(),
        "[1e+16,1000000000000000.0,0.0001,1e-05,0,100.0,123456.789]"
    );
}

#[test]
fn only_json_is_read() {
    for bad in [
        "",
        "[1,]",
        "{\"a\" 1}",
        "01",
        "1.",
        "+1",
        "nul",
        "\"a",
        "\"\\x\"",
        "\"\t\"",
        "\"\\ud800\"",
        "[1] 2",
        "1e999",
        "NaN",
        "{a:1}",
        "[1 2]",
    ] {
        assert!(Value::parse(bad).is_err(), "{bad}");
    }
    assert!(Value::parse(&"[".repeat(100_000)).is_err());
    let deep = Value::parse(&format!("{}1{}", "[".repeat(101), "]".repeat(101))).expect("JSON");
    assert!(encode(&deep, Level::Columns).is_err());
    assert_eq!(
        Value::parse(r#" {"a":"\ud83d\ude00\u00e9\/","a":[]} "#)
            .unwrap()
            .to_json(),
        r#"{"a":[]}"#
    );
    assert_eq!(
        Value::parse(r#""\ud83d\ude00\u00e9\n""#).unwrap().as_str(),
        Some("😀é\n")
    );
}

/// Changes texts at random, also with letters of several bytes: the reader refuses or reads, and never panics.
#[test]
fn damaged_texts_never_panic() {
    let mut seed = 0x9e37_79b9_7f4a_7c15_u64;
    let mut next = move |n: usize| {
        seed ^= seed << 13;
        seed ^= seed >> 7;
        seed ^= seed << 17;
        (seed % n as u64) as usize
    };
    let bits = [
        "\"", "[", "]", "{", "}", "{}", "{{", "^", "=", ",", ":", ">", ".", "@", "@[1]", " ", "-",
        "\n", "\\", "\\u", "?", "?{", "\t", "é", "😀", "\u{2028}", "1e5", "key",
    ];
    let texts = [
        "@ a=1 b=\"é è\"\n@c[2] d=x{e}-{^f} g={h}é e h{i j} k=[1 2] l=2026-{}é m\né {1 é} 03 n=\"\\u00e9\" \n\"\" - \"a b\" o.p=?{s=1}",
        "@x{2} key a\n\"é\" 1\n2 b\n@y[1] a\nz\n@w[1]^y,w n={^key}{^a}\n 3 m=4\n@v{1}[2]^y key q\n",
        "@{3}[4] é{è{à}} ç=\"{é}{key}\" é.ù=😀{}😀 key é{ù}\na {😀}\na -\nb null\nc {}",
        "@= {é=[1 \"é\" ?] \"a b\"={}}",
    ];
    let rounds = std::env::var("AMTHE_FUZZ")
        .ok()
        .and_then(|n| n.parse().ok())
        .unwrap_or(30_000);
    for round in 0..rounds {
        let mut text: Vec<char> = texts[round % texts.len()].chars().collect();
        for _ in 0..=next(4) {
            let (i, bit) = (next(text.len() + 1), bits[next(bits.len())]);
            let end = (i + next(3)).min(text.len());
            text.splice(i..end, bit.chars());
        }
        let text: String = text.into_iter().collect();
        for lenient in [false, true] {
            if let Ok((v, _)) = decode_with(
                &text,
                Options {
                    lenient,
                    max_expanded: 100_000,
                    ..Options::default()
                },
            ) {
                for level in [Level::Names, Level::Columns, Level::Max] {
                    let tree = encode(&v, level).expect("a tree");
                    assert_eq!(decode(&tree).as_ref(), Ok(&v), "{text}\n{tree}");
                }
            }
        }
        let _ = (guide(&text), is_tree(&text));
    }
}
