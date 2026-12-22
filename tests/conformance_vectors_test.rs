//! tests/conformance_vectors_test.rs -- le serveur Rust verifie les memes
//! vecteurs que Python (conformance/vectors.json, 2026-11-25).
//!
//! Signature : le message JSON du vecteur passe par l'entree JSON
//! (`json_gateway::json_to_wire`), puis par le vrai lecteur ; les octets
//! canoniques doivent etre exactement ceux du vecteur, et la signature doit
//! etre acceptee par `signing::check_signature`.
//! Jetons : le message canonique et chaque verdict doivent etre ceux du
//! vecteur.

use amthe_parser::server::audit::signing_bytes;
use amthe_parser::server::json_gateway::json_to_wire;
use amthe_parser::server::parser::parse_payload;
use amthe_parser::server::server_key::{verify_authorization, Authorization, AuthzError};
use amthe_parser::signing::{check_signature, SignatureCheck};

fn vectors() -> serde_json::Value {
    let path = concat!(env!("CARGO_MANIFEST_DIR"), "/conformance/vectors.json");
    serde_json::from_str(&std::fs::read_to_string(path).expect("conformance/vectors.json")).unwrap()
}

#[test]
fn signing_vectors_match_the_server() {
    let v = vectors();
    for case in v["signing"].as_array().unwrap() {
        let name = case["name"].as_str().unwrap();
        let payload = parse_payload(&json_to_wire(&case["message"]).unwrap()).unwrap();
        let canon = String::from_utf8(signing_bytes(&payload)).unwrap();
        assert_eq!(
            canon,
            case["canonical"].as_str().unwrap(),
            "octets canoniques, vecteur {name}"
        );
        assert_eq!(
            check_signature(&payload),
            SignatureCheck::Valid,
            "signature, vecteur {name}"
        );
    }
}

#[test]
fn token_vectors_match_the_server() {
    let v = vectors();
    let t = &v["token"];
    let f = &t["fields"];
    let s = |k: &str| f[k].as_str().unwrap().to_string();
    let base = Authorization {
        agent: s("agent"),
        action: s("action"),
        request_id: s("request_id"),
        issued_at: f["issued_at"].as_u64().unwrap(),
        expires_at: f["expires_at"].as_u64().unwrap(),
        audit_hash: s("audit_hash"),
        amount: f["amount"].as_str().map(String::from),
        agent_key: None,
        args_sha256: None,
        policy_hash: None,
        mandate: None,
        on_behalf_of: None,
    };
    assert_eq!(base.message(), t["message"].as_str().unwrap());
    let key = t["server_public_key"].as_str().unwrap();
    let sig = t["signature"].as_str().unwrap();
    for c in t["verdicts"].as_array().unwrap() {
        let mut a = base.clone();
        if let Some(over) = c["token"].as_object() {
            if let Some(amount) = over.get("amount") {
                a.amount = amount.as_str().map(str::to_string);
            }
            if let Some(h) = over.get("audit_hash").and_then(|h| h.as_str()) {
                a.audit_hash = h.to_string();
            }
        }
        let got = verify_authorization(
            key,
            &a,
            sig,
            c["action"].as_str().unwrap(),
            c["agent"].as_str(),
            c["amount"].as_str(),
            c["now"].as_u64().unwrap(),
            t["skew"].as_u64().unwrap(),
        );
        let got = match got {
            Ok(()) => "ok",
            Err(AuthzError::BadSignature) => "bad_signature",
            Err(AuthzError::BadKey) => "bad_key",
            Err(AuthzError::WrongAction) => "wrong_action",
            Err(AuthzError::WrongAgent) => "wrong_agent",
            Err(AuthzError::WrongAmount) => "wrong_amount",
            Err(AuthzError::Expired) => "expired",
            Err(AuthzError::NotYetValid) => "not_yet_valid",
            Err(AuthzError::ProofRequired) => "proof_required",
            Err(AuthzError::BadProof) => "bad_proof",
            Err(AuthzError::UnboundToken) => "unbound_token",
            Err(AuthzError::AlreadyUsed) => "already_used",
            Err(AuthzError::WrongArgs) => "wrong_args",
            Err(AuthzError::UnboundArgs) => "unbound_args",
            Err(AuthzError::Live(s)) => s,
        };
        assert_eq!(
            got,
            c["expect"].as_str().unwrap(),
            "verdict : {}",
            c["case"]
        );
    }
}

