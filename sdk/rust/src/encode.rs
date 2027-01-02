//! Writes a document as an Amthe tree: same choices, and same text, as `amthe_tree2.py`.

use crate::json::{Number, Object, Value};
use crate::text::{
    cell, cost_word, escape, inline, integer_key, name, path, quoted, rule, unknown, word,
};
use crate::{Error, Level, MAX_DEPTH, MAX_DIGITS, MAX_REFS};
use std::borrow::Cow;
use std::cmp::Reverse;
use std::collections::{HashMap, HashSet};
use std::rc::Rc;

/// Cells of a line at the level `Names`.
const FEW: usize = 3;

/// What is written as a table: a list of objects, an object of similar objects, an object of lists of similar objects.
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub(crate) enum Kind {
    List,
    Map,
    Lists,
}

type Path<'a> = Vec<&'a str>;
/// Something for some of the rows, in the order of the rows.
type ByRow<T> = Vec<(usize, T)>;

fn at<T>(m: &[(usize, T)], i: usize) -> Option<&T> {
    match m.get(i) {
        Some((j, x)) if *j == i => Some(x),
        _ => m
            .binary_search_by_key(&i, |(j, _)| *j)
            .ok()
            .map(|k| &m[k].1),
    }
}

// --- shape of the data ---------------------------------------------------------------------------------------------

fn check(v: &Value, depth: usize) -> Result<(), Error> {
    match v {
        Value::Array(_) | Value::Object(_) if depth > MAX_DEPTH => {
            Err(Error::new(format!("nested deeper than {MAX_DEPTH} levels")))
        }
        Value::Array(x) => x.iter().try_for_each(|e| check(e, depth + 1)),
        Value::Object(o) => o.values().try_for_each(|e| check(e, depth + 1)),
        Value::Number(n) if n.digits() > MAX_DIGITS => Err(Error::new(format!(
            "an integer of more than {MAX_DIGITS} digits"
        ))),
        _ => Ok(()),
    }
}

/// The items of a list of objects that is not empty.
fn rows(v: &Value) -> Option<&[Value]> {
    let x = v.as_array()?;
    (!x.is_empty()
        && x.iter()
            .all(|e| e.as_object().is_some() && unknown(e).is_none()))
    .then_some(x)
}

/// An object with fields, that is not an unknown value.
fn filled(v: &Value) -> Option<&Object> {
    v.as_object()
        .filter(|o| !o.is_empty() && unknown(v).is_none())
}

/// Do the objects share most (70 %) of their fields?
fn alike<'a>(objs: impl Iterator<Item = &'a Object>) -> bool {
    let (mut names, mut n, mut total) = (HashSet::new(), 0, 0);
    for o in objs {
        n += 1;
        total += o.len();
        names.extend(o.keys());
    }
    10 * total >= 7 * names.len() * n
}

fn kind(v: &Value) -> Option<Kind> {
    if rows(v).is_some() {
        return Some(Kind::List);
    }
    let o = filled(v)?;
    if o.len() > 2
        && o.values().all(|x| filled(x).is_some())
        && alike(o.values().filter_map(filled))
    {
        return Some(Kind::Map);
    }
    if o.len() > 1 && o.values().all(|x| rows(x).is_some()) {
        let flat: Vec<&Object> = o
            .values()
            .filter_map(rows)
            .flatten()
            .filter_map(Value::as_object)
            .collect();
        let names = flat
            .iter()
            .flat_map(|x| x.keys())
            .collect::<HashSet<_>>()
            .len();
        if flat.iter().all(|x| !x.is_empty())
            && flat.len() < o.len() * names
            && alike(flat.iter().copied())
        {
            return Some(Kind::Lists);
        }
    }
    None
}

// --- tables --------------------------------------------------------------------------------------------------------

struct Table<'a> {
    path: Path<'a>,
    kind: Kind,
    rows: Vec<&'a Object>,
    /// Keys of the rows, in a map.
    keys: Vec<&'a str>,
    /// Their rows in the parent table.
    ups: Vec<usize>,
    /// Parent tables; None: the root.
    parents: Vec<Option<usize>>,
    kids: Vec<usize>,
    /// Number of keys, or of items.
    count: usize,
    cols: Vec<Col<'a>>,
    top: Group<'a>,
    solid: Vec<usize>,
    refs: Vec<Ref<'a>>,
    /// Each row says everything, nothing in the header.
    whole: bool,
}

struct Placed {
    depth: usize,
    table: usize,
    row: usize,
    up: Option<usize>,
}

