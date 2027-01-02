//! The Amthe tree, version 2: a JSON document in far fewer tokens, without loss.
//!
//! ```
//! use amthe_tree::{decode_to_json, encode_json, guide, Level};
//!
//! let json = r#"{"orders":[{"id":"o1","client":"Roy","url":"https://x.io/o1"},
//!                          {"id":"o2","client":"Cote","url":"https://x.io/o2"}]}"#;
//! let tree = encode_json(json, Level::Columns)?;
//! assert_eq!(tree, "@orders[2] url=https://x.io/{id} id client\no1 Roy\no2 Cote");
//! let prompt = format!("{}\n\n{tree}", guide(&tree)?); // what a model reads
//! assert_eq!(decode_to_json(&tree)?, r#"{"orders":[{"id":"o1","client":"Roy","url":"https://x.io/o1"},{"id":"o2","client":"Cote","url":"https://x.io/o2"}]}"#);
//! # Ok::<(), amthe_tree::Error>(())
//! ```
//!
//! Same text, same reading and same refusals as the Python, TypeScript, Go and Java SDKs: the five pass the same vectors.
//! Rules of the format: `docs/AMTHE_TREE_V2_SPEC_EN.md` in the repository. To sign or compare documents, use
//! [`Value::canonical`], never the text of a tree. No dependency, no `unsafe`.

#![forbid(unsafe_code)]

mod decode;
mod encode;
mod guide;
mod json;
mod text;

pub use json::{Number, Object, Value};

/// Levels of nesting of a document.
pub const MAX_DEPTH: usize = 100;
/// Digits of an integer.
pub const MAX_DIGITS: usize = 4300;
/// Characters the rules of a text may produce, unless `Options::max_expanded` says otherwise.
pub const MAX_EXPANDED: usize = 50_000_000;
/// Values a model `{...}` may cite.
pub const MAX_REFS: usize = 8;

/// How much is put in the headers.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub enum Level {
    /// Three cells at most, then every field named on its line, and a list on the line of its parent: for small models.
    Names,
    /// Every useful column, named once, and one table per child list.
    #[default]
    Columns,
    /// Common beginnings and ends too, `date=2026-01-{}T00:00:00Z`: the fewest tokens, harder to read.
    Max,
}

/// How a text is read.
#[derive(Clone, Copy, Debug)]
pub struct Options {
    /// Accepts a wrong number of rows, missing cells at the end of a line, and any width of indentation.
    pub lenient: bool,
    /// Characters the rules of the text may produce.
    pub max_expanded: usize,
    /// Demands the last line `@end`, `format!("{tree}\n@end")`: a text cut anywhere is then refused. This line may say the
    /// counts again, `@end orders=8 lines=21`: they are checked.
    pub end: bool,
}

impl Default for Options {
    fn default() -> Options {
        Options {
            lenient: false,
            max_expanded: MAX_EXPANDED,
            end: false,
        }
    }
}

/// Why a text or a document is refused.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Error(String);

impl Error {
    pub(crate) fn new(message: impl Into<String>) -> Error {
        Error(message.into())
    }
}

impl std::fmt::Display for Error {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(&self.0)
    }
}

impl std::error::Error for Error {}

/// Writes a document as a tree. `decode` gives exactly the same document back; the order of the fields of an object may
/// change, as in JSON.
pub fn encode(data: &Value, level: Level) -> Result<String, Error> {
    encode::encode(data, level)
}

/// Writes a JSON text as a tree.
pub fn encode_json(json: &str, level: Level) -> Result<String, Error> {
    encode(&Value::parse(json)?, level)
}

/// Reads a tree; any deviation from the rules is an error.
pub fn decode(text: &str) -> Result<Value, Error> {
    Ok(decode_with(text, Options::default())?.0)
}

/// Reads a tree: the document, and one warning for each deviation `Options::lenient` let through.
pub fn decode_with(text: &str, options: Options) -> Result<(Value, Vec<String>), Error> {
    decode::decode(text, options)
}

/// Reads a tree, and writes it as compact JSON.
pub fn decode_to_json(text: &str) -> Result<String, Error> {
    Ok(decode(text)?.to_json())
}

/// Is this text a tree of version 2? Its first line in `@` is enough to tell.
pub fn is_tree(text: &str) -> bool {
    decode::is_tree(text)
}

/// What to put before a tree a model will read: one sentence, and only the rules of this text that cannot be guessed.
pub fn guide(text: &str) -> Result<String, Error> {
    guide::guide(text)
}

/// Every rule, and an example: for a model that will write trees, or read many of them.
pub fn full_guide() -> String {
    guide::full()
}
