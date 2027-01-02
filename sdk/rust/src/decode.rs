//! Reads an Amthe tree: same documents and same refusals as `amthe_tree2.py`.

use crate::encode::Kind;
use crate::json::{string, Number, Object, Value};
use crate::text::{integer_key, is_number, is_space, path, SPACES, UNKNOWN};
use crate::{Error, Options, MAX_DEPTH, MAX_DIGITS, MAX_REFS};
use std::cell::Cell;
use std::collections::{HashMap, HashSet};
use std::rc::Rc;

fn fail<T>(message: String) -> Result<T, Error> {
    Err(Error::new(message))
}

/// The beginning of a text, for an error message.
fn show(s: &str) -> String {
    format!("{:?}", s.chars().take(60).collect::<String>())
}

fn deeper(depth: usize) -> Result<usize, Error> {
    if depth >= MAX_DEPTH {
        return fail(format!("nested deeper than {MAX_DEPTH} levels"));
    }
    Ok(depth + 1)
}

// --- words ---------------------------------------------------------------------------------------------------------

/// Position after the bracket that closes the one at `start`.
fn close(s: &str, start: usize) -> Result<usize, Error> {
    let (b, mut want, mut i) = (s.as_bytes(), Vec::new(), start);
    while let Some(c) = b.get(i) {
        match c {
            b'"' => {
                i = string(s, i)?.1;
                continue;
            }
            b'[' => want.push(b']'),
            b'{' => want.push(b'}'),
            b']' | b'}' => {
                if want.pop() != Some(*c) {
                    break;
                }
                if want.is_empty() {
                    return Ok(i + 1);
                }
            }
            _ => {}
        }
        i += 1;
    }
    fail(format!("unbalanced brackets: {}", show(&s[start..])))
}

/// The words of a line; `"..."`, `[...]` and `{...}` keep their spaces.
fn split(s: &str, commas: bool) -> Result<Vec<&str>, Error> {
    let (b, mut out, mut i) = (s.as_bytes(), Vec::new(), 0);
    let between = |c: u8| is_space(c) || commas && c == b',';
    while i < b.len() {
        if between(b[i]) {
            i += 1;
            continue;
        }
        let start = i;
        while i < b.len() && !between(b[i]) {
            i = match b[i] {
                b'"' => string(s, i)?.1,
                b'[' | b'{' if i == start || matches!(b[i - 1], b'=' | b'?') => close(s, i)?,
                _ => i + 1,
            };
        }
        out.push(&s[start..i]);
    }
    Ok(out)
}

fn atom(w: &str) -> Result<Value, Error> {
    Ok(match w {
        "null" => Value::Null,
        "true" => Value::Bool(true),
        "false" => Value::Bool(false),
        _ if !is_number(w) => Value::String(w.to_string()),
        _ => match Number::parse(w) {
            Some(n) if n.digits() <= MAX_DIGITS => Value::Number(n),
            _ => return fail(format!("number too large: {}", show(w))),
        },
    })
}

/// A name, bare or between quotes, and the position after it.
fn read_name(s: &str, i: usize) -> Result<(String, usize), Error> {
    if s[i..].starts_with('"') {
        return string(s, i);
    }
    let end = s[i..]
        .find(|c: char| " \t\r\"[]{}^=,:>.".contains(c))
        .map_or(s.len(), |n| i + n);
    if end == i {
        return fail(format!("name expected: {}", show(&s[i..])));
    }
    Ok((s[i..end].to_string(), end))
}

fn read_path(s: &str, mut i: usize) -> Result<(Vec<String>, usize), Error> {
    let mut p = Vec::new();
    loop {
        let (k, end) = read_name(s, i)?;
        p.push(k);
        if !s[end..].starts_with('.') {
            return Ok((p, end));
        }
        deeper(p.len())?;
        i = end + 1;
    }
}

/// The value written at `i`, and the position after it. Also reads how version 1 writes it: `[a,b]`, `{k:v}`.
fn read_value(s: &str, i: usize, depth: usize) -> Result<(Value, usize), Error> {
    let b = s.as_bytes();
    let skip = |mut i: usize, commas: bool| {
        while b
            .get(i)
            .is_some_and(|c| is_space(*c) || commas && *c == b',')
        {
            i += 1;
        }
        i
    };
    match b.get(i) {
        Some(b'?')
            if b.get(i + 1)
                .map_or(true, |c| is_space(*c) || b",]}{".contains(c)) =>
        {
            let (details, end) = if b.get(i + 1) == Some(&b'{') {
                read_value(s, i + 1, deeper(depth)?)?
            } else {
                (Value::Object(Object::new()), i + 1)
            };
            Ok((
                Value::Object([(UNKNOWN.to_string(), details)].into_iter().collect()),
                end,
            ))
        }
        Some(b'"') => string(s, i).map(|(x, end)| (Value::String(x), end)),
        Some(b'[') => {
            let (depth, mut out, mut i) = (deeper(depth)?, Vec::new(), skip(i + 1, true));
            while b.get(i) != Some(&b']') {
                if i >= b.len() {
                    return fail(format!("']' expected: {}", show(s)));
                }
                let (v, end) = read_value(s, i, depth)?;
                out.push(v);
                i = skip(end, true);
            }
            Ok((Value::Array(out), i + 1))
        }
        Some(b'{') => {
            let (depth, mut out, mut i) = (deeper(depth)?, Object::new(), skip(i + 1, true));
            while b.get(i) != Some(&b'}') {
                let (k, end) = if b.get(i) == Some(&b'"') {
                    string(s, i)?
                } else {
                    let end = s[i..]
                        .find(|c: char| " \t\r,:=\"[]{}".contains(c))
                        .map_or(s.len(), |n| i + n);
                    (s[i..end].to_string(), end)
                };
                if !matches!(b.get(end), Some(b'=' | b':')) {
                    return fail(format!("'name=value' expected: {}", show(s)));
                }
                if out.contains_key(&k) {
                    return fail(format!("field written twice: {k:?}"));
                }
                let (v, end) = read_value(s, skip(end + 1, false), depth)?;
                out.insert(k, v);
                i = skip(end, true);
            }
            Ok((Value::Object(out), i + 1))
        }
        _ => {
            let end = s[i..]
                .find(|c: char| " \t\r,]}\"[{".contains(c))
                .map_or(s.len(), |n| i + n);
            if end == i {
                return fail(format!("value expected: {}", show(s)));
            }
            Ok((atom(&s[i..end])?, end))
        }
    }
}

