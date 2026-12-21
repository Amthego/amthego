//! Les conditions d'une regle publiee (`amount_at_most=500`...) : aucune ne
//! fait planter le serveur, et le texte de regle montre dans un refus
//! (`rule_text`) ne peut pas casser la reponse (pas de `,` `[` `]` `"`, ni de
//! saut de ligne, ni caractere de controle : trouve le 2026-12-19).
#![no_main]
use amthe_parser::server::action_authorization::{rule_text, Conditions, Rule};
use libfuzzer_sys::fuzz_target;
use std::collections::HashMap;

fuzz_target!(|attrs: Vec<(String, String)>| {
    let m: HashMap<String, String> = attrs.into_iter().collect();
    let c = Conditions::from_attrs(&m);
    let _ = c.describe();
    let r = Rule {
        subject: "role:x".into(),
        object: "pay".into(),
        modality: "MAY".into(),
        authorized: true,
        author: None,
        reason: None,
        why_ignored: None,
        conditions: c,
    };
    let t = rule_text(&r);
    assert!(!t.contains([',', '[', ']', '"', '\n', '\r']), "{t:?}");
    assert!(!t.chars().any(char::is_control), "{t:?}");
    assert_eq!(t, t.trim(), "{t:?}");
});
