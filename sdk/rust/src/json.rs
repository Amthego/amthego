//! JSON values, kept exactly: the order of the fields, `1` apart from `1.0`, integers of any length.

use crate::text::{is_number, quote};
use crate::{Error, MAX_DEPTH};
use std::collections::HashMap;
use std::fmt;

/// Nesting `Value::parse` accepts.
const DEEPEST: usize = 512;
/// An object with more fields than this finds them with an index.
const INDEXED: usize = 16;

/// A JSON value.
#[derive(Clone, Debug, PartialEq)]
pub enum Value {
    Null,
    Bool(bool),
    Number(Number),
    String(String),
    Array(Vec<Value>),
    Object(Object),
}

/// A number, kept as its text: `1` and `1.0` are two values, `0.0` and `-0.0` too, and an integer has any length.
#[derive(Clone, Debug, PartialEq, Eq, Hash)]
pub struct Number(String);

/// An object: its fields, in order. Two objects with the same fields in another order are equal.
#[derive(Clone, Debug, Default)]
pub struct Object {
    fields: Vec<(String, Value)>,
    index: HashMap<String, usize>,
}

impl Value {
    /// Reads a JSON text.
    pub fn parse(json: &str) -> Result<Value, Error> {
        let mut p = Parser { s: json, i: 0 };
        let v = p.value(0)?;
        p.blank();
        if p.i < json.len() {
            return Err(p.fail("text after the value"));
        }
        Ok(v)
    }

    /// Writes the value as compact JSON.
    pub fn to_json(&self) -> String {
        let mut out = String::new();
        self.write(&mut out);
        out
    }

    /// The canonical JSON of the value (RFC 8785): the same data gives the same bytes, in every SDK, whatever text it was
    /// read from. Sign or hash these bytes, never the text of a tree. None beyond 2^53, or 100 levels of nesting.
    pub fn canonical(&self) -> Result<String, Error> {
        let mut out = String::new();
        self.write_canonical(&mut out, 0)?;
        Ok(out)
    }

    fn write_canonical(&self, out: &mut String, depth: usize) -> Result<(), Error> {
        match self {
            Value::Array(_) | Value::Object(_) if depth == MAX_DEPTH => {
                return Err(Error::new("no canonical form beyond 100 levels of nesting"));
            }
            Value::Number(n) => out.push_str(&n.canonical()?),
            Value::Array(x) => {
                out.push('[');
                for (i, v) in x.iter().enumerate() {
                    if i > 0 {
                        out.push(',');
                    }
                    v.write_canonical(out, depth + 1)?;
                }
                out.push(']');
            }
            Value::Object(o) => {
                let mut fields: Vec<_> = o.iter().collect();
                fields.sort_by(|a, b| a.0.encode_utf16().cmp(b.0.encode_utf16()));
                out.push('{');
                for (i, (k, v)) in fields.into_iter().enumerate() {
                    if i > 0 {
                        out.push(',');
                    }
                    quote(k, out);
                    out.push(':');
                    v.write_canonical(out, depth + 1)?;
                }
                out.push('}');
            }
            _ => self.write(out),
        }
        Ok(())
    }

    fn write(&self, out: &mut String) {
        match self {
            Value::Null => out.push_str("null"),
            Value::Bool(b) => out.push_str(if *b { "true" } else { "false" }),
            Value::Number(n) => out.push_str(&n.0),
            Value::String(s) => quote(s, out),
            Value::Array(x) => {
                for (i, v) in x.iter().enumerate() {
                    out.push(if i == 0 { '[' } else { ',' });
                    v.write(out);
                }
                out.push_str(if x.is_empty() { "[]" } else { "]" });
            }
            Value::Object(o) => {
                for (i, (k, v)) in o.iter().enumerate() {
                    out.push(if i == 0 { '{' } else { ',' });
                    quote(k, out);
                    out.push(':');
                    v.write(out);
                }
                out.push_str(if o.is_empty() { "{}" } else { "}" });
            }
        }
    }

    pub fn as_str(&self) -> Option<&str> {
        match self {
            Value::String(s) => Some(s),
            _ => None,
        }
    }

    pub fn as_number(&self) -> Option<&Number> {
        match self {
            Value::Number(n) => Some(n),
            _ => None,
        }
    }