fn ended(w: &str, i: usize) -> Result<(), Error> {
    if i != w.len() {
        return fail(format!("unexpected text next to a value: {}", show(w)));
    }
    Ok(())
}

/// The value of a cell; None for `-`.
fn read_cell(w: &str) -> Result<Option<Value>, Error> {
    if w == "-" {
        return Ok(None);
    }
    if w.starts_with(['"', '[', '{']) || w == "?" || w.starts_with("?{") {
        let (v, end) = read_value(w, 0, 0)?;
        ended(w, end)?;
        return Ok(Some(v));
    }
    atom(&read_word(w)?).map(Some)
}

/// A cell that is always read as text.
fn read_word(w: &str) -> Result<String, Error> {
    if !w.contains('"') {
        return Ok(w.to_string());
    }
    let (v, end) = if w.starts_with('"') {
        string(w, 0)?
    } else {
        (String::new(), 0)
    };
    ended(w, end)?;
    Ok(v)
}

/// `name=value`: the path and the text of the value; None if the word is something else.
fn read_named(w: &str) -> Option<(Vec<String>, &str)> {
    if !w.contains('=') {
        return None;
    }
    let (p, i) = read_path(w, 0).ok()?;
    Some((p, w[i..].strip_prefix('=')?))
}

// --- headers -------------------------------------------------------------------------------------------------------

/// The number of a path. Two equal paths have the same number.
type Id = u32;

#[derive(Default)]
pub(crate) struct Paths {
    ids: HashMap<String, HashMap<Id, Id>>,
    last: Id,
}

impl Paths {
    fn child(&mut self, above: Id, name: &str) -> Id {
        if !self.ids.contains_key(name) {
            self.ids.insert(name.to_string(), HashMap::new());
        }
        let last = &mut self.last;
        let next = |last: &mut Id| {
            *last += 1;
            *last
        };
        self.ids
            .get_mut(name)
            .map_or(0, |by| *by.entry(above).or_insert_with(|| next(last)))
    }

    fn of(&mut self, above: Id, p: &[String]) -> Id {
        p.iter().fold(above, |id, k| self.child(id, k))
    }
}

pub(crate) enum Piece {
    Text(String),
    /// `{}`
    Hole,
    /// `{a.b}`, or `{^a.b}` if `up`
    Ref {
        up: bool,
        path: Vec<String>,
        id: Id,
    },
}

/// The pieces of `a{b.c}d{^e}`; `{{` and `}}` are braces.
fn read_model(s: &str, paths: &mut Paths) -> Result<Vec<Piece>, Error> {
    let (b, mut out, mut text, mut i) = (s.as_bytes(), Vec::new(), String::new(), 0);
    while i < b.len() {
        match b[i] {
            c @ (b'{' | b'}') if b.get(i + 1) == Some(&c) => {
                text.push(char::from(c));
                i += 2;
            }
            b'{' => {
                let (mut piece, mut end) = (Piece::Hole, i + 1);
                if b.get(end) != Some(&b'}') {
                    let up = b.get(end) == Some(&b'^');
                    let (path, j) = read_path(s, end + usize::from(up))?;
                    piece = Piece::Ref {
                        up,
                        id: paths.of(0, &path),
                        path,
                    };
                    end = j;
                }
                if b.get(end) != Some(&b'}') {
                    return fail(format!("'}}' expected in a rule: {}", show(s)));
                }
                if !text.is_empty() {
                    out.push(Piece::Text(std::mem::take(&mut text)));
                }
                out.push(piece);
                i = end + 1;
            }
            b'}' => return fail(format!("lone '}}' in a rule: {}", show(s))),
            _ => {
                let end = s[i..].find(['{', '}']).map_or(s.len(), |n| i + n);
                text.push_str(&s[i..end]);
                i = end;
            }
        }
    }
    if !text.is_empty() {
        out.push(Piece::Text(text));
    }
    Ok(out)
}

