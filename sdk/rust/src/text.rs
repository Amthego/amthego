//! How a name, a value and a rule are written, and what each costs.

use crate::json::{Object, Value};

/// The field of an unknown value: `{"$unknown": {}}`.
pub(crate) const UNKNOWN: &str = "$unknown";

/// Separates words; `\n` ends a line.
pub(crate) const SPACES: &[char] = &[' ', '\t', '\r'];

pub(crate) fn is_space(b: u8) -> bool {
    matches!(b, b' ' | b'\t' | b'\r')
}

/// Spaces and control characters: never bare.
fn gap(c: char) -> bool {
    matches!(c, '\0'..=' ' | '\x7f'..='\u{a0}' | '\u{1680}' | '\u{2000}'..='\u{200a}' | '\u{2028}' | '\u{2029}' | '\u{202f}'
        | '\u{205f}' | '\u{3000}' | '\u{feff}')
}

/// Words with a meaning of their own.
fn taken(s: &str) -> bool {
    matches!(s, "" | "-" | "." | "?" | "null" | "true" | "false")
}

fn digits(b: &[u8], i: usize) -> usize {
    i + b[i.min(b.len())..]
        .iter()
        .take_while(|c| c.is_ascii_digit())
        .count()
}

/// Position after the exponent that starts at `i`, if there is one.
fn exponent(b: &[u8], i: usize) -> usize {
    if matches!(b.get(i), Some(b'e' | b'E')) {
        let from = i + 1 + usize::from(matches!(b.get(i + 1), Some(b'+' | b'-')));
        let end = digits(b, from);
        if end > from {
            return end;
        }
    }
    i
}

/// Is it a JSON number?
pub(crate) fn is_number(s: &str) -> bool {
    let b = s.as_bytes();
    let from = usize::from(b.first() == Some(&b'-'));
    let mut i = digits(b, from);
    if i == from || b[from] == b'0' && i > from + 1 {
        return false;
    }
    if b.get(i) == Some(&b'.') {
        let end = digits(b, i + 1);
        if end == i + 1 {
            return false;
        }
        i = end;
    }
    exponent(b, i) == b.len()
}

/// Would somebody read it as a number? 007, +5, .5, 1.
fn number_like(s: &str) -> bool {
    let b = s.as_bytes();
    let from = usize::from(matches!(b.first(), Some(b'+' | b'-')));
    let whole = digits(b, from);
    let end = if b.get(whole) == Some(&b'.') {
        digits(b, whole + 1)
    } else {
        whole
    };
    let any = b[from..end].iter().any(u8::is_ascii_digit);
    any && exponent(b, end) == b.len()
}

/// Is a key an integer: at most 15 digits, no zero in front?
pub(crate) fn integer_key(k: &str) -> bool {
    let d = k.strip_prefix('-').unwrap_or(k);
    k == "0"
        || d.len() <= 15
            && !d.starts_with('0')
            && !d.is_empty()
            && d.bytes().all(|c| c.is_ascii_digit())
}

/// Estimated number of tokens: the matches of ` ?[A-Za-z]+| ?[0-9]{1,3}|[^ A-Za-z0-9]+| +`.
fn cost(s: &str) -> usize {
    let (b, mut i, mut n) = (s.as_bytes(), 0, 0);
    while i < b.len() {
        n += 1;
        let j = i + usize::from(b[i] == b' ');
        let run = |from: usize, most: usize, f: fn(&u8) -> bool| {
            from + b[from..].iter().take(most).take_while(|c| f(c)).count()
        };
        i = match b.get(j) {
            Some(c) if c.is_ascii_alphabetic() => run(j, usize::MAX, u8::is_ascii_alphabetic),
            Some(c) if c.is_ascii_digit() => run(j, 3, u8::is_ascii_digit),
            _ if j > i => run(j, usize::MAX, |c| *c == b' '),
            _ => run(j, usize::MAX, |c| *c != b' ' && !c.is_ascii_alphanumeric()),
        };
    }
    n
}

/// Cost of a word and of the space before it.
pub(crate) fn cost_word(s: &str) -> usize {
    match s.as_bytes().first() {
        None => 1,
        Some(b' ') => cost(&format!(" {s}")),
        Some(c) => cost(s) + usize::from(!c.is_ascii_alphanumeric()),
    }
}

