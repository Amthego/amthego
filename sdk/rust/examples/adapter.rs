//! What `conformance/tree_v2/check.py` talks to: one question per line on the standard input, one answer per line.
//!
//! ```text
//! cargo build --example adapter
//! python3 ../../conformance/tree_v2/check.py --write target/debug/examples/adapter
//! ```

use amthe_tree::{decode_with, encode, Error, Level, Object, Options, Value};
use std::io::{self, BufRead, Write};

fn answer(question: &str) -> Result<(&'static str, Value), Error> {
    let q = Value::parse(question)?;
    if let Some(data) = q.get("write") {
        let level = match q.get("level").and_then(Value::as_str) {
            Some("names") => Level::Names,
            Some("max") => Level::Max,
            _ => Level::Columns,
        };
        return Ok(("text", Value::from(encode(data, level)?.as_str())));
    }
    let text = q.get("read").and_then(Value::as_str).unwrap_or("");
    let options = Options {
        lenient: q.get("lenient") == Some(&Value::Bool(true)),
        ..Options::default()
    };
    Ok(("data", decode_with(text, options)?.0))
}

fn main() -> io::Result<()> {
    let mut out = io::BufWriter::new(io::stdout().lock());
    for line in io::stdin().lock().lines() {
        let (name, value) =
            answer(&line?).unwrap_or_else(|e| ("error", Value::from(e.to_string().as_str())));
        let object: Object = [(name.to_string(), value)].into_iter().collect();
        writeln!(out, "{}", Value::Object(object))?;
    }
    Ok(())
}