/// A parent written after `^`: a path, `@` (the root list: an empty path), or `.` (the root itself: None).
pub(crate) type Parent = Option<Vec<String>>;

struct Start<'a> {
    path: Vec<String>,
    keys: Option<&'a str>,
    rows: Option<&'a str>,
    ups: Vec<Parent>,
    end: usize,
}

/// The beginning of a header, `@path{K}[N]^parents`; None if this is not one.
fn start(s: &str) -> Option<Start<'_>> {
    let (path, mut i) = if s[1..].starts_with(['{', '[']) {
        (Vec::new(), 1)
    } else {
        read_path(s, 1).ok()?
    };
    let mut size = |open: char, close: char| {
        let Some(rest) = s[i..].strip_prefix(open) else {
            return Some(None);
        };
        let n = &rest[..rest.find(close)?];
        i += n.len() + 2;
        (n.len() <= 15 && n.bytes().all(|c| c.is_ascii_digit())).then_some(Some(n))
    };
    let (keys, rows) = (size('{', '}')?, size('[', ']')?);
    let mut ups = Vec::new();
    while s[i..].starts_with(if ups.is_empty() { '^' } else { ',' }) {
        i += 1;
        let (up, end) = match s.as_bytes().get(i) {
            Some(b'@') => (Some(Vec::new()), i + 1),
            Some(b'.') => (None, i + 1),
            _ => read_path(s, i).ok().map(|(p, end)| (Some(p), end))?,
        };
        ups.push(up);
        i = end;
    }
    let ends = s.as_bytes().get(i).map_or(true, |c| is_space(*c));
    (ends && (keys.is_some() || rows.is_some())).then_some(Start {
        path,
        keys,
        rows,
        ups,
        end: i,
    })
}

pub(crate) struct Column {
    name: String,
    id: Id,
    pub(crate) kids: Option<Vec<Column>>,
    /// The beginning and the end of its text, given by the header.
    part: Option<(String, String)>,
}

pub(crate) struct Rule<T> {
    pub(crate) path: Vec<String>,
    /// The number of each beginning of the path.
    ids: Vec<Id>,
    pub(crate) gives: T,
}

pub(crate) struct Head {
    path: Vec<String>,
    id: Id,
    pub(crate) kind: Kind,
    pub(crate) cols: Vec<Column>,
    /// Common values, and what each costs.
    pub(crate) common: Vec<Rule<(Value, usize)>>,
    /// Models; true: the value cited, not its text.
    pub(crate) models: Vec<Rule<(Vec<Piece>, bool)>>,
    pub(crate) parts: bool,
    /// Fields given by a common value or a model.
    given: HashSet<Id>,
    rows: Option<u64>,
    keys: Option<u64>,
    seen_rows: Cell<u64>,
    seen_keys: Cell<u64>,
}

struct HeadReader<'a> {
    s: &'a str,
    paths: &'a mut Paths,
    common: Vec<Rule<(Value, usize)>>,
    models: Vec<Rule<(Vec<Piece>, bool)>>,
    parts: HashMap<Id, (String, String)>,
    ruled: HashSet<Id>,
}

pub(crate) fn read_head(
    s: &str,
    n: usize,
    paths: &mut Paths,
) -> Result<(Head, Vec<Parent>), Error> {
    let Some(start) = start(s) else {
        return fail(format!("line {n}: unreadable header: {}", show(s)));
    };
    let count = |x: Option<&str>| x.and_then(|x| x.parse().ok());
    let (kind, rows, keys) = match (start.keys, start.rows) {
        (None, rows) => (Kind::List, count(rows), None),
        (keys, None) => (Kind::Map, count(keys), None),
        (keys, rows) => (Kind::Lists, count(rows), count(keys)),
    };
    let mut r = HeadReader {
        s,
        paths,
        common: Vec::new(),
        models: Vec::new(),
        parts: HashMap::new(),
        ruled: HashSet::new(),
    };
    let (mut cols, _) = r.cols(start.end, 0, 0)?;
    if kind != Kind::List {
        if !cols
            .first()
            .is_some_and(|c| c.name == "key" && c.kids.is_none())
        {
            return fail(format!("line {n}: first column 'key' expected"));
        }
        cols.remove(0);
    }
    once(&cols)?;
    let (common, models, mut parts) = (r.common, r.models, r.parts);
    let some = !parts.is_empty();
    if some {
        place(&mut cols, &mut parts);
    }
    if !parts.is_empty() {
        return fail(format!("line {n}: no cell for '{{}}'"));
    }
    let given = common
        .iter()
        .map(last)
        .chain(models.iter().map(last))
        .collect();
    let (seen_rows, seen_keys) = (Cell::new(0), Cell::new(0));
    let id = paths.of(0, &start.path);
    Ok((
        Head {
            path: start.path,
            id,
            kind,
            cols,
            common,
            models,
            parts: some,
            given,
            rows,
            keys,
            seen_rows,
            seen_keys,
        },
        start.ups,
    ))
}

fn last<T>(rule: &Rule<T>) -> Id {
    rule.ids[rule.ids.len() - 1]
}

