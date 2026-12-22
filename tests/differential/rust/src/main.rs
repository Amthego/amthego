//! Lecteur Rust : differential args|serde|amt < corpus. "serde" lit avec
//! serde_json::from_str, ce qu'un integrateur faisait avant parse_args.
use amthe_parser::server::guard::{args_sha256, parse_args};
use amthe_parser::server::server_key::decimal;
use std::io::{BufRead, Write};

fn main() {
    let mode = std::env::args().nth(1).unwrap_or_default();
    let mut w = std::io::BufWriter::new(std::io::stdout().lock());
    for line in std::io::stdin().lock().lines() {
        let line = line.unwrap();
        if mode == "amt" {
            let (a, b): (String, String) = serde_json::from_str(&line).unwrap();
            let eq = matches!((decimal(&a), decimal(&b)), (Some(x), Some(y)) if x == y);
            writeln!(w, "{}", if eq { "eq" } else { "ne" }).unwrap();
            continue;
        }
        let body: String = serde_json::from_str(&line).unwrap();
        let v = if mode == "serde" {
            serde_json::from_str::<serde_json::Value>(&body).ok()
        } else {
            parse_args(body.as_bytes()).ok()
        };
        let h = v.and_then(|v| args_sha256(&v).ok());
        writeln!(w, "{}", h.unwrap_or_else(|| "ERR".into())).unwrap();
    }
}
