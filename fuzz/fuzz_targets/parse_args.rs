//! Le lecteur strict des arguments (`parse_args`, red team 2026-12-22) : ne
//! plante pas ; ce qu'il accepte, serde_json le lit pareil (il est plus
//! strict, jamais different) ; son JSON canonique se relit en la meme forme
//! canonique, donc la meme empreinte. Sinon le garde et l'outil pourraient lire deux
//! valeurs differentes dans le meme corps.
#![no_main]
use amthe_parser::server::guard::{canonical_args, parse_args};
use libfuzzer_sys::fuzz_target;

fuzz_target!(|data: &[u8]| {
    let Ok(v) = parse_args(data) else { return };
    let lenient: serde_json::Value =
        serde_json::from_slice(data).expect("accepte par parse_args, refuse par serde_json");
    assert_eq!(lenient, v, "parse_args et serde_json lisent deux valeurs");
    let c = canonical_args(&v).expect("parse_args a deja verifie la forme canonique");
    // Pas `back == v` : `-0` se lit -0.0 et s'ecrit `0`, comme dans les quatre
    // autres SDK (meme empreinte) ; c'est la forme canonique qui doit tenir.
    let back = parse_args(c.as_bytes()).expect("la forme canonique doit se relire");
    assert_eq!(
        canonical_args(&back).unwrap(),
        c,
        "forme canonique instable"
    );
});