fn once(cols: &[Column]) -> Result<(), Error> {
    let mut seen = HashSet::new();
    match cols.iter().find(|c| !seen.insert(c.id)) {
        Some(c) => fail(format!("column declared twice: {:?}", c.name)),
        None => Ok(()),
    }
}

/// Gives each column the beginning and the end of its text.
fn place(cols: &mut [Column], parts: &mut HashMap<Id, (String, String)>) {
    for c in cols {
        match &mut c.kids {
            Some(kids) => place(kids, parts),
            None => c.part = parts.remove(&c.id),
        }
    }
}

impl HeadReader<'_> {
    /// Columns `name` and `name{...}`, and rules `name=text`, from `i` on.
    fn cols(
        &mut self,
        mut i: usize,
        above: Id,
        depth: usize,
    ) -> Result<(Vec<Column>, usize), Error> {
        let (s, b, mut cols) = (self.s, self.s.as_bytes(), Vec::new());
        loop {
            while b.get(i).is_some_and(|c| is_space(*c)) {
                i += 1;
            }
            if i >= b.len() || b[i] == b'}' {
                if (i < b.len()) != (depth > 0) {
                    return fail(format!("unbalanced '{{}}' in a header: {}", show(s)));
                }
                return Ok((cols, i + 1));
            }
            let (mut p, end) = read_path(s, i)?;
            if b.get(end) == Some(&b'=') && depth == 0 {
                i = self.rule(p, end + 1)?;
                continue;
            }
            if p.len() > 1
                || !b
                    .get(end)
                    .map_or(true, |c| is_space(*c) || b"{}".contains(c))
            {
                return fail(format!("unreadable column: {}", show(&s[i..])));
            }
            i = end;
            let name = p.remove(0);
            let id = self.paths.child(above, &name);
            let mut kids = None;
            if b.get(end) == Some(&b'{') {
                let (inner, after) = self.cols(end + 1, id, deeper(depth)?)?;
                once(&inner)?;
                if inner.is_empty() {
                    return fail(format!("object without columns: {name:?}"));
                }
                kids = Some(inner);
                i = after;
            }
            cols.push(Column {
                name,
                id,
                kids,
                part: None,
            });
        }
    }

    /// The rule of the field `p`, whose text starts at `i`.
    fn rule(&mut self, p: Vec<String>, i: usize) -> Result<usize, Error> {
        let (s, b) = (self.s, self.s.as_bytes());
        let mut ids = Vec::with_capacity(p.len());
        for k in &p {
            let above = ids.last().copied().unwrap_or(0);
            ids.push(self.paths.child(above, k));
        }
        let id = ids[ids.len() - 1];
        if !self.ruled.insert(id) {
            return fail(format!("rule written twice: {}", path(&p)));
        }
        let mut end = i + usize::from(s[i..].starts_with("?{"));
        if b.get(end) == Some(&b'[') || is_object(s, end) {
            end = close(s, end)?;
        }
        while end < b.len() && !is_space(b[end]) {
            end = if b[end] == b'"' {
                string(s, end)?.1
            } else {
                end + 1
            }; // a bare model may hold a name between quotes
        }
        let w = &s[i..end];
        if w.is_empty() || w == "-" {
            return fail(format!("value expected: {}=", path(&p)));
        }
        if w.starts_with('[') || w == "?" || w.starts_with("?{") || is_object(w, 0) {
            let v = read_cell(w)?.unwrap_or(Value::Null);
            let cost = weight(&v);
            self.common.push(Rule {
                path: p,
                ids,
                gives: (v, cost),
            });
            return Ok(end);
        }
        let quoted = w.starts_with('"');
        let pieces = read_model(
            &if quoted { read_word(w)? } else { w.to_string() },
            self.paths,
        )?;
        if !quoted
            && pieces
                .iter()
                .any(|x| matches!(x, Piece::Text(t) if t.contains('"')))
        {
            return fail(format!("unexpected text next to a value: {}", show(w)));
        }
        let refs = pieces
            .iter()
            .filter(|x| !matches!(x, Piece::Text(_)))
            .count();
        if let Some(hole) = pieces.iter().position(|x| matches!(x, Piece::Hole)) {
            if refs > 1 {
                return fail(format!("'{{}}' stands alone in a rule: {}", show(w)));
            }
            let text = |x: &[Piece]| {
                x.iter()
                    .map(|x| {
                        if let Piece::Text(t) = x {
                            t.as_str()
                        } else {
                            ""
                        }
                    })
                    .collect()
            };
            self.parts
                .insert(id, (text(&pieces[..hole]), text(&pieces[hole + 1..])));
        } else if refs > MAX_REFS {
            return fail(format!(
                "more than {MAX_REFS} references in a rule: {}",
                show(w)
            ));
        } else if refs > 0 {
            let alias = pieces.len() == 1 && !quoted;
            self.models.push(Rule {
                path: p,
                ids,
                gives: (pieces, alias),
            });
        } else {
            let text = pieces
                .into_iter()
                .map(|x| {
                    if let Piece::Text(t) = x {
                        t
                    } else {
                        String::new()
                    }
                })
                .collect::<String>();
            let cost = 16 + text.chars().count();
            let v = if quoted {
                Value::String(text)
            } else {
                atom(&text)?
            };
            self.common.push(Rule {
                path: p,
                ids,
                gives: (v, cost),
            });
        }
        Ok(end)
    }
}

