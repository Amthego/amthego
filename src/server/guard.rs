//! src/server/guard.rs -- garde complet pour un systeme qui execute, en Rust
//! (2026-12-06).
//!
//! Avant, un systeme vise ecrit en Rust devait appeler lui-meme, dans le bon
//! ordre, `verify_authorization` (signature, action, agent, montant, temps),
//! `verify_proof` (cle de l'agent), `verify_args` (arguments exacts) et
//! `UsedTokens::consume` (usage unique). En oublier un ne produisait aucune
//! erreur : la protection manquait en silence. C'est ce qu'une revue externe
//! a releve. `Guard` fait tout, dans l'ordre de la spec (section 7.3), et il
//! est FERME par defaut : un jeton non lie a la cle de l'agent, ou sans
//! arguments fixes, est refuse tant que le systeme ne l'accepte pas
//! explicitement (`allow_unbound_tokens`, `allow_unbound_args`).
//!
//! ```no_run
//! use amthe_parser::server::guard::{Guard, Call};
//! # let (pubkey, fields, body, proof) = ("", std::collections::HashMap::new(), b"".as_slice(), "");
//! let guard = Guard::new(pubkey).unwrap();
//! let token = Guard::token_from_fields(&fields).unwrap();
//! let args = serde_json::json!({"order_id": 42, "amount": 80});
//! guard.run(&token, &Call::new("refund_order").amount("80").args(&args).proof(proof, body),
//!           || println!("rembourse"))
//!      .unwrap();
//! ```

use std::collections::HashMap;
use std::io::{Read, Write};
use std::net::{TcpStream, ToSocketAddrs};
use std::sync::Mutex;
use std::time::{Duration, SystemTime, UNIX_EPOCH};

use ed25519_dalek::{Signature, Verifier, VerifyingKey};
use sha2::{Digest, Sha256};

use super::server_key::{decimal, verify_proof, Authorization, AuthzError, UsedTokens};

/// Un jeton recu : son contenu signe et la signature du serveur.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Token {
    pub auth: Authorization,
    pub signature: String,
}

/// L'appel que le systeme s'apprete a executer.
#[derive(Debug, Clone, Default)]
pub struct Call<'a> {
    pub action: &'a str,
    pub agent: Option<&'a str>,
    pub amount: Option<&'a str>,
    pub args: Option<&'a serde_json::Value>,
    pub proof: Option<&'a str>,
    pub body: &'a [u8],
}

impl<'a> Call<'a> {
    pub fn new(action: &'a str) -> Self {
        Call {
            action,
            ..Default::default()
        }
    }
    /// L'agent attendu, si le systeme le connait.
    pub fn agent(mut self, a: &'a str) -> Self {
        self.agent = Some(a);
        self
    }
    /// Le montant REELLEMENT execute.
    pub fn amount(mut self, a: &'a str) -> Self {
        self.amount = Some(a);
        self
    }
    /// Les arguments REELLEMENT executes (leur JSON canonique est hache).
    pub fn args(mut self, a: &'a serde_json::Value) -> Self {
        self.args = Some(a);
        self
    }
    /// Preuve de possession (en-tete `X-AMTHE-Proof`) et corps exact de la requete.
    pub fn proof(mut self, proof_hex: &'a str, body: &'a [u8]) -> Self {
        self.proof = Some(proof_hex);
        self.body = body;
        self
    }
}

/// Garde complet. Le registre d'usage unique vit dans ce processus ; pour le
/// partager entre plusieurs systemes, ou survivre a un redemarrage, ajoutez
/// la verification en direct du serveur (`token_status`, `consume=true`).
///
/// Usage unique au-dela d'un processus (audit 2, 2026-12-18) : `replay_db`
/// (ou `AMTHE_REPLAY_DB`) garde les jetons executes dans un fichier SQLite,
/// le meme format que le garde Python, donc partage entre processus et apres
/// un redemarrage ; `online` (ou `AMTHE_GUARD_ONLINE=hote:port`) consomme
/// aussi chaque jeton aupres du serveur, partage entre machines, et refuse un
/// jeton revoque ou sous arret d'urgence.
pub struct Guard {
    /// Plusieurs cles (2026-12-22) : rotation de la cle du serveur, ou
    /// plusieurs serveurs. Une signature est valide sous l'une d'elles.
    keys: Vec<VerifyingKey>,
    require_proof: bool,
    require_args: bool,
    skew: u64,
    step_memory: u64,
    /// `max_age` (2026-12-19): refuse a token issued more than this many
    /// seconds ago, whatever its expiry. Shortens the window in which an
    /// offline guard still accepts a token after a revocation or a stop.
    max_age: Option<u64>,
    used: Mutex<UsedTokens>,
    /// Heure la plus recente a laquelle un jeton a ete accepte (2026-12-22).
    /// Une horloge revenue plus loin en arriere que `skew` est refusee
    /// (`clock_went_back`) : sinon, apres un saut en avant, le menage du
    /// registre oubliait des jetons qui redevenaient valides au retour.
    latest: Mutex<u64>,
    replay: Option<Mutex<rusqlite::Connection>>,
    online: Option<(String, u16)>,
    online_timeout: Duration,
    /// TLS vers le serveur en direct (2026-12-22) : `AMTHE_TLS_CA_PATH`, comme
    /// les gardes TypeScript, Go et Java. Avant, le garde Rust ne parlait que
    /// TCP en clair, et refusait tout face a un serveur en TLS.
    online_tls: Option<(std::sync::Arc<rustls::ClientConfig>, String)>,
}

impl Guard {
    /// `server_public_hex` : la cle publique du serveur, recue hors bande
    /// (`<db>.server_key.pub`), jamais celle qu'une reponse annonce.
    pub fn new(server_public_hex: &str) -> Result<Self, AuthzError> {
        // Separees par des virgules ou des espaces.
        let keys = server_public_hex
            .split(|c: char| c == ',' || c.is_whitespace())
            .filter(|k| !k.is_empty())
            .map(|k| {
                let bytes: [u8; 32] = hex::decode(k)
                    .ok()
                    .and_then(|b| b.try_into().ok())
                    .ok_or(AuthzError::BadKey)?;
                VerifyingKey::from_bytes(&bytes).map_err(|_| AuthzError::BadKey)
            })
            .collect::<Result<Vec<_>, _>>()?;
        if keys.is_empty() {
            return Err(AuthzError::BadKey);
        }
        let mut g = Guard {
            keys,
            require_proof: true,
            require_args: true,
            skew: 5,
            step_memory: 86_400,
            max_age: None,
            used: Mutex::new(UsedTokens::new()),
            latest: Mutex::new(0),
            replay: None,
            online: None,
            online_timeout: Duration::from_secs(5),
            online_tls: None,
        };
        if let Ok(v) = std::env::var("AMTHE_TOKEN_MAX_AGE_SECS") {
            if !v.trim().is_empty() {
                let secs: u64 = v
                    .trim()
                    .parse()
                    .map_err(|_| AuthzError::Live("bad_max_age"))?;
                g.max_age = (secs > 0).then_some(secs);
            }
        }
        // Comme les gardes Python et Go : durable ou en ligne sans toucher au code.
        if let Some(p) = std::env::var("AMTHE_REPLAY_DB")
            .ok()
            .filter(|p| !p.is_empty() && p != "none" && p != ":memory:")
        {
            g = g.replay_db(&p)?;
        }
        if let Ok(addr) = std::env::var("AMTHE_GUARD_ONLINE") {
            if !addr.trim().is_empty() {
                let (host, port) = addr
                    .trim()
                    .rsplit_once(':')
                    .ok_or(AuthzError::Live("bad_online_address"))?;
                let port = port
                    .parse()
                    .map_err(|_| AuthzError::Live("bad_online_address"))?;
                g = g.online(if host.is_empty() { "127.0.0.1" } else { host }, port);
            }
        }
        if let Ok(ca) = std::env::var("AMTHE_TLS_CA_PATH") {
            if !ca.trim().is_empty() {
                let read = |k: &str| {
                    std::env::var(k)
                        .ok()
                        .filter(|p| !p.is_empty())
                        .map(std::fs::read)
                        .transpose()
                };
                let bad = |_| AuthzError::Live("bad_tls_config");
                let trust = std::fs::read(ca.trim()).map_err(bad)?;
                let cert = read("AMTHE_TLS_CLIENT_CERT_PATH").map_err(bad)?;
                let key = read("AMTHE_TLS_CLIENT_KEY_PATH").map_err(bad)?;
                let name = std::env::var("AMTHE_TLS_SERVER_NAME")
                    .ok()
                    .filter(|n| !n.is_empty())
                    .unwrap_or_else(|| "localhost".into());
                g = g.online_tls(&trust, cert.as_deref(), key.as_deref(), &name)?;
            }
        }
        Ok(g)
    }