    pub fn as_array(&self) -> Option<&[Value]> {
        match self {
            Value::Array(x) => Some(x),
            _ => None,
        }
    }

    pub fn as_object(&self) -> Option<&Object> {
        match self {
            Value::Object(o) => Some(o),
            _ => None,
        }
    }

    /// A field of an object; None if this is not an object, or has no such field.
    pub fn get(&self, name: &str) -> Option<&Value> {
        self.as_object()?.get(name)
    }
}

/// The value as compact JSON.
impl fmt::Display for Value {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.to_json())
    }
}

impl From<&str> for Value {
    fn from(s: &str) -> Value {
        Value::String(s.to_string())
    }
}

impl From<i64> for Value {
    fn from(n: i64) -> Value {
        Value::Number(Number(n.to_string()))
    }
}

impl Number {
    /// Reads the text of a JSON number; None if it is not one, or if a `f64` cannot hold it.
    pub fn parse(text: &str) -> Option<Number> {
        if !is_number(text) {
            return None;
        }
        if text.contains(['.', 'e', 'E']) {
            return Number::from_f64(text.parse().ok()?);
        }
        Some(Number(if text == "-0" { "0" } else { text }.to_string()))
    }

    /// The shortest text that gives this number back, always with `.` or an exponent; None for an infinity or NaN.
    pub fn from_f64(f: f64) -> Option<Number> {
        let (sign, digits, exp) = shortest(f)?;
        Some(Number(if (-4..16).contains(&exp) {
            let text = plain(&digits, exp);
            let end = if text.contains('.') { "" } else { ".0" };
            format!("{sign}{text}{end}")
        } else {
            let (mark, exp) = (if exp < 0 { '-' } else { '+' }, exp.unsigned_abs());
            format!("{sign}{}e{mark}{exp:02}", plain(&digits, 0))
        }))
    }

    /// The number as ECMAScript writes it: `80` for `80.0`, `1e-7` for `1e-07`.
    fn canonical(&self) -> Result<String, Error> {
        const EXACT: u64 = 1 << 53;
        let f = self.as_f64();
        let exact = match self.digits() {
            0 => f.abs() <= EXACT as f64,
            _ => self.as_i64().is_some_and(|n| n.unsigned_abs() <= EXACT),
        };
        let (sign, digits, exp) = shortest(f)
            .filter(|_| exact)
            .ok_or_else(|| Error::new(format!("no canonical form beyond 2^53: {}", self.0)))?;
        Ok(if f == 0.0 {
            "0".to_string()
        } else if exp >= -6 {
            format!("{sign}{}", plain(&digits, exp))
        } else {
            format!("{sign}{}e{exp}", plain(&digits, 0))
        })
    }

    pub fn as_str(&self) -> &str {
        &self.0
    }

    /// The number as an integer; None if it is not one (`1.0`), or too large.
    pub fn as_i64(&self) -> Option<i64> {
        self.0.parse().ok()
    }

    pub fn as_f64(&self) -> f64 {
        self.0.parse().unwrap_or(f64::NAN)
    }

    /// Digits of an integer; 0 for a number with `.` or an exponent.
    pub(crate) fn digits(&self) -> usize {
        if self.0.contains(['.', 'e']) {
            0
        } else {
            self.0.trim_start_matches('-').len()
        }
    }
}

/// The fewest digits that give `f` back: its sign, they, and the power of ten of the first one; None if `f` is not finite.
fn shortest(f: f64) -> Option<(&'static str, String, i32)> {
    if !f.is_finite() {
        return None;
    }
    let (sign, f) = (if f.is_sign_negative() { "-" } else { "" }, f.abs());
    let digits = |text: String| text.split('e').next().unwrap_or("").replace('.', "");
    let text = format!("{f:e}"); // 1.25e-7
    let exp: i32 = text.split_once('e')?.1.parse().ok()?;
    let mut best = digits(text);
    // Halfway between two texts of that length, Rust takes the upper one, and the other languages the even one:
    // 1397524057064040.25 is ...040.2, not ...040.3.
    let last = best.len() - 1;
    if best.as_bytes()[last] % 2 == 1 {
        let lower = format!("{}{}", &best[..last], char::from(best.as_bytes()[last] - 1));
        let half = format!("{lower}5");
        let exactly = |n: usize| digits(format!("{f:.n$e}")).trim_end_matches('0') == half;
        // A double has at most 767 digits; the first look spares most numbers the long one.
        if exactly(last + 1)
            && exactly(800)
            && format!("{lower}e{}", exp - last as i32).parse() == Ok(f)
        {
            best = lower;
        }
    }
    Some((sign, best, exp))
}

