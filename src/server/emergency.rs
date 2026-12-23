//! Arret d'urgence et revocation des cles (2026-11-25).
//!
//! Arret d'urgence : tant qu'il est en vigueur, toute `action_request` qu'il
//! couvre est refusee (`reason=emergency_stop`), quelles que soient les
//! regles. Deux sources :
//!   - un auteur de politique (`AMTHE_POLICY_AUTHORS`), par un message signe
//!     `purpose=emergency_stop, scope=..., state=on|off, policy_seq=...` ;
//!     portee `all`, `agent:<nom>` ou `action:<motif>` (`refund_*`) ;
//!   - l'operateur de la machine, par un FICHIER : s'il existe, tout est
//!     arrete. Aucun agent ne peut le lever, meme avec une cle d'auteur volee.
//!     Par defaut `<base>.emergency_stop` (a cote de `<base>.server_key`), ou
//!     `AMTHE_EMERGENCY_STOP_FILE`.
//!
//! Revocation : voir `handler.rs` (`purpose=key_revoke`, `key_enroll`).

use std::path::{Path, PathBuf};

/// Fichier d'arret de l'operateur.
pub fn stop_file(server_key_path: Option<&Path>) -> Option<PathBuf> {
    if let Ok(p) = std::env::var("AMTHE_EMERGENCY_STOP_FILE") {
        if !p.is_empty() {
            return Some(PathBuf::from(p));
        }
    }
    let key = server_key_path?.to_str()?;
    Some(PathBuf::from(format!(
        "{}.emergency_stop",
        key.strip_suffix(".server_key").unwrap_or(key)
    )))
}

/// Raison de l'arret de l'operateur (premiere ligne du fichier), s'il existe.
pub fn operator_stop(file: Option<&Path>) -> Option<String> {
    let file = file?;
    if !file.exists() {
        return None;
    }
    let text = std::fs::read_to_string(file).unwrap_or_default();
    let first: String = text
        .lines()
        .next()
        .unwrap_or("")
        .chars()
        .filter(|c| c.is_ascii_alphanumeric() || matches!(c, '_' | '-' | '.' | ' '))
        .take(120)
        .collect();
    Some(if first.trim().is_empty() {
        "operator".to_string()
    } else {
        first.trim().to_string()
    })
}

fn valid_name(s: &str) -> bool {
    !s.is_empty()
        && s.len() <= 128
        && s.chars()
            .all(|c| c.is_ascii_alphanumeric() || matches!(c, '_' | '.' | '-'))
}

/// `all`, `agent:<nom>` ou `action:<nom>` / `action:<prefixe>*`.
pub fn valid_scope(scope: &str) -> bool {
    if scope == "all" {
        return true;
    }
    if let Some(a) = scope.strip_prefix("agent:") {
        return valid_name(a);
    }
    if let Some(p) = scope.strip_prefix("action:") {
        let base = p.strip_suffix('*').unwrap_or(p);
        return valid_name(base) || (p == "*");
    }
    false
}

/// Premier arret qui couvre cet agent et cette action.
pub fn covering<'a>(
    scopes: impl IntoIterator<Item = &'a str>,
    agent: &str,
    action: Option<&str>,
) -> Option<&'a str> {
    scopes.into_iter().find(|s| applies(s, agent, action))
}

pub fn applies(scope: &str, agent: &str, action: Option<&str>) -> bool {
    if scope == "all" {
        return true;
    }
    if let Some(a) = scope.strip_prefix("agent:") {
        return a == agent;
    }
    if let Some(p) = scope.strip_prefix("action:") {
        // Action absente ou invalide : un arret par action s'applique (prudence).
        let Some(action) = action else { return true };
        return match p.strip_suffix('*') {
            Some(prefix) => action.starts_with(prefix),
            None => p == action,
        };
    }
    false
}

/// Detection de comportement anormal (2026-11-25) : plus de
/// `AMTHE_ANOMALY_MAX_PER_MIN` demandes d'action d'un MEME agent en 60 s
/// declenchent un arret d'urgence `agent:<nom>`, pose par
/// `anomaly_detector` et persiste. Seul un auteur de politique le leve.
pub fn anomaly_max_per_min() -> Option<usize> {
    std::env::var("AMTHE_ANOMALY_MAX_PER_MIN")
        .ok()
        .and_then(|v| v.parse().ok())
        .filter(|v: &usize| *v > 0)
}

