//! Traduction SQLite -> PostgreSQL (`db::pg`, 2026-12-23). Le SQL traduit est
//! celui du serveur (les valeurs passent en parametres, jamais dans le
//! texte) ; la cible verifie que la traduction ne casse jamais le texte :
//! - aucune entree ne fait planter `split_statements` ni `translate` ;
//! - les chaines entre guillemets sont recopiees telles quelles, dans le
//!   meme ordre (une valeur fixe du code ne change jamais) ;
//! - aucun `?` ne reste hors des chaines (chaque parametre devient `$n`) ;
//! - couper un script en requetes ne perd ni n'ajoute aucune chaine.
#![no_main]
use amthe_parser::db::pg::{split_statements, translate, Kind};
use libfuzzer_sys::fuzz_target;

/// (chaines, code hors chaines), avec la meme regle de guillemets que db.rs.
/// Une chaine non fermee (SQL invalide, refuse par PostgreSQL) est gardee.
fn literals(sql: &str) -> (Vec<String>, String) {
    let (mut lits, mut code, mut cur) = (Vec::new(), String::new(), String::new());
    let mut quote: Option<char> = None;
    let mut chars = sql.chars().peekable();
    while let Some(c) = chars.next() {
        match quote {
            Some(q) => {
                cur.push(c);
                if c == q {
                    if chars.peek() == Some(&q) {
                        cur.push(chars.next().unwrap_or(q));
                    } else {
                        quote = None;
                        lits.push(std::mem::take(&mut cur));
                    }
                }
            }
            None if c == '\'' || c == '"' => {
                quote = Some(c);
                cur.push(c);
            }
            None => code.push(c),
        }
    }
    if !cur.is_empty() {
        lits.push(cur);
    }
    (lits, code)
}

/// Vrai si toutes les chaines sont fermees.
fn closed(sql: &str) -> bool {
    let mut quote: Option<char> = None;
    let mut chars = sql.chars().peekable();
    while let Some(c) = chars.next() {
        match quote {
            Some(q) if c == q => {
                if chars.peek() == Some(&q) {
                    chars.next();
                } else {
                    quote = None;
                }
            }
            Some(_) => {}
            None if c == '\'' || c == '"' => quote = Some(c),
            None => {}
        }
    }
    quote.is_none()
}

fuzz_target!(|data: &[u8]| {
    let Ok(sql) = std::str::from_utf8(data) else {
        return;
    };
    let parts = split_statements(sql);
    // Un guillemet jamais ferme : SQL invalide, que PostgreSQL refuse ;
    // seul compte alors l'absence de plantage.
    if !closed(sql) || !parts.iter().all(|p| closed(p)) {
        for stmt in &parts {
            let _ = translate(stmt, &mut |_: &str| Ok(vec!["id".to_string()]));
        }
        return;
    }
    if !sql.contains("--") && !sql.to_ascii_uppercase().contains("TRIGGER") {
        let whole: Vec<String> = parts.iter().flat_map(|p| literals(p).0).collect();
        assert_eq!(
            whole,
            literals(sql).0,
            "split_statements a change une chaine"
        );
    }
    for stmt in &parts {
        let mut pk = |_: &str| Ok(vec!["id".to_string()]);
        let Ok(Kind::Plain(out)) = translate(stmt, &mut pk) else {
            continue;
        };
        let (lits_in, _) = literals(stmt);
        let (lits_out, code_out) = literals(&out);
        assert_eq!(lits_in, lits_out, "chaines changees : {stmt:?} -> {out:?}");
        assert!(!code_out.contains('?'), "`?` restant : {stmt:?} -> {out:?}");
    }
});
