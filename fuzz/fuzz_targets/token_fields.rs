//! La garde (systeme qui execute) : un jeton signe pour UN appel ne vaut pour
//! aucun autre. On signe un jeton de reference, puis on en change les champs
//! au hasard ; la garde ne doit accepter que le jeton d'origine, tel quel.
//! En particulier, aucun deplacement de texte d'un champ a l'autre (un saut
//! de ligne dans une valeur) ne doit garder la signature valide.
#![no_main]
use amthe_parser::server::guard::{args_sha256, Call, Guard, Token};
use amthe_parser::server::server_key::{Authorization, ServerKey};
use arbitrary::Arbitrary;
use libfuzzer_sys::fuzz_target;
use std::sync::OnceLock;

#[derive(Arbitrary, Debug)]
struct Edit {
    agent: Option<String>,
    action: Option<String>,
    request_id: Option<String>,
    issued_at: Option<u64>,
    expires_at: Option<u64>,
    audit_hash: Option<String>,
    amount: Option<Option<String>>,
    args_sha256: Option<Option<String>>,
    policy_hash: Option<Option<String>>,
    mandate: Option<Option<String>>,
    on_behalf_of: Option<Option<String>>,
    call_amount: Option<String>,
    with_args: bool,
    unbound_ok: bool,
}

fn args() -> &'static serde_json::Value {
    static A: OnceLock<serde_json::Value> = OnceLock::new();
    A.get_or_init(|| serde_json::json!({"order_id": 42}))
}

fn base() -> Authorization {
    Authorization {
        agent: "bot".into(),
        action: "pay".into(),
        request_id: "r1".into(),
        issued_at: 1_000,
        expires_at: 1_060,
        audit_hash: "sha256:aa".into(),
        amount: Some("500".into()),
        agent_key: None,
        args_sha256: Some(args_sha256(args()).expect("args")),
        policy_hash: Some("sha256:cc".into()),
        mandate: Some("m1".into()),
        on_behalf_of: Some("alice".into()),
    }
}

fn setup() -> &'static (ServerKey, String) {
    static K: OnceLock<(ServerKey, String)> = OnceLock::new();
    K.get_or_init(|| {
        let k = ServerKey::ephemeral();
        let sig = k.sign_hex(base().message().as_bytes());
        (k, sig)
    })
}

fuzz_target!(|e: Edit| {
    let (key, sig) = setup();
    let mut a = base();
    if let Some(v) = e.agent {
        a.agent = v
    }
    if let Some(v) = e.action {
        a.action = v
    }
    if let Some(v) = e.request_id {
        a.request_id = v
    }
    if let Some(v) = e.issued_at {
        a.issued_at = v
    }
    if let Some(v) = e.expires_at {
        a.expires_at = v
    }
    if let Some(v) = e.audit_hash {
        a.audit_hash = v
    }
    if let Some(v) = e.amount {
        a.amount = v
    }
    if let Some(v) = e.args_sha256 {
        a.args_sha256 = v
    }
    if let Some(v) = e.policy_hash {
        a.policy_hash = v
    }
    if let Some(v) = e.mandate {
        a.mandate = v
    }
    if let Some(v) = e.on_behalf_of {
        a.on_behalf_of = v
    }
    let mut g = Guard::new(&key.public_hex()).expect("cle");
    if e.unbound_ok {
        g = g.allow_unbound_tokens().allow_unbound_args();
    }
    let call = Call {
        action: &a.action.clone(),
        agent: Some(&a.agent.clone()),
        amount: e.call_amount.as_deref(),
        args: e.with_args.then(args),
        proof: None,
        body: b"",
    };
    let t = Token {
        auth: a.clone(),
        signature: sig.clone(),
    };
    if g.check_at(&t, &call, 1_030).is_ok() {
        assert_eq!(a, base(), "jeton modifie accepte : {a:?}");
    }
});