/// The tables of a section, and all its rows in order. At the level `Names` there is no child table: a small model reads
/// a list better on the line of its parent, and that line then says everything (docs/BENCHMARK_ARBRE_V2.md).
struct Section<'a> {
    level: Level,
    tables: Vec<Table<'a>>,
    at: HashMap<Path<'a>, usize>,
    order: Vec<Placed>,
}

/// Child lists of an object, in the order of its fields.
fn kids<'a>(o: &'a Object, path: &mut Path<'a>, out: &mut Vec<(Path<'a>, &'a Value, Kind)>) {
    for (k, v) in o.iter() {
        path.push(k);
        if let Some(kind) = kind(v) {
            out.push((path.clone(), v, kind));
        } else if let Some(x) = filled(v) {
            kids(x, path, out);
        }
        path.pop();
    }
}

/// A value without its child lists. Miss: an object that had nothing else. Kid: a child list itself.
enum Slot<'a> {
    Miss,
    Kid,
    Is(Cow<'a, Value>),
}

impl<'a> Section<'a> {
    fn add(
        &mut self,
        path: Path<'a>,
        v: &'a Value,
        kind: Kind,
        up: Option<usize>,
        row: usize,
        depth: usize,
    ) {
        let t = self.at.get(&path).copied().unwrap_or(self.tables.len());
        if t == self.tables.len() {
            self.at.insert(path.clone(), t);
            self.tables.push(Table {
                path,
                kind,
                rows: Vec::new(),
                keys: Vec::new(),
                ups: Vec::new(),
                parents: Vec::new(),
                kids: Vec::new(),
                count: 0,
                cols: Vec::new(),
                top: Group::default(),
                solid: Vec::new(),
                refs: Vec::new(),
                whole: false,
            });
        }
        if self.tables[t].kind != kind {
            return; // stays on the line of its parent
        }
        if !self.tables[t].parents.contains(&up) {
            self.tables[t].parents.push(up);
            if let Some(u) = up {
                self.tables[u].kids.push(t);
            }
        }
        let mut items: Vec<(&str, &Value)> = Vec::new();
        match v {
            Value::Array(x) => items.extend(x.iter().map(|o| ("", o))),
            Value::Object(o) if kind == Kind::Map => items.extend(o.iter()),
            Value::Object(o) => items.extend(
                o.iter()
                    .flat_map(|(k, x)| x.as_array().unwrap_or(&[]).iter().map(move |o| (k, o))),
            ),
            _ => {}
        }
        self.tables[t].count += v.as_object().map_or(items.len(), Object::len);
        for (key, o) in items {
            let (Some(o), i) = (o.as_object(), self.tables[t].rows.len()) else {
                continue;
            };
            self.tables[t].rows.push(o);
            self.tables[t].keys.push(key);
            self.tables[t].ups.push(row);
            self.order.push(Placed {
                depth,
                table: t,
                row: i,
                up,
            });
            let mut found = Vec::new();
            kids(o, &mut Vec::new(), &mut found);
            if self.level == Level::Names {
                self.tables[t].whole |= !found.is_empty();
                continue;
            }
            for (p, x, k) in found {
                self.add(p, x, k, Some(t), i, depth + 1);
            }
        }
    }

    fn strip(&self, v: &'a Value, path: &mut Path<'a>) -> Slot<'a> {
        if let Some(k) = kind(v) {
            let t = (self.level != Level::Names).then(|| self.at.get(path));
            return if t.flatten().is_some_and(|&t| self.tables[t].kind == k) {
                Slot::Kid
            } else {
                Slot::Is(Cow::Borrowed(v))
            };
        }
        let Some(o) = filled(v) else {
            return Slot::Is(Cow::Borrowed(v));
        };
        let mut left = Vec::new();
        for (k, x) in o.iter() {
            path.push(k);
            if let Slot::Is(x) = self.strip(x, path) {
                left.push((k, x));
            }
            path.pop();
        }
        if left.is_empty() {
            Slot::Miss
        } else if left.len() == o.len() && left.iter().all(|(_, x)| matches!(x, Cow::Borrowed(_))) {
            Slot::Is(Cow::Borrowed(v))
        } else {
            Slot::Is(Cow::Owned(Value::Object(
                left.into_iter()
                    .map(|(k, x)| (k.to_string(), x.into_owned()))
                    .collect(),
            )))
        }
    }
}

// --- columns -------------------------------------------------------------------------------------------------------

#[derive(Clone, Copy, PartialEq, Debug)]
enum Mode {
    /// name=value, on the line
    Named,
    /// a cell
    Cell,
    /// a cell: the variable part of a text whose beginning and end are in the header
    Part,
    /// a common value, in the header
    Common,
    /// made of other values, in the header
    Model,
    /// in an object written on the line
    Inside,
}

