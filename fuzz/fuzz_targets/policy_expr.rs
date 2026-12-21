//! Les conditions `when` des regles (CEL restreint) : aucune expression ne
//! fait planter le lecteur ni le verificateur de types.
#![no_main]
use amthe_parser::server::policy_expr;
use libfuzzer_sys::fuzz_target;

fuzz_target!(|data: &[u8]| {
    let Ok(s) = std::str::from_utf8(data) else {
        return;
    };
    if let Ok(e) = policy_expr::parse(s) {
        let _ = policy_expr::typecheck(&e, None, &Default::default());
    }
});