    /// Parler TLS au serveur en direct : `trust_pem` (la CA, ou le certificat
    /// du serveur), certificat client pour le TLS mutuel, nom attendu dans le
    /// certificat. Configuration illisible : `bad_tls_config`.
    pub fn online_tls(
        mut self,
        trust_pem: &[u8],
        client_cert_pem: Option<&[u8]>,
        client_key_pem: Option<&[u8]>,
        server_name: &str,
    ) -> Result<Self, AuthzError> {
        let cfg = super::tls::client_config(trust_pem, client_cert_pem, client_key_pem)
            .map_err(|_| AuthzError::Live("bad_tls_config"))?;
        rustls::pki_types::ServerName::try_from(server_name.to_string())
            .map_err(|_| AuthzError::Live("bad_tls_config"))?;
        self.online_tls = Some((cfg, server_name.to_string()));
        Ok(self)
    }

    /// Registre durable des jetons executes (fichier SQLite, table
    /// `used_tokens_v2` du garde Python). Ouverture impossible :
    /// `replay_db_unavailable`.
    pub fn replay_db(mut self, path: &str) -> Result<Self, AuthzError> {
        let c = rusqlite::Connection::open(path)
            .map_err(|_| AuthzError::Live("replay_db_unavailable"))?;
        c.busy_timeout(Duration::from_secs(5))
            .map_err(|_| AuthzError::Live("replay_db_unavailable"))?;
        c.execute_batch(
            "CREATE TABLE IF NOT EXISTS used_tokens_v2 (key TEXT PRIMARY KEY, expires_at INTEGER);
             CREATE TABLE IF NOT EXISTS guard_clock (id INTEGER PRIMARY KEY CHECK (id = 1), latest INTEGER NOT NULL);",
        )
        .map_err(|_| AuthzError::Live("replay_db_unavailable"))?;
        self.replay = Some(Mutex::new(c));
        Ok(self)
    }

    /// Avant d'executer, consommer aussi le jeton aupres du serveur AMTHE
    /// (`purpose=token_status`, `consume=true`), reponse signee et nonce neuf.
    /// Serveur muet ou reponse douteuse : `status_unavailable` (ferme).
    pub fn online(mut self, host: &str, port: u16) -> Self {
        self.online = Some((host.to_string(), port));
        self
    }

    /// Delai d'attente du serveur en direct (5 s par defaut).
    pub fn online_timeout(mut self, d: Duration) -> Self {
        self.online_timeout = d;
        self
    }

    /// Duree du souvenir d'une etape executee, au-dela de l'expiration de son
    /// jeton (86400 s par defaut).
    /// Refuse (`expired`) a token issued more than `secs` seconds ago,
    /// whatever its expiry. 0 turns it off. AMTHE_TOKEN_MAX_AGE_SECS sets it.
    pub fn max_age(mut self, secs: u64) -> Self {
        self.max_age = (secs > 0).then_some(secs);
        self
    }

    pub fn step_memory(mut self, secs: u64) -> Self {
        self.step_memory = secs;
        self.used = Mutex::new(UsedTokens::new().with_step_memory(secs));
        self
    }

    /// Accepte un jeton non lie a la cle de l'agent (meme processus que
    /// l'agent : rien ne voyage sur un lien).
    pub fn allow_unbound_tokens(mut self) -> Self {
        self.require_proof = false;
        self
    }

    /// Accepte un jeton sans arguments fixes (action sans autre argument que
    /// son montant).
    pub fn allow_unbound_args(mut self) -> Self {
        self.require_args = false;
        self
    }

    /// Tolerance d'horloge, en secondes (5 par defaut).
    pub fn skew(mut self, secs: u64) -> Self {
        self.skew = secs;
        self
    }

    /// Lit le jeton d'une reponse `action_authorization` (ses champs
    /// `INTENT_PAYLOAD`). `None` si la decision n'est pas `allowed` ou si un
    /// champ manque : rien n'est alors permis.
    pub fn token_from_fields(f: &HashMap<String, String>) -> Option<Token> {
        if f.get("decision").map(String::as_str) != Some("allowed") {
            return None;
        }
        let g = |k: &str| f.get(k).cloned();
        let auth = Authorization {
            agent: g("receiver")?,
            action: g("action")?,
            request_id: g("request_id")?,
            issued_at: f.get("issued_at")?.parse().ok()?,
            expires_at: f.get("expires_at")?.parse().ok()?,
            audit_hash: g("audit_hash")?,
            amount: g("amount"),
            agent_key: g("agent_key"),
            args_sha256: g("args_sha256"),
            policy_hash: g("policy_hash"),
            mandate: g("mandate"),
            on_behalf_of: g("on_behalf_of"),
        };
        Some(Token {
            auth,
            signature: g("authorization")?,
        })
    }

    /// Vrai si l'une des cles du serveur valide `sig`.
    fn verifies(&self, msg: &[u8], sig: &Signature) -> bool {
        self.keys.iter().any(|k| k.verify(msg, sig).is_ok())
    }

    /// Verifie le jeton pour cet appel, a l'instant `now` (secondes unix),
    /// SANS le consommer. Ordre de la spec, section 7.3.
    pub fn check_at(&self, t: &Token, call: &Call, now: u64) -> Result<(), AuthzError> {
        let a = &t.auth;
        if !a.is_single_line() {
            return Err(AuthzError::BadSignature);
        }
        let sig: [u8; 64] = hex::decode(&t.signature)
            .ok()
            .and_then(|b| b.try_into().ok())
            .ok_or(AuthzError::BadSignature)?;
        if !self.verifies(a.message().as_bytes(), &Signature::from_bytes(&sig)) {
            return Err(AuthzError::BadSignature);
        }
        if a.action != call.action {
            return Err(AuthzError::WrongAction);
        }
        if call.agent.is_some_and(|x| x != a.agent) {
            return Err(AuthzError::WrongAgent);
        }
        if call.amount.is_some() || a.amount.is_some() {
            match (
                call.amount.and_then(decimal),
                a.amount.as_deref().and_then(decimal),
            ) {
                (Some(x), Some(y)) if x == y => {}
                _ => return Err(AuthzError::WrongAmount),
            }
        }
        verify_proof(a, call.proof, call.body, self.require_proof)?;
        match a.args_sha256.as_deref() {
            Some(want) => {
                let got = call.args.and_then(|v| args_sha256(v).ok());
                if got.as_deref() != Some(want) {
                    return Err(AuthzError::WrongArgs);
                }
            }
            None if self.require_args => return Err(AuthzError::UnboundArgs),
            None => {}
        }
        if a.issued_at > now + self.skew {
            return Err(AuthzError::NotYetValid);
        }
        if now > a.expires_at + self.skew
            || self
                .max_age
                .is_some_and(|m| now > a.issued_at.saturating_add(m) + self.skew)
        {
            return Err(AuthzError::Expired);
        }
        Ok(())
    }