/// A value a model cites: a text, a number as it is written, or the key of a row.
#[derive(Clone, Copy)]
enum Cited<'a> {
    Text(&'a str),
    Number(&'a Number),
    Key(&'a str),
}

impl<'a> Cited<'a> {
    fn of(v: &Slot<'a>) -> Option<Cited<'a>> {
        match v {
            Slot::Is(Cow::Borrowed(Value::String(s))) => Some(Cited::Text(s)),
            Slot::Is(Cow::Borrowed(Value::Number(n))) => Some(Cited::Number(n)),
            _ => None,
        }
    }

    fn text(self) -> &'a str {
        match self {
            Cited::Text(s) | Cited::Key(s) => s,
            Cited::Number(n) => n.as_str(),
        }
    }

    /// Is it the same value? `{key}` alone is an integer if the key is one.
    fn is(self, v: &Value) -> bool {
        match (self, v) {
            (Cited::Key(k), Value::Number(n)) => integer_key(k) && n.as_str() == k,
            (Cited::Key(k), Value::String(s)) => !integer_key(k) && s == k,
            (Cited::Text(t), Value::String(s)) => s == t,
            (Cited::Number(m), Value::Number(n)) => m == n,
            _ => false,
        }
    }
}

/// What a rule gives to a row.
enum Given<'a> {
    Same(Cited<'a>),
    Text(String),
}

impl Given<'_> {
    fn is(&self, v: &Slot<'_>) -> bool {
        match (self, v) {
            (Given::Same(c), Slot::Is(v)) => c.is(v),
            (Given::Text(t), Slot::Is(v)) => v.as_str() == Some(t),
            _ => false,
        }
    }
}

/// A field of a table. An object written as columns has its own fields in `kids`.
struct Col<'a> {
    path: Path<'a>,
    /// The rows where its object exists.
    alive: Rc<Vec<usize>>,
    /// Its values, as they are in the document.
    raw: ByRow<&'a Value>,
    /// The same without child lists.
    vals: ByRow<Slot<'a>>,
    cells: ByRow<String>,
    kids: Option<Group<'a>>,
    solid: Vec<usize>,
    mode: Mode,
    rule: Option<String>,
    /// What its model gives.
    given: ByRow<Given<'a>>,
    price: usize,
    cited: bool,
}

/// The fields of an object.
#[derive(Default)]
struct Group<'a> {
    list: Vec<usize>,
    by: HashMap<&'a str, usize>,
}

/// A value the models of a table may cite: a field of the row, its key, or the same of the parent row.
#[derive(Clone)]
struct Ref<'a> {
    name: String,
    col: Option<usize>,
    vals: Rc<ByRow<Cited<'a>>>,
}

/// A rule is true for at least three rows of four.
fn holds(n: usize, c: &Col) -> bool {
    4 * n >= 3 * c.alive.len()
}

impl<'a> Col<'a> {
    fn name(&self) -> String {
        name(self.path[self.path.len() - 1])
    }

    fn rule_cost(&self, text: &str) -> usize {
        cost_word(&format!("{}={text}", path(&self.path)))
    }

    /// Prepares a field that is not written as columns of its own.
    fn leaf(&mut self, section: &Section<'a>) {
        self.kids = None;
        self.vals.clear();
        for &(i, v) in &self.raw {
            match section.strip(v, &mut self.path) {
                Slot::Miss => {}
                v => self.vals.push((i, v)),
            }
        }
        self.write_cells();
    }

    fn write_cells(&mut self) {
        let inside = self.path.len() > 1;
        let text = |(i, v): &(usize, Slot)| {
            if let Slot::Is(v) = v {
                Some((*i, cell(v, inside)))
            } else {
                None
            }
        };
        self.cells = self.vals.iter().filter_map(text).collect();
    }