// -- Liaison, corps d'arguments et montants (2026-12-22, red team) ------------
// Les memes jetons lies, preuves, corps et montants que les quatre SDK.

fn vector_auth(t: &serde_json::Value) -> Authorization {
    let f = &t["fields"];
    let s = |k: &str| f[k].as_str().map(String::from);
    let a = Authorization {
        agent: s("agent").unwrap(),
        action: s("action").unwrap(),
        request_id: s("request_id").unwrap(),
        issued_at: f["issued_at"].as_u64().unwrap(),
        expires_at: f["expires_at"].as_u64().unwrap(),
        audit_hash: s("audit_hash").unwrap(),
        amount: s("amount"),
        agent_key: s("agent_key"),
        args_sha256: s("args_sha256"),
        policy_hash: None,
        mandate: None,
        on_behalf_of: None,
    };
    assert_eq!(a.message(), t["message"].as_str().unwrap());
    a
}

#[test]
fn binding_vectors_match_the_server() {
    let v = vectors();
    run_binding(&v, v["token"]["server_public_key"].as_str().unwrap(), None);
}

/// Plusieurs cles du serveur (2026-12-22) : memes verdicts, ou
/// bad_signature, ou pas de garde.
#[test]
fn server_keys_vectors_match_the_server() {
    use amthe_parser::server::guard::Guard;
    let v = vectors();
    for k in v["server_keys"]["cases"].as_array().unwrap() {
        let keys = k["keys"].as_str().unwrap();
        match k["expect"].as_str().unwrap() {
            "bad_key" => assert!(Guard::new(keys).is_err(), "{}", k["case"]),
            "same" => run_binding(&v, keys, None),
            other => run_binding(&v, keys, Some(other)),
        }
    }
}

fn run_binding(v: &serde_json::Value, server: &str, force: Option<&str>) {
    use amthe_parser::server::guard::{parse_args, Call, Guard, Token};
    use amthe_parser::server::server_key::proof_message;
    use sha2::{Digest, Sha256};
    let b = &v["binding"];
    let bound = vector_auth(&b["bound"]);
    let body_hash = hex::encode(Sha256::digest(br#"{"amount":80,"order_id":42}"#));
    assert_eq!(
        proof_message(&bound, &body_hash),
        b["proof_message"].as_str().unwrap()
    );
    for c in b["cases"].as_array().unwrap() {
        let which = &b[c["token"].as_str().unwrap()];
        let token = Token {
            auth: vector_auth(which),
            signature: which["signature"].as_str().unwrap().to_string(),
        };
        let mut g = Guard::new(server).unwrap().skew(0);
        if !c["require_proof"].as_bool().unwrap() {
            g = g.allow_unbound_tokens();
        }
        if !c["require_args"].as_bool().unwrap() {
            g = g.allow_unbound_args();
        }
        let body = c["body"].as_str().unwrap().as_bytes();
        let args = c["args"]
            .as_str()
            .map(|a| parse_args(a.as_bytes()).unwrap());
        let mut call = Call::new("refund_order").agent("bot").amount("80");
        if let Some(p) = c["proof"].as_str() {
            call = call.proof(p, body);
        }
        if let Some(a) = &args {
            call = call.args(a);
        }
        let got = match g.check_at(&token, &call, 1010) {
            Ok(()) => "ok",
            Err(e) => e.as_str(),
        };
        let want = force.unwrap_or_else(|| c["expect"].as_str().unwrap());
        assert_eq!(got, want, "{} [{server}]", c["case"]);
    }
}

#[test]
fn args_body_vectors_match_the_server() {
    use amthe_parser::server::guard::{args_sha256, parse_args};
    for a in vectors()["args"].as_array().unwrap() {
        let body = a["body"].as_str().unwrap();
        let got = parse_args(body.as_bytes())
            .ok()
            .and_then(|v| args_sha256(&v).ok());
        assert_eq!(
            got.as_deref(),
            a["sha256"].as_str(),
            "{}",
            &body[..body.len().min(80)]
        );
    }
}

#[test]
fn amount_vectors_match_the_server() {
    use amthe_parser::server::server_key::decimal;
    for a in vectors()["amounts"].as_array().unwrap() {
        let x = decimal(a["a"].as_str().unwrap());
        let y = decimal(a["b"].as_str().unwrap());
        let equal = x.is_some() && y.is_some() && x == y;
        assert_eq!(equal, a["equal"].as_bool().unwrap(), "{a}");
    }
}
