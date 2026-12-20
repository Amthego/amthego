//! La passerelle JSON (`POST /v1/message`) : un message JSON accepte devient
//! un texte que le lecteur relit avec EXACTEMENT les memes champs. Sinon, ce
//! que l'expediteur a signe (en JSON) ne serait pas ce que le serveur lit.
#![no_main]
use amthe_parser::server::{json_gateway, parser};
use libfuzzer_sys::fuzz_target;
use serde_json::Value;

fn strings(v: Option<&Value>) -> std::collections::HashMap<String, String> {
    v.and_then(Value::as_object)
        .map(|m| {
            m.iter()
                .map(|(k, v)| (k.clone(), v.as_str().unwrap_or_default().to_string()))
                .collect()
        })
        .unwrap_or_default()
}

fuzz_target!(|data: &[u8]| {
    let Ok(msg) = serde_json::from_slice::<Value>(data) else {
        return;
    };
    let Ok(wire) = json_gateway::json_to_wire(&msg) else {
        return;
    };
    let p = parser::parse_payload(&wire)
        .unwrap_or_else(|e| panic!("texte refuse par le lecteur: {e:?}\n{wire}"));
    assert_eq!(
        p.intent,
        strings(msg.get("intent")),
        "intent lu autrement\n{wire}"
    );
    assert_eq!(
        p.meta,
        strings(msg.get("meta")),
        "meta lu autrement\n{wire}"
    );
    let rels: Vec<_> = msg
        .get("relations")
        .and_then(Value::as_array)
        .map(|a| a.iter().map(|r| strings(Some(r))).collect())
        .unwrap_or_default();
    assert_eq!(p.relations, rels, "relations lues autrement\n{wire}");
});
