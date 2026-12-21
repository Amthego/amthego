//! Le lecteur de messages texte (ce qui arrive sur le port TCP) : aucune
//! entree ne le fait planter, et ce qu'il accepte se relit pareil une fois
//! passe en JSON puis de nouveau en texte (pas deux lectures du meme message).
#![no_main]
use amthe_parser::server::{json_gateway, parser};
use libfuzzer_sys::fuzz_target;

fuzz_target!(|data: &[u8]| {
    let Ok(text) = std::str::from_utf8(data) else {
        return;
    };
    let Ok(first) = parser::parse_payload(text) else {
        return;
    };
    let json = json_gateway::wire_to_json(text);
    if let Ok(again) = json_gateway::json_to_wire(&json) {
        let second =
            parser::parse_payload(&again).expect("le texte produit depuis le JSON doit se relire");
        assert_eq!(
            first.intent, second.intent,
            "INTENT_PAYLOAD change par l'aller-retour JSON"
        );
        assert_eq!(
            first.meta, second.meta,
            "META change par l'aller-retour JSON"
        );
        assert_eq!(
            first.relations, second.relations,
            "RELATION change par l'aller-retour JSON"
        );
    }
});
