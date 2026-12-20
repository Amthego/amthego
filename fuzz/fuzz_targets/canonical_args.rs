//! Le JSON canonique des arguments (spec 7.8, l'empreinte que le jeton
//! porte) : ne plante pas, et relire sa sortie redonne la meme sortie. Sinon
//! deux systemes pourraient calculer deux empreintes pour les memes arguments.
#![no_main]
use amthe_parser::server::guard::canonical_args;
use libfuzzer_sys::fuzz_target;

fuzz_target!(|data: &[u8]| {
    let Ok(v) = serde_json::from_slice::<serde_json::Value>(data) else {
        return;
    };
    let Ok(c) = canonical_args(&v) else { return };
    let back: serde_json::Value =
        serde_json::from_str(&c).expect("le JSON canonique doit se relire");
    assert_eq!(canonical_args(&back).expect("relu"), c, "pas stable");
});