/// These digits without an exponent, the first one being worth 10^`exp`.
fn plain(digits: &str, exp: i32) -> String {
    match usize::try_from(exp) {
        Ok(e) if digits.len() <= e + 1 => format!("{digits:0<width$}", width = e + 1),
        Ok(e) => format!("{}.{}", &digits[..=e], &digits[e + 1..]),
        Err(_) => format!("0.{}{digits}", "0".repeat(exp.unsigned_abs() as usize - 1)),
    }
}

impl Object {
    pub fn new() -> Object {
        Object::default()
    }

    pub fn len(&self) -> usize {
        self.fields.len()
    }

    pub fn is_empty(&self) -> bool {
        self.fields.is_empty()
    }

    fn position(&self, name: &str) -> Option<usize> {
        if self.fields.len() > INDEXED {
            self.index.get(name).copied()
        } else {
            self.fields.iter().position(|(k, _)| k == name)
        }
    }

    pub fn get(&self, name: &str) -> Option<&Value> {
        self.position(name).map(|i| &self.fields[i].1)
    }

    pub fn get_mut(&mut self, name: &str) -> Option<&mut Value> {
        self.position(name).map(|i| &mut self.fields[i].1)
    }

    pub fn contains_key(&self, name: &str) -> bool {
        self.position(name).is_some()
    }

    /// Adds a field, or changes its value in place.
    pub fn insert(&mut self, name: String, v: Value) -> Option<Value> {
        if let Some(i) = self.position(&name) {
            return Some(std::mem::replace(&mut self.fields[i].1, v));
        }
        self.fields.push((name, v));
        let n = self.fields.len();
        if n == INDEXED + 1 {
            self.index = self
                .fields
                .iter()
                .enumerate()
                .map(|(i, (k, _))| (k.clone(), i))
                .collect();
        } else if n > INDEXED {
            self.index.insert(self.fields[n - 1].0.clone(), n - 1);
        }
        None
    }

    /// The object under `name`, made if the field is missing; None if the field holds something else.
    pub(crate) fn object_mut(&mut self, name: &str) -> Option<&mut Object> {
        if !self.contains_key(name) {
            self.insert(name.to_string(), Value::Object(Object::new()));
        }
        match self.get_mut(name) {
            Some(Value::Object(o)) => Some(o),
            _ => None,
        }
    }

    pub fn iter(&self) -> impl Iterator<Item = (&str, &Value)> {
        self.fields.iter().map(|(k, v)| (k.as_str(), v))
    }

    pub fn keys(&self) -> impl Iterator<Item = &str> {
        self.fields.iter().map(|(k, _)| k.as_str())
    }

    pub fn values(&self) -> impl Iterator<Item = &Value> {
        self.fields.iter().map(|(_, v)| v)
    }
}

impl PartialEq for Object {
    fn eq(&self, other: &Object) -> bool {
        self.len() == other.len() && self.iter().all(|(k, v)| other.get(k) == Some(v))
    }
}

impl FromIterator<(String, Value)> for Object {
    fn from_iter<I: IntoIterator<Item = (String, Value)>>(fields: I) -> Object {
        let mut o = Object::new();
        for (k, v) in fields {
            o.insert(k, v);
        }
        o
    }
}

struct Parser<'a> {
    s: &'a str,
    i: usize,
}

