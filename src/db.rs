//! Connexion a la base du serveur (2026-12-22) : SQLite par defaut,
//! PostgreSQL avec la feature `postgres` (plusieurs serveurs sur plusieurs
//! machines, `docs/MULTI_SERVER_PLAN.md`).
//!
//! `AdnStore` ecrit son SQL une seule fois, dans le dialecte SQLite. Ici :
//! - SQLite : passe tel quel a rusqlite ;
//! - PostgreSQL : chaque requete est traduite (`pg::translate`) : `?N` en
//!   `$N`, types (`INTEGER` en `BIGINT`, `REAL`, `BLOB`), `INSERT OR IGNORE`,
//!   `INSERT OR REPLACE` (selon la cle primaire), `LIKE` (insensible a la
//!   casse, comme SQLite), `IS ?` (egalite qui accepte NULL), declencheurs.
//!   Les valeurs passent par les types de rusqlite (`Value`) : la meme
//!   conversion que SQLite a la lecture (un entier lu en `bool`, etc.).
//!
//! Transactions : `BEGIN` prend, en plus, un verrou consultatif PostgreSQL
//! (`pg_advisory_xact_lock`) : un seul ecrivain a la fois entre tous les
//! serveurs, comme le verrou d'ecriture de SQLite. Dans une transaction,
//! chaque requete est dans un point de sauvegarde : une erreur annule la
//! requete seule, pas la transaction (comme SQLite).
//!
//! Les erreurs restent des `rusqlite::Error` (`SqliteFailure` avec le code
//! SQLite equivalent : contrainte, occupe, erreur), pour ne rien changer aux
//! appelants.

use rusqlite::types::{FromSql, FromSqlError, ToSqlOutput, Value, ValueRef};
use rusqlite::ToSql;

pub type Result<T> = std::result::Result<T, rusqlite::Error>;

fn owned(v: ValueRef<'_>) -> Value {
    match v {
        ValueRef::Null => Value::Null,
        ValueRef::Integer(i) => Value::Integer(i),
        ValueRef::Real(f) => Value::Real(f),
        ValueRef::Text(t) => Value::Text(String::from_utf8_lossy(t).into_owned()),
        ValueRef::Blob(b) => Value::Blob(b.to_vec()),
    }
}

fn value_of<T: ToSql + ?Sized>(p: &T) -> Result<Value> {
    Ok(match p.to_sql()? {
        ToSqlOutput::Borrowed(v) => owned(v),
        ToSqlOutput::Owned(v) => v,
        _ => return Err(rusqlite::Error::InvalidQuery),
    })
}

/// Parametres d'une requete : les memes formes que rusqlite (`params![..]`,
/// `[a, b]`, `[]`, `&[&dyn ToSql]`), plus `Vec<Value>`.
pub trait Params {
    fn into_values(self) -> Result<Vec<Value>>;
}

impl Params for [&(dyn ToSql + Send + Sync); 0] {
    fn into_values(self) -> Result<Vec<Value>> {
        Ok(Vec::new())
    }
}

impl Params for () {
    fn into_values(self) -> Result<Vec<Value>> {
        Ok(Vec::new())
    }
}

impl Params for &[&dyn ToSql] {
    fn into_values(self) -> Result<Vec<Value>> {
        self.iter().map(|p| value_of(*p)).collect()
    }
}

impl Params for Vec<Value> {
    fn into_values(self) -> Result<Vec<Value>> {
        Ok(self)
    }
}

impl Params for &[Value] {
    fn into_values(self) -> Result<Vec<Value>> {
        Ok(self.to_vec())
    }
}

macro_rules! params_for_arrays {
    ($($N:literal)+) => {$(
        impl<T: ToSql + ?Sized> Params for &[&T; $N] {
            fn into_values(self) -> Result<Vec<Value>> {
                self.iter().map(|p| value_of(*p)).collect()
            }
        }
        impl<T: ToSql> Params for [T; $N] {
            fn into_values(self) -> Result<Vec<Value>> {
                self.iter().map(|p| value_of(p)).collect()
            }
        }
    )+};
}

params_for_arrays!(1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20 21 22 23 24 25 26 27 28 29 30 31 32);

/// Index d'une colonne : position ou nom.
pub trait ColIndex {
    fn index(&self, names: &[String]) -> Result<usize>;
}

impl ColIndex for usize {
    fn index(&self, names: &[String]) -> Result<usize> {
        if *self < names.len() {
            Ok(*self)
        } else {
            Err(rusqlite::Error::InvalidColumnIndex(*self))
        }
    }
}

impl ColIndex for &str {
    fn index(&self, names: &[String]) -> Result<usize> {
        names
            .iter()
            .position(|n| n.eq_ignore_ascii_case(self))
            .ok_or_else(|| rusqlite::Error::InvalidColumnName(self.to_string()))
    }
}

/// Une ligne de resultat (valeurs deja lues).
pub struct Row<'a> {
    vals: &'a [Value],
    names: &'a [String],
}

impl Row<'_> {
    pub fn get<I: ColIndex, T: FromSql>(&self, idx: I) -> Result<T> {
        let i = idx.index(self.names)?;
        let v = ValueRef::from(&self.vals[i]);
        T::column_result(v).map_err(|e| match e {
            FromSqlError::InvalidType => {
                rusqlite::Error::InvalidColumnType(i, self.names[i].clone(), v.data_type())
            }
            FromSqlError::OutOfRange(n) => rusqlite::Error::IntegralValueOutOfRange(i, n),
            other => rusqlite::Error::FromSqlConversionFailure(i, v.data_type(), Box::new(other)),
        })
    }

    pub fn get_ref<I: ColIndex>(&self, idx: I) -> Result<ValueRef<'_>> {
        let i = idx.index(self.names)?;
        Ok(ValueRef::from(&self.vals[i]))
    }
}

fn sqlite_rows(
    stmt: &mut rusqlite::Statement<'_>,
    vals: Vec<Value>,
) -> Result<(Vec<String>, Vec<Vec<Value>>)> {
    let names: Vec<String> = stmt.column_names().map(|s| s.to_string()).collect();
    let n = names.len();
    let mut rows = stmt.query(rusqlite::params_from_iter(vals.iter()))?;
    let mut out = Vec::new();
    while let Some(r) = rows.next()? {
        let mut v = Vec::with_capacity(n);
        for i in 0..n {
            v.push(owned(r.get_ref(i)?));
        }
        out.push(v);
    }
    Ok((names, out))
}

fn map_rows<T, F>(names: &[String], rows: &[Vec<Value>], mut f: F) -> Vec<Result<T>>
where
    F: FnMut(&Row<'_>) -> Result<T>,
{
    rows.iter().map(|vals| f(&Row { vals, names })).collect()
}

pub enum Conn {
    Sqlite(rusqlite::Connection),
    #[cfg(feature = "postgres")]
    Pg(pg::PgConn),
}

enum StmtInner<'c> {
    Sqlite(rusqlite::Statement<'c>),
    SqliteCached(rusqlite::CachedStatement<'c>),
    #[cfg(feature = "postgres")]
    Pg(&'c pg::PgConn, String),
}

pub struct Statement<'c> {
    inner: StmtInner<'c>,
}

impl Statement<'_> {
    fn rows<P: Params>(&mut self, params: P) -> Result<(Vec<String>, Vec<Vec<Value>>)> {
        let vals = params.into_values()?;
        match &mut self.inner {
            StmtInner::Sqlite(s) => sqlite_rows(s, vals),
            StmtInner::SqliteCached(s) => sqlite_rows(s, vals),
            #[cfg(feature = "postgres")]
            StmtInner::Pg(c, sql) => c.query(sql, vals),
        }
    }

    /// Toutes les lignes, lues d'avance, puis `f` sur chacune.
    pub fn query_map<P: Params, T, F>(
        &mut self,
        params: P,
        f: F,
    ) -> Result<std::vec::IntoIter<Result<T>>>
    where
        F: FnMut(&Row<'_>) -> Result<T>,
    {
        let (names, rows) = self.rows(params)?;
        Ok(map_rows(&names, &rows, f).into_iter())
    }

    pub fn query_row<P: Params, T, F>(&mut self, params: P, f: F) -> Result<T>
    where
        F: FnOnce(&Row<'_>) -> Result<T>,
    {
        let (names, rows) = self.rows(params)?;
        match rows.first() {
            Some(vals) => f(&Row {
                vals,
                names: &names,
            }),
            None => Err(rusqlite::Error::QueryReturnedNoRows),
        }
    }

    pub fn execute<P: Params>(&mut self, params: P) -> Result<usize> {
        let vals = params.into_values()?;
        match &mut self.inner {
            StmtInner::Sqlite(s) => s.execute(rusqlite::params_from_iter(vals.iter())),
            StmtInner::SqliteCached(s) => s.execute(rusqlite::params_from_iter(vals.iter())),
            #[cfg(feature = "postgres")]
            StmtInner::Pg(c, sql) => c.execute(sql, vals),
        }
    }
}

/// Ecritures de ce processus dans les tables dont les lectures sont gardees
/// en memoire (`AdnStore`, 2026-12-25) : regles, cles revoquees, arrets
/// d'urgence, registre. Chaque ecriture l'augmente ; une lecture gardee avant
/// n'est plus servie. Les ecritures des autres serveurs, elles, se voient a la
/// version tenue par un declencheur (`registry_version`).
static TOUCHED: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);

const WATCHED: [&str; 4] = [
    "adn_relations",
    "revoked_keys",
    "emergency_stops",
    "registry_version",
];

/// Toutes les ecritures de ce processus (2026-12-25) : une lecture faite
/// d'avance (`Conn::prefetch`) n'est plus servie apres l'une d'elles.
static WRITES: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);

pub fn writes() -> u64 {
    WRITES.load(std::sync::atomic::Ordering::SeqCst)
}

pub fn touched() -> u64 {
    TOUCHED.load(std::sync::atomic::Ordering::SeqCst)
}

/// Note une ecriture eventuelle dans une table surveillee (prudent : tout
/// ce qui n'est pas une simple lecture compte).
fn touch(sql: &str) {
    let t = sql.trim_start();
    if t.len() >= 6 && t[..6].eq_ignore_ascii_case("select") {
        return;
    }
    WRITES.fetch_add(1, std::sync::atomic::Ordering::SeqCst);
    let low = sql.to_ascii_lowercase();
    if WATCHED.iter().any(|w| low.contains(w)) {
        TOUCHED.fetch_add(1, std::sync::atomic::Ordering::SeqCst);
    }
}

pub struct Transaction<'c> {
    conn: &'c Conn,
    done: bool,
}