/// `{name=...` is an object; `{name}`, `{^name}` and `{}` are references.
fn is_object(s: &str, i: usize) -> bool {
    s[i..].starts_with('{')
        && read_path(s, i + 1).is_ok_and(|(_, end)| s[end..].starts_with(['=', ':']))
}

/// The weight of a value, to bound what the rules produce.
fn weight(v: &Value) -> usize {
    16 + match v {
        Value::Object(o) => o.iter().map(|(k, x)| k.chars().count() + weight(x)).sum(),
        Value::Array(x) => x.iter().map(weight).sum(),
        Value::String(s) => s.chars().count(),
        _ => 0,
    }
}

// --- rows ----------------------------------------------------------------------------------------------------------

/// A row: its object, and what the lines below may need of it.
struct Line {
    o: Object,
    head: Rc<Head>,
    key: String,
    /// Values a model may cite, and their text.
    said: HashMap<Id, (Value, String)>,
    /// Fields written `-`, and objects written `{}`.
    closed: HashSet<Id>,
    /// Fields a rule gave.
    filled: HashSet<Id>,
    /// Child lists already started.
    lists: HashSet<Id>,
}

impl Line {
    fn say(&mut self, id: Id, v: &Value, w: &str) {
        match v {
            Value::String(s) => self.said.insert(id, (v.clone(), s.clone())),
            Value::Number(_) => self.said.insert(id, (v.clone(), w.to_string())),
            _ => None,
        };
    }
}

struct Reader {
    lenient: bool,
    warnings: Vec<String>,
    room: usize,
    paths: Paths,
    data: Object,
    /// The document, if it is a list or a map without a name.
    whole: Option<Value>,
    root: Option<Rc<Head>>,
    heads: Vec<Rc<Head>>,
    by_path: HashMap<Id, Rc<Head>>,
    /// The child lists of each list.
    kids: HashMap<Id, Vec<Rc<Head>>>,
    pairs: HashSet<(Id, Id)>,
    cited: HashSet<Id>,
    stack: Vec<Line>,
    widths: Vec<usize>,
    /// Rows read in each table, for the line `@end`.
    rows: HashMap<Vec<String>, u64>,
}

/// Counts what the rules cost: a text of one MB must not be able to produce thousands.
fn pay(room: &mut usize, n: usize) -> Result<(), Error> {
    match room.checked_sub(n) {
        Some(left) => {
            *room = left;
            Ok(())
        }
        None => fail("the rules of this text produce too much data".to_string()),
    }
}

fn find<'a>(o: &'a Object, p: &[String]) -> Option<&'a Value> {
    let (first, rest) = p.split_first()?;
    rest.iter().try_fold(o.get(first)?, |v, k| v.get(k))
}

fn find_mut<'a>(o: &'a mut Object, p: &[String]) -> Option<&'a mut Value> {
    let (last, above) = p.split_last()?;
    above
        .iter()
        .try_fold(o, |o, k| o.object_mut(k))?
        .get_mut(last)
}

/// Writes a field, and the objects around it.
fn put(o: &mut Object, p: &[String], v: Value, n: usize) -> Result<(), Error> {
    let Some((last, above)) = p.split_last() else {
        return Ok(());
    };
    let Some(o) = above.iter().try_fold(o, |o, k| o.object_mut(k)) else {
        return fail(format!(
            "line {n}: a field of something that is not an object: {}",
            path(p)
        ));
    };
    if o.contains_key(last) {
        return fail(format!("line {n}: field written twice: {}", path(p)));
    }
    o.insert(last.clone(), v);
    Ok(())
}

/// Does the line let a rule give this field?
fn free<T>(room: &mut usize, line: &Line, rule: &Rule<T>) -> Result<bool, Error> {
    pay(room, 16 * rule.path.len())?;
    let mut o = Some(&line.o); // None: an object nobody wrote yet
    for (k, (name, id)) in rule.path.iter().zip(&rule.ids).enumerate() {
        if line.closed.contains(id) {
            return Ok(false);
        }
        let v = o.and_then(|o| o.get(name));
        if k + 1 == rule.path.len() {
            return Ok(v.is_none());
        }
        o = match v {
            None => None,
            Some(Value::Object(x)) => Some(x),
            Some(_) => return Ok(false),
        };
    }
    Ok(true)
}

fn fill<T>(line: &mut Line, rule: &Rule<T>, v: Value) {
    let Some((name, above)) = rule.path.split_last() else {
        return;
    };
    if let Some(o) = above.iter().try_fold(&mut line.o, |o, k| o.object_mut(k)) {
        o.insert(name.clone(), v);
        line.filled.insert(last(rule));
    }
}