/// Un auteur leve l'arret de `agent` : son compteur repart de zero (sinon la
/// demande suivante le redeclencherait aussitot).
/// Err : la fenetre n'a pas ete videe ; l'appelant ne leve pas l'arret
/// (revue 2026-12-23 : sinon l'agent etait arrete de nouveau aussitot).
pub fn reset_window(
    store: &crate::adn_store::AdnStore,
    agent: &str,
) -> Result<(), rusqlite::Error> {
    store.rate_window_reset("request", agent)
}

/// Compte une demande de `agent` a `now` ; true si la limite est depassee.
/// La fenetre est dans la base (2026-12-23) : tous les serveurs d'une meme
/// base comptent ensemble. Err si la base n'a pas pu compter (occupee) :
/// l'appelant refuse la demande, mais n'arrete PAS l'agent. Un arret est
/// persistant ; une base lente ne doit pas arreter n'importe qui (red team 3,
/// R1 : c'etait le cas dans la premiere version).
pub fn record_request(
    store: &crate::adn_store::AdnStore,
    agent: &str,
    now: i64,
    max: usize,
) -> Result<bool, rusqlite::Error> {
    store
        .rate_window_record("request", agent, now, "", max)
        .map(|w| w.len() > max)
}

/// Alerte sur une hausse de refus (2026-12-14) : plus de
/// `AMTHE_ALERT_DENIALS_PER_MIN` refus pour un MEME agent en 60 s. Une
/// rafale de refus est souvent le premier signe d'une injection (l'agent
/// essaie, se fait refuser, essaie autre chose), plus qu'une erreur du
/// modele. Les demandes d'accord humain ne comptent pas.
pub fn denial_alert_max() -> Option<usize> {
    std::env::var("AMTHE_ALERT_DENIALS_PER_MIN")
        .ok()
        .and_then(|v| v.trim().parse().ok())
        .filter(|v: &usize| *v > 0)
}

/// Un refus qui compte pour l'alerte : pas une demande d'accord en cours.
pub fn denial_counts(reason: &str) -> bool {
    // Base occupee ou illisible : pas la faute de l'agent. Compter ces refus
    // permettait d'arreter un agent innocent en ralentissant la base (revue
    // 2026-12-23, meme attaque que R1 par la voie des refus).
    !matches!(
        reason,
        "approval_required"
            | "approval_pending"
            | "approval_waiting"
            | "store_busy"
            | "store_error"
    )
}

/// Compte un refus de `agent` a `now`. Some(raisons de la fenetre, de la
/// plus frequente a la moins frequente) quand la limite est depassee et
/// qu'aucune alerte n'est partie pour cet agent depuis 10 minutes, d'aucun
/// serveur de la base (2026-12-23).
pub fn record_denial(
    store: &crate::adn_store::AdnStore,
    agent: &str,
    reason: &str,
    now: i64,
    max: usize,
) -> Option<Vec<(String, usize)>> {
    let reason: String = reason.chars().take(64).collect();
    let w = match store.rate_window_record("denial", agent, now, &reason, max) {
        Ok(w) => w,
        Err(e) => {
            log::error!("[Emergency] denial window failed: {e}");
            return None;
        }
    };
    if w.len() <= max {
        return None;
    }
    match store.claim_rate_alert(agent, now, 600) {
        Ok(true) => {}
        Ok(false) => return None,
        Err(e) => {
            log::error!("[Emergency] alert claim failed: {e}");
            return None;
        }
    }
    let mut counts: std::collections::HashMap<&str, usize> = Default::default();
    for r in &w {
        *counts.entry(r.as_str()).or_default() += 1;
    }
    let mut out: Vec<(String, usize)> = counts
        .into_iter()
        .map(|(r, n)| (r.to_string(), n))
        .collect();
    out.sort_by(|a, b| b.1.cmp(&a.1).then(a.0.cmp(&b.0)));
    Some(out)
}