impl Transaction<'_> {
    pub fn commit(mut self) -> Result<()> {
        self.done = true;
        self.conn.execute_batch("COMMIT")
    }
}

impl std::ops::Deref for Transaction<'_> {
    type Target = Conn;
    fn deref(&self) -> &Conn {
        self.conn
    }
}

impl Drop for Transaction<'_> {
    fn drop(&mut self) {
        if !self.done {
            let _ = self.conn.execute_batch("ROLLBACK");
        }
    }
}

static NO_TEST_HOOK: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);

/// Le serveur (main.rs) l'appelle au demarrage : AMTHE_TEST_PG_URL ne vaut
/// que pour les tests de la bibliotheque, jamais pour un vrai serveur.
pub fn disable_test_database() {
    NO_TEST_HOOK.store(true, std::sync::atomic::Ordering::SeqCst);
}

#[cfg(feature = "postgres")]
fn test_pg_url() -> Option<String> {
    if NO_TEST_HOOK.load(std::sync::atomic::Ordering::SeqCst) {
        return None;
    }
    std::env::var("AMTHE_TEST_PG_URL")
        .ok()
        .filter(|u| !u.trim().is_empty())
}

/// `postgres://` ou `postgresql://`.
pub fn is_postgres_url(location: &str) -> bool {
    let l = location.trim_start().to_ascii_lowercase();
    l.starts_with("postgres://") || l.starts_with("postgresql://")
}

impl Conn {
    /// Chemin SQLite (ou ":memory:"), ou URL PostgreSQL.
    pub fn open(location: &str) -> Result<Conn> {
        if is_postgres_url(location) {
            // AMTHE_DATABASE_SCHEMA : un schema a soi dans une base partagee
            // (cree s'il manque).
            #[cfg(feature = "postgres")]
            return Ok(Conn::Pg(pg::PgConn::connect(
                location,
                std::env::var("AMTHE_DATABASE_SCHEMA")
                    .ok()
                    .map(|s| s.trim().to_string())
                    .filter(|s| !s.is_empty()),
            )?));
            #[cfg(not(feature = "postgres"))]
            return Err(rusqlite::Error::InvalidParameterName(
                "base PostgreSQL demandee, mais ce binaire est compile sans la feature `postgres`"
                    .into(),
            ));
        }
        // Tests contre PostgreSQL (feature `postgres` seulement) :
        // AMTHE_TEST_PG_URL fait ouvrir chaque base SQLite des tests comme un
        // schema PostgreSQL propre a son chemin (":memory:" : un schema neuf).
        #[cfg(feature = "postgres")]
        if let Some(url) = test_pg_url() {
            return Ok(Conn::Pg(pg::PgConn::connect(
                &url,
                Some(pg::test_schema_for(location)),
            )?));
        }
        Ok(Conn::Sqlite(rusqlite::Connection::open(location)?))
    }

    pub fn from_sqlite(c: rusqlite::Connection) -> Conn {
        Conn::Sqlite(c)
    }

    pub fn is_postgres(&self) -> bool {
        !matches!(self, Conn::Sqlite(_))
    }

    /// La connexion SQLite, pour ce qui n'existe qu'en SQLite (`VACUUM INTO`).
    pub fn sqlite(&self) -> Option<&rusqlite::Connection> {
        match self {
            Conn::Sqlite(c) => Some(c),
            #[cfg(feature = "postgres")]
            _ => None,
        }
    }

    pub fn execute<P: Params>(&self, sql: &str, params: P) -> Result<usize> {
        touch(sql);
        let vals = params.into_values()?;
        match self {
            Conn::Sqlite(c) => c.execute(sql, rusqlite::params_from_iter(vals.iter())),
            #[cfg(feature = "postgres")]
            Conn::Pg(c) => c.execute(sql, vals),
        }
    }

    /// Ecriture dont l'appelant n'attend pas le resultat (2026-12-25). En
    /// SQLite : executee tout de suite. En PostgreSQL, dans une transaction :
    /// envoyee avec la requete suivante ou avec le COMMIT, dans le meme envoi
    /// (un aller et retour de moins, verrou d'ecriture tenu). Son echec annule
    /// toute la transaction : le COMMIT echoue, rien n'est ecrit. Hors
    /// transaction : executee tout de suite.
    pub fn execute_deferred<P: Params>(&self, sql: &str, params: P) -> Result<()> {
        touch(sql);
        let vals = params.into_values()?;
        match self {
            Conn::Sqlite(c) => c
                .execute(sql, rusqlite::params_from_iter(vals.iter()))
                .map(|_| ()),
            #[cfg(feature = "postgres")]
            Conn::Pg(c) => c.execute_deferred(sql, vals),
        }
    }

    /// Lectures faites d'avance, toutes d'un seul envoi (2026-12-25,
    /// PostgreSQL ; rien en SQLite). La meme requete, avec les memes
    /// valeurs, hors transaction, recoit ensuite ce resultat une fois, dans
    /// les 100 ms et si ce processus n'a rien ecrit entre-temps ; sinon elle
    /// est lue dans la base comme avant. Une erreur ici est sans effet.
    pub fn prefetch(&self, queries: Vec<(&'static str, Vec<Value>)>) {
        match self {
            Conn::Sqlite(_) => {
                let _ = queries;
            }
            #[cfg(feature = "postgres")]
            Conn::Pg(c) => c.prefetch(queries),
        }
    }

    pub fn execute_batch(&self, sql: &str) -> Result<()> {
        touch(sql);
        match self {
            Conn::Sqlite(c) => c.execute_batch(sql),
            #[cfg(feature = "postgres")]
            Conn::Pg(c) => c.batch(sql),
        }
    }

    pub fn query_row<P: Params, T, F>(&self, sql: &str, params: P, f: F) -> Result<T>
    where
        F: FnOnce(&Row<'_>) -> Result<T>,
    {
        self.prepare(sql)?.query_row(params, f)
    }

    pub fn prepare(&self, sql: &str) -> Result<Statement<'_>> {
        // Une ecriture preparee compte (prudent : meme si elle n'est pas executee).
        touch(sql);
        Ok(Statement {
            inner: match self {
                Conn::Sqlite(c) => StmtInner::Sqlite(c.prepare(sql)?),
                #[cfg(feature = "postgres")]
                Conn::Pg(c) => StmtInner::Pg(c, sql.to_string()),
            },
        })
    }

    pub fn prepare_cached(&self, sql: &str) -> Result<Statement<'_>> {
        // Une ecriture preparee compte (prudent : meme si elle n'est pas executee).
        touch(sql);
        Ok(Statement {
            inner: match self {
                Conn::Sqlite(c) => StmtInner::SqliteCached(c.prepare_cached(sql)?),
                #[cfg(feature = "postgres")]
                Conn::Pg(c) => StmtInner::Pg(c, sql.to_string()),
            },
        })
    }

    /// Transaction annulee si elle n'est pas validee (`commit`), comme
    /// `rusqlite::Connection::unchecked_transaction`.
    pub fn transaction(&self) -> Result<Transaction<'_>> {
        self.execute_batch("BEGIN DEFERRED")?;
        Ok(Transaction {
            conn: self,
            done: false,
        })
    }

    pub fn is_autocommit(&self) -> bool {
        match self {
            Conn::Sqlite(c) => c.is_autocommit(),
            #[cfg(feature = "postgres")]
            Conn::Pg(c) => !c.in_transaction(),
        }
    }

    pub fn last_insert_rowid(&self) -> i64 {
        match self {
            Conn::Sqlite(c) => c.last_insert_rowid(),
            #[cfg(feature = "postgres")]
            Conn::Pg(c) => c
                .query("SELECT lastval()", Vec::new())
                .ok()
                .and_then(|(_, rows)| rows.first().and_then(|r| r.first().cloned()))
                .and_then(|v| match v {
                    Value::Integer(i) => Some(i),
                    _ => None,
                })
                .unwrap_or(0),
        }
    }

    /// Script sans traduction (SQL propre a la base : declencheurs).
    pub fn execute_native(&self, sql: &str) -> Result<()> {
        touch(sql);
        match self {
            Conn::Sqlite(c) => c.execute_batch(sql),
            #[cfg(feature = "postgres")]
            Conn::Pg(c) => c.native(sql),
        }
    }

    /// Verrou du serveur sur la base, tenu tant que la connexion vit :
    /// exclusif (un seul serveur) ou partage (AMTHE_SHARED_DATABASE=1).
    /// PostgreSQL seulement (SQLite : fichier `<db>.server.lock`).
    #[cfg_attr(not(feature = "postgres"), allow(unused_variables))]
    pub fn try_server_lock(&self, shared: bool) -> Result<bool> {
        match self {
            Conn::Sqlite(_) => Err(rusqlite::Error::InvalidQuery),
            #[cfg(feature = "postgres")]
            Conn::Pg(c) => c.server_lock(shared),
        }
    }

    /// Le verrou du serveur est-il toujours a lui (PostgreSQL : repris
    /// apres une panne) ? Ok(true) en SQLite (verrou de fichier).
    pub fn server_lock_held(&self) -> Result<bool> {
        match self {
            Conn::Sqlite(_) => Ok(true),
            #[cfg(feature = "postgres")]
            Conn::Pg(c) => c.server_lock_held(),
        }
    }

    /// Creation du schema : un serveur a la fois (PostgreSQL ; rien en SQLite).
    #[cfg_attr(not(feature = "postgres"), allow(unused_variables))]
    pub fn schema_lock(&self, on: bool) -> Result<()> {
        match self {
            Conn::Sqlite(_) => Ok(()),
            #[cfg(feature = "postgres")]
            Conn::Pg(c) => {
                let f = if on {
                    "pg_advisory_lock"
                } else {
                    "pg_advisory_unlock"
                };
                c.query(
                    &format!("SELECT {f}(hashtext(current_schema() || ':amthe_schema'))::text"),
                    Vec::new(),
                )
                .map(|_| ())
            }
        }
    }
}

#[cfg(feature = "postgres")]
pub mod pg {
    //! PostgreSQL. Le client (tokio-postgres) tourne sur son propre moteur
    //! tokio : il ne peut pas tourner sur un fil du serveur (deja dans tokio).
    //! Chaque connexion a donc son fil ; les requetes y passent par un canal.