/// Common values, then models.
fn apply_rules(room: &mut usize, line: &mut Line, up: Option<&Line>) -> Result<(), Error> {
    let head = line.head.clone();
    for rule in &head.common {
        if free(room, line, rule)? {
            pay(room, rule.gives.1)?;
            fill(line, rule, rule.gives.0.clone());
        }
    }
    'models: for rule in &head.models {
        if !free(room, line, rule)? {
            continue;
        }
        let (pieces, alias) = &rule.gives;
        let (mut text, mut value) = (String::new(), None);
        for piece in pieces {
            match piece {
                Piece::Text(t) => text.push_str(t),
                Piece::Hole => {}
                Piece::Ref { up: above, id, .. } => {
                    let row = if *above { up } else { Some(&*line) };
                    match row.and_then(|r| r.said.get(id)) {
                        None => continue 'models, // neither a text nor a number: the rule says nothing
                        Some((v, _)) if *alias => value = Some(v.clone()),
                        Some((_, t)) => text.push_str(t),
                    }
                }
            }
        }
        let v = value.unwrap_or(Value::String(text));
        pay(room, v.as_str().map_or(0, |s| s.chars().count()))?;
        fill(line, rule, v);
    }
    Ok(())
}

impl Reader {
    fn warn(&mut self, message: String) -> Result<(), Error> {
        if !self.lenient {
            return fail(message);
        }
        self.warnings.push(message);
        Ok(())
    }

    /// The value of `name=text`; nothing after the `=`: a text cut short.
    fn given(&mut self, text: &str, w: &str, n: usize) -> Result<Option<Value>, Error> {
        if text.is_empty() {
            self.warn(format!("line {n}: value expected: {}", show(w)))?;
            return Ok(Some(Value::String(String::new())));
        }
        read_cell(text)
    }

    /// Cells in the order of the columns, then `name=value`.
    fn cells(
        &mut self,
        cols: &[Column],
        words: &[&str],
        above: Id,
        line: &mut Line,
        n: usize,
    ) -> Result<Object, Error> {
        let (mut o, mut at) = (Object::new(), 0);
        for c in cols {
            if at == words.len() || read_named(words[at]).is_some() {
                self.warn(format!("line {n}: value missing for {:?}", c.name))?;
                break;
            }
            let w = words[at];
            at += 1;
            let v = match (&c.kids, &c.part) {
                (Some(kids), _) if w.starts_with('{') => {
                    ended(w, close(w, 0)?)?;
                    let inner = split(&w[1..w.len() - 1], true)?;
                    if inner.is_empty() {
                        line.closed.insert(c.id);
                        Some(Value::Object(Object::new()))
                    } else {
                        Some(Value::Object(self.cells(kids, &inner, c.id, line, n)?))
                    }
                }
                (_, Some(_)) if w == "-" => None,
                (_, Some((pre, post))) => {
                    Some(Value::String(format!("{pre}{}{post}", read_word(w)?)))
                }
                _ => read_cell(w)?,
            };
            match v {
                None => {
                    line.closed.insert(c.id);
                }
                Some(v) => {
                    if self.cited.contains(&c.id) {
                        line.say(c.id, &v, w);
                    }
                    o.insert(c.name.clone(), v);
                }
            }
        }
        for w in &words[at..] {
            let Some((p, text)) = read_named(w) else {
                return fail(format!(
                    "line {n}: 'name=value' expected: {} (a text with a space needs quotes)",
                    show(w)
                ));
            };
            let v = self.given(text, w, n)?;
            let id = self.paths.of(above, &p);
            if line.closed.contains(&id) || find(&o, &p).is_some() {
                return fail(format!("line {n}: field written twice: {}", path(&p)));
            }
            match v {
                None => {
                    line.closed.insert(id);
                }
                Some(v) => {
                    if self.cited.contains(&id) {
                        line.say(id, &v, text);
                    }
                    put(&mut o, &p, v, n)?;
                }
            }
        }
        Ok(o)
    }

    fn header(&mut self, s: &str, n: usize) -> Result<(), Error> {
        let (head, ups) = read_head(s, n, &mut self.paths)?;
        let head = Rc::new(head);
        if ups.is_empty() || ups.contains(&None) {
            self.end_section()?;
            self.root = Some(head.clone());
            let empty = if head.kind == Kind::List {
                Value::Array(Vec::new())
            } else {
                Value::Object(Object::new())
            };
            if self.whole.is_some() || head.path.is_empty() && !self.data.is_empty() {
                return fail(format!("line {n}: the root is already written"));
            }
            if head.path.is_empty() {
                self.whole = Some(empty);
            } else {
                put(&mut self.data, &head.path, empty, n)?;
            }
        } else if self.root.is_none() {
            return fail(format!("line {n}: child list without its parent list"));
        }
        if self.by_path.insert(head.id, head.clone()).is_some() {
            return fail(format!(
                "line {n}: list declared twice: {}",
                path(&head.path)
            ));
        }
        let ups: Vec<Id> = ups.iter().flatten().map(|p| self.paths.of(0, p)).collect();
        for &up in &ups {
            if self.pairs.insert((up, head.id)) {
                self.kids.entry(up).or_default().push(head.clone());
            }
        }
        self.heads.push(head.clone());
        let key = self.paths.child(0, "key");
        for piece in head.models.iter().flat_map(|m| &m.gives.0) {
            let Piece::Ref { up, path: p, id } = piece else {
                continue;
            };
            self.cited.insert(*id);
            let own = [head.id];
            for t in if *up { &ups[..] } else { &own[..] }
                .iter()
                .filter_map(|id| self.by_path.get(id))
            {
                if t.given.contains(id) && (t.kind == Kind::List || *id != key) {
                    return fail(format!(
                        "line {n}: a rule cites {}, given by another rule",
                        path(p)
                    ));
                }
            }
        }
        Ok(())
    }