    /// Verifie puis consomme le jeton (usage unique), a l'instant `now`.
    pub fn admit_at(&self, t: &Token, call: &Call, now: u64) -> Result<(), AuthzError> {
        self.check_at(t, call, now)?;
        let mut latest = self.latest.lock().unwrap_or_else(|e| e.into_inner());
        if now.saturating_add(self.skew) < *latest {
            return Err(AuthzError::Live("clock_went_back"));
        }
        if let Some(db) = &self.replay {
            let mut db = db.lock().unwrap_or_else(|e| e.into_inner());
            let key = format!("{}\n{}", t.auth.agent, t.auth.request_id);
            let keep = t.auth.expires_at.max(now.saturating_add(self.step_memory)) as i64;
            // Heure la plus recente, menage et inscription : une seule
            // transaction, partagee par tous les processus du fichier. Une
            // erreur annule tout (rollback a la sortie).
            let unavailable = |_| AuthzError::Live("replay_db_unavailable");
            let tx = db
                .transaction_with_behavior(rusqlite::TransactionBehavior::Immediate)
                .map_err(unavailable)?;
            let stored: Option<i64> = tx
                .query_row("SELECT latest FROM guard_clock WHERE id = 1", [], |r| {
                    r.get(0)
                })
                .map(Some)
                .or_else(|e| match e {
                    rusqlite::Error::QueryReturnedNoRows => Ok(None),
                    e => Err(e),
                })
                .map_err(unavailable)?;
            if stored.is_some_and(|l| (now.saturating_add(self.skew) as i64) < l) {
                return Err(AuthzError::Live("clock_went_back"));
            }
            tx.execute(
                "INSERT INTO guard_clock VALUES (1, ?1) ON CONFLICT(id) DO UPDATE SET latest = MAX(latest, excluded.latest)",
                [now as i64],
            )
            .map_err(unavailable)?;
            tx.execute(
                "DELETE FROM used_tokens_v2 WHERE expires_at < ?1",
                [now.saturating_sub(self.skew) as i64],
            )
            .map_err(unavailable)?;
            match tx.execute(
                "INSERT INTO used_tokens_v2 VALUES (?1, ?2)",
                rusqlite::params![key, keep],
            ) {
                Ok(_) => {}
                Err(rusqlite::Error::SqliteFailure(e, _))
                    if e.code == rusqlite::ErrorCode::ConstraintViolation =>
                {
                    return Err(AuthzError::AlreadyUsed)
                }
                Err(_) => return Err(AuthzError::Live("replay_db_unavailable")),
            }
            tx.commit().map_err(unavailable)?;
        }
        self.used
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .consume(&t.auth, now, self.skew)?;
        *latest = (*latest).max(now);
        drop(latest);
        if self.online.is_some() {
            match self.live_status(t, true) {
                "valid" => {}
                "used" => return Err(AuthzError::AlreadyUsed),
                s => return Err(AuthzError::Live(s)),
            }
        }
        Ok(())
    }

    /// Demande au serveur si le jeton vaut encore (spec 7.6), et le consomme
    /// avec `consume`. Sans `online` : `valid`.
    pub fn live_status(&self, t: &Token, consume: bool) -> &'static str {
        let Some((host, port)) = &self.online else {
            return "valid";
        };
        let nonce = hex::encode(rand::random::<[u8; 16]>());
        let extra = if consume {
            format!(
                ", consume=true, token_proof={}",
                super::server_key::consume_proof(&t.signature)
            )
        } else {
            String::new()
        };
        let text = format!("#!AMTHE v5.0.0 MODE=A\nMETA [encoder=amthe_guard, produced_by=amthe_guard]\n\
                            INTENT_PAYLOAD [purpose=token_status, sender=amthe_guard, receiver=server, audit_hash={}, nonce={nonce}{extra}]\n---END---\n",
                           t.auth.audit_hash);
        let Some(raw) = send_raw(
            host,
            *port,
            &text,
            self.online_timeout,
            self.online_tls.as_ref(),
        ) else {
            return "status_unavailable";
        };
        let Some(line) = raw.lines().find(|l| l.starts_with("INTENT_PAYLOAD [")) else {
            return "status_unavailable";
        };
        let body = line
            .trim_start_matches("INTENT_PAYLOAD [")
            .trim_end_matches(']');
        let f: HashMap<&str, &str> = body
            .split(", ")
            .filter_map(|p| p.split_once('=').map(|(k, v)| (k.trim(), v.trim())))
            .collect();
        let get = |k: &str| f.get(k).copied().unwrap_or("");
        if get("purpose") != "token_status"
            || get("nonce") != nonce
            || get("audit_hash") != t.auth.audit_hash
            || (consume && get("consume") != "true")
        {
            return "status_unavailable";
        }
        let msg = format!(
            "amthe-token-status-v1\naudit_hash={}\nstatus={}\nnonce={nonce}\nchecked_at={}{}",
            t.auth.audit_hash,
            get("status"),
            get("checked_at"),
            if consume { "\nconsume=true" } else { "" }
        );
        let sig: Option<[u8; 64]> = hex::decode(get("signature"))
            .ok()
            .and_then(|b| b.try_into().ok());
        if !sig.is_some_and(|s| self.verifies(msg.as_bytes(), &Signature::from_bytes(&s))) {
            return "status_unavailable";
        }
        match get("status") {
            "valid" => "valid",
            "used" => "used",
            "expired" => "expired",
            "revoked" => "revoked",
            "stopped" => "stopped",
            "unknown" => "unknown",
            "policy_changed" => "policy_changed",
            _ => "status_unavailable",
        }
    }

    /// Verifie puis consomme le jeton, maintenant.
    pub fn admit(&self, t: &Token, call: &Call) -> Result<(), AuthzError> {
        self.admit_at(t, call, unix_now())
    }

    /// Execute `f` SEULEMENT avec un jeton valide jamais utilise.
    pub fn run<R>(&self, t: &Token, call: &Call, f: impl FnOnce() -> R) -> Result<R, AuthzError> {
        self.admit(t, call)?;
        Ok(f())
    }
}

/// Red team 2026-12-22: `timeout` bounds the WHOLE exchange (before, each
/// read: a hostile server sending one byte at a time held the guard
/// forever), and a token status answer is at most 64 KiB.
fn send_raw(
    host: &str,
    port: u16,
    text: &str,
    timeout: Duration,
    tls: Option<&(std::sync::Arc<rustls::ClientConfig>, String)>,
) -> Option<String> {
    /// Le socket, avec l'echeance de tout l'echange : chaque lecture ou
    /// ecriture recoit le temps qui reste, et echoue une fois l'echeance
    /// passee. Sous TLS aussi : rustls peut lire plusieurs fois le socket pour
    /// un seul enregistrement, qu'un faux serveur enverrait octet par octet.
    struct Deadline {
        tcp: TcpStream,
        until: std::time::Instant,
    }
    impl Deadline {
        fn left(&self) -> std::io::Result<Duration> {
            match self.until.checked_duration_since(std::time::Instant::now()) {
                Some(d) if !d.is_zero() => Ok(d),
                _ => Err(std::io::ErrorKind::TimedOut.into()),
            }
        }
    }
    impl Read for Deadline {
        fn read(&mut self, b: &mut [u8]) -> std::io::Result<usize> {
            let left = self.left()?;
            self.tcp.set_read_timeout(Some(left))?;
            self.tcp.read(b)
        }
    }
    impl Write for Deadline {
        fn write(&mut self, b: &[u8]) -> std::io::Result<usize> {
            let left = self.left()?;
            self.tcp.set_write_timeout(Some(left))?;
            self.tcp.write(b)
        }
        fn flush(&mut self) -> std::io::Result<()> {
            self.tcp.flush()
        }
    }

    let until = std::time::Instant::now() + timeout;
    let addr = (host, port).to_socket_addrs().ok()?.next()?;
    let tcp = TcpStream::connect_timeout(&addr, timeout).ok()?;
    let raw = Deadline { tcp, until };
    let mut s: Box<dyn ReadWrite> = match tls {
        None => Box::new(raw),
        Some((cfg, name)) => {
            let name = rustls::pki_types::ServerName::try_from(name.clone()).ok()?;
            let conn = rustls::ClientConnection::new(cfg.clone(), name).ok()?;
            Box::new(rustls::StreamOwned::new(conn, raw))
        }
    };
    s.write_all(text.as_bytes()).ok()?;
    s.flush().ok()?;
    let mut buf = Vec::new();
    let mut chunk = [0u8; 16384];
    loop {
        let n = s.read(&mut chunk).ok()?;
        if n == 0 {
            return None;
        }
        let from = buf.len().saturating_sub(8);
        buf.extend_from_slice(&chunk[..n]);
        if buf[from..].windows(9).any(|w| w == b"---END---") {
            return String::from_utf8(buf).ok();
        }
        if buf.len() > 64 << 10 {
            return None;
        }
    }
}

trait ReadWrite: Read + Write {}
impl<T: Read + Write> ReadWrite for T {}

fn unix_now() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0)
}

impl AuthzError {
    /// Le verdict, tel que la spec (section 7.3) et les autres SDK le nomment.
    pub fn as_str(&self) -> &'static str {
        match self {
            AuthzError::BadKey => "bad_key",
            AuthzError::BadSignature => "bad_signature",
            AuthzError::WrongAction => "wrong_action",
            AuthzError::WrongAgent => "wrong_agent",
            AuthzError::Expired => "expired",
            AuthzError::NotYetValid => "not_yet_valid",
            AuthzError::WrongAmount => "wrong_amount",
            AuthzError::ProofRequired => "proof_required",
            AuthzError::BadProof => "bad_proof",
            AuthzError::UnboundToken => "unbound_token",
            AuthzError::AlreadyUsed => "already_used",
            AuthzError::WrongArgs => "wrong_args",
            AuthzError::UnboundArgs => "unbound_args",
            AuthzError::Live(s) => s,
        }
    }
}