    /// The cheapest way to write the field, without a model. kinds: 0, named on each line; 1, or a column; 2, or once in
    /// the header, if all the rows have the same value (with exceptions, a small model answers the exception for all of
    /// them); 3, or a column without its common beginning and end.
    fn choose(&mut self, kinds: usize) {
        let (name, inside, n) = (self.name(), self.path.len() > 1, self.cells.len());
        let total: usize = self.cells.iter().map(|(_, x)| cost_word(x)).sum();
        let gaps = self.alive.len() - n;
        self.mode = Mode::Named;
        self.rule = None;
        self.price = cost_word(&format!("{name}=")) * n + total;
        let column = cost_word(&name) + gaps;
        if kinds > 0 && column + total <= self.price {
            self.mode = Mode::Cell;
            self.price = column + total;
        }
        if kinds > 1 && n == self.alive.len() && n > 1 {
            if let Some(text) = self.common() {
                let p = self.rule_cost(&text);
                if p <= self.price {
                    self.mode = Mode::Common;
                    self.price = p;
                    self.rule = Some(text);
                }
            }
        }
        if kinds > 2 && n > 2 && 2 * n > self.alive.len() {
            let texts: Option<Vec<&str>> = self
                .vals
                .iter()
                .map(|(_, v)| {
                    if let Slot::Is(v) = v {
                        v.as_str()
                    } else {
                        None
                    }
                })
                .collect();
            let Some(texts) = texts else { return };
            let (pre, post) = affix(&texts);
            let cores: Vec<&str> = texts.iter().map(|v| &v[pre..v.len() - post]).collect();
            if cores.iter().any(|x| x.is_empty()) {
                return;
            }
            let text = rule(&format!(
                "{}{{}}{}",
                escape(&texts[0][..pre]),
                escape(&texts[0][texts[0].len() - post..])
            ));
            let cells: ByRow<String> = self
                .vals
                .iter()
                .zip(cores)
                .map(|((i, _), x)| (*i, word(x, inside)))
                .collect();
            let p = column
                + self.rule_cost(&text)
                + cells.iter().map(|(_, x)| cost_word(x)).sum::<usize>();
            if p < self.price {
                self.mode = Mode::Part;
                self.price = p;
                self.rule = Some(text);
                self.cells = cells;
            }
        }
    }

    /// The text of the value all the rows have.
    fn common(&self) -> Option<String> {
        let mut vals = self
            .vals
            .iter()
            .map(|(_, v)| if let Slot::Is(v) = v { Some(v) } else { None });
        let v = vals.next()??;
        if !vals.all(|x| x == Some(v)) || v.as_object().is_some_and(Object::is_empty) {
            return None;
        }
        Some(v.as_str().map_or_else(|| inline(v), |s| rule(&escape(s))))
    }

    /// Cost of the lines that contradict a model.
    fn exceptions(&self, given: &[(usize, Given)]) -> usize {
        let named = cost_word(&format!("{}=", self.name()));
        let differ = |i: usize| {
            !at(given, i)
                .zip(at(&self.vals, i))
                .is_some_and(|(g, v)| g.is(v))
        };
        self.cells
            .iter()
            .filter(|(i, _)| differ(*i))
            .map(|(_, x)| named + cost_word(x))
            .sum::<usize>()
            + given
                .iter()
                .filter(|(i, _)| at(&self.vals, *i).is_none())
                .count()
                * (named + 1)
    }
}

/// Length of the beginning and of the end all the texts share, never cut inside a word (12px: two words).
fn affix(texts: &[&str]) -> (usize, usize) {
    let in_word = |c: &char| *c > '\x7f' || c.is_ascii_alphanumeric();
    let (Some(low), Some(high)) = (texts.iter().min(), texts.iter().max()) else {
        return (0, 0);
    };
    let short = texts.iter().map(|v| v.chars().count()).min().unwrap_or(0);
    let mut pre: Vec<char> = low
        .chars()
        .zip(high.chars())
        .take(short)
        .take_while(|(a, b)| a == b)
        .map(|(a, _)| a)
        .collect();
    while pre.last().is_some_and(in_word) {
        pre.pop();
    }
    let (mut ends, mut post) = (
        texts.iter().map(|v| v.chars().rev()).collect::<Vec<_>>(),
        Vec::new(),
    );
    let before = loop {
        let next: Vec<Option<char>> = ends.iter_mut().map(Iterator::next).collect();
        match next[0] {
            Some(c) if pre.len() + post.len() < short && next.iter().all(|x| *x == next[0]) => {
                post.push(c)
            }
            _ => break next,
        }
    };
    let digit = |c: Option<char>| c.is_some_and(|c| c.is_ascii_digit());
    let mut j = post.len();
    while j > 0 && in_word(&post[j - 1]) {
        let after_number = if j < post.len() {
            digit(Some(post[j]))
        } else {
            before.iter().all(|c| digit(*c))
        };
        if post[j - 1].is_ascii_alphabetic() && after_number {
            break; // everywhere a unit right after a number, like 12px or 00Z
        }
        j -= 1;
    }
    (
        pre.iter().map(|c| c.len_utf8()).sum(),
        post[..j].iter().map(|c| c.len_utf8()).sum(),
    )
}

/// A field written with other values of its row.
struct Model<'a> {
    right: usize,
    rule: String,
    given: ByRow<Given<'a>>,
    cited: Vec<usize>,
}