    use super::Result;
    use regex::Regex;
    use rusqlite::types::Value;
    use std::cell::Cell;
    use std::collections::HashMap;
    use std::sync::mpsc;
    use std::sync::OnceLock;
    use tokio_postgres::types::{to_sql_checked, FromSql, IsNull, ToSql, Type};

    type BoxErr = Box<dyn std::error::Error + Sync + Send>;

    fn failure(code: i32, msg: String) -> rusqlite::Error {
        rusqlite::Error::SqliteFailure(rusqlite::ffi::Error::new(code), Some(msg))
    }

    fn map_err(e: tokio_postgres::Error) -> rusqlite::Error {
        match e.as_db_error() {
            Some(db) => {
                let code = db.code().code();
                let msg = db.message().to_string();
                let sqlite = if code.starts_with("23") || code == "P0001" {
                    rusqlite::ffi::SQLITE_CONSTRAINT
                } else if code == "55P03" || code == "40P01" || code == "40001" {
                    rusqlite::ffi::SQLITE_BUSY
                } else {
                    rusqlite::ffi::SQLITE_ERROR
                };
                let msg = match code {
                    "42P01" => format!("no such table: {msg}"),
                    "42701" => format!("duplicate column name: {msg}"),
                    _ => format!("{msg} (postgres {code})"),
                };
                failure(sqlite, msg)
            }
            None => {
                let mut msg = format!("postgres: {e}");
                let mut src = std::error::Error::source(&e);
                while let Some(s) = src {
                    msg.push_str(&format!(" : {s}"));
                    src = s.source();
                }
                failure(rusqlite::ffi::SQLITE_IOERR, msg)
            }
        }
    }

    fn pg_code(e: &tokio_postgres::Error) -> Option<String> {
        e.as_db_error().map(|d| d.code().code().to_string())
    }

