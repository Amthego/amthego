//! The signed token text names one set of fields, and one only: read back
//! line by line, it gives the same token. A field with a line break breaks
//! this (it could take the place of the next field, 2026-12-19), so the
//! guards refuse such a token; this target checks the rule is enough.
#![no_main]
use amthe_parser::server::server_key::Authorization;
use arbitrary::Arbitrary;
use libfuzzer_sys::fuzz_target;

#[derive(Arbitrary, Debug)]
struct Fields {
    agent: String,
    action: String,
    request_id: String,
    issued_at: u64,
    expires_at: u64,
    audit_hash: String,
    amount: Option<String>,
    agent_key: Option<String>,
    args_sha256: Option<String>,
    policy_hash: Option<String>,
    mandate: Option<String>,
    on_behalf_of: Option<String>,
}

fn read_back(text: &str) -> Option<Authorization> {
    let mut lines = text.split('\n');
    if lines.next()? != "amthe-authz-v1" {
        return None;
    }
    let mut f = std::collections::BTreeMap::new();
    let order = [
        "agent",
        "action",
        "request_id",
        "issued_at",
        "expires_at",
        "audit_hash",
        "amount",
        "agent_key",
        "args_sha256",
        "policy_hash",
        "mandate",
        "on_behalf_of",
    ];
    let mut at = 0;
    for line in lines {
        let (k, v) = line.split_once('=')?;
        let i = order.iter().position(|o| *o == k)?;
        if i < at {
            return None;
        }
        at = i + 1;
        f.insert(k, v.to_string());
    }
    Some(Authorization {
        agent: f.remove("agent")?,
        action: f.remove("action")?,
        request_id: f.remove("request_id")?,
        issued_at: f.remove("issued_at")?.parse().ok()?,
        expires_at: f.remove("expires_at")?.parse().ok()?,
        audit_hash: f.remove("audit_hash")?,
        amount: f.remove("amount"),
        agent_key: f.remove("agent_key"),
        args_sha256: f.remove("args_sha256"),
        policy_hash: f.remove("policy_hash"),
        mandate: f.remove("mandate"),
        on_behalf_of: f.remove("on_behalf_of"),
    })
}

fuzz_target!(|x: Fields| {
    let a = Authorization {
        agent: x.agent,
        action: x.action,
        request_id: x.request_id,
        issued_at: x.issued_at,
        expires_at: x.expires_at,
        audit_hash: x.audit_hash,
        amount: x.amount,
        agent_key: x.agent_key,
        args_sha256: x.args_sha256,
        policy_hash: x.policy_hash,
        mandate: x.mandate,
        on_behalf_of: x.on_behalf_of,
    };
    if a.is_single_line() {
        assert_eq!(
            read_back(&a.message()).as_ref(),
            Some(&a),
            "two tokens could share this signed text"
        );
    }
});