enum Bit<'a, 'r> {
    Text(&'a str),
    Ref(&'r Ref<'a>),
}

fn model<'a>(c: usize, cols: &[Col<'a>], refs: &[Ref<'a>]) -> Option<Model<'a>> {
    let col = &cols[c];
    let long = |x: &str| x.chars().nth(1).is_some();
    let texts: ByRow<&'a str> = col
        .vals
        .iter()
        .filter_map(|(i, v)| Cited::of(v).map(|v| (*i, v.text())))
        .filter(|(_, x)| long(x))
        .collect();
    if texts.len() < 2 || !holds(texts.len(), col) {
        return None;
    }
    let some: Vec<_> = texts.iter().step_by((texts.len() / 16).max(1)).collect();
    let (mut best, mut tried): (Option<Model>, Vec<usize>) = (None, Vec::new());
    for (p, s) in [texts[0], texts[texts.len() / 2], texts[texts.len() - 1]] {
        if tried.contains(&p) {
            continue;
        }
        tried.push(p);
        let mut found: Vec<(&Ref, &str)> = Vec::new();
        for r in refs {
            let usable = r
                .col
                .map_or(true, |k| k != c && cols[k].mode != Mode::Model);
            if let Some(x) = at(&r.vals, p)
                .map(|v| v.text())
                .filter(|x| usable && long(x) && s.contains(x))
            {
                found.push((r, x));
            }
        }
        found.sort_by_key(|(_, x)| Reverse(x.chars().count()));
        let mut here: Vec<(&Ref, &str)> = Vec::new();
        for (r, x) in found {
            let cites = |(i, t): &&&(usize, &str)| {
                at(&r.vals, *i).is_some_and(|y| !y.text().is_empty() && t.contains(y.text()))
            };
            if here.iter().all(|(_, y)| *y != x)
                && 2 * some.iter().filter(cites).count() >= some.len()
            {
                here.push((r, x));
                if here.len() == 4 {
                    break;
                }
            }
        }
        for once in [true, false] {
            let mut bits = vec![Bit::Text(s)]; // each cited value in one place, then everywhere
            for (r, x) in &here {
                let (mut out, mut done) = (Vec::new(), false);
                for bit in bits {
                    match bit {
                        Bit::Text(t) if t.contains(x) && !(done && once) => {
                            done = true;
                            for (k, b) in t.splitn(if once { 2 } else { usize::MAX }, x).enumerate()
                            {
                                out.extend((k > 0).then_some(Bit::Ref(r)));
                                out.extend((!b.is_empty()).then_some(Bit::Text(b)));
                            }
                        }
                        _ => out.push(bit),
                    }
                }
                bits = out;
            }
            let used: Vec<&Ref> = bits
                .iter()
                .filter_map(|b| if let Bit::Ref(r) = b { Some(*r) } else { None })
                .collect();
            if used.is_empty() || used.len() > MAX_REFS {
                continue;
            }
            let Some(Slot::Is(v)) = at(&col.vals, p) else {
                continue;
            };
            let alias = bits.len() == 1 && at(&used[0].vals, p).is_some_and(|x| x.is(v));
            if !alias && v.as_str().is_none() {
                continue;
            }
            let mut given = Vec::new();
            for &i in col.alive.iter() {
                if alias {
                    given.extend(at(&used[0].vals, i).map(|x| (i, Given::Same(*x))));
                    continue;
                }
                let text: Option<String> = bits
                    .iter()
                    .map(|b| match b {
                        Bit::Text(t) => Some(*t),
                        Bit::Ref(r) => at(&r.vals, i).map(|x| x.text()),
                    })
                    .collect();
                given.extend(text.map(|t| (i, Given::Text(t))));
            }
            let right = given
                .iter()
                .filter(|(i, g)| at(&col.vals, *i).is_some_and(|v| g.is(v)))
                .count();
            if holds(right, col) && best.as_ref().map_or(true, |b| right > b.right) {
                let text: String = bits
                    .iter()
                    .map(|b| match b {
                        Bit::Text(t) => escape(t),
                        Bit::Ref(r) => format!("{{{}}}", r.name),
                    })
                    .collect();
                let rule = match (alias, bits.len()) {
                    (true, _) => text,
                    (_, 1) => quoted(&text),
                    _ => rule(&text),
                };
                best = Some(Model {
                    right,
                    rule,
                    given,
                    cited: used.iter().filter_map(|r| r.col).collect(),
                });
            }
        }
    }
    best
}

impl<'a> Section<'a> {
    /// The fields of a series of objects. An object there on at least half of the rows, almost always with the same
    /// fields, is written as columns.
    fn fields(
        &self,
        objs: &[(usize, &'a Object)],
        above: &Path<'a>,
        cols: &mut Vec<Col<'a>>,
        flat: &mut Vec<usize>,
    ) -> Group<'a> {
        let mut found: Vec<(&str, ByRow<&Value>)> = Vec::new();
        let mut by: HashMap<&str, usize> = HashMap::new();
        for &(i, o) in objs {
            for (k, v) in o.iter() {
                let n = *by.entry(k).or_insert(found.len());
                if n == found.len() {
                    found.push((k, Vec::new()));
                }
                found[n].1.push((i, v));
            }
        }
        let alive = Rc::new(objs.iter().map(|(i, _)| *i).collect::<Vec<_>>());
        let mut out = Group::default();
        for (k, raw) in found {
            let c = cols.len();
            out.list.push(c);
            out.by.insert(k, c);
            let subs: Vec<(usize, &Object)> = raw
                .iter()
                .filter_map(|(i, v)| filled(v).map(|o| (*i, o)))
                .collect();
            let split = objs.len() > 1
                && 2 * subs.len() >= objs.len()
                && raw
                    .iter()
                    .all(|(_, v)| **v == Value::Null || filled(v).is_some())
                && !raw.iter().any(|(_, v)| kind(v).is_some())
                && alike(subs.iter().map(|(_, o)| *o));
            let path: Path = above.iter().copied().chain([k]).collect();
            cols.push(Col {
                path: path.clone(),
                alive: alive.clone(),
                raw,
                vals: Vec::new(),
                cells: Vec::new(),
                kids: None,
                solid: Vec::new(),
                mode: Mode::Named,
                rule: None,
                given: Vec::new(),
                price: 0,
                cited: false,
            });
            if split {
                let kids = self.fields(&subs, &path, cols, flat);
                cols[c].kids = Some(kids);
            } else {
                cols[c].leaf(self);
                flat.push(c);
            }
        }
        out
    }

    /// What the models of a table may cite: its own values, then those of the parent row.
    fn refs(&self, t: usize, own: &[Ref<'a>]) -> Vec<Ref<'a>> {
        let (table, mut refs) = (&self.tables[t], own.to_vec());
        if let [Some(up)] = table.parents[..] {
            for r in &self.tables[up].refs {
                let here = table
                    .ups
                    .iter()
                    .enumerate()
                    .filter_map(|(i, row)| at(&r.vals, *row).map(|v| (i, *v)));
                refs.push(Ref {
                    name: format!("^{}", r.name),
                    col: None,
                    vals: Rc::new(here.collect()),
                });
            }
        }
        refs.retain(|r| r.vals.iter().any(|(_, v)| v.text() != r.vals[0].1.text()));
        refs
    }

    /// The columns of a table, and the cheapest way to write each of them.
    fn columns(&mut self, t: usize) {
        let table = &self.tables[t];
        let (list, names) = (table.kind == Kind::List, self.level == Level::Names);
        let kinds = [0, 2, 3][self.level as usize];
        let (mut cols, mut flat) = (Vec::new(), Vec::new());
        let objs: Vec<(usize, &Object)> = table.rows.iter().copied().enumerate().collect();
        let top = self.fields(&objs, &Vec::new(), &mut cols, &mut flat);
        for &c in &flat {
            cols[c].choose(kinds);
        }
        let some: Vec<usize> = flat
            .into_iter()
            .filter(|&c| !names || cols[c].path.len() == 1)
            .collect(); // « names »: nothing in the objects
        let mut own = Vec::new();
        for &c in &some {
            let col: &Col = &cols[c];
            if col.mode != Mode::Common && (list || col.path != ["key"]) {
                let vals = col
                    .vals
                    .iter()
                    .filter_map(|(i, v)| Cited::of(v).map(|v| (*i, v)))
                    .collect();
                own.push(Ref {
                    name: path(&col.path),
                    col: Some(c),
                    vals: Rc::new(vals),
                });
            }
        }
        if !list {
            let vals = table
                .keys
                .iter()
                .map(|k| Cited::Key(k))
                .enumerate()
                .collect();
            own.push(Ref {
                name: "key".to_string(),
                col: None,
                vals: Rc::new(vals),
            });
        }
        if table.rows.len() > 1 && !table.whole {
            let refs = self.refs(t, &own);
            for &c in some.iter().rev() {
                let Some(m) = (if cols[c].cited {
                    None
                } else {
                    model(c, &cols, &refs)
                }) else {
                    continue;
                };
                let p = cols[c].rule_cost(&m.rule) + cols[c].exceptions(&m.given);
                if p < cols[c].price {
                    let col = &mut cols[c];
                    if col.mode == Mode::Part {
                        col.write_cells();
                    }
                    col.mode = Mode::Model;
                    col.price = p;
                    col.rule = Some(m.rule);
                    col.given = m.given;
                    for r in m.cited {
                        cols[r].cited = true;
                    }
                }
            }
        }
        if names {
            let mut few = usize::from(!list); // three cells at most (the key counts), of simple fields
            for &c in &some {
                let simple = |(_, v): &(usize, Slot)| matches!(v, Slot::Is(v) if !matches!(**v, Value::Array(_) | Value::Object(_)));
                if few < FEW && cols[c].mode == Mode::Named && cols[c].vals.iter().all(simple) {
                    cols[c].choose(1);
                    few += usize::from(cols[c].mode == Mode::Cell);
                }
            }
        }
        let solid = self.settle(&mut cols, &top, if names { 0 } else { 2 });
        own.retain(|r| {
            r.col.map_or(true, |c| {
                !matches!(cols[c].mode, Mode::Model | Mode::Inside)
            })
        });
        let table = &mut self.tables[t];
        (table.cols, table.top, table.solid, table.refs) = (cols, top, solid, own);
    }

    /// Decides which objects are written as columns; gives the fields that have a place in the header.
    fn settle(&self, cols: &mut Vec<Col<'a>>, group: &Group<'a>, kinds: usize) -> Vec<usize> {
        for &c in &group.list {
            let Some(kids) = cols[c].kids.take() else {
                continue;
            };
            let mut solid = self.settle(cols, &kids, kinds);
            if solid.is_empty() {
                solid = kids
                    .list
                    .iter()
                    .copied()
                    .filter(|&k| cols[k].cited)
                    .collect(); // a cited field stays visible on the line
                for &k in &solid {
                    cols[k].mode = Mode::Cell;
                }
            }
            if solid.is_empty() {
                for &k in &kids.list {
                    cols[k].mode = Mode::Inside;
                }
                cols[c].leaf(self);
                cols[c].choose(kinds);
            } else {
                let cell = solid
                    .iter()
                    .any(|&k| matches!(cols[k].mode, Mode::Cell | Mode::Part));
                cols[c].mode = if cell { Mode::Cell } else { Mode::Common };
                cols[c].solid = solid;
                cols[c].kids = Some(kids);
            }
        }
        group
            .list
            .iter()
            .copied()
            .filter(|&c| cols[c].mode != Mode::Named)
            .collect()
    }
}

// --- text ----------------------------------------------------------------------------------------------------------

/// Columns and rules of a header.
fn head(cols: &[Col], solid: &[usize], names: &mut Vec<String>, rules: &mut Vec<String>) {
    for c in solid.iter().map(|&c| &cols[c]) {
        if c.kids.is_some() {
            let mut inner = Vec::new();
            head(cols, &c.solid, &mut inner, rules);
            if !inner.is_empty() {
                names.push(format!("{}{{{}}}", c.name(), inner.join(" ")));
            }
        } else if matches!(c.mode, Mode::Cell | Mode::Part) {
            names.push(c.name());
        }
        if let Some(text) = &c.rule {
            rules.push(format!("{}={text}", path(&c.path)));
        }
    }
}

/// Cells, then `name=value`, of the object of row `i`.
fn row(cols: &[Col], group: &Group, solid: &[usize], o: &Object, i: usize) -> Vec<String> {
    let (mut cells, mut named) = (Vec::new(), Vec::new());
    for c in solid.iter().map(|&c| &cols[c]) {
        if let Some(kids) = &c.kids {
            let v = at(&c.raw, i);
            let gone = if v.is_some() { "null" } else { "-" };
            let inner = v
                .and_then(|v| filled(v))
                .map(|x| row(cols, kids, &c.solid, x, i));
            match (c.mode, inner) {
                (Mode::Cell, Some(x)) => cells.push(format!("{{{}}}", x.join(" "))),
                (Mode::Cell, None) => cells.push(gone.to_string()),
                (_, Some(x)) => named.extend(x.into_iter().map(|w| format!("{}.{w}", c.name()))),
                (_, None) => named.push(format!("{}={gone}", c.name())),
            }
        } else if matches!(c.mode, Mode::Cell | Mode::Part) {
            cells.push(at(&c.cells, i).cloned().unwrap_or_else(|| "-".to_string()));
        } else if c.mode == Mode::Model {
            match (at(&c.vals, i), at(&c.given, i)) {
                (None, None) | (Some(Slot::Kid), _) => {}
                (None, Some(_)) => named.push(format!("{}=-", c.name())),
                (Some(v), Some(g)) if g.is(v) => {}
                _ => named.extend(at(&c.cells, i).map(|x| format!("{}={x}", c.name()))),
            }
        }
    }
    if solid.len() < group.list.len() {
        for c in o.keys().filter_map(|k| group.by.get(k)).map(|&c| &cols[c]) {
            if c.mode == Mode::Named {
                named.extend(at(&c.cells, i).map(|x| format!("{}={x}", c.name())));
            }
        }
    }
    cells.extend(named);
    cells
}

/// The name of a table at the start of a line, in quotes if it begins like `@end`: a text cut there would look whole.
fn title(p: &[&str]) -> String {
    let text = path(p);
    if !text.starts_with("end") {
        return text;
    }
    let (first, rest) = text.split_at(text.find('.').unwrap_or(text.len()));
    format!("\"{first}\"{rest}")
}

/// A root table and its child lists: the headers, then the rows.
fn section(root: Path, value: &Value, kind: Kind, level: Level, lines: &mut Vec<String>) {
    let mut s = Section {
        level,
        tables: Vec::new(),
        at: HashMap::new(),
        order: Vec::new(),
    };
    s.add(root, value, kind, None, 0, 0);
    for t in 0..s.tables.len() {
        s.columns(t);
        let table = &s.tables[t];
        let size = match table.kind {
            Kind::List => format!("[{}]", table.rows.len()),
            Kind::Map => format!("{{{}}}", table.count),
            Kind::Lists => format!("{{{}}}[{}]", table.count, table.rows.len()),
        };
        let mut line = format!("@{}{size}", title(&table.path));
        if table.parents != [None] {
            let above = table.parents.iter().map(|up| match up {
                None => ".".to_string(),
                Some(u) if s.tables[*u].path.is_empty() => "@".to_string(),
                Some(u) => path(&s.tables[*u].path),
            });
            line = format!("{line}^{}", above.collect::<Vec<_>>().join(","));
        }
        let (mut names, mut rules) = (Vec::new(), Vec::new());
        head(&table.cols, &table.solid, &mut names, &mut rules);
        if table.kind != Kind::List {
            names.insert(0, "key".to_string());
        }
        for w in rules.iter().chain(&names) {
            line.push(' ');
            line.push_str(w);
        }
        lines.push(line);
    }
    for p in &s.order {
        let t = &s.tables[p.table];
        let mut words = row(&t.cols, &t.top, &t.solid, t.rows[p.row], p.row);
        if t.kind != Kind::List {
            words.insert(0, word(t.keys[p.row], false));
        }
        let mut line = " ".repeat(p.depth);
        if p.up.is_some_and(|u| s.tables[u].kids.len() > 1) {
            line.push_str(&path(&t.path));
            line.push_str("> ");
        }
        line.push_str(if words.is_empty() { "." } else { "" });
        line.push_str(&words.join(" "));
        lines.push(line);
    }
}

/// The root: its tables (also those inside nested objects) and its plain fields.
fn split_root<'a>(
    o: &'a Object,
    above: &Path<'a>,
    roots: &mut Vec<(Path<'a>, &'a Value, Kind)>,
) -> Vec<(&'a str, Cow<'a, Value>)> {
    let mut rest = Vec::new();
    for (k, v) in o.iter() {
        let path: Path = above.iter().copied().chain([k]).collect();
        if let Some(kind) = kind(v) {
            roots.push((path, v, kind));
        } else if let Some(x) = filled(v) {
            let n = roots.len();
            let left = split_root(x, &path, roots);
            if roots.len() == n {
                rest.push((k, Cow::Borrowed(v)));
            } else if !left.is_empty() {
                let left = left
                    .into_iter()
                    .map(|(k, v)| (k.to_string(), v.into_owned()))
                    .collect();
                rest.push((k, Cow::Owned(Value::Object(left))));
            }
        } else {
            rest.push((k, Cow::Borrowed(v)));
        }
    }
    rest
}

pub(crate) fn encode(data: &Value, level: Level) -> Result<String, Error> {
    check(data, 1)?;
    let (mut lines, mut roots) = (Vec::new(), Vec::new());
    if let Some(kind) = kind(data) {
        roots.push((Vec::new(), data, kind));
    } else if let Some(o) = filled(data) {
        let rest = split_root(o, &Vec::new(), &mut roots);
        if !rest.is_empty() {
            let words: Vec<String> = rest
                .iter()
                .map(|(k, v)| format!("{}={}", name(k), cell(v, false)))
                .collect();
            lines.push(format!("@ {}", words.join(" ")));
        }
    } else {
        return Ok(format!("@= {}", inline(data)));
    }
    for (path, v, kind) in roots {
        section(path, v, kind, level, &mut lines);
    }
    Ok(lines.join("\n"))
}