    /// Schema des tests (AMTHE_TEST_PG_URL) pour un chemin SQLite.
    pub fn test_schema_for(location: &str) -> String {
        use std::hash::{Hash, Hasher};
        if location == ":memory:" || location.is_empty() {
            static N: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);
            let n = N.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
            let t = std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .map(|d| d.as_nanos())
                .unwrap_or(0);
            return format!("tmem_{}_{}_{}", std::process::id(), n, t % 1_000_000_000);
        }
        // Chemin absolu : "amthe_adn.db" dans deux dossiers = deux bases.
        let abs = std::env::current_dir()
            .map(|d| d.join(location))
            .unwrap_or_else(|_| std::path::PathBuf::from(location));
        // Un schema par execution des tests : un fichier de test "efface"
        // d'une execution a l'autre l'est aussi ici (sinon les donnees de
        // l'execution precedente restaient, vu le 2026-12-23). Le meme
        // chemin, rouvert dans la meme execution, retrouve ses donnees.
        static RUN: std::sync::OnceLock<(u32, u128)> = std::sync::OnceLock::new();
        let run = RUN.get_or_init(|| {
            let t = std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .map(|d| d.as_nanos())
                .unwrap_or(0);
            (std::process::id(), t)
        });
        let mut h = std::collections::hash_map::DefaultHasher::new();
        abs.hash(&mut h);
        run.hash(&mut h);
        format!("tfile_{:016x}", h.finish())
    }

    // ── Valeurs : rusqlite `Value` <-> format binaire PostgreSQL ─────────

    struct In<'a>(&'a Value);

    fn as_i64(v: &Value) -> std::result::Result<i64, BoxErr> {
        match v {
            Value::Integer(i) => Ok(*i),
            Value::Real(f) if f.fract() == 0.0 && f.abs() < 9.2e18 => Ok(*f as i64),
            Value::Text(s) => Ok(s.trim().parse::<i64>()?),
            other => Err(format!("entier attendu, recu {other:?}").into()),
        }
    }

    fn as_f64(v: &Value) -> std::result::Result<f64, BoxErr> {
        match v {
            Value::Integer(i) => Ok(*i as f64),
            Value::Real(f) => Ok(*f),
            Value::Text(s) => Ok(s.trim().parse::<f64>()?),
            other => Err(format!("nombre attendu, recu {other:?}").into()),
        }
    }

    fn as_text(v: &Value) -> String {
        match v {
            Value::Integer(i) => i.to_string(),
            Value::Real(f) => format!("{f:?}"),
            Value::Text(s) => s.clone(),
            Value::Blob(b) => String::from_utf8_lossy(b).into_owned(),
            Value::Null => String::new(),
        }
    }

    impl std::fmt::Debug for In<'_> {
        fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
            self.0.fmt(f)
        }
    }

    impl ToSql for In<'_> {
        fn to_sql(
            &self,
            ty: &Type,
            out: &mut tokio_postgres::types::private::BytesMut,
        ) -> std::result::Result<IsNull, BoxErr> {
            let v = self.0;
            if matches!(v, Value::Null) {
                return Ok(IsNull::Yes);
            }
            match *ty {
                Type::INT8 => as_i64(v)?.to_sql(ty, out),
                Type::INT4 => i32::try_from(as_i64(v)?)?.to_sql(ty, out),
                Type::INT2 => i16::try_from(as_i64(v)?)?.to_sql(ty, out),
                Type::OID => u32::try_from(as_i64(v)?)?.to_sql(ty, out),
                Type::FLOAT8 => as_f64(v)?.to_sql(ty, out),
                Type::FLOAT4 => (as_f64(v)? as f32).to_sql(ty, out),
                Type::BOOL => (as_i64(v)? != 0).to_sql(ty, out),
                Type::BYTEA => match v {
                    Value::Blob(b) => b.to_sql(ty, out),
                    other => as_text(other).as_bytes().to_sql(ty, out),
                },
                Type::NUMERIC => {
                    let s = match v {
                        Value::Real(f) => format!("{f}"),
                        other => as_text(other),
                    };
                    encode_numeric(s.trim(), out)?;
                    Ok(IsNull::No)
                }
                Type::TEXT | Type::VARCHAR | Type::BPCHAR | Type::NAME | Type::UNKNOWN => {
                    as_text(v).to_sql(&Type::TEXT, out)
                }
                ref other => Err(format!("type de parametre non pris en charge : {other}").into()),
            }
        }

        fn accepts(_: &Type) -> bool {
            true
        }

        to_sql_checked!();
    }

    struct Out(Value);

    impl<'a> FromSql<'a> for Out {
        fn from_sql(ty: &Type, raw: &'a [u8]) -> std::result::Result<Self, BoxErr> {
            Ok(Out(match *ty {
                Type::INT8 => Value::Integer(i64::from_sql(ty, raw)?),
                Type::INT4 => Value::Integer(i32::from_sql(ty, raw)? as i64),
                Type::INT2 => Value::Integer(i16::from_sql(ty, raw)? as i64),
                Type::OID => Value::Integer(u32::from_sql(ty, raw)? as i64),
                Type::FLOAT8 => Value::Real(f64::from_sql(ty, raw)?),
                Type::FLOAT4 => Value::Real(f32::from_sql(ty, raw)? as f64),
                Type::BOOL => Value::Integer(bool::from_sql(ty, raw)? as i64),
                Type::BYTEA => Value::Blob(raw.to_vec()),
                Type::NUMERIC => decode_numeric(raw)?,
                Type::TEXT | Type::VARCHAR | Type::BPCHAR | Type::NAME | Type::UNKNOWN => {
                    Value::Text(std::str::from_utf8(raw)?.to_string())
                }
                ref other => {
                    return Err(format!("type de colonne non pris en charge : {other}").into())
                }
            }))
        }

        fn from_sql_null(_: &Type) -> std::result::Result<Self, BoxErr> {
            Ok(Out(Value::Null))
        }

        fn accepts(_: &Type) -> bool {
            true
        }
    }

    /// NUMERIC binaire : nombre de groupes, poids, signe, echelle, groupes
    /// de 4 chiffres decimaux. Entier si la partie decimale est nulle.
    fn decode_numeric(raw: &[u8]) -> std::result::Result<Value, BoxErr> {
        if raw.len() < 8 {
            return Err("numeric trop court".into());
        }
        let rd = |i: usize| i16::from_be_bytes([raw[i], raw[i + 1]]);
        let ndigits = rd(0) as usize;
        let weight = rd(2) as i64;
        let sign = u16::from_be_bytes([raw[4], raw[5]]);
        let dscale = u16::from_be_bytes([raw[6], raw[7]]) as usize;
        if sign == 0xC000 {
            return Ok(Value::Real(f64::NAN));
        }
        if raw.len() < 8 + 2 * ndigits {
            return Err("numeric tronque".into());
        }
        let digit = |i: i64| -> i16 {
            if i >= 0 && (i as usize) < ndigits {
                rd(8 + 2 * i as usize)
            } else {
                0
            }
        };
        let mut int = String::new();
        if weight < 0 {
            int.push('0');
        } else {
            for p in (0..=weight).rev() {
                let d = digit(weight - p);
                if int.is_empty() {
                    int.push_str(&d.to_string());
                } else {
                    int.push_str(&format!("{d:04}"));
                }
            }
        }
        let mut frac = String::new();
        let groups = dscale.div_ceil(4) as i64;
        for p in 1..=groups {
            frac.push_str(&format!("{:04}", digit(weight + p)));
        }
        frac.truncate(dscale);
        let neg = sign == 0x4000;
        if frac.chars().all(|c| c == '0') {
            if let Ok(i) = int.parse::<i64>() {
                return Ok(Value::Integer(if neg { -i } else { i }));
            }
        }
        let s = format!(
            "{}{}.{}",
            if neg { "-" } else { "" },
            int,
            if frac.is_empty() { "0" } else { &frac }
        );
        Ok(Value::Real(s.parse::<f64>()?))
    }

    fn encode_numeric(
        s: &str,
        out: &mut tokio_postgres::types::private::BytesMut,
    ) -> std::result::Result<(), BoxErr> {
        let (neg, body) = match s.strip_prefix('-') {
            Some(b) => (true, b),
            None => (false, s.strip_prefix('+').unwrap_or(s)),
        };
        if body.contains(['e', 'E']) {
            return encode_numeric(
                &format!("{}", body.parse::<f64>()? * if neg { -1.0 } else { 1.0 }),
                out,
            );
        }
        let (ip, fp) = body.split_once('.').unwrap_or((body, ""));
        if !ip.chars().chain(fp.chars()).all(|c| c.is_ascii_digit())
            || (ip.is_empty() && fp.is_empty())
        {
            return Err(format!("nombre invalide : {s}").into());
        }
        let ip = ip.trim_start_matches('0');
        let dscale = fp.len();
        // Groupes de 4 alignes sur la virgule.
        let pad_left = (4 - ip.len() % 4) % 4;
        let ints = format!("{}{}", "0".repeat(pad_left), ip);
        let pad_right = (4 - fp.len() % 4) % 4;
        let fracs = format!("{}{}", fp, "0".repeat(pad_right));
        let mut groups: Vec<i16> = Vec::new();
        for c in ints.as_bytes().chunks(4).chain(fracs.as_bytes().chunks(4)) {
            groups.push(std::str::from_utf8(c)?.parse::<i16>()?);
        }
        let mut weight = (ints.len() / 4) as i16 - 1;
        while groups.first() == Some(&0) {
            groups.remove(0);
            weight -= 1;
        }
        while groups.last() == Some(&0) {
            groups.pop();
        }
        if groups.is_empty() {
            weight = 0;
        }
        out.extend_from_slice(&(groups.len() as i16).to_be_bytes());
        out.extend_from_slice(&weight.to_be_bytes());
        out.extend_from_slice(
            &(if neg && !groups.is_empty() {
                0x4000u16
            } else {
                0
            })
            .to_be_bytes(),
        );
        out.extend_from_slice(&(dscale as u16).to_be_bytes());
        for g in groups {
            out.extend_from_slice(&g.to_be_bytes());
        }
        Ok(())
    }

    // ── Traduction du SQL ────────────────────────────────────────────────

    #[derive(Clone, Debug, PartialEq)]
    pub enum Kind {
        /// Requete ordinaire.
        Plain(String),
        /// Plusieurs requetes sans parametre (declencheur).
        Script(String),
        Begin,
        Commit,
        Rollback,
        /// Rien a faire (PRAGMA).
        Nothing,
    }

    /// Coupe un script en requetes : `;` hors chaines et hors corps de
    /// declencheur (`CREATE TRIGGER ... BEGIN ... END;`).
    pub fn split_statements(sql: &str) -> Vec<String> {
        let mut out = Vec::new();
        let mut cur = String::new();
        let mut quote: Option<char> = None;
        let mut chars = sql.chars().peekable();
        while let Some(c) = chars.next() {
            if let Some(q) = quote {
                cur.push(c);
                if c == q {
                    if chars.peek() == Some(&q) {
                        cur.push(chars.next().unwrap_or(q));
                    } else {
                        quote = None;
                    }
                }
                continue;
            }
            match c {
                '\'' | '"' => {
                    quote = Some(c);
                    cur.push(c);
                }
                '-' if chars.peek() == Some(&'-') => {
                    // Commentaire jusqu'a la fin de la ligne.
                    for d in chars.by_ref() {
                        if d == '\n' {
                            cur.push('\n');
                            break;
                        }
                    }
                }
                ';' => {
                    let up = cur.trim_start().to_ascii_uppercase();
                    let in_trigger =
                        up.starts_with("CREATE TRIGGER") && !up.trim_end().ends_with("END");
                    if in_trigger {
                        cur.push(c);
                    } else {
                        if !cur.trim().is_empty() {
                            out.push(cur.trim().to_string());
                        }
                        cur.clear();
                    }
                }
                _ => cur.push(c),
            }
        }
        if !cur.trim().is_empty() {
            out.push(cur.trim().to_string());
        }
        out
    }

    /// Morceaux de code et chaines (`'...'`, `"..."`), dans l'ordre.
    fn segments(sql: &str) -> Vec<(bool, String)> {
        let mut out: Vec<(bool, String)> = Vec::new();
        let mut cur = String::new();
        let mut quote: Option<char> = None;
        let mut chars = sql.chars().peekable();
        while let Some(c) = chars.next() {
            match quote {
                Some(q) => {
                    cur.push(c);
                    if c == q {
                        if chars.peek() == Some(&q) {
                            cur.push(chars.next().unwrap_or(q));
                        } else {
                            quote = None;
                            out.push((true, std::mem::take(&mut cur)));
                        }
                    }
                }
                None => {
                    if c == '\'' || c == '"' {
                        if !cur.is_empty() {
                            out.push((false, std::mem::take(&mut cur)));
                        }
                        quote = Some(c);
                    }
                    cur.push(c);
                }
            }
        }
        if !cur.is_empty() {
            out.push((quote.is_some(), cur));
        }
        out
    }

    fn re(p: &str) -> Regex {
        Regex::new(p).expect("regex")
    }

    struct Rules {
        autoinc: Regex,
        integer: Regex,
        real: Regex,
        blob: Regex,
        add_column: Regex,
        like: Regex,
        is_not_param: Regex,
        is_param: Regex,
        or_ignore: Regex,
        or_replace: Regex,
        returning: Regex,
        trigger: Regex,
        placeholder: Regex,
    }

    fn rules() -> &'static Rules {
        static R: OnceLock<Rules> = OnceLock::new();
        R.get_or_init(|| Rules {
            autoinc: re(r"(?i)\bINTEGER\s+PRIMARY\s+KEY\s+AUTOINCREMENT\b"),
            integer: re(r"(?i)\bINTEGER\b"),
            real: re(r"(?i)\bREAL\b"),
            blob: re(r"(?i)\bBLOB\b"),
            add_column: re(r"(?i)\bADD\s+COLUMN\s+(?:IF\s+NOT\s+EXISTS\s+)?"),
            like: re(r"(?i)\bLIKE\b"),
            is_not_param: re(r"(?i)\bIS\s+NOT\s+\?"),
            is_param: re(r"(?i)\bIS\s+\?"),
            or_ignore: re(r"(?i)^\s*INSERT\s+OR\s+IGNORE\s+INTO\b"),
            or_replace: re(r"(?i)^\s*INSERT\s+OR\s+REPLACE\s+INTO\s+(\w+)\s*\(([^)]*)\)"),
            returning: re(r"(?i)\bRETURNING\b"),
            trigger: re(
                r"(?is)^\s*CREATE\s+TRIGGER\s+(?:IF\s+NOT\s+EXISTS\s+)?(\w+)\s+(BEFORE|AFTER)\s+(DELETE|UPDATE|INSERT)\s+ON\s+(\w+)\s+BEGIN\s+SELECT\s+RAISE\s*\(\s*ABORT\s*,\s*'((?:[^']|'')*)'\s*\)\s*;\s*END\s*;?\s*$",
            ),
            placeholder: re(r"\?(\d*)"),
        })
    }

    /// Plus grand numero de parametre accepte par PostgreSQL.
    pub const MAX_PARAMS: usize = 65_535;

    /// Traduit une requete SQLite. `primary_key(table)` donne la cle
    /// primaire (pour `INSERT OR REPLACE`).
    pub fn translate(
        stmt: &str,
        primary_key: &mut dyn FnMut(&str) -> Result<Vec<String>>,
    ) -> Result<Kind> {
        let r = rules();
        let s = stmt.trim().trim_end_matches(';').trim();
        let up = s.to_ascii_uppercase();
        let first = up.split_whitespace().next().unwrap_or("");
        match first {
            "" | "PRAGMA" => return Ok(Kind::Nothing),
            "BEGIN" => return Ok(Kind::Begin),
            "COMMIT" | "END" => return Ok(Kind::Commit),
            "ROLLBACK" if !up.contains(" TO ") => return Ok(Kind::Rollback),
            _ => {}
        }
        if let Some(c) = r.trigger.captures(s) {
            let (name, when, op, table, msg) = (&c[1], &c[2], &c[3], &c[4], &c[5]);
            return Ok(Kind::Script(format!(
                "CREATE OR REPLACE FUNCTION {name}_fn() RETURNS trigger LANGUAGE plpgsql AS $amthe$ \
                 BEGIN RAISE EXCEPTION '%', '{msg}'; END $amthe$; \
                 CREATE OR REPLACE TRIGGER {name} {when} {op} ON {table} FOR EACH ROW EXECUTE FUNCTION {name}_fn()"
            )));
        }
        let mut conflict: Option<String> = None;
        let mut body = s.to_string();
        if r.or_ignore.is_match(&body) {
            body = r.or_ignore.replace(&body, "INSERT INTO").into_owned();
            conflict = Some("ON CONFLICT DO NOTHING".into());
        } else if let Some(c) = r.or_replace.captures(&body) {
            let table = c[1].to_string();
            let cols: Vec<String> = c[2].split(',').map(|x| x.trim().to_string()).collect();
            let pk = primary_key(&table)?;
            if pk.is_empty() {
                return Err(failure(
                    rusqlite::ffi::SQLITE_ERROR,
                    format!("INSERT OR REPLACE : la table {table} n'a pas de cle primaire"),
                ));
            }
            let sets: Vec<String> = cols
                .iter()
                .filter(|c| !pk.iter().any(|p| p.eq_ignore_ascii_case(c)))
                .map(|c| format!("{c} = EXCLUDED.{c}"))
                .collect();
            conflict = Some(if sets.is_empty() {
                format!("ON CONFLICT ({}) DO NOTHING", pk.join(", "))
            } else {
                format!(
                    "ON CONFLICT ({}) DO UPDATE SET {}",
                    pk.join(", "),
                    sets.join(", ")
                )
            });
            body = re(r"(?i)^\s*INSERT\s+OR\s+REPLACE\s+INTO")
                .replace(&body, "INSERT INTO")
                .into_owned();
        }
        let mut n = 0usize;
        let mut out = String::new();
        for (lit, seg) in segments(&body) {
            if lit {
                out.push_str(&seg);
                continue;
            }
            let mut t = r
                .autoinc
                .replace_all(&seg, "BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY")
                .into_owned();
            t = r.integer.replace_all(&t, "BIGINT").into_owned();
            t = r.real.replace_all(&t, "DOUBLE PRECISION").into_owned();
            t = r.blob.replace_all(&t, "BYTEA").into_owned();
            t = r
                .add_column
                .replace_all(&t, "ADD COLUMN IF NOT EXISTS ")
                .into_owned();
            t = r.like.replace_all(&t, "ILIKE").into_owned();
            t = r
                .is_not_param
                .replace_all(&t, "IS DISTINCT FROM ?")
                .into_owned();
            t = r
                .is_param
                .replace_all(&t, "IS NOT DISTINCT FROM ?")
                .into_owned();
            // PostgreSQL : au plus 65 535 parametres (fuzzing 2026-12-23 :
            // `?18446744073709551615` puis `?` faisait deborder le compteur).
            let mut too_many = false;
            t = r
                .placeholder
                .replace_all(&t, |c: &regex::Captures| {
                    let k = if c[1].is_empty() {
                        n + 1
                    } else {
                        c[1].parse::<usize>().unwrap_or(usize::MAX)
                    };
                    if k == 0 || k > MAX_PARAMS {
                        too_many = true;
                        return String::new();
                    }
                    n = n.max(k);
                    format!("${k}")
                })
                .into_owned();
            if too_many {
                return Err(failure(
                    rusqlite::ffi::SQLITE_RANGE,
                    format!("parametre hors limite (1 a {MAX_PARAMS})"),
                ));
            }
            out.push_str(&t);
        }
        if let Some(c) = conflict {
            match r.returning.find(&out) {
                Some(m) => out.insert_str(m.start(), &format!("{c} ")),
                None => {
                    out.push(' ');
                    out.push_str(&c);
                }
            }
        }
        Ok(Kind::Plain(out))
    }

    // ── Fil de la connexion ──────────────────────────────────────────────

    struct State {
        client: PgClient,
        stmts: HashMap<String, tokio_postgres::Statement>,
        /// Point de sauvegarde a relacher, envoye avec la requete suivante.
        release_pending: bool,
        /// Transaction annulee par PostgreSQL : COMMIT doit echouer.
        tx_failed: bool,
        /// BEGIN et le verrou d'ecriture pas encore envoyes : ils partent avec
        /// la premiere requete de la transaction (2026-12-23).
        begin_pending: bool,
        /// Ecritures differees de la transaction (`execute_deferred`), pas
        /// encore envoyees : elles partent avant la requete suivante.
        deferred: Vec<(tokio_postgres::Statement, Vec<Value>)>,
        /// Lectures faites d'avance (`Conn::prefetch`) : (requete, valeurs) ->
        /// (quand, `writes()` alors, resultat).
        prefetched: HashMap<(String, String), (std::time::Instant, u64, Rows)>,
        translated: HashMap<String, Vec<Kind>>,
        pks: HashMap<String, Vec<String>>,
        in_tx: bool,
        url: String,
        schema: Option<String>,
        /// Verrou de session du serveur a reprendre apres une reconnexion.
        relock: Option<String>,
        /// Verrou repris par un autre serveur pendant la panne.
        lock_lost: bool,
    }

    impl State {
        /// PostgreSQL redemarre ou la connexion tombe (2026-12-23) : nouvelle
        /// connexion avant la requete suivante. Une transaction en cours est
        /// perdue (PostgreSQL l'a annulee) : la requete qui la suivait echoue,
        /// et l'appelant refuse. Sans reconnexion, le serveur refusait tout
        /// jusqu'a son redemarrage.
        fn reconnect_if_closed(&mut self) {
            if !self.client.is_closed() {
                return;
            }
            match connect_client(&self.url, self.schema.as_deref()) {
                Ok(c) => {
                    self.client = c;
                    self.stmts.clear();
                    self.in_tx = false;
                    self.release_pending = false;
                    self.tx_failed = false;
                    self.begin_pending = false;
                    self.deferred.clear();
                    self.prefetched.clear();
                    log::warn!("[db] connexion PostgreSQL retablie");
                    if let Some(sql) = &self.relock {
                        let got = self
                            .client
                            .query_one(sql.as_str(), &[])
                            .map(|r| r.get::<_, bool>(0))
                            .unwrap_or(false);
                        if !got {
                            self.lock_lost = true;
                            log::error!("[db] verrou du serveur repris par un autre serveur");
                        }
                    }
                }
                Err(e) => log::error!("[db] reconnexion PostgreSQL impossible : {e}"),
            }
        }
    }

    type Job = Box<dyn FnOnce(&mut State) + Send>;

    pub struct PgConn {
        jobs: mpsc::Sender<Job>,
        in_tx: Cell<bool>,
    }

    type Rows = (Vec<String>, Vec<Vec<Value>>);

    impl PgConn {
        pub fn connect(url: &str, schema: Option<String>) -> Result<PgConn> {
            let (jobs, rx) = mpsc::channel::<Job>();
            let (ready_tx, ready_rx) = mpsc::sync_channel::<Result<()>>(1);
            let url = url.to_string();
            std::thread::Builder::new()
                .name("amthe-postgres".into())
                .spawn(move || {
                    let client = match connect_client(&url, schema.as_deref()) {
                        Ok(c) => c,
                        Err(e) => {
                            let _ = ready_tx.send(Err(e));
                            return;
                        }
                    };
                    let _ = ready_tx.send(Ok(()));
                    let mut st = State {
                        client,
                        stmts: HashMap::new(),
                        release_pending: false,
                        tx_failed: false,
                        begin_pending: false,
                        deferred: Vec::new(),
                        prefetched: HashMap::new(),
                        translated: HashMap::new(),
                        pks: HashMap::new(),
                        in_tx: false,
                        url,
                        schema,
                        relock: None,
                        lock_lost: false,
                    };
                    while let Ok(job) = rx.recv() {
                        st.reconnect_if_closed();
                        job(&mut st);
                    }
                })
                .map_err(|e| {
                    failure(rusqlite::ffi::SQLITE_IOERR, format!("postgres: fil : {e}"))
                })?;
            ready_rx.recv().map_err(|_| {
                failure(
                    rusqlite::ffi::SQLITE_IOERR,
                    "postgres: connexion perdue".into(),
                )
            })??;
            Ok(PgConn {
                jobs,
                in_tx: Cell::new(false),
            })
        }

        fn call<R: Send + 'static>(
            &self,
            f: impl FnOnce(&mut State) -> R + Send + 'static,
        ) -> Result<R> {
            let (tx, rx) = mpsc::sync_channel(1);
            self.jobs
                .send(Box::new(move |st| {
                    let _ = tx.send(f(st));
                }))
                .map_err(|_| {
                    failure(
                        rusqlite::ffi::SQLITE_IOERR,
                        "postgres: connexion fermee".into(),
                    )
                })?;
            rx.recv().map_err(|_| {
                failure(
                    rusqlite::ffi::SQLITE_IOERR,
                    "postgres: connexion perdue".into(),
                )
            })
        }

        fn run(&self, sql: &str, vals: Vec<Value>, want_rows: bool) -> Result<(Rows, u64)> {
            let sql = sql.to_string();
            let (res, in_tx) = self.call(move |st| {
                let r = st.run_sql(&sql, &vals, want_rows);
                (r, st.in_tx)
            })?;
            self.in_tx.set(in_tx);
            res
        }

        pub fn query(&self, sql: &str, vals: Vec<Value>) -> Result<Rows> {
            self.run(sql, vals, true).map(|(r, _)| r)
        }

        pub fn execute(&self, sql: &str, vals: Vec<Value>) -> Result<usize> {
            self.run(sql, vals, false).map(|(_, n)| n as usize)
        }

        pub fn prefetch(&self, queries: Vec<(&'static str, Vec<Value>)>) {
            let _ = self.call(move |st| st.prefetch(queries));
        }

        pub fn execute_deferred(&self, sql: &str, vals: Vec<Value>) -> Result<()> {
            let sql = sql.to_string();
            let (res, in_tx) = self.call(move |st| {
                let r = st.defer(&sql, vals);
                (r, st.in_tx)
            })?;
            self.in_tx.set(in_tx);
            res
        }

        pub fn batch(&self, sql: &str) -> Result<()> {
            for s in split_statements(sql) {
                self.run(&s, Vec::new(), false)?;
            }
            Ok(())
        }

        pub fn native(&self, sql: &str) -> Result<()> {
            let sql = sql.to_string();
            self.call(move |st| {
                st.prefetched.clear();
                if !st.deferred.is_empty() {
                    st.flush_with(None)?;
                }
                if std::mem::take(&mut st.begin_pending) {
                    st.client.batch_execute(BEGIN_SQL).map_err(map_err)?;
                }
                st.client.batch_execute(&sql).map_err(map_err)
            })?
        }

        pub fn in_transaction(&self) -> bool {
            self.in_tx.get()
        }

        /// Prend le verrou de session du serveur, et le reprend a chaque
        /// reconnexion.
        pub fn server_lock(&self, shared: bool) -> Result<bool> {
            let f = if shared {
                "pg_try_advisory_lock_shared"
            } else {
                "pg_try_advisory_lock"
            };
            let sql = format!("SELECT {f}(hashtext(current_schema() || ':amthe_server'))");
            self.call(move |st| {
                let got = st
                    .client
                    .query_one(sql.as_str(), &[])
                    .map(|r| r.get::<_, bool>(0))
                    .map_err(map_err)?;
                if got {
                    st.relock = Some(sql);
                }
                Ok(got)
            })?
        }

        /// Faux si le verrou du serveur a ete pris par un autre serveur
        /// pendant une panne. Err : base injoignable pour l'instant.
        pub fn server_lock_held(&self) -> Result<bool> {
            self.call(|st| {
                st.client.simple_query("SELECT 1").map_err(map_err)?;
                Ok(!st.lock_lost)
            })?
        }
    }

    const BEGIN_SQL: &str =
        "BEGIN; SELECT pg_advisory_xact_lock(hashtext(current_schema() || ':amthe_write'))";

    /// Client PostgreSQL du fil de la connexion (2026-12-23) : tokio-postgres
    /// sur un moteur tokio a lui, pour envoyer plusieurs requetes d'un coup
    /// (pipeline) ; le client synchrone attendait chaque reponse.
    pub(super) struct PgClient {
        rt: tokio::runtime::Runtime,
        c: tokio_postgres::Client,
    }

    type PgResult<T> = std::result::Result<T, tokio_postgres::Error>;

    /// Un envoi d'un pipeline : un script sans parametre, ou une requete preparee.
    enum Step<'a> {
        Batch(String),
        Exec(
            &'a tokio_postgres::Statement,
            Vec<&'a (dyn ToSql + Sync)>,
            bool,
        ),
    }

    fn rows_of(st: &tokio_postgres::Statement, rows: Vec<tokio_postgres::Row>) -> PgResult<Rows> {
        let names: Vec<String> = st.columns().iter().map(|c| c.name().to_string()).collect();
        let mut out = Vec::with_capacity(rows.len());
        for r in &rows {
            let mut v = Vec::with_capacity(names.len());
            for i in 0..names.len() {
                v.push(r.try_get::<_, Out>(i)?.0);
            }
            out.push(v);
        }
        Ok((names, out))
    }

    impl PgClient {
        fn connect_with<T>(config: &tokio_postgres::Config, tls: T) -> Result<PgClient>
        where
            T: tokio_postgres::tls::MakeTlsConnect<tokio_postgres::Socket> + Send + 'static,
            T::Stream: Send + 'static,
        {
            let rt = tokio::runtime::Builder::new_current_thread()
                .enable_all()
                .build()
                .map_err(|e| failure(rusqlite::ffi::SQLITE_IOERR, format!("postgres: {e}")))?;
            let (c, conn) = rt.block_on(config.connect(tls)).map_err(map_err)?;
            rt.spawn(async move {
                if let Err(e) = conn.await {
                    log::warn!("[db] connexion PostgreSQL fermee : {e}");
                }
            });
            Ok(PgClient { rt, c })
        }

        pub(super) fn is_closed(&self) -> bool {
            self.c.is_closed()
        }

        pub(super) fn batch_execute(&self, sql: &str) -> PgResult<()> {
            self.rt.block_on(self.c.batch_execute(sql))
        }

        pub(super) fn simple_query(&self, sql: &str) -> PgResult<()> {
            self.rt.block_on(self.c.simple_query(sql)).map(|_| ())
        }

        pub(super) fn query_one(
            &self,
            sql: &str,
            params: &[&(dyn ToSql + Sync)],
        ) -> PgResult<tokio_postgres::Row> {
            self.rt.block_on(self.c.query_one(sql, params))
        }

        pub(super) fn query(
            &self,
            sql: &str,
            params: &[&(dyn ToSql + Sync)],
        ) -> PgResult<Vec<tokio_postgres::Row>> {
            self.rt.block_on(self.c.query(sql, params))
        }

        pub(super) fn prepare(&self, sql: &str) -> PgResult<tokio_postgres::Statement> {
            self.rt.block_on(self.c.prepare(sql))
        }

        pub(super) fn prepare_typed(
            &self,
            sql: &str,
            types: &[Type],
        ) -> PgResult<tokio_postgres::Statement> {
            self.rt.block_on(self.c.prepare_typed(sql, types))
        }

        fn run(
            &self,
            st: &tokio_postgres::Statement,
            params: &[&(dyn ToSql + Sync)],
            want_rows: bool,
        ) -> PgResult<(Rows, u64)> {
            self.rt.block_on(async {
                if want_rows {
                    let rows = self.c.query(st, params).await?;
                    Ok((rows_of(st, rows)?, 0))
                } else {
                    let k = self.c.execute(st, params).await?;
                    Ok(((Vec::new(), Vec::new()), k))
                }
            })
        }

        /// Plusieurs envois d'un coup (2026-12-25), dans l'ordre, sans
        /// attendre chaque reponse : un seul aller et retour.
        fn send_all(&self, steps: &[Step<'_>]) -> Vec<PgResult<(Rows, u64)>> {
            use futures_util::future::{join_all, BoxFuture, FutureExt};
            self.rt.block_on(async {
                let futs: Vec<BoxFuture<'_, PgResult<(Rows, u64)>>> = steps
                    .iter()
                    .map(|step| match step {
                        Step::Batch(sql) => async move {
                            self.c.batch_execute(sql).await?;
                            Ok(((Vec::new(), Vec::new()), 0))
                        }
                        .boxed(),
                        Step::Exec(st, params, want_rows) => async move {
                            if *want_rows {
                                let rows = self.c.query(*st, params).await?;
                                Ok((rows_of(st, rows)?, 0))
                            } else {
                                let k = self.c.execute(*st, params).await?;
                                Ok(((Vec::new(), Vec::new()), k))
                            }
                        }
                        .boxed(),
                    })
                    .collect();
                join_all(futs).await
            })
        }

        /// `pre` (sans parametre) puis la requete, envoyes ensemble.
        fn pipelined(
            &self,
            pre: &str,
            st: &tokio_postgres::Statement,
            params: &[&(dyn ToSql + Sync)],
            want_rows: bool,
        ) -> (PgResult<()>, PgResult<(Rows, u64)>) {
            self.rt.block_on(async {
                let first = self.c.batch_execute(pre);
                let second = async {
                    if want_rows {
                        let rows = self.c.query(st, params).await?;
                        Ok((rows_of(st, rows)?, 0))
                    } else {
                        let k = self.c.execute(st, params).await?;
                        Ok(((Vec::new(), Vec::new()), k))
                    }
                };
                tokio::join!(first, second)
            })
        }
    }

    fn env_file(name: &str) -> Result<Option<Vec<u8>>> {
        match std::env::var(name) {
            Ok(p) if !p.trim().is_empty() => std::fs::read(p.trim()).map(Some).map_err(|e| {
                failure(
                    rusqlite::ffi::SQLITE_CANTOPEN,
                    format!("{name} : {p} illisible : {e}"),
                )
            }),
            _ => Ok(None),
        }
    }

    /// TLS (2026-12-22) : obligatoire des que la base n'est pas sur cette
    /// machine. `AMTHE_DATABASE_CA` (PEM) : l'autorite qui signe le
    /// certificat de PostgreSQL ; `AMTHE_DATABASE_CERT`/`_KEY` : certificat
    /// client si PostgreSQL l'exige. Sans CA, une base distante est refusee :
    /// les regles, les jetons et l'audit y passent en clair sinon.
    /// AMTHE_DATABASE_INSECURE=1 : reseau prive, en connaissance de cause.
    fn connect_client(url: &str, schema: Option<&str>) -> Result<PgClient> {
        use std::str::FromStr;
        let mut config = tokio_postgres::Config::from_str(url).map_err(map_err)?;
        // Base injoignable (reseau coupe) : echec en 5 s, pas d'attente sans fin.
        if config.get_connect_timeout().is_none() {
            config.connect_timeout(std::time::Duration::from_secs(5));
        }
        config.keepalives(true);
        config.keepalives_idle(std::time::Duration::from_secs(30));
        let local = config.get_hosts().iter().all(|h| match h {
            tokio_postgres::config::Host::Tcp(n) => {
                matches!(n.as_str(), "localhost" | "127.0.0.1" | "::1" | "[::1]")
            }
            #[cfg(unix)]
            tokio_postgres::config::Host::Unix(_) => true,
        });
        if let Some(sc) = schema {
            if sc.is_empty() || !sc.chars().all(|c| c.is_ascii_alphanumeric() || c == '_') {
                return Err(failure(
                    rusqlite::ffi::SQLITE_MISUSE,
                    format!("schema invalide : {sc}"),
                ));
            }
        }
        let ca = env_file("AMTHE_DATABASE_CA")?;
        let client = match ca {
            Some(ca) => {
                let cert = env_file("AMTHE_DATABASE_CERT")?;
                let key = env_file("AMTHE_DATABASE_KEY")?;
                let tls = crate::server::tls::client_config(&ca, cert.as_deref(), key.as_deref())
                    .map_err(|e| {
                    failure(
                        rusqlite::ffi::SQLITE_CANTOPEN,
                        format!("TLS PostgreSQL : {e}"),
                    )
                })?;
                config.ssl_mode(tokio_postgres::config::SslMode::Require);
                let tls = tokio_postgres_rustls::MakeRustlsConnect::new((*tls).clone());
                PgClient::connect_with(&config, tls)?
            }
            None => {
                let insecure =
                    std::env::var("AMTHE_DATABASE_INSECURE").is_ok_and(|v| v.trim() == "1");
                if !local && !insecure {
                    return Err(failure(
                        rusqlite::ffi::SQLITE_CANTOPEN,
                        "PostgreSQL sur une autre machine sans TLS : donner AMTHE_DATABASE_CA=<ca.pem> \
                         (ou AMTHE_DATABASE_INSECURE=1 sur un reseau prive, en connaissance de cause)"
                            .into(),
                    ));
                }
                PgClient::connect_with(&config, tokio_postgres::NoTls)?
            }
        };
        // Attente d'un verrou (un autre serveur ecrit) : 5 s au plus, comme
        // le delai de SQLite ; au-dela, refus (`store_busy`), jamais d'attente
        // sans fin.
        let mut setup = String::from("SET lock_timeout = '5s'; SET client_min_messages = warning;");
        if let Some(s) = schema {
            if !s.chars().all(|c| c.is_ascii_alphanumeric() || c == '_') {
                return Err(failure(
                    rusqlite::ffi::SQLITE_MISUSE,
                    format!("schema invalide : {s}"),
                ));
            }
            setup.push_str(&format!(
                "CREATE SCHEMA IF NOT EXISTS {s}; SET search_path TO {s};"
            ));
        }
        client.batch_execute(&setup).map_err(map_err)?;
        Ok(client)
    }

    impl State {
        fn primary_key(&mut self, table: &str) -> Result<Vec<String>> {
            if let Some(pk) = self.pks.get(table) {
                return Ok(pk.clone());
            }
            let rows = self
                .client
                .query(
                    "SELECT a.attname::text FROM pg_index i \
                     JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = ANY(i.indkey) \
                     WHERE i.indrelid = to_regclass($1) AND i.indisprimary",
                    &[&table.to_ascii_lowercase()],
                )
                .map_err(map_err)?;
            let pk: Vec<String> = rows.iter().map(|r| r.get::<_, String>(0)).collect();
            self.pks.insert(table.to_string(), pk.clone());
            Ok(pk)
        }

        fn translate_all(&mut self, sql: &str) -> Result<Vec<Kind>> {
            if let Some(k) = self.translated.get(sql) {
                return Ok(k.clone());
            }
            let mut kinds = Vec::new();
            for s in split_statements(sql) {
                let mut pk = |t: &str| self.primary_key(t);
                kinds.push(translate(&s, &mut pk)?);
            }
            if self.translated.len() > 4096 {
                self.translated.clear();
            }
            self.translated.insert(sql.to_string(), kinds.clone());
            Ok(kinds)
        }

        fn run_sql(&mut self, sql: &str, vals: &[Value], want_rows: bool) -> Result<(Rows, u64)> {
            if !self.prefetched.is_empty() {
                if want_rows && !self.in_tx {
                    let key = (sql.to_string(), format!("{vals:?}"));
                    if let Some((at, w, rows)) = self.prefetched.remove(&key) {
                        if at.elapsed() < std::time::Duration::from_millis(100)
                            && w == crate::db::writes()
                        {
                            return Ok((rows, 0));
                        }
                    }
                } else {
                    self.prefetched.clear();
                }
            }
            let kinds = self.translate_all(sql)?;
            let mut last: (Rows, u64) = ((Vec::new(), Vec::new()), 0);
            for k in kinds {
                last = self.run_kind(&k, vals, want_rows)?;
            }
            Ok(last)
        }

        fn run_kind(&mut self, k: &Kind, vals: &[Value], want_rows: bool) -> Result<(Rows, u64)> {
            let none = ((Vec::new(), Vec::new()), 0);
            match k {
                Kind::Nothing => Ok(none),
                Kind::Begin => {
                    if self.in_tx {
                        return Err(failure(
                            rusqlite::ffi::SQLITE_ERROR,
                            "cannot start a transaction within a transaction".into(),
                        ));
                    }
                    // Un seul ecrivain a la fois, tous serveurs confondus. BEGIN
                    // et le verrou partent avec la premiere requete (2026-12-23) :
                    // un aller et retour de moins, verrou tenu. Base occupee :
                    // cette requete echoue (`SQLITE_BUSY`), puis le COMMIT.
                    self.release_pending = false;
                    self.tx_failed = false;
                    self.begin_pending = true;
                    self.deferred.clear();
                    self.in_tx = true;
                    Ok(none)
                }
                Kind::Commit => {
                    if !self.in_tx {
                        return Err(failure(
                            rusqlite::ffi::SQLITE_ERROR,
                            "cannot commit - no transaction is active".into(),
                        ));
                    }
                    self.in_tx = false;
                    if !self.deferred.is_empty() && !self.tx_failed {
                        // Ecritures differees et COMMIT : un seul envoi. Une
                        // ecriture refusee : PostgreSQL repond ROLLBACK au
                        // COMMIT, sans erreur ; c'est donc ici qu'on echoue.
                        let r = self.flush_with(Some(Step::Batch("COMMIT".into())));
                        self.release_pending = false;
                        self.tx_failed = false;
                        return match r {
                            Ok(Some(Ok(_))) => Ok(none),
                            Ok(Some(Err(e))) => Err(map_err(e)),
                            Ok(None) => Ok(none),
                            Err(e) => {
                                let _ = self.client.batch_execute("ROLLBACK");
                                Err(failure(
                                    rusqlite::ffi::SQLITE_ABORT,
                                    format!(
                                        "postgres: transaction annulee, rien n'a ete ecrit ({e})"
                                    ),
                                ))
                            }
                        };
                    }
                    self.deferred.clear();
                    self.release_pending = false;
                    if std::mem::take(&mut self.begin_pending) {
                        // Rien n'a ete envoye : rien a valider.
                        return Ok(none);
                    }
                    if self.tx_failed {
                        // PostgreSQL repondrait ROLLBACK a ce COMMIT, sans erreur.
                        let _ = self.client.batch_execute("ROLLBACK");
                        return Err(failure(
                            rusqlite::ffi::SQLITE_ABORT,
                            "postgres: transaction annulee, rien n'a ete ecrit".into(),
                        ));
                    }
                    self.client
                        .batch_execute("COMMIT")
                        .map_err(map_err)
                        .map(|_| none)
                }
                Kind::Rollback => {
                    if !self.in_tx {
                        return Err(failure(
                            rusqlite::ffi::SQLITE_ERROR,
                            "cannot rollback - no transaction is active".into(),
                        ));
                    }
                    self.deferred.clear();
                    let r = if std::mem::take(&mut self.begin_pending) {
                        Ok(())
                    } else {
                        self.client.batch_execute("ROLLBACK").map_err(map_err)
                    };
                    self.in_tx = false;
                    self.release_pending = false;
                    self.tx_failed = false;
                    r.map(|_| none)
                }
                Kind::Script(s) => self.guarded(|st| st.client.batch_execute(s).map(|_| none)),
                Kind::Plain(s) if self.in_tx => self.plain_in_tx(s, vals, want_rows),
                Kind::Plain(s) => self.plain(s, vals, want_rows).map_err(map_err),
            }
        }

        /// Dans une transaction : la requete seule est annulee si elle
        /// echoue (point de sauvegarde), comme en SQLite.
        fn guarded<T>(
            &mut self,
            f: impl FnOnce(&mut State) -> std::result::Result<T, tokio_postgres::Error>,
        ) -> Result<T> {
            if !self.in_tx {
                return f(self).map_err(map_err);
            }
            if !self.deferred.is_empty() {
                self.flush_with(None)?;
            }
            let pre = self.prefix();
            if let Err(e) = self.client.batch_execute(&pre) {
                self.tx_failed = true;
                return Err(map_err(e));
            }
            match f(self) {
                Ok(v) => {
                    self.client
                        .batch_execute("RELEASE SAVEPOINT amthe_sp")
                        .map_err(map_err)?;
                    Ok(v)
                }
                Err(e) => {
                    if self
                        .client
                        .batch_execute("ROLLBACK TO SAVEPOINT amthe_sp; RELEASE SAVEPOINT amthe_sp")
                        .is_err()
                    {
                        self.tx_failed = true;
                    }
                    Err(map_err(e))
                }
            }
        }

        /// `Conn::prefetch` : les lectures, d'un seul envoi, gardees pour
        /// la requete identique qui suit.
        fn prefetch(&mut self, queries: Vec<(&'static str, Vec<Value>)>) {
            self.prefetched.clear();
            if self.in_tx {
                return;
            }
            let w = crate::db::writes();
            let mut prepared = Vec::new();
            for (sql, vals) in queries {
                let Ok(kinds) = self.translate_all(sql) else {
                    continue;
                };
                let [Kind::Plain(q)] = kinds.as_slice() else {
                    continue;
                };
                let q = q.clone();
                let Ok(st) = self.statement(&q, &vals) else {
                    continue;
                };
                prepared.push((sql, st, vals));
            }
            if prepared.is_empty() {
                return;
            }
            let ins: Vec<Vec<In<'_>>> = prepared
                .iter()
                .map(|(_, _, vals)| vals.iter().map(In).collect())
                .collect();
            let steps: Vec<Step<'_>> = prepared
                .iter()
                .zip(ins.iter())
                .map(|((_, st, _), vals)| {
                    let refs: Vec<&(dyn ToSql + Sync)> =
                        vals.iter().map(|p| p as &(dyn ToSql + Sync)).collect();
                    let n = st.params().len();
                    Step::Exec(st, refs[..n.min(refs.len())].to_vec(), true)
                })
                .collect();
            let res = self.client.send_all(&steps);
            let now = std::time::Instant::now();
            let mut got = HashMap::new();
            for ((sql, _, vals), r) in prepared.iter().zip(res) {
                if let Ok((rows, _)) = r {
                    got.insert((sql.to_string(), format!("{vals:?}")), (now, w, rows));
                }
            }
            self.prefetched = got;
        }

        /// `execute_deferred` : mise en attente dans une transaction, executee
        /// tout de suite sinon (ou si elle n'est pas une requete simple).
        fn defer(&mut self, sql: &str, vals: Vec<Value>) -> Result<()> {
            self.prefetched.clear();
            if !self.in_tx {
                return self.run_sql(sql, &vals, false).map(|_| ());
            }
            let kinds = self.translate_all(sql)?;
            let [Kind::Plain(q)] = kinds.as_slice() else {
                return self.run_sql(sql, &vals, false).map(|_| ());
            };
            let st = self.statement(q, &vals).map_err(map_err)?;
            self.deferred.push((st, vals));
            Ok(())
        }

        /// BEGIN et le verrou s'ils sont en attente, puis le relachement du
        /// point de sauvegarde precedent : ce qui part en tete d'un envoi.
        fn head(&mut self) -> String {
            let mut pre = String::new();
            if std::mem::take(&mut self.begin_pending) {
                pre.push_str(BEGIN_SQL);
                pre.push_str("; ");
            }
            if std::mem::take(&mut self.release_pending) {
                pre.push_str("RELEASE SAVEPOINT amthe_sp; ");
            }
            pre
        }

        /// La tete, les ecritures differees, puis `tail` (s'il y en a), d'un
        /// seul envoi. Err si l'une des ecritures echoue : la transaction est
        /// alors perdue (`tx_failed`). Renvoie le resultat de `tail`.
        fn flush_with(
            &mut self,
            tail: Option<Step<'_>>,
        ) -> std::result::Result<Option<PgResult<(Rows, u64)>>, rusqlite::Error> {
            let head = self.head();
            let deferred = std::mem::take(&mut self.deferred);
            let ins: Vec<Vec<In<'_>>> = deferred
                .iter()
                .map(|(_, vals)| vals.iter().map(In).collect())
                .collect();
            let mut steps: Vec<Step<'_>> = Vec::new();
            if !head.is_empty() {
                steps.push(Step::Batch(head));
            }
            let first_deferred = steps.len();
            for ((st, _), vals) in deferred.iter().zip(ins.iter()) {
                let refs: Vec<&(dyn ToSql + Sync)> =
                    vals.iter().map(|p| p as &(dyn ToSql + Sync)).collect();
                let n = st.params().len();
                steps.push(Step::Exec(st, refs[..n.min(refs.len())].to_vec(), false));
            }
            let has_tail = tail.is_some();
            if let Some(t) = tail {
                steps.push(t);
            }
            let mut res = self.client.send_all(&steps);
            let tail_res = if has_tail { res.pop() } else { None };
            for (i, r) in res.into_iter().enumerate() {
                if let Err(e) = r {
                    self.tx_failed = true;
                    if i >= first_deferred {
                        log::warn!("[db] ecriture differee refusee : {e}");
                    }
                    return Err(map_err(e));
                }
            }
            Ok(tail_res)
        }

        /// Ce qui part avant la requete, dans le meme envoi : BEGIN et le
        /// verrou s'ils sont en attente, le relachement du point de sauvegarde
        /// precedent, le nouveau point de sauvegarde.
        fn prefix(&mut self) -> String {
            let mut pre = String::new();
            if std::mem::take(&mut self.begin_pending) {
                pre.push_str(BEGIN_SQL);
                pre.push_str("; ");
            }
            if std::mem::take(&mut self.release_pending) {
                pre.push_str("RELEASE SAVEPOINT amthe_sp; ");
            }
            pre.push_str("SAVEPOINT amthe_sp");
            pre
        }

        fn statement(
            &mut self,
            sql: &str,
            vals: &[Value],
        ) -> std::result::Result<tokio_postgres::Statement, tokio_postgres::Error> {
            if let Some(s) = self.stmts.get(sql) {
                return Ok(s.clone());
            }
            let st = match self.client.prepare(sql) {
                Ok(s) => s,
                // Type d'un parametre indeterminable (`SELECT ?1`) : on le
                // deduit de la valeur.
                Err(e) if pg_code(&e).as_deref() == Some("42P18") => {
                    let types: Vec<Type> = vals
                        .iter()
                        .map(|v| match v {
                            Value::Integer(_) => Type::INT8,
                            Value::Real(_) => Type::FLOAT8,
                            Value::Blob(_) => Type::BYTEA,
                            _ => Type::TEXT,
                        })
                        .collect();
                    return self.client.prepare_typed(sql, &types);
                }
                Err(e) => return Err(e),
            };
            if self.stmts.len() > 1024 {
                self.stmts.clear();
            }
            self.stmts.insert(sql.to_string(), st.clone());
            Ok(st)
        }

        /// Dans une transaction (2026-12-23) : le point de sauvegarde (et le
        /// relachement du precedent) part dans le meme envoi que la requete
        /// (pipeline). Avant : trois allers et retours par requete, ce qui,
        /// verrou d'ecriture tenu, divisait le debit par la latence du reseau.
        fn plain_in_tx(
            &mut self,
            sql: &str,
            vals: &[Value],
            want_rows: bool,
        ) -> Result<(Rows, u64)> {
            let st = self.statement(sql, vals).map_err(map_err)?;
            if !self.deferred.is_empty() {
                // Ecritures differees, point de sauvegarde, requete : un envoi.
                let ins: Vec<In<'_>> = vals.iter().map(In).collect();
                let refs: Vec<&(dyn ToSql + Sync)> =
                    ins.iter().map(|p| p as &(dyn ToSql + Sync)).collect();
                let n = st.params().len();
                let refs = refs[..n.min(refs.len())].to_vec();
                let sp_and_stmt = self.flush_and_run(&st, refs, want_rows);
                return sp_and_stmt;
            }
            let pre = self.prefix();
            let ins: Vec<In<'_>> = vals.iter().map(In).collect();
            let refs: Vec<&(dyn ToSql + Sync)> =
                ins.iter().map(|p| p as &(dyn ToSql + Sync)).collect();
            let n = st.params().len();
            let refs = &refs[..n.min(refs.len())];
            let (sp, res) = self.client.pipelined(&pre, &st, refs, want_rows);
            if let Err(e) = sp {
                // Pas de point de sauvegarde : la transaction est perdue.
                self.tx_failed = true;
                self.release_pending = false;
                return Err(map_err(e));
            }
            self.release_pending = true;
            match res {
                Ok(r) => Ok(r),
                Err(e) => {
                    if self
                        .client
                        .batch_execute("ROLLBACK TO SAVEPOINT amthe_sp")
                        .is_err()
                    {
                        self.tx_failed = true;
                    }
                    Err(map_err(e))
                }
            }
        }

        /// `plain_in_tx` avec des ecritures differees : tete, ecritures, point
        /// de sauvegarde et requete partent ensemble.
        fn flush_and_run(
            &mut self,
            st: &tokio_postgres::Statement,
            refs: Vec<&(dyn ToSql + Sync)>,
            want_rows: bool,
        ) -> Result<(Rows, u64)> {
            // Le point de sauvegarde est un envoi a part, juste avant la requete.
            let head = self.head();
            let deferred = std::mem::take(&mut self.deferred);
            let ins: Vec<Vec<In<'_>>> = deferred
                .iter()
                .map(|(_, vals)| vals.iter().map(In).collect())
                .collect();
            let mut steps: Vec<Step<'_>> = Vec::new();
            if !head.is_empty() {
                steps.push(Step::Batch(head));
            }
            for ((d, _), vals) in deferred.iter().zip(ins.iter()) {
                let r: Vec<&(dyn ToSql + Sync)> =
                    vals.iter().map(|p| p as &(dyn ToSql + Sync)).collect();
                let n = d.params().len();
                steps.push(Step::Exec(d, r[..n.min(r.len())].to_vec(), false));
            }
            steps.push(Step::Batch("SAVEPOINT amthe_sp".into()));
            steps.push(Step::Exec(st, refs, want_rows));
            let mut res = self.client.send_all(&steps);
            let last = res.pop().expect("requete");
            for r in res {
                if let Err(e) = r {
                    // Une ecriture differee (ou la tete) refusee : transaction perdue.
                    self.tx_failed = true;
                    self.release_pending = false;
                    return Err(map_err(e));
                }
            }
            self.release_pending = true;
            match last {
                Ok(r) => Ok(r),
                Err(e) => {
                    if self
                        .client
                        .batch_execute("ROLLBACK TO SAVEPOINT amthe_sp")
                        .is_err()
                    {
                        self.tx_failed = true;
                    }
                    Err(map_err(e))
                }
            }
        }

        fn plain(
            &mut self,
            sql: &str,
            vals: &[Value],
            want_rows: bool,
        ) -> std::result::Result<(Rows, u64), tokio_postgres::Error> {
            let st = self.statement(sql, vals)?;
            let ins: Vec<In<'_>> = vals.iter().map(In).collect();
            let refs: Vec<&(dyn ToSql + Sync)> =
                ins.iter().map(|p| p as &(dyn ToSql + Sync)).collect();
            let n = st.params().len();
            let refs = &refs[..n.min(refs.len())];
            self.client.run(&st, refs, want_rows)
        }
    }

    #[cfg(test)]
    mod tests {
        use super::*;

        fn t(s: &str) -> Kind {
            translate(s, &mut |_t: &str| Ok(vec!["id".to_string()])).unwrap()
        }

        #[test]
        fn translation() {
            assert_eq!(
                t("SELECT a FROM x WHERE b = ?1 AND c LIKE 'role:?%' AND d = ?"),
                Kind::Plain("SELECT a FROM x WHERE b = $1 AND c ILIKE 'role:?%' AND d = $2".into())
            );
            assert_eq!(
                t("INSERT OR IGNORE INTO t (a) VALUES (?1)"),
                Kind::Plain("INSERT INTO t (a) VALUES ($1) ON CONFLICT DO NOTHING".into())
            );
            assert_eq!(
                t("INSERT OR REPLACE INTO t (id, a, b) VALUES (?1, ?2, ?3)"),
                Kind::Plain("INSERT INTO t (id, a, b) VALUES ($1, $2, $3) ON CONFLICT (id) DO UPDATE SET a = EXCLUDED.a, b = EXCLUDED.b".into())
            );
            assert_eq!(
                t("CREATE TABLE x (id INTEGER PRIMARY KEY AUTOINCREMENT, v REAL, b BLOB, n INTEGER)"),
                Kind::Plain("CREATE TABLE x (id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY, v DOUBLE PRECISION, b BYTEA, n BIGINT)".into())
            );
            assert_eq!(t("PRAGMA foreign_keys = ON"), Kind::Nothing);
            assert_eq!(t("BEGIN IMMEDIATE"), Kind::Begin);
            assert_eq!(
                t("SELECT SUM(d IS NOT ?5) FROM x WHERE e IS ?5"),
                Kind::Plain(
                    "SELECT SUM(d IS DISTINCT FROM $5) FROM x WHERE e IS NOT DISTINCT FROM $5"
                        .into()
                )
            );
            assert_eq!(
                t("ALTER TABLE x ADD COLUMN y TEXT"),
                Kind::Plain("ALTER TABLE x ADD COLUMN IF NOT EXISTS y TEXT".into())
            );
            assert_eq!(
                split_statements("CREATE TABLE a (x TEXT); -- c;\nCREATE TRIGGER t BEFORE DELETE ON a BEGIN SELECT RAISE(ABORT, 'no; way'); END; SELECT 1"),
                vec![
                    "CREATE TABLE a (x TEXT)".to_string(),
                    "CREATE TRIGGER t BEFORE DELETE ON a BEGIN SELECT RAISE(ABORT, 'no; way'); END".to_string(),
                    "SELECT 1".to_string()
                ]
            );
            assert!(matches!(
                t("CREATE TRIGGER IF NOT EXISTS t BEFORE DELETE ON a BEGIN SELECT RAISE(ABORT, 'no way'); END;"),
                Kind::Script(_)
            ));
        }

        #[test]
        fn placeholder_numbers_are_bounded() {
            let mut pk = |_: &str| Ok(vec!["id".to_string()]);
            for bad in [
                "SELECT ?18446744073709551615, ?",
                "SELECT ?0",
                "SELECT ?65536",
                "SELECT ?65535, ?",
            ] {
                assert!(translate(bad, &mut pk).is_err(), "{bad}");
            }
            assert_eq!(
                translate("SELECT ?2, ?", &mut pk).unwrap(),
                Kind::Plain("SELECT $2, $3".to_string())
            );
        }

        /// Red team (2026-12-22) : une base sur une autre machine, sans CA,
        /// est refusee avant toute connexion ; un nom de schema qui
        /// glisserait du SQL aussi.
        #[test]
        fn remote_without_tls_and_hostile_schema_are_refused() {
            std::env::remove_var("AMTHE_DATABASE_INSECURE");
            std::env::remove_var("AMTHE_DATABASE_CA");
            let e = PgConn::connect("postgres://u@db.example.invalid:5432/x", None)
                .err()
                .expect("refus")
                .to_string();
            assert!(e.contains("sans TLS"), "{e}");
            let e = PgConn::connect(
                "postgres://u@127.0.0.1:1/x",
                Some("x; DROP SCHEMA public CASCADE".into()),
            )
            .err()
            .expect("refus")
            .to_string();
            assert!(e.contains("schema invalide"), "{e}");
            assert!(connect_client("postgres://u@127.0.0.1:1/x", Some("a;b")).is_err());
        }

        #[test]
        fn numeric_round_trip() {
            for s in [
                "0",
                "1",
                "-1",
                "10000",
                "123456789.25",
                "-0.0001",
                "0.5",
                "99999999999",
            ] {
                let mut b = tokio_postgres::types::private::BytesMut::new();
                encode_numeric(s, &mut b).unwrap();
                let v = decode_numeric(&b).unwrap();
                let want: f64 = s.parse().unwrap();
                match v {
                    Value::Integer(i) => assert_eq!(i as f64, want, "{s}"),
                    Value::Real(f) => assert!((f - want).abs() < 1e-9, "{s}: {f}"),
                    other => panic!("{s}: {other:?}"),
                }
            }
        }
    }
}