/// `amthe_parser --guard-check` : lit sur l'entree standard une liste de cas
/// JSON `{server_key, token: {agent, action, request_id, issued_at,
/// expires_at, audit_hash, signature, amount?, agent_key?, args_sha256?,
/// policy_hash?, mandate?, on_behalf_of?}, call: {action, agent?, amount?,
/// args?, proof?, body?}, now, require_proof, require_args}` et ecrit le
/// verdict de chacun (`ok` ou le refus). Sert a comparer ce garde a ceux des
/// autres langages, sur de vrais jetons du serveur.
pub fn check_cli() -> i32 {
    use std::io::Read;
    let mut input = String::new();
    if std::io::stdin().read_to_string(&mut input).is_err() {
        return 2;
    }
    let cases: Vec<serde_json::Value> = match serde_json::from_str(&input) {
        Ok(v) => v,
        Err(e) => {
            println!(
                "{}",
                serde_json::json!({"error": format!("entree illisible : {e}")})
            );
            return 2;
        }
    };
    let out: Vec<String> = cases
        .iter()
        .map(|c| {
            let s = |v: &serde_json::Value, k: &str| v[k].as_str().map(str::to_string);
            let t = &c["token"];
            let token = Token {
                auth: Authorization {
                    agent: s(t, "agent").unwrap_or_default(),
                    action: s(t, "action").unwrap_or_default(),
                    request_id: s(t, "request_id").unwrap_or_default(),
                    issued_at: t["issued_at"].as_u64().unwrap_or(0),
                    expires_at: t["expires_at"].as_u64().unwrap_or(0),
                    audit_hash: s(t, "audit_hash").unwrap_or_default(),
                    amount: s(t, "amount"),
                    agent_key: s(t, "agent_key"),
                    args_sha256: s(t, "args_sha256"),
                    policy_hash: s(t, "policy_hash"),
                    mandate: s(t, "mandate"),
                    on_behalf_of: s(t, "on_behalf_of"),
                },
                signature: s(t, "signature").unwrap_or_default(),
            };
            let mut g = match Guard::new(c["server_key"].as_str().unwrap_or("")) {
                Ok(g) => g,
                Err(e) => return e.as_str().to_string(),
            };
            if c["require_proof"] == false {
                g = g.allow_unbound_tokens();
            }
            if c["require_args"] == false {
                g = g.allow_unbound_args();
            }
            let k = &c["call"];
            let body = k["body"].as_str().unwrap_or("");
            let call = Call {
                action: k["action"].as_str().unwrap_or(""),
                agent: k["agent"].as_str(),
                amount: k["amount"].as_str(),
                args: k.get("args"),
                proof: k["proof"].as_str(),
                body: body.as_bytes(),
            };
            match g.check_at(&token, &call, c["now"].as_u64().unwrap_or_else(unix_now)) {
                Ok(()) => "ok".to_string(),
                Err(e) => e.as_str().to_string(),
            }
        })
        .collect();
    println!("{}", serde_json::json!(out));
    0
}

// --------------------------------------------- JSON canonique des arguments

/// Arguments sans forme canonique (nombre non fini, entier au-dela de 2^53).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ArgsError(pub String);

const MAX_SAFE: u64 = 1 << 53;

/// Nombre au format ECMAScript (`Number.prototype.toString`), comme
/// `amthe_guard.canonical_args` en Python et `canonicalArgs` en TypeScript.
fn es_number(f: f64) -> Result<String, ArgsError> {
    if !f.is_finite() {
        return Err(ArgsError("nombre non fini".into()));
    }
    // Au-dela de 2^53, tout double est un entier, et sa forme canonique
    // (`8000000000000000000` pour `8e18`) se relirait comme un entier hors
    // plage, refuse : meme refus quelle que soit l'ecriture, dans tous les SDK
    // (trouve par fuzz/fuzz_targets/canonical_args.rs, 2026-12-19).
    if f.abs() > MAX_SAFE as f64 {
        return Err(ArgsError("number beyond 2^53".into()));
    }
    if f == 0.0 {
        return Ok("0".into());
    }
    let (sign, f) = if f < 0.0 { ("-", -f) } else { ("", f) };
    let e = format!("{f:e}"); // chiffres les plus courts qui relisent f : "1.2345e20"
    let (mant, exp) = e.split_once('e').expect("format {:e}");
    let digits = mant.replace('.', "");
    let exp: i64 = exp.parse().expect("exposant");
    let digits = ties_to_even(f, digits, exp);
    let (n, k) = (exp + 1, digits.len() as i64);
    Ok(if k <= n && n <= 21 {
        format!("{sign}{digits}{}", "0".repeat((n - k) as usize))
    } else if 0 < n && n <= 21 {
        format!("{sign}{}.{}", &digits[..n as usize], &digits[n as usize..])
    } else if -6 < n && n <= 0 {
        format!("{sign}0.{}{digits}", "0".repeat((-n) as usize))
    } else {
        let m = if k > 1 {
            format!("{}.{}", &digits[..1], &digits[1..])
        } else {
            digits.clone()
        };
        format!(
            "{sign}{m}e{}{}",
            if n - 1 < 0 { "-" } else { "+" },
            (n - 1).abs()
        )
    })
}

/// Ecart avec ECMAScript trouve au red team du 2026-12-22 : quand deux
/// ecritures les plus courtes relisent le meme double et sont a egale distance
/// de sa valeur exacte, ECMAScript (et Python, Go, Java) prend celle dont le
/// dernier chiffre est pair ; `format!("{:e}")` prenait celle du dessus
/// (`-1397524057064040.25` donnait `...040.3` au lieu de `...040.2`), donc une
/// autre empreinte que les autres SDK.
fn ties_to_even(f: f64, digits: String, exp: i64) -> String {
    let b = digits.as_bytes();
    let last = b[b.len() - 1] - b'0';
    if last.is_multiple_of(2) {
        return digits;
    }
    // Valeur exacte du double : au plus 767 chiffres significatifs.
    let exact = format!("{f:.1100e}");
    let (m, e) = exact.split_once('e').expect("format {:e}");
    if e.parse::<i64>().ok() != Some(exp) {
        return digits;
    }
    let exact_digits = m.replace('.', "");
    let exact_digits = exact_digits.trim_end_matches('0');
    let head = &digits[..digits.len() - 1];
    for alt in [last - 1, last + 1] {
        if alt > 9 {
            continue;
        }
        let low = last.min(alt);
        // Milieu exact entre les deux ecritures : le plus petit suivi d'un 5.
        if exact_digits == format!("{head}{low}5") {
            let cand = format!("{head}{alt}");
            let text = format!("{}.{}e{exp}", &cand[..1], &cand[1..]);
            if text.parse::<f64>().ok() == Some(f) {
                return cand;
            }
        }
    }
    digits
}

fn json_string(s: &str, out: &mut String) {
    out.push('"');
    for c in s.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\u{8}' => out.push_str("\\b"),
            '\u{c}' => out.push_str("\\f"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if (c as u32) < 0x20 => out.push_str(&format!("\\u{:04x}", c as u32)),
            c => out.push(c),
        }
    }
    out.push('"');
}