#[cfg(test)]
mod tests {
    #[test]
    fn a_burst_of_denials_alerts_once_then_waits() {
        use super::{denial_counts, record_denial};
        let store = crate::adn_store::AdnStore::open(":memory:").unwrap();
        let s = &store;
        let a = format!("denial_test_{}", std::process::id());
        for i in 0..3 {
            assert!(record_denial(s, &a, "no_rule", 1000 + i, 3).is_none());
        }
        let alert = record_denial(s, &a, "evidence_mismatch", 1003, 3).expect("4e refus en 60 s");
        assert_eq!(alert[0], ("no_rule".to_string(), 3));
        assert!(
            record_denial(s, &a, "no_rule", 1004, 3).is_none(),
            "une alerte par 10 minutes"
        );
        for i in 0..3 {
            assert!(record_denial(s, &a, "no_rule", 1700 + i, 3).is_none());
        }
        assert!(
            record_denial(s, &a, "no_rule", 1703, 3).is_some(),
            "10 minutes plus tard, nouvelle alerte"
        );
        assert!(record_denial(s, "someone_else", "no_rule", 1003, 3).is_none());
        // Les alertes de plus d'une heure sont oubliees.
        for i in 0..4 {
            let _ = record_denial(s, "old_agent", "no_rule", 10 + i, 3);
        }
        let rows = |st: &crate::adn_store::AdnStore| st.rate_alerts_count().unwrap();
        assert!(rows(s) >= 1);
        // Une nouvelle alerte (4 refus) purge celles de plus d'une heure.
        for i in 0..4 {
            let _ = record_denial(s, "late", "no_rule", 10_000 + i, 3);
        }
        assert_eq!(rows(s), 1, "seule l'alerte recente reste");
        assert!(
            !denial_counts("approval_required")
                && denial_counts("approval_rejected")
                && denial_counts("no_rule")
                && !denial_counts("store_busy")
                && !denial_counts("store_error")
        );
    }

    #[test]
    fn too_many_requests_in_a_minute_trip_the_detector() {
        let store = crate::adn_store::AdnStore::open(":memory:").unwrap();
        let s = &store;
        let a = format!("anomaly_test_{}", std::process::id());
        for i in 0..3 {
            assert!(!record_request(s, &a, 1000 + i, 3).unwrap());
        }
        assert!(
            record_request(s, &a, 1003, 3).unwrap(),
            "4e demande en 60 s"
        );
        assert!(
            !record_request(s, &a, 2000, 3).unwrap(),
            "une minute plus tard : fenetre videe"
        );
        assert!(!record_request(s, "someone_else", 1003, 3).unwrap());
        // Un serveur en avance de 2 minutes (horloge) n'efface pas les
        // demandes que les autres viennent de compter.
        let b = format!("skew_test_{}", std::process::id());
        for i in 0..3 {
            assert!(!record_request(s, &b, 5000 + i, 3).unwrap());
        }
        assert!(!record_request(s, "other_clock", 5120, 3).unwrap());
        assert!(record_request(s, &b, 5003, 3).unwrap(), "fenetre intacte");
        // Un flot ne fait pas grandir la fenetre : au plus max + 1 lignes.
        let f = format!("flood_test_{}", std::process::id());
        for i in 0..50 {
            let _ = record_request(s, &f, 7000 + i % 5, 3);
        }
        assert!(s.rate_events_count("request", &f).unwrap() <= 4);
    }

    use super::*;

    #[test]
    fn scopes_are_validated_and_matched() {
        for ok in [
            "all",
            "agent:bot_1",
            "action:refund_order",
            "action:refund_*",
            "action:*",
        ] {
            assert!(valid_scope(ok), "{ok}");
        }
        for bad in [
            "",
            "ALL",
            "agent:",
            "agent:a b",
            "action:",
            "action:x,y",
            "role:x",
        ] {
            assert!(!valid_scope(bad), "{bad}");
        }
        assert!(applies("all", "a", Some("x")));
        assert!(applies("agent:a", "a", Some("x")));
        assert!(!applies("agent:a", "b", Some("x")));
        assert!(applies("action:refund_*", "a", Some("refund_order")));
        assert!(!applies("action:refund_*", "a", Some("read_logs")));
        assert!(
            applies("action:wipe_db", "a", None),
            "action inconnue : l'arret s'applique"
        );
        assert_eq!(
            covering(["agent:b", "action:wipe_db"], "a", Some("wipe_db")),
            Some("action:wipe_db")
        );
    }

    #[test]
    fn operator_file_stops_everything_and_gives_its_reason() {
        let dir = std::env::temp_dir().join(format!("amthe_stop_{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let key = dir.join("amthe_adn.db.server_key");
        let file = stop_file(Some(&key)).unwrap();
        assert_eq!(file, dir.join("amthe_adn.db.emergency_stop"));
        assert_eq!(operator_stop(Some(&file)), None);
        std::fs::write(&file, "incident_42, \"quote\"]\nautre ligne").unwrap();
        assert_eq!(
            operator_stop(Some(&file)).as_deref(),
            Some("incident_42 quote")
        );
        std::fs::write(&file, "").unwrap();
        assert_eq!(operator_stop(Some(&file)).as_deref(), Some("operator"));
        let _ = std::fs::remove_dir_all(&dir);
    }
}