/// Writes a text between quotes, as in JSON.
pub(crate) fn quote(s: &str, out: &mut String) {
    out.push('"');
    for c in s.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            '\x08' => out.push_str("\\b"),
            '\x0c' => out.push_str("\\f"),
            c if c < ' ' => out.push_str(&format!("\\u{:04x}", u32::from(c))),
            c => out.push(c),
        }
    }
    out.push('"');
}

pub(crate) fn quoted(s: &str) -> String {
    let mut out = String::with_capacity(s.len() + 2);
    quote(s, &mut out);
    out
}

fn bare_or_quoted(s: &str, bare: bool) -> String {
    if bare {
        s.to_string()
    } else {
        quoted(s)
    }
}

pub(crate) fn name(k: &str) -> String {
    bare_or_quoted(
        k,
        !(taken(k) || k.starts_with('@') || k.contains(|c| gap(c) || "\"[]{}^=,:>.".contains(c))),
    )
}

pub(crate) fn path<S: AsRef<str>>(p: &[S]) -> String {
    p.iter()
        .map(|k| name(k.as_ref()))
        .collect::<Vec<_>>()
        .join(".")
}

/// The details of an unknown value.
pub(crate) fn unknown(v: &Value) -> Option<&Object> {
    match v.as_object() {
        Some(o) if o.len() == 1 => o.get(UNKNOWN)?.as_object(),
        _ => None,
    }
}

/// Never bare between brackets.
fn splits(s: &str) -> bool {
    s.contains(|c| gap(c) || "\"[]{},".contains(c))
}

/// A value between brackets: `[a b c]`, `{name=value name2=value2}`, `?{...}`.
pub(crate) fn inline(v: &Value) -> String {
    let mut out = String::new();
    write_inline(v, &mut out);
    out
}

fn write_inline(v: &Value, out: &mut String) {
    match v {
        Value::String(s) if taken(s) || s.starts_with('?') || number_like(s) || splits(s) => {
            quote(s, out)
        }
        Value::String(s) => out.push_str(s),
        Value::Array(x) => {
            out.push('[');
            for (i, e) in x.iter().enumerate() {
                out.push_str(if i == 0 { "" } else { " " });
                write_inline(e, out);
            }
            out.push(']');
        }
        Value::Object(o) => {
            let details = unknown(v);
            out.push_str(if details.is_some() { "?" } else { "" });
            if details.is_some_and(Object::is_empty) {
                return;
            }
            out.push('{');
            for (i, (k, e)) in details.unwrap_or(o).iter().enumerate() {
                out.push_str(if i == 0 { "" } else { " " });
                out.push_str(&name(k));
                out.push('=');
                write_inline(e, out);
            }
            out.push('}');
        }
        _ => out.push_str(&v.to_json()),
    }
}

/// Does it start like `name=`?
fn named(s: &str) -> bool {
    let n = s
        .find(|c| gap(c) || "\"[]{}^=,:>".contains(c))
        .unwrap_or(s.len());
    n > 0 && s[n..].starts_with('=')
}

/// Can a text be a cell without quotes?
fn bare(s: &str, inside: bool) -> bool {
    let b = s.as_bytes();
    !(taken(s)
        || s.starts_with(['[', '{', '@'])
        || s.contains(|c| gap(c) || c == '"')
        || b.windows(2)
            .any(|w| matches!(w, [b'=' | b'?', b'[' | b'{']))
        || named(s)
        || inside && splits(s))
}

/// The cell of a value; `inside`: between the braces of an object.
pub(crate) fn cell(v: &Value, inside: bool) -> String {
    match v {
        Value::String(s) => bare_or_quoted(s, bare(s, inside) && !number_like(s)),
        _ => inline(v),
    }
}

/// A cell that is always read as text (a key, the variable part of a text): 007 stays bare.
pub(crate) fn word(s: &str, inside: bool) -> String {
    bare_or_quoted(s, bare(s, inside))
}

pub(crate) fn escape(s: &str) -> String {
    s.replace('{', "{{").replace('}', "}}")
}

/// The text of a rule `name=text`.
pub(crate) fn rule(s: &str) -> String {
    let quotes = taken(s)
        || s.starts_with(['[', '?'])
        || s.contains("{{")
        || s.contains("}}")
        || number_like(s);
    bare_or_quoted(s, !quotes && !s.contains(|c| gap(c) || c == '"'))
}