fn canon(v: &serde_json::Value, out: &mut String) -> Result<(), ArgsError> {
    use serde_json::Value;
    match v {
        Value::Null => out.push_str("null"),
        Value::Bool(b) => out.push_str(if *b { "true" } else { "false" }),
        Value::String(s) => json_string(s, out),
        Value::Number(n) => {
            if let Some(i) = n.as_i64() {
                if i.unsigned_abs() > MAX_SAFE {
                    return Err(ArgsError("entier au-dela de 2^53".into()));
                }
                out.push_str(&i.to_string());
            } else if let Some(u) = n.as_u64() {
                if u > MAX_SAFE {
                    return Err(ArgsError("entier au-dela de 2^53".into()));
                }
                out.push_str(&u.to_string());
            } else {
                out.push_str(&es_number(
                    n.as_f64()
                        .ok_or_else(|| ArgsError("nombre illisible".into()))?,
                )?);
            }
        }
        Value::Array(items) => {
            out.push('[');
            for (i, x) in items.iter().enumerate() {
                if i > 0 {
                    out.push(',');
                }
                canon(x, out)?;
            }
            out.push(']');
        }
        Value::Object(m) => {
            // serde_json reserve ces cles a ses jetons internes (RawValue) :
            // un objet qui en commence une ne se relit pas. Refusees partout,
            // pour que l'ordre des cles ne change pas la reponse.
            if m.keys().any(|k| k.starts_with("$serde_json::private::")) {
                return Err(ArgsError("cle reservee".into()));
            }
            let mut keys: Vec<&String> = m.keys().collect();
            keys.sort_by(|a, b| a.encode_utf16().cmp(b.encode_utf16()));
            out.push('{');
            for (i, k) in keys.into_iter().enumerate() {
                if i > 0 {
                    out.push(',');
                }
                json_string(k, out);
                out.push(':');
                canon(&m[k], out)?;
            }
            out.push('}');
        }
    }
    Ok(())
}

/// JSON canonique des arguments d'une action (spec 7.8) : cles triees par
/// unites UTF-16, aucun espace, nombres ECMAScript, UTF-8.
pub fn canonical_args(v: &serde_json::Value) -> Result<String, ArgsError> {
    let mut s = String::new();
    canon(v, &mut s)?;
    Ok(s)
}

/// Lecture stricte du corps d'un appel (2026-12-22, red team) : refuse une
/// cle repetee (serde_json garde la derniere, d'autres lecteurs la premiere),
/// une cle reservee de serde_json (`{"$serde_json::private::RawValue":"1"}` se
/// lisait `1`, avant meme que `canonical_args` ne la voie), un entier au-dela
/// de 2^53, un demi-caractere UTF-16 isole et un texte qui n'est pas de
/// l'UTF-8 ; comme `strict_json_loads` (Python), `strictJsonCheck`
/// (TypeScript), `ParseArgs` (Go) et `Json.parseArgs` (Java). Donner la meme
/// valeur au garde (`Call::args`) et a l'outil.
/// Imbrication maximale d'un corps d'arguments : 100 tableaux ou objets, la
/// meme limite dans les cinq SDK (2026-12-22, red team).
pub const MAX_ARGS_DEPTH: usize = 100;

pub fn parse_args(body: &[u8]) -> Result<serde_json::Value, ArgsError> {
    use serde::de::{Deserialize, Deserializer, MapAccess, SeqAccess, Visitor};
    use serde_json::{Map, Value};

    struct Strict(Value);
    struct V;
    impl<'de> Visitor<'de> for V {
        type Value = Strict;
        fn expecting(&self, f: &mut std::fmt::Formatter) -> std::fmt::Result {
            f.write_str("une valeur JSON")
        }
        fn visit_bool<E>(self, b: bool) -> Result<Strict, E> {
            Ok(Strict(Value::Bool(b)))
        }
        fn visit_i64<E>(self, n: i64) -> Result<Strict, E> {
            Ok(Strict(Value::from(n)))
        }
        fn visit_u64<E>(self, n: u64) -> Result<Strict, E> {
            Ok(Strict(Value::from(n)))
        }
        fn visit_f64<E: serde::de::Error>(self, n: f64) -> Result<Strict, E> {
            serde_json::Number::from_f64(n)
                .map(|n| Strict(Value::Number(n)))
                .ok_or_else(|| E::custom("nombre non fini"))
        }
        fn visit_str<E>(self, s: &str) -> Result<Strict, E> {
            Ok(Strict(Value::String(s.to_owned())))
        }
        fn visit_string<E>(self, s: String) -> Result<Strict, E> {
            Ok(Strict(Value::String(s)))
        }
        fn visit_unit<E>(self) -> Result<Strict, E> {
            Ok(Strict(Value::Null))
        }
        fn visit_seq<A: SeqAccess<'de>>(self, mut a: A) -> Result<Strict, A::Error> {
            let mut out = Vec::new();
            while let Some(Strict(v)) = a.next_element()? {
                out.push(v);
            }
            Ok(Strict(Value::Array(out)))
        }
        fn visit_map<A: MapAccess<'de>>(self, mut a: A) -> Result<Strict, A::Error> {
            use serde::de::Error;
            let mut out = Map::new();
            while let Some(k) = a.next_key::<String>()? {
                if k.starts_with("$serde_json::private::") {
                    return Err(A::Error::custom("cle reservee"));
                }
                if out.contains_key(&k) {
                    return Err(A::Error::custom(format!("cle repetee : {k}")));
                }
                let Strict(v) = a.next_value()?;
                out.insert(k, v);
            }
            Ok(Strict(Value::Object(out)))
        }
    }
    impl<'de> Deserialize<'de> for Strict {
        fn deserialize<D: Deserializer<'de>>(d: D) -> Result<Self, D::Error> {
            d.deserialize_any(V)
        }
    }

    let text = std::str::from_utf8(body)
        .map_err(|_| ArgsError("corps qui n'est pas de l'UTF-8 valide".into()))?;
    let mut de = serde_json::Deserializer::from_str(text);
    let Strict(v) =
        Strict::deserialize(&mut de).map_err(|e| ArgsError(format!("JSON illisible : {e}")))?;
    de.end()
        .map_err(|_| ArgsError("texte apres la valeur JSON".into()))?;
    // 100 tableaux ou objets au plus, comme les autres SDK (serde_json
    // refusait des 128, Go acceptait 1001).
    let mut todo = vec![(&v, 1usize)];
    while let Some((x, d)) = todo.pop() {
        let kids: Vec<&Value> = match x {
            Value::Array(a) => a.iter().collect(),
            Value::Object(o) => o.values().collect(),
            _ => continue,
        };
        if d > MAX_ARGS_DEPTH {
            return Err(ArgsError(format!(
                "arguments imbriques sur plus de {MAX_ARGS_DEPTH} niveaux"
            )));
        }
        todo.extend(kids.into_iter().map(|k| (k, d + 1)));
    }
    canonical_args(&v)?;
    Ok(v)
}

/// Empreinte des arguments exacts : sha256 hex de leur JSON canonique.
pub fn args_sha256(v: &serde_json::Value) -> Result<String, ArgsError> {
    Ok(hex::encode(Sha256::digest(canonical_args(v)?.as_bytes())))
}

#[cfg(test)]
mod tests {
    use super::*;
    use ed25519_dalek::{Signer, SigningKey};
    use serde_json::json;