    /// End of a section: are the announced numbers right?
    fn end_section(&mut self) -> Result<(), Error> {
        self.unwind(0);
        for h in std::mem::take(&mut self.heads) {
            *self.rows.entry(h.path.to_vec()).or_default() += h.seen_rows.get();
            for (said, seen, what) in [
                (h.rows, h.seen_rows.get(), "rows"),
                (h.keys, h.seen_keys.get(), "keys"),
            ] {
                if let Some(said) = said.filter(|said| *said != seen) {
                    self.warn(format!(
                        "{}: {said} {what} announced, {seen} written",
                        path(&h.path)
                    ))?;
                }
            }
        }
        self.by_path.clear();
        self.kids.clear();
        self.pairs.clear();
        self.cited.clear();
        self.widths = vec![0];
        Ok(())
    }

    /// Puts the finished rows deeper than `depth` in the list that holds them.
    fn unwind(&mut self, depth: usize) {
        while self.stack.len() > depth {
            let Some(line) = self.stack.pop() else { return };
            let home = match self.stack.last_mut() {
                Some(up) => find_mut(&mut up.o, &line.head.path),
                None if line.head.path.is_empty() => self.whole.as_mut(),
                None => find_mut(&mut self.data, &line.head.path),
            };
            let o = Value::Object(line.o);
            match home {
                Some(Value::Array(x)) => x.push(o),
                Some(Value::Object(x)) if line.head.kind == Kind::Map => {
                    x.insert(line.key, o);
                }
                Some(Value::Object(x)) => {
                    if let Some(Value::Array(x)) = x.get_mut(&line.key) {
                        x.push(o);
                    }
                }
                _ => {}
            }
        }
    }

    fn row(&mut self, line: &str, s: &str, n: usize) -> Result<(), Error> {
        let Some(root) = self.root.clone() else {
            return fail(format!("line {n}: no list declared before this row"));
        };
        let mut depth = line.len() - line.trim_start_matches(SPACES).len();
        if self.lenient {
            while self.widths.len() > 1 && depth < self.widths[self.widths.len() - 1] {
                self.widths.pop();
            }
            if depth > self.widths[self.widths.len() - 1] {
                self.widths.push(depth);
            }
            depth = self.widths.len() - 1;
        }
        if depth > self.stack.len() {
            return fail(format!("line {n}: element without a parent (indentation)"));
        }
        deeper(depth)?;
        self.unwind(depth);
        let words = split(s, false)?;
        let mut words = &words[..];
        let mut head = root;
        if let Some(up) = self.stack.last() {
            let heads = self.kids.get(&up.head.id).map_or(&[][..], Vec::as_slice);
            let Some(first) = heads.first() else {
                return fail(format!("line {n}: no child list declared here"));
            };
            head = first.clone();
            if heads.len() > 1 {
                let tag = words[0];
                let p = if tag.ends_with('>') {
                    read_path(tag, 0)?
                } else {
                    (Vec::new(), 0)
                };
                let id = self.paths.of(0, &p.0);
                let found = self
                    .by_path
                    .get(&id)
                    .filter(|_| &tag[p.1..] == ">" && self.pairs.contains(&(up.head.id, id)));
                let Some(found) = found else {
                    return fail(format!("line {n}: 'name>' expected: {}", show(tag)));
                };
                head = found.clone();
                words = &words[1..];
            }
        }
        let mut key = String::new();
        if head.kind != Kind::List {
            let Some((first, rest)) = words.split_first() else {
                return fail(format!("line {n}: key expected"));
            };
            (key, words) = (read_word(first)?, rest);
        } else if words == ["."] {
            words = &[];
        }
        let (said, closed, filled, lists) = (
            HashMap::new(),
            HashSet::new(),
            HashSet::new(),
            HashSet::new(),
        );
        let mut new = Line {
            o: Object::new(),
            head: head.clone(),
            key,
            said,
            closed,
            filled,
            lists,
        };
        new.o = self.cells(&head.cols, words, 0, &mut new, n)?;
        if head.kind != Kind::List {
            let v = Number::parse(&new.key)
                .filter(|_| integer_key(&new.key))
                .map_or_else(|| Value::String(new.key.clone()), Value::Number);
            new.said
                .insert(self.paths.child(0, "key"), (v, new.key.clone()));
        }
        apply_rules(&mut self.room, &mut new, self.stack.last())?;
        self.open(&new, n)?;
        self.stack.push(new);
        Ok(())
    }

