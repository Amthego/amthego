//! What to tell a model that reads a tree.

use crate::decode::{is_root, read_head, Paths, Piece};
use crate::encode::encode;
use crate::text::{inline, name, SPACES};
use crate::{Error, Level, Value};
use std::collections::HashSet;

const DEMO: &str = concat!(
    r#"{"status":"open","orders":[{"id":"o1","client":"Anne Roy","total":12.5,"ship":{"city":"Laval","zip":"H7A"},"currency":"CAD","#,
    r#""url":"https://x.io/o/o1","lines":[{"sku":"A7","qty":2},{"sku":"B1","qty":1}]},"#,
    r#"{"id":"o2","client":"Cote","total":8,"ship":{"city":"Levis","zip":"G6V"},"currency":"CAD","note":"gift","url":"https://x.io/o/o2"},"#,
    r#"{"id":"o3","client":"Morin","total":4,"currency":"CAD","url":"https://x.io/o/o3","lines":[{"sku":"A7","qty":9}]},"#,
    r#"{"id":"o4","client":"Gagnon","total":31,"ship":{"city":"Gaspe","zip":"G4X"},"currency":"CAD","url":"https://x.io/o/o4"}]}"#
);

const GUIDE: [(&str, &str); 15] = [
    ("", "AMTHE tree, same content as JSON:"),
    ("root", "`@ a=1`: document fields."),
    (
        "table",
        "`@name[N] a b`: N items, one per line, values in the order of columns a b.",
    ),
    ("missing", "`-`: no such field."),
    ("named", "`c=v` on a line: one more field."),
    (
        "object",
        "`o{x y}`: object o with fields x y, also in `{ }` on the lines.",
    ),
    (
        "map",
        "`@name{N} key a`: N entries, each line starts with its key.",
    ),
    (
        "child",
        "`@name[N]^parent`: child list, indented under its parent.",
    ),
    ("tag", "`name>`: line of the list name."),
    (
        "except",
        "`c=v` on an `@` line: every item has it, unless its line says `c=...`.",
    ),
    ("model", "`{id}` there: the item's id."),
    ("parent", "`{^id}` there: the parent's id."),
    (
        "part",
        "`{}` there: what the line gives; answer with the whole text.",
    ),
    ("inline", "`[a b]`: list. `{x=1}`: object."),
    ("unknown", "`?`: unknown."),
];

/// The line with each quoted text emptied.
fn without_texts(line: &str) -> String {
    let (mut out, mut rest) = (String::new(), line);
    while let Some(i) = rest.find('"') {
        let (before, quoted) = rest.split_at(i);
        out.push_str(before);
        let mut escaped = false;
        let end = quoted[1..].find(|c| {
            let end = c == '"' && !escaped;
            escaped = c == '\\' && !escaped;
            end
        });
        match end {
            Some(n) => {
                out.push_str("\"\"");
                rest = &quoted[n + 2..];
            }
            None => {
                out.push('"');
                rest = &quoted[1..];
            }
        }
    }
    out + rest
}

/// Is the sign `c` alone, between a character of `before` and one of `after`?
fn alone(line: &str, c: char, before: &str, after: &str) -> bool {
    line.match_indices(c).any(|(i, _)| {
        line[..i]
            .chars()
            .next_back()
            .map_or(true, |x| before.contains(x))
            && line[i + 1..]
                .chars()
                .next()
                .map_or(true, |x| after.contains(x))
    })
}

/// Last name of each `name=` of a line.
fn last_names(line: &str) -> impl Iterator<Item = &str> {
    line.split(' ').filter_map(|w| {
        let n = w.find(['{', '}', '='])?;
        (n > 0 && w[n..].starts_with('=')).then(|| w[..n].rsplit('.').next().unwrap_or(""))
    })
}

/// The ways of writing of a text that have to be explained; the others are read better without an explanation.
fn features(text: &str) -> Result<HashSet<&'static str>, Error> {
    let (mut out, mut parents, mut given) = (HashSet::from([""]), HashSet::new(), HashSet::new());
    let mut paths = Paths::default();
    for (n, line) in text.split('\n').enumerate() {
        let row = !line.starts_with('@');
        let mut values = String::new();
        if !row && !is_root(line) && !line.starts_with("@=") {
            let (head, ups) = read_head(line.trim_matches(SPACES), n + 1, &mut paths)?;
            let ups: Vec<Vec<String>> = ups.into_iter().flatten().collect();
            let mut add = |name, yes: bool| out.extend(yes.then_some(name));
            add("object", head.cols.iter().any(|c| c.kids.is_some()));
            add("child", !ups.is_empty());
            add("tag", ups.iter().any(|p| parents.contains(p)));
            add("part", head.parts);
            for piece in head.models.iter().flat_map(|m| &m.gives.0) {
                if let Piece::Ref { up, .. } = piece {
                    add(if *up { "parent" } else { "model" }, true);
                }
            }
            parents.extend(ups);
            let common = head
                .common
                .iter()
                .map(|r| &r.path)
                .chain(head.models.iter().map(|r| &r.path));
            given.extend(common.filter_map(|p| p.last()).map(|k| name(k)).map(|k| {
                if k.starts_with('"') {
                    "\"\"".to_string()
                } else {
                    k
                }
            }));
            let whole = |v: &&Value| matches!(v, Value::Array(_) | Value::Object(_));
            values = head
                .common
                .iter()
                .map(|r| &r.gives.0)
                .filter(whole)
                .map(inline)
                .collect::<Vec<_>>()
                .join(" ");
        }
        let bare = without_texts(if row || is_root(line) || line.starts_with("@=") {
            line
        } else {
            &values
        });
        if row && alone(&bare, '-', " ={", " }") {
            out.insert("missing");
        }
        if row && last_names(&bare).any(|k| given.contains(k)) {
            out.insert("except");
        }
        if alone(&bare, '?', " =[{", "] }{") {
            out.insert("unknown");
        }
    }
    Ok(out)
}

pub(crate) fn guide(text: &str) -> Result<String, Error> {
    let used = features(text)?;
    Ok(GUIDE
        .iter()
        .filter(|(k, _)| used.contains(k))
        .map(|(_, x)| *x)
        .collect::<Vec<_>>()
        .join("\n"))
}

pub(crate) fn full() -> String {
    let rules = GUIDE.map(|(_, x)| x).join("\n");
    let tree = Value::parse(DEMO)
        .and_then(|v| encode(&v, Level::Columns))
        .unwrap_or_default();
    format!("{rules}\nExample, {DEMO} is written:\n{tree}")
}