impl Parser<'_> {
    fn fail(&self, what: &str) -> Error {
        Error::new(format!("JSON, position {}: {what}", self.i))
    }

    fn peek(&self) -> Option<u8> {
        self.s.as_bytes().get(self.i).copied()
    }

    fn blank(&mut self) {
        while matches!(self.peek(), Some(b' ' | b'\t' | b'\n' | b'\r')) {
            self.i += 1;
        }
    }

    fn string(&mut self) -> Result<String, Error> {
        if self.peek() != Some(b'"') {
            return Err(self.fail("text expected"));
        }
        let (s, i) = string(self.s, self.i)?;
        self.i = i;
        Ok(s)
    }

    fn value(&mut self, depth: usize) -> Result<Value, Error> {
        if depth > DEEPEST {
            return Err(self.fail("nested too deep"));
        }
        self.blank();
        match self.peek() {
            Some(b'"') => Ok(Value::String(self.string()?)),
            Some(b'[') => {
                let mut out = Vec::new();
                self.items(b']', |p| {
                    out.push(p.value(depth + 1)?);
                    Ok(())
                })?;
                Ok(Value::Array(out))
            }
            Some(b'{') => {
                let mut out = Object::new();
                self.items(b'}', |p| {
                    let k = p.string()?;
                    p.blank();
                    if p.peek() != Some(b':') {
                        return Err(p.fail("':' expected"));
                    }
                    p.i += 1;
                    out.insert(k, p.value(depth + 1)?);
                    Ok(())
                })?;
                Ok(Value::Object(out))
            }
            _ => {
                let rest = &self.s[self.i..];
                let word = &rest[..rest
                    .find(|c: char| !(c.is_ascii_alphanumeric() || "+-.".contains(c)))
                    .unwrap_or(rest.len())];
                let v = match word {
                    "null" => Value::Null,
                    "true" => Value::Bool(true),
                    "false" => Value::Bool(false),
                    _ => Value::Number(
                        Number::parse(word).ok_or_else(|| self.fail("value expected"))?,
                    ),
                };
                self.i += word.len();
                Ok(v)
            }
        }
    }

    /// What is between the brackets that start here, separated by commas.
    fn items(
        &mut self,
        end: u8,
        mut item: impl FnMut(&mut Self) -> Result<(), Error>,
    ) -> Result<(), Error> {
        self.i += 1;
        self.blank();
        if self.peek() == Some(end) {
            self.i += 1;
            return Ok(());
        }
        loop {
            self.blank();
            item(self)?;
            self.blank();
            self.i += 1;
            match self.s.as_bytes().get(self.i - 1) {
                Some(b',') => {}
                Some(c) if *c == end => return Ok(()),
                _ => return Err(self.fail("',' or the end of the brackets expected")),
            }
        }
    }
}

/// The JSON string whose opening quote is at `start`: its text, and the position after its closing quote.
pub(crate) fn string(s: &str, start: usize) -> Result<(String, usize), Error> {
    let b = s.as_bytes();
    let bad = |what: &str| {
        Error::new(format!(
            "{what}: {:?}",
            s[start..].chars().take(60).collect::<String>()
        ))
    };
    let hex = |i: usize| {
        let h = s
            .get(i..i + 4)
            .filter(|h| h.bytes().all(|c| c.is_ascii_hexdigit()));
        h.and_then(|h| u32::from_str_radix(h, 16).ok())
            .ok_or_else(|| bad("unreadable string"))
    };
    let (mut out, mut i, mut from) = (String::new(), start + 1, start + 1);
    loop {
        match b.get(i) {
            None => return Err(bad("unclosed quotes")),
            Some(b'"') => {
                out.push_str(&s[from..i]);
                return Ok((out, i + 1));
            }
            Some(b'\\') => {
                out.push_str(&s[from..i]);
                i += 2;
                out.push(match b.get(i - 1) {
                    Some(c @ (b'"' | b'\\' | b'/')) => char::from(*c),
                    Some(b'b') => '\x08',
                    Some(b'f') => '\x0c',
                    Some(b'n') => '\n',
                    Some(b'r') => '\r',
                    Some(b't') => '\t',
                    Some(b'u') => {
                        let mut u = hex(i)?;
                        i += 4;
                        if (0xd800..0xdc00).contains(&u) && b[i..].starts_with(b"\\u") {
                            let low = hex(i + 2)?;
                            if (0xdc00..0xe000).contains(&low) {
                                u = 0x10000 + ((u - 0xd800) << 10) + (low - 0xdc00);
                                i += 6;
                            }
                        }
                        char::from_u32(u).ok_or_else(|| bad("half of a surrogate pair"))?
                    }
                    _ => return Err(bad("unreadable string")),
                });
                from = i;
            }
            Some(c) if *c < 0x20 => return Err(bad("control character in a string")),
            Some(_) => i += 1,
        }
    }
}