    /// Checks that a row has its place in the list (or the object) that will hold it.
    fn open(&mut self, line: &Line, n: usize) -> Result<(), Error> {
        let h = &line.head;
        if let Some(up) = self.stack.last_mut() {
            if !up.lists.contains(&h.id) {
                let Some((name, above)) = h.path.split_last() else {
                    return fail(format!("line {n}: a child list without a name"));
                };
                let Some(o) = above.iter().try_fold(&mut up.o, |o, k| o.object_mut(k)) else {
                    return fail(format!(
                        "line {n}: a list in something that is not an object: {}",
                        path(&h.path)
                    ));
                };
                if o.contains_key(name) && !up.filled.contains(&h.id) {
                    return fail(format!("line {n}: field written twice: {}", path(&h.path)));
                }
                o.insert(
                    name.clone(),
                    if h.kind == Kind::List {
                        Value::Array(Vec::new())
                    } else {
                        Value::Object(Object::new())
                    },
                );
                up.lists.insert(h.id);
            }
        }
        h.seen_rows.set(h.seen_rows.get() + 1);
        if h.kind == Kind::List {
            return Ok(());
        }
        let home = match self.stack.last_mut() {
            Some(up) => find_mut(&mut up.o, &h.path),
            None if h.path.is_empty() => self.whole.as_mut(),
            None => find_mut(&mut self.data, &h.path),
        };
        let Some(Value::Object(home)) = home else {
            return Ok(());
        };
        if home.contains_key(&line.key) {
            if h.kind == Kind::Map {
                return fail(format!("line {n}: key written twice: {:?}", line.key));
            }
        } else if h.kind == Kind::Lists {
            h.seen_keys.set(h.seen_keys.get() + 1);
            home.insert(line.key.clone(), Value::Array(Vec::new()));
        }
        Ok(())
    }
}

/// The number of a line, the line as it is, and without the spaces around it.
type Line3<'a> = (usize, &'a str, &'a str);

/// The lines of a text, but the empty ones, and the words of the line `@end` that ends it. `end`: this line has to be there.
pub(crate) fn lines(text: &str, end: bool) -> Result<(Vec<Line3<'_>>, Vec<&str>), Error> {
    let mut lines: Vec<_> = text
        .split('\n')
        .enumerate()
        .map(|(n, line)| (n + 1, line, line.trim_matches(SPACES)))
        .filter(|(_, _, s)| !s.is_empty())
        .collect();
    let last = |line: &str| {
        line.starts_with("@end") && line.as_bytes().get(4).map_or(true, |c| is_space(*c))
    };
    match lines.last() {
        Some(&(_, line, s)) if last(line) => {
            lines.pop();
            Ok((lines, split(s, false)?.split_off(1)))
        }
        _ if end => fail("no @end: this text may be cut".to_string()),
        _ => Ok((lines, Vec::new())),
    }
}

pub(crate) fn decode(text: &str, options: Options) -> Result<(Value, Vec<String>), Error> {
    let mut r = Reader {
        lenient: options.lenient,
        warnings: Vec::new(),
        room: options.max_expanded,
        paths: Paths::default(),
        data: Object::new(),
        whole: None,
        root: None,
        heads: Vec::new(),
        by_path: HashMap::new(),
        kids: HashMap::new(),
        pairs: HashSet::new(),
        cited: HashSet::new(),
        stack: Vec::new(),
        widths: vec![0],
        rows: HashMap::new(),
    };
    let (lines, foot) = lines(text, options.end)?;
    for &(n, line, s) in &lines {
        if let Some(value) = line.strip_prefix("@=") {
            let value = value.trim_matches(SPACES);
            let (v, end) = read_value(value, 0, 0)?;
            if end != value.len() || lines.len() > 1 || !foot.is_empty() {
                return fail(format!("line {n}: a root value stands alone"));
            }
            return Ok((v, r.warnings));
        }
        if !line.starts_with('@') {
            r.row(line, s, n)?;
        } else if !is_root(line) {
            r.header(s, n)?;
        } else if r.root.is_some() {
            return fail(format!("line {n}: root fields come first"));
        } else {
            let words = split(&s[1..], false)?;
            if words.is_empty() {
                return fail(format!("line {n}: 'name=value' expected"));
            }
            for w in words {
                let Some((p, text)) = read_named(w).filter(|(p, _)| p.len() == 1) else {
                    return fail(format!("line {n}: 'name=value' expected: {}", show(w)));
                };
                if let Some(v) = r.given(text, w, n)? {
                    put(&mut r.data, &p, v, n)?;
                }
            }
        }
    }
    r.end_section()?;
    for w in foot {
        let Some((p, said)) = read_named(w) else {
            return fail(format!("@end: 'name=rows' expected: {}", show(w)));
        };
        let seen = r.rows.get(&p).map_or(0, |n| *n);
        if said != seen.to_string() {
            r.warn(format!(
                "@end: {}: {} rows announced, {seen} written",
                path(&p),
                show(said)
            ))?;
        }
    }
    Ok((r.whole.unwrap_or(Value::Object(r.data)), r.warnings))
}

/// `@ name=value ...`: the fields of the root.
pub(crate) fn is_root(line: &str) -> bool {
    line.as_bytes().get(1).map_or(true, |c| is_space(*c))
}

pub(crate) fn is_tree(text: &str) -> bool {
    let line = text
        .split('\n')
        .find(|line| line.starts_with('@'))
        .map_or("", |line| line.trim_matches(SPACES));
    line.starts_with('@') && (is_root(line) || line[1..].starts_with('=') || start(line).is_some())
}
