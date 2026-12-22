//! Garde Rust du test entre langues : crossreplay REQUETE_JSON -> verdict.
//! REQUETE : {"store": fichier SQLite, "now", "server_key", "token", "op": "run"}.
use amthe_parser::server::guard::{Call, Guard, Token};
use amthe_parser::server::server_key::Authorization;

fn main() {
    let r: serde_json::Value = serde_json::from_str(&std::env::args().nth(1).unwrap()).unwrap();
    let t = &r["token"];
    let s = |k: &str| t[k].as_str().map(String::from);
    let token = Token {
        auth: Authorization {
            agent: s("agent").unwrap(),
            action: s("action").unwrap(),
            request_id: s("request_id").unwrap(),
            issued_at: t["issued_at"].as_u64().unwrap(),
            expires_at: t["expires_at"].as_u64().unwrap(),
            audit_hash: s("audit_hash").unwrap(),
            amount: s("amount"),
            agent_key: None,
            args_sha256: None,
            policy_hash: None,
            mandate: None,
            on_behalf_of: None,
        },
        signature: s("signature").unwrap(),
    };
    let g = Guard::new(r["server_key"].as_str().unwrap())
        .unwrap()
        .allow_unbound_tokens()
        .allow_unbound_args()
        .skew(5)
        .replay_db(r["store"].as_str().unwrap())
        .unwrap();
    let call = Call::new(&token.auth.action)
        .agent(&token.auth.agent)
        .amount(token.auth.amount.as_deref().unwrap_or(""));
    let now = r["now"].as_f64().unwrap() as u64;
    match g.admit_at(&token, &call, now) {
        Ok(()) => println!("ok"),
        Err(e) => println!("{}", e.as_str()),
    }
}