    #[test]
    fn canonical_args_match_the_shared_vectors() {
        let path = concat!(
            env!("CARGO_MANIFEST_DIR"),
            "/sdk/typescript/test/args_vectors.json"
        );
        let vectors: Vec<serde_json::Value> =
            serde_json::from_str(&std::fs::read_to_string(path).unwrap()).unwrap();
        assert!(vectors.len() >= 4);
        for v in vectors {
            assert_eq!(
                canonical_args(&v["args"]).unwrap(),
                v["canonical"].as_str().unwrap(),
                "{v}"
            );
            assert_eq!(
                args_sha256(&v["args"]).unwrap(),
                v["sha256"].as_str().unwrap()
            );
        }
        assert!(canonical_args(&json!({"x": 9007199254740993u64})).is_err());
        // Cle reservee de serde_json : refusee quelle que soit sa place.
        let late: serde_json::Value =
            serde_json::from_str(r#"{"a":1,"$serde_json::private::RawValue":2}"#).unwrap();
        assert!(canonical_args(&late).is_err());
        // 8e18 ecrit en exposant : refuse comme 8000000000000000000.
        let big: serde_json::Value = serde_json::from_str(r#"{"x": 8e18}"#).unwrap();
        assert!(canonical_args(&big).is_err());
        assert_eq!(
            canonical_args(&json!({"x": 9007199254740992.0})).unwrap(),
            r#"{"x":9007199254740992}"#
        );
    }

    struct Fixture {
        server: SigningKey,
        agent: SigningKey,
    }

    impl Fixture {
        fn new() -> Self {
            Fixture {
                server: SigningKey::from_bytes(&[7; 32]),
                agent: SigningKey::from_bytes(&[9; 32]),
            }
        }
        fn guard(&self) -> Guard {
            Guard::new(&hex::encode(self.server.verifying_key().to_bytes())).unwrap()
        }
        fn token(&self, rid: &str, args: Option<&serde_json::Value>, bind: bool) -> Token {
            let auth = Authorization {
                agent: "bot".into(),
                action: "refund_order".into(),
                request_id: rid.into(),
                issued_at: 1000,
                expires_at: 1060,
                audit_hash: "sha256:ab".into(),
                amount: Some("80".into()),
                agent_key: bind.then(|| hex::encode(self.agent.verifying_key().to_bytes())),
                args_sha256: args.map(|a| args_sha256(a).unwrap()),
                policy_hash: None,
                mandate: None,
                on_behalf_of: None,
            };
            let signature = hex::encode(self.server.sign(auth.message().as_bytes()).to_bytes());
            Token { auth, signature }
        }
        fn proof(&self, t: &Token, body: &[u8]) -> String {
            let msg = super::super::server_key::proof_message(
                &t.auth,
                &hex::encode(Sha256::digest(body)),
            );
            hex::encode(self.agent.sign(msg.as_bytes()).to_bytes())
        }
    }

    #[test]
    fn one_call_checks_everything_and_is_closed_by_default() {
        let fx = Fixture::new();
        let g = fx.guard();
        let args = json!({"order_id": 42, "amount": 80});
        let other = json!({"order_id": 43, "amount": 80});
        let body = br#"{"order_id":42}"#;
        let t = fx.token("r1", Some(&args), true);
        let p = fx.proof(&t, body);
        let ok = Call::new("refund_order")
            .agent("bot")
            .amount("80.0")
            .args(&args)
            .proof(&p, body);
        let v = |t: &Token, c: &Call| g.check_at(t, c, 1010).err().map(|e| e.as_str());

        assert_eq!(v(&t, &ok), None);
        assert_eq!(
            v(
                &t,
                &Call {
                    action: "wipe_db",
                    ..ok.clone()
                }
            ),
            Some("wrong_action")
        );
        assert_eq!(v(&t, &ok.clone().agent("eve")), Some("wrong_agent"));
        assert_eq!(v(&t, &ok.clone().amount("8000")), Some("wrong_amount"));
        assert_eq!(
            v(
                &t,
                &Call {
                    proof: None,
                    ..ok.clone()
                }
            ),
            Some("proof_required")
        );
        assert_eq!(
            v(&t, &ok.clone().proof(&p, b"autre corps")),
            Some("bad_proof")
        );
        assert_eq!(
            v(&t, &ok.clone().args(&other)),
            Some("wrong_args"),
            "commande 43 avec le jeton de la 42"
        );
        assert_eq!(
            v(
                &t,
                &Call {
                    args: None,
                    ..ok.clone()
                }
            ),
            Some("wrong_args")
        );
        assert_eq!(g.check_at(&t, &ok, 2000).unwrap_err().as_str(), "expired");
        assert_eq!(
            g.check_at(&t, &ok, 900).unwrap_err().as_str(),
            "not_yet_valid"
        );
        let forged = Token {
            signature: t.signature.replace(&t.signature[..2], "00"),
            ..t.clone()
        };
        assert_eq!(v(&forged, &ok), Some("bad_signature"));

        // Ferme par defaut : jeton non lie, ou sans arguments fixes.
        let plain = fx.token("r2", Some(&args), false);
        assert_eq!(v(&plain, &ok), Some("unbound_token"));
        let no_args = fx.token("r3", None, true);
        let p3 = fx.proof(&no_args, body);
        assert_eq!(
            v(&no_args, &ok.clone().proof(&p3, body)),
            Some("unbound_args")
        );
        let relaxed = fx.guard().allow_unbound_tokens().allow_unbound_args();
        assert!(relaxed.check_at(&plain, &ok, 1010).is_ok());
        assert!(relaxed
            .check_at(&no_args, &ok.clone().proof(&p3, body), 1010)
            .is_ok());

        // Usage unique.
        assert!(g.admit_at(&t, &ok, 1010).is_ok());
        assert_eq!(
            g.admit_at(&t, &ok, 1011).unwrap_err().as_str(),
            "already_used"
        );
    }

    #[test]
    fn max_age_refuses_an_old_token_before_its_expiry() {
        let fx = Fixture::new();
        let t = fx.token("r1", None, false);
        let call = Call::new("refund_order").agent("bot").amount("80");
        let g = fx
            .guard()
            .allow_unbound_tokens()
            .allow_unbound_args()
            .skew(0);
        assert!(
            g.check_at(&t, &call, 1010).is_ok(),
            "sans max_age, valide jusqu'a expires_at"
        );
        let short = fx
            .guard()
            .allow_unbound_tokens()
            .allow_unbound_args()
            .skew(0)
            .max_age(5);
        assert!(short.check_at(&t, &call, 1004).is_ok());
        assert_eq!(
            short.check_at(&t, &call, 1010).unwrap_err().as_str(),
            "expired"
        );
        let off = fx
            .guard()
            .allow_unbound_tokens()
            .allow_unbound_args()
            .skew(0)
            .max_age(0);
        assert!(off.check_at(&t, &call, 1010).is_ok(), "0 : pas de limite");
    }

    #[test]
    fn a_line_break_cannot_move_a_signed_field() {
        // The signed text joins fields with line breaks. A value holding one
        // could swallow the next field and keep the signature valid: here the
        // args hash moves into audit_hash, and a guard that allows unbound
        // args would run order 43 with the token of order 42.
        let fx = Fixture::new();
        let args = json!({"order_id": 42});
        let other = json!({"order_id": 43});
        let t = fx.token("r1", Some(&args), false);
        let mut moved = t.clone();
        moved.auth.audit_hash = format!(
            "{}\namount=80\nargs_sha256={}",
            t.auth.audit_hash,
            t.auth.args_sha256.clone().unwrap()
        );
        moved.auth.amount = None;
        moved.auth.args_sha256 = None;
        assert_eq!(moved.auth.message(), t.auth.message(), "same signed text");
        let relaxed = fx.guard().allow_unbound_tokens().allow_unbound_args();
        let call = Call::new("refund_order").agent("bot").args(&other);
        assert_eq!(
            relaxed.check_at(&moved, &call, 1010).unwrap_err().as_str(),
            "bad_signature"
        );
    }

    #[test]
    fn run_executes_only_with_a_valid_unused_token() {
        let fx = Fixture::new();
        let g = fx.guard().allow_unbound_tokens();
        let args = json!({"order_id": 42});
        let mut t = fx.token("r9", Some(&args), false);
        // Fenetre autour de maintenant, pour `run` (horloge reelle).
        let now = unix_now();
        t.auth.issued_at = now;
        t.auth.expires_at = now + 60;
        t.signature = hex::encode(fx.server.sign(t.auth.message().as_bytes()).to_bytes());
        let call = Call::new("refund_order").amount("80").args(&args);
        let mut runs = 0;
        assert!(g.run(&t, &call, || runs += 1).is_ok());
        assert_eq!(
            g.run(&t, &call, || runs += 1).unwrap_err(),
            AuthzError::AlreadyUsed
        );
        assert_eq!(runs, 1);
    }

    #[test]
    fn a_token_is_read_from_the_answer_fields() {
        let fx = Fixture::new();
        let t = fx.token("r5", None, false);
        let mut f: HashMap<String, String> = [
            ("decision", "allowed"),
            ("receiver", "bot"),
            ("action", "refund_order"),
            ("request_id", "r5"),
            ("issued_at", "1000"),
            ("expires_at", "1060"),
            ("audit_hash", "sha256:ab"),
            ("amount", "80"),
        ]
        .into_iter()
        .map(|(k, v)| (k.to_string(), v.to_string()))
        .collect();
        f.insert("authorization".into(), t.signature.clone());
        assert_eq!(Guard::token_from_fields(&f), Some(t));
        f.insert("decision".into(), "denied".into());
        assert_eq!(Guard::token_from_fields(&f), None);
        f.insert("decision".into(), "allowed".into());
        f.remove("authorization");
        assert_eq!(
            Guard::token_from_fields(&f),
            None,
            "allowed sans signature ne permet rien"
        );
    }

    /// Faux serveur AMTHE : repond `status` a une demande token_status, signe
    /// par `key` (celle du serveur, ou une autre pour une fausse reponse).
    fn fake_server(key: SigningKey, status: &'static str) -> u16 {
        let l = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
        let port = l.local_addr().unwrap().port();
        std::thread::spawn(move || {
            for mut c in l.incoming().flatten() {
                let mut buf = vec![0u8; 8192];
                let n = c.read(&mut buf).unwrap_or(0);
                let req = String::from_utf8_lossy(&buf[..n]).to_string();
                let field = |k: &str| {
                    req.split(&format!("{k}="))
                        .nth(1)
                        .map(|r| r.split([',', ']']).next().unwrap().to_string())
                        .unwrap_or_default()
                };
                let (ah, nonce, consume) = (
                    field("audit_hash"),
                    field("nonce"),
                    req.contains("consume=true"),
                );
                let msg = format!("amthe-token-status-v1\naudit_hash={ah}\nstatus={status}\nnonce={nonce}\nchecked_at=1010{}",
                                  if consume { "\nconsume=true" } else { "" });
                let sig = hex::encode(key.sign(msg.as_bytes()).to_bytes());
                let _ = c.write_all(format!("META [status=processed]\nINTENT_PAYLOAD [purpose=token_status, sender=server, audit_hash={ah}, \
                     status={status}, nonce={nonce}, checked_at=1010{}, signature={sig}]\n---END---\n",
                     if consume { ", consume=true" } else { "" }).as_bytes());
            }
        });
        port
    }

    #[test]
    fn single_use_holds_across_guards_with_a_replay_db_or_online() {
        // Audit 2 (2026-12-18) : le registre etait en memoire ; un second
        // processus, ou un redemarrage, acceptait de nouveau le meme jeton.
        let fx = Fixture::new();
        let args = json!({"order_id": 42, "amount": 80});
        let t = fx.token("r9", Some(&args), true);
        let body = b"x";
        let p = fx.proof(&t, body);
        let ok = Call::new("refund_order")
            .amount("80")
            .args(&args)
            .proof(&p, body);

        let dir = std::env::temp_dir().join(format!("amthe_replay_{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let db = dir.join("used.db");
        let _ = std::fs::remove_file(&db);
        let a = fx.guard().replay_db(db.to_str().unwrap()).unwrap();
        let b = fx.guard().replay_db(db.to_str().unwrap()).unwrap();
        assert!(a.admit_at(&t, &ok, 1010).is_ok());
        assert_eq!(
            b.admit_at(&t, &ok, 1010).unwrap_err().as_str(),
            "already_used",
            "autre processus"
        );
        drop((a, b));
        let restarted = fx.guard().replay_db(db.to_str().unwrap()).unwrap();
        assert_eq!(
            restarted.admit_at(&t, &ok, 1011).unwrap_err().as_str(),
            "already_used",
            "apres redemarrage"
        );
        assert_eq!(
            fx.guard()
                .replay_db(dir.join("absent/x.db").to_str().unwrap())
                .err()
                .map(|e| e.as_str()),
            Some("replay_db_unavailable")
        );

        let at = |status: &'static str, key: SigningKey| {
            let g = fx.guard().online("127.0.0.1", fake_server(key, status));
            g.admit_at(&t, &ok, 1010).err().map(|e| e.as_str())
        };
        let server = || SigningKey::from_bytes(&[7; 32]);
        assert_eq!(at("valid", server()), None);
        assert_eq!(
            at("used", server()),
            Some("already_used"),
            "consomme par un autre garde"
        );
        assert_eq!(
            at("stopped", server()),
            Some("stopped"),
            "arret d'urgence apres emission"
        );
        assert_eq!(at("revoked", server()), Some("revoked"));
        assert_eq!(
            at("valid", SigningKey::from_bytes(&[8; 32])),
            Some("status_unavailable"),
            "fausse reponse"
        );
        let dead = std::net::TcpListener::bind("127.0.0.1:0")
            .unwrap()
            .local_addr()
            .unwrap()
            .port();
        let g = fx
            .guard()
            .online("127.0.0.1", dead)
            .online_timeout(Duration::from_millis(300));
        assert_eq!(
            g.admit_at(&t, &ok, 1010).unwrap_err().as_str(),
            "status_unavailable",
            "serveur muet : ferme"
        );
        let _ = std::fs::remove_dir_all(&dir);
    }

    // -- Serveur hostile (red team 2026-12-22) --------------------------------

    /// Faux serveur qui envoie sans fin, sans `---END---` : un octet toutes les
    /// 100 ms (`drip`) ou des blocs de 64 Kio (`flood`).
    fn endless_server(drip: bool) -> u16 {
        use std::io::{BufRead, BufReader, Write};
        let l = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
        let port = l.local_addr().unwrap().port();
        std::thread::spawn(move || {
            for c in l.incoming().flatten() {
                std::thread::spawn(move || {
                    let mut r = BufReader::new(c.try_clone().unwrap());
                    let mut line = String::new();
                    while r.read_line(&mut line).map(|n| n > 0).unwrap_or(false)
                        && !line.starts_with("---END---")
                    {
                        line.clear();
                    }
                    let mut c = c;
                    let junk = vec![b'A'; 1 << 16];
                    for _ in 0..(1 << 15) {
                        let w = if drip {
                            c.write_all(b"x")
                        } else {
                            c.write_all(&junk)
                        };
                        if w.is_err() {
                            return;
                        }
                        if drip {
                            std::thread::sleep(Duration::from_millis(100));
                        }
                    }
                });
            }
        });
        port
    }

    #[test]
    fn a_hostile_server_never_holds_the_online_guard_past_its_timeout() {
        // Avant : le delai valait pour chaque lecture ; un octet toutes les
        // 100 ms tenait le garde sans fin.
        let fx = Fixture::new();
        let t = fx.token("r1", None, false);
        // Muet : accepte, ne lit rien, ne repond rien.
        let silent = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
        let silent_port = silent.local_addr().unwrap().port();
        std::thread::spawn(move || {
            let _kept: Vec<_> = silent.incoming().take(1).collect();
            std::thread::sleep(Duration::from_secs(10));
        });
        let g = fx
            .guard()
            .online("127.0.0.1", silent_port)
            .online_timeout(Duration::from_secs(2));
        let start = std::time::Instant::now();
        assert_eq!(g.live_status(&t, true), "status_unavailable");
        assert!(
            start.elapsed() < Duration::from_secs(4),
            "silent : {:?}",
            start.elapsed()
        );
        for drip in [true, false] {
            let g = fx
                .guard()
                .online("127.0.0.1", endless_server(drip))
                .online_timeout(Duration::from_secs(2));
            let start = std::time::Instant::now();
            assert_eq!(g.live_status(&t, true), "status_unavailable");
            assert!(
                start.elapsed() < Duration::from_secs(4),
                "drip={drip} : {:?}",
                start.elapsed()
            );
        }
    }

    /// Faux serveur TLS (2026-12-22). `mode` : `honest` (reponse signee),
    /// `drip` (un octet en clair toutes les 100 ms, chacun dans son
    /// enregistrement TLS), `slow_record` (UNE reponse signee, dont les octets
    /// chiffres partent un par un toutes les 100 ms : rustls lit le socket
    /// plusieurs fois pour un seul enregistrement).
    fn tls_server(key: SigningKey, pki: &super::super::tls::TestPki, mode: &'static str) -> u16 {
        use std::io::{Read, Write};
        let certs: Vec<_> = rustls_pemfile::certs(&mut &pki.server_cert_pem[..])
            .collect::<Result<_, _>>()
            .unwrap();
        let k = rustls_pemfile::private_key(&mut &pki.server_key_pem[..])
            .unwrap()
            .unwrap();
        let _ = rustls::crypto::aws_lc_rs::default_provider().install_default();
        let cfg = std::sync::Arc::new(
            rustls::ServerConfig::builder()
                .with_no_client_auth()
                .with_single_cert(certs, k)
                .unwrap(),
        );
        let l = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
        let port = l.local_addr().unwrap().port();
        std::thread::spawn(move || {
            for c in l.incoming().flatten() {
                let (cfg, key) = (cfg.clone(), key.clone());
                std::thread::spawn(move || {
                    let mut tcp = c;
                    let mut conn = rustls::ServerConnection::new(cfg).unwrap();
                    let mut req = Vec::new();
                    // Poignee de main, puis la requete jusqu'a ---END---.
                    while !req.windows(9).any(|w| w == b"---END---") {
                        if conn.complete_io(&mut tcp).is_err() {
                            return;
                        }
                        let mut b = [0u8; 4096];
                        match conn.reader().read(&mut b) {
                            Ok(n) => req.extend_from_slice(&b[..n]),
                            Err(e) if e.kind() == std::io::ErrorKind::WouldBlock => {}
                            Err(_) => return,
                        }
                    }
                    let req = String::from_utf8_lossy(&req).to_string();
                    let field = |k: &str| {
                        req.split(&format!("{k}="))
                            .nth(1)
                            .map(|r| r.split([',', ']']).next().unwrap().to_string())
                            .unwrap_or_default()
                    };
                    let (ah, nonce) = (field("audit_hash"), field("nonce"));
                    let msg = format!("amthe-token-status-v1\naudit_hash={ah}\nstatus=valid\nnonce={nonce}\nchecked_at=1010\nconsume=true");
                    let sig = hex::encode(key.sign(msg.as_bytes()).to_bytes());
                    let answer = format!("INTENT_PAYLOAD [purpose=token_status, sender=server, audit_hash={ah}, status=valid, \
                                          nonce={nonce}, checked_at=1010, consume=true, signature={sig}]\n---END---\n");
                    match mode {
                        "honest" => {
                            let _ = conn.writer().write_all(answer.as_bytes());
                            let _ = conn.complete_io(&mut tcp);
                        }
                        "drip" => {
                            for _ in 0..600 {
                                if conn.writer().write_all(b"x").is_err()
                                    || conn.complete_io(&mut tcp).is_err()
                                {
                                    return;
                                }
                                std::thread::sleep(Duration::from_millis(100));
                            }
                        }
                        _ => {
                            let _ = conn.writer().write_all(answer.as_bytes());
                            let mut wire = Vec::new();
                            while conn.wants_write() {
                                conn.write_tls(&mut wire).unwrap();
                            }
                            for b in wire {
                                if tcp.write_all(&[b]).is_err() {
                                    return;
                                }
                                std::thread::sleep(Duration::from_millis(100));
                            }
                        }
                    }
                });
            }
        });
        port
    }

    #[test]
    fn the_online_guard_speaks_tls_and_keeps_its_timeout_under_tls() {
        let fx = Fixture::new();
        let t = fx.token("r1", None, false);
        let pki = super::super::tls::generate_test_pki(vec!["localhost".into()], "guard").unwrap();
        let guard = |port| {
            fx.guard()
                .online("127.0.0.1", port)
                .online_timeout(Duration::from_secs(2))
                .online_tls(&pki.ca_cert_pem, None, None, "localhost")
                .unwrap()
        };
        let server = || SigningKey::from_bytes(&[7; 32]);
        assert_eq!(
            guard(tls_server(server(), &pki, "honest")).live_status(&t, true),
            "valid"
        );
        // Un autre nom que celui du certificat : refuse.
        let other = fx
            .guard()
            .online("127.0.0.1", tls_server(server(), &pki, "honest"))
            .online_tls(&pki.ca_cert_pem, None, None, "example.com")
            .unwrap();
        assert_eq!(other.live_status(&t, true), "status_unavailable");
        // Sans TLS face a un serveur TLS : refuse, sans attendre.
        let plain = fx
            .guard()
            .online("127.0.0.1", tls_server(server(), &pki, "honest"))
            .online_timeout(Duration::from_secs(2));
        assert_eq!(plain.live_status(&t, true), "status_unavailable");
        for mode in ["drip", "slow_record"] {
            let start = std::time::Instant::now();
            assert_eq!(
                guard(tls_server(server(), &pki, mode)).live_status(&t, true),
                "status_unavailable",
                "{mode}"
            );
            assert!(
                start.elapsed() < Duration::from_secs(4),
                "{mode} : {:?}",
                start.elapsed()
            );
        }
        assert_eq!(
            fx.guard()
                .online_tls(b"pas un certificat", None, None, "localhost")
                .err()
                .map(|e| e.as_str()),
            Some("bad_tls_config")
        );
    }

    // -- Horloge manipulee (2026-12-22, menace T6) ---------------------------

    fn timed(fx: &Fixture, rid: &str, issued: u64) -> Token {
        let mut t = fx.token(rid, None, false);
        t.auth.issued_at = issued;
        t.auth.expires_at = issued + 60;
        t.signature = hex::encode(fx.server.sign(t.auth.message().as_bytes()).to_bytes());
        t
    }

    fn verdict(g: &Guard, t: &Token, now: u64) -> &'static str {
        let call = Call::new("refund_order").agent("bot").amount("80");
        match g.admit_at(t, &call, now) {
            Ok(()) => "ok",
            Err(e) => e.as_str(),
        }
    }

    #[test]
    fn a_manipulated_clock_never_runs_a_token_twice() {
        let fx = Fixture::new();
        let open = || {
            fx.guard()
                .allow_unbound_tokens()
                .allow_unbound_args()
                .skew(5)
        };
        let g = open();
        assert_eq!(verdict(&g, &timed(&fx, "r", 1000), 1066), "expired");
        assert_eq!(verdict(&g, &timed(&fx, "r", 1000), 994), "not_yet_valid");
        assert_eq!(verdict(&g, &timed(&fx, "A", 1000), 1050), "ok");
        assert_eq!(verdict(&g, &timed(&fx, "A", 1000), 1046), "already_used");
        assert_eq!(verdict(&g, &timed(&fx, "B", 1000), 1046), "ok");

        // Le serveur et le garde sautent de deux jours en avant (jeton F signe
        // la-bas), puis reviennent : un garde sur le meme fichier refuse.
        let dir = std::env::temp_dir().join(format!("amthe_clock_{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let db = dir.join("replay.db");
        let _ = std::fs::remove_file(&db);
        let db = db.to_str().unwrap();
        let g1 = open().replay_db(db).unwrap();
        assert_eq!(verdict(&g1, &timed(&fx, "A", 1000), 1010), "ok");
        let far = 1010 + 2 * 86_400;
        assert_eq!(verdict(&g1, &timed(&fx, "F", far - 10), far), "ok");
        let g2 = open().replay_db(db).unwrap();
        assert_eq!(
            verdict(&g2, &timed(&fx, "A", 1000), 1020),
            "clock_went_back"
        );
        assert_eq!(
            verdict(&g1, &timed(&fx, "C", 1000), 1020),
            "clock_went_back"
        );
        // Le fichier est celui du garde Python : meme table, meme regle.
        let c = rusqlite::Connection::open(db).unwrap();
        let latest: i64 = c
            .query_row("SELECT latest FROM guard_clock WHERE id = 1", [], |r| {
                r.get(0)
            })
            .unwrap();
        assert_eq!(latest, far as i64);
        let _ = std::fs::remove_dir_all(&dir);
    }

    /// 2026-12-22 : le garde Rust lit l'heure UNE fois par admission
    /// (`admit` -> `admit_at(.., unix_now())`) : elle ne change pas entre la
    /// verification et l'inscription. Ici, elle saute entre les presentations
    /// (deux jours en arriere, en avant, aller-retour), en memoire et sur un
    /// fichier partage : le jeton passe une fois au plus.
    #[test]
    fn a_clock_that_jumps_between_presentations_never_runs_a_token_twice() {
        let fx = Fixture::new();
        let open = || {
            fx.guard()
                .allow_unbound_tokens()
                .allow_unbound_args()
                .skew(5)
        };
        let dir = std::env::temp_dir().join(format!("amthe_jump_{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let t = timed(&fx, "move", 200_000);
        for (i, jumps) in [
            vec![200_010, 200_010 - 2 * 86_400],
            vec![200_010, 200_010 + 2 * 86_400],
            vec![200_010, 199_900, 200_010],
        ]
        .into_iter()
        .enumerate()
        {
            for durable in [false, true] {
                let db = dir.join(format!("r{i}.db"));
                let _ = std::fs::remove_file(&db);
                let mk = || {
                    if durable {
                        open().replay_db(db.to_str().unwrap()).unwrap()
                    } else {
                        open()
                    }
                };
                let (g, other) = (mk(), mk());
                let mut runs = 0;
                for now in jumps.iter().chain(jumps.iter()) {
                    if verdict(&g, &t, *now) == "ok" {
                        runs += 1;
                    }
                }
                if durable {
                    for _ in 0..3 {
                        if verdict(&other, &t, 200_010) == "ok" {
                            runs += 1;
                        }
                    }
                }
                assert!(runs <= 1, "{jumps:?} durable={durable} : {runs} executions");
            }
        }
        let _ = std::fs::remove_dir_all(&dir);
    }
}
