//! Rapprochement avec le grand livre (2026-12-14, docs/GRAND_LIVRE_SPEC.md).
//!
//! Un recu d'execution (receipt.rs) est une AFFIRMATION de l'executant : il
//! dit `ok` ou `failed`, rien ne le prouve. Le grand livre (la banque, le
//! prestataire de paiement, la base de production) sait ce qui s'est
//! VRAIMENT passe. Une source nommee par `AMTHE_LEDGER_SOURCES` (le relais
//! qui recoit les webhooks signes du prestataire) envoie
//! `purpose=ledger_entry`, signe de SA cle : la reference chez le
//! prestataire, le jeton (`audit_hash`, porte en metadonnee par le
//! paiement), l'action, le statut (`settled`, `failed`, `reversed`), le
//! montant, la devise et le beneficiaire.
//!
//! Le serveur compare au jeton et rend un verdict, signe de sa cle :
//! - `verified` : le grand livre confirme ce que le jeton permettait ;
//! - `ghost` : de l'argent a bouge sans jeton -- la barriere a ete
//!   contournee ;
//! - `duplicate` : un deuxieme mouvement pour le meme jeton ;
//! - `mismatch_amount` (plus que permis), `mismatch_payee`,
//!   `mismatch_currency`, `mismatch_action` ;
//! - `mismatch_receipt` : l'executant a dit `failed` alors que l'argent
//!   est parti (ou `ok` alors que rien n'est parti) ;
//! - `reversed` : remboursement ou retour, pour information.
//!
//! Un incident (`ghost`, `duplicate`, `mismatch_*`) alerte et, par defaut,
//! arrete l'agent (`AMTHE_LEDGER_ON_MISMATCH=stop|alert`). Un recu `failed`
//! contredit par le grand livre ne libere plus sa part des plafonds, et un
//! depassement compte dans les totaux. Enfin, un agent dont trop
//! d'executions restent non verifiees apres le delai de grace ne recoit plus
//! de jeton pour ces actions (`unverified_backlog`) : la verification
//! retourne dans la decision, elle n'est pas qu'un tableau de bord.

use sha2::{Digest, Sha256};

fn list(var: &str) -> Vec<String> {
    std::env::var(var).ok().unwrap_or_default()
        .split(',').map(|s| s.trim().to_string()).filter(|s| !s.is_empty()).collect()
}

fn matches(p: &str, name: &str) -> bool {
    match p.strip_suffix('*') {
        Some(prefix) => name.starts_with(prefix),
        None => p == name,
    }
}

/// `sender` peut-il declarer une entree du grand livre pour un jeton de
/// `agent` (`None` : pas de jeton) ? Separation des roles : ni l'agent, ni un
/// executant (`AMTHE_EXECUTORS`) ne confirme sa propre execution.
pub fn may_report(sender: &str, agent: Option<&str>) -> Result<(), &'static str> {
    check_reporter(&list("AMTHE_LEDGER_SOURCES"), super::receipt::is_executor(sender), sender, agent)
}

fn check_reporter(sources: &[String], is_executor: bool, sender: &str, agent: Option<&str>) -> Result<(), &'static str> {
    if sources.is_empty() {
        Err("ledger_not_configured")
    } else if agent == Some(sender) {
        Err("self_report")
    } else if !sources.iter().any(|p| matches(p, sender)) {
        Err("not_a_ledger_source")
    } else if is_executor {
        Err("executor_cannot_confirm")
    } else {
        Ok(())
    }
}

/// Que faire d'un incident : arreter l'agent (defaut) ou seulement alerter.
pub fn stop_on_incident() -> bool {
    !std::env::var("AMTHE_LEDGER_ON_MISMATCH").is_ok_and(|v| v.trim() == "alert")
}

/// Exigence de verification (`AMTHE_LEDGER_ACTIONS`, `AMTHE_LEDGER_MAX_UNVERIFIED`,
/// `AMTHE_LEDGER_GRACE_SECS`). Absente : aucun refus pour retard.
#[derive(Debug, Clone, PartialEq)]
pub struct Backlog {
    pub actions: Vec<String>,
    pub max: usize,
    pub grace_secs: i64,
}

impl Backlog {
    pub fn from_env() -> Option<Self> {
        let actions = list("AMTHE_LEDGER_ACTIONS");
        if actions.is_empty() {
            return None;
        }
        let max = std::env::var("AMTHE_LEDGER_MAX_UNVERIFIED").ok()
            .and_then(|v| v.trim().parse().ok()).unwrap_or(3);
        let grace_secs = std::env::var("AMTHE_LEDGER_GRACE_SECS").ok()
            .and_then(|v| v.trim().parse().ok()).filter(|v: &i64| *v >= 0).unwrap_or(900);
        Some(Backlog { actions, max, grace_secs })
    }

    pub fn covers(&self, action: &str) -> bool {
        self.actions.iter().any(|p| matches(p, action))
    }
}

/// Ce que le jeton permettait.
pub struct Token<'a> {
    pub action: &'a str,
    pub amount: Option<f64>,
    pub args: Option<serde_json::Value>,
}

/// Ce que dit le grand livre.
pub struct Entry<'a> {
    pub status: &'a str,
    pub action: &'a str,
    pub amount: Option<f64>,
    pub currency: Option<&'a str>,
    pub payee_arg: Option<&'a str>,
    pub payee: Option<&'a str>,
}

/// Verdict et beneficiaire verifie (`false` : le serveur n'avait pas les
/// arguments du jeton, donc rien a comparer).
pub fn verdict(token: Option<&Token>, e: &Entry, receipt_status: Option<&str>, other_settled: usize) -> (&'static str, bool) {
    // Un retour d'argent n'est jamais un contournement : information seulement.
    if e.status == "reversed" {
        return ("reversed", false);
    }
    let Some(t) = token else { return ("ghost", false) };
    if e.action != t.action {
        return ("mismatch_action", false);
    }
    if e.status == "failed" {
        return (if receipt_status == Some("ok") { "mismatch_receipt" } else { "verified" }, false);
    }
    if other_settled > 0 {
        return ("duplicate", false);
    }
    if let (Some(allowed), Some(paid)) = (t.amount, e.amount) {
        if paid > allowed + 1e-9 {
            return ("mismatch_amount", false);
        }
    }
    let arg = |k: &str| t.args.as_ref().and_then(|a| a.get(k)).and_then(super::approval::normalize_value);
    if let (Some(c), Some(want)) = (e.currency, arg("currency")) {
        if c.to_ascii_lowercase() != want.trim_matches('"') {
            return ("mismatch_currency", false);
        }
    }
    let mut payee_checked = false;
    if let (Some(k), Some(p)) = (e.payee_arg, e.payee) {
        if let Some(want) = arg(k) {
            if super::approval::normalize_value(&serde_json::Value::String(p.to_string())).as_deref() != Some(want.as_str()) {
                return ("mismatch_payee", false);
            }
            payee_checked = true;
        }
    }
    if receipt_status == Some("failed") {
        return ("mismatch_receipt", payee_checked);
    }
    ("verified", payee_checked)
}

pub fn is_incident(verdict: &str) -> bool {
    verdict == "ghost" || verdict == "duplicate" || verdict.starts_with("mismatch_")
}

pub fn valid_ref(r: &str) -> bool {
    !r.is_empty() && r.len() <= 128 && r.chars().all(|c| c.is_ascii_alphanumeric() || matches!(c, '_' | '-' | '.' | ':'))
}

pub fn valid_currency(c: &str) -> bool {
    c.len() == 3 && c.chars().all(|c| c.is_ascii_alphabetic())
}

/// Entree enregistree, telle que le serveur la signe.
pub struct Record<'a> {
    pub ledger_ref: &'a str,
    pub source: &'a str,
    pub audit_hash: Option<&'a str>,
    pub agent: Option<&'a str>,
    pub action: &'a str,
    pub status: &'a str,
    pub amount: Option<f64>,
    pub currency: Option<&'a str>,
    pub payee_arg: Option<&'a str>,
    /// sha256 hex de la valeur normalisee : le beneficiaire en clair ne sort pas.
    pub payee_sha256: Option<&'a str>,
    pub payee_checked: bool,
    pub verdict: &'a str,
    pub recorded_at: i64,
}

impl Record<'_> {
    /// Octets signes par le serveur. Une ligne par champ, dans cet ordre ; un
    /// champ absent n'a pas de ligne.
    pub fn message(&self) -> String {
        let mut m = format!("amthe-ledger-entry-v1\nledger_ref={}\nsource={}", self.ledger_ref, self.source);
        if let Some(h) = self.audit_hash { m.push_str(&format!("\naudit_hash={h}")); }
        if let Some(a) = self.agent { m.push_str(&format!("\nagent={a}")); }
        m.push_str(&format!("\naction={}\nstatus={}", self.action, self.status));
        if let Some(x) = self.amount { m.push_str(&format!("\namount={}", fmt_amount(x))); }
        if let Some(c) = self.currency { m.push_str(&format!("\ncurrency={}", c.to_ascii_uppercase())); }
        if let (Some(a), Some(p)) = (self.payee_arg, self.payee_sha256) {
            m.push_str(&format!("\npayee_arg={a}\npayee_sha256={p}\npayee_checked={}", self.payee_checked));
        }
        m.push_str(&format!("\nverdict={}\nrecorded_at={}", self.verdict, self.recorded_at));
        m
    }
}

/// Montant sans zeros inutiles (`12.5`, `40`).
pub fn fmt_amount(x: f64) -> String {
    let s = format!("{x:.6}");
    let s = s.trim_end_matches('0').trim_end_matches('.');
    if s.is_empty() || s == "-0" { "0".to_string() } else { s.to_string() }
}

pub fn hash(message: &str) -> String {
    format!("sha256:{}", hex::encode(Sha256::digest(message.as_bytes())))
}

pub fn payee_sha256(payee: &str) -> String {
    let n = super::approval::normalize_value(&serde_json::Value::String(payee.to_string())).unwrap_or_default();
    hex::encode(Sha256::digest(n.as_bytes()))
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn tok(amount: Option<f64>, args: serde_json::Value) -> Token<'static> {
        Token { action: "pay_invoice", amount, args: Some(args) }
    }

    fn entry<'a>(status: &'a str, amount: Option<f64>, payee: Option<&'a str>) -> Entry<'a> {
        Entry { status, action: "pay_invoice", amount, currency: None, payee_arg: payee.map(|_| "iban"), payee }
    }

    #[test]
    fn verdicts() {
        let t = tok(Some(499.0), json!({"iban": "FR76 3000 6000 0112 3456 7890 189", "currency": "EUR"}));
        assert_eq!(verdict(None, &entry("settled", Some(10.0), None), None, 0).0, "ghost");
        assert_eq!(verdict(None, &entry("reversed", Some(10.0), None), None, 0).0, "reversed");
        assert_eq!(verdict(Some(&t), &entry("settled", Some(499.0), Some("fr7630006000011234567890189")), Some("ok"), 0), ("verified", true));
        assert_eq!(verdict(Some(&t), &entry("settled", Some(450.0), None), Some("ok"), 0), ("verified", false));
        assert_eq!(verdict(Some(&t), &entry("settled", Some(499.01), None), Some("ok"), 0).0, "mismatch_amount");
        assert_eq!(verdict(Some(&t), &entry("settled", Some(499.0), Some("DE89370400440532013000")), Some("ok"), 0).0, "mismatch_payee");
        assert_eq!(verdict(Some(&t), &entry("settled", Some(499.0), None), Some("ok"), 1).0, "duplicate");
        assert_eq!(verdict(Some(&t), &entry("settled", Some(499.0), None), Some("failed"), 0).0, "mismatch_receipt");
        assert_eq!(verdict(Some(&t), &entry("failed", None, None), Some("ok"), 0).0, "mismatch_receipt");
        assert_eq!(verdict(Some(&t), &entry("failed", None, None), Some("failed"), 0).0, "verified");
        assert_eq!(verdict(Some(&t), &entry("reversed", Some(499.0), None), Some("ok"), 1).0, "reversed");
        let usd = Entry { currency: Some("usd"), ..entry("settled", Some(499.0), None) };
        assert_eq!(verdict(Some(&t), &usd, Some("ok"), 0).0, "mismatch_currency");
        let other = Entry { action: "refund", ..entry("settled", Some(1.0), None) };
        assert_eq!(verdict(Some(&t), &other, None, 0).0, "mismatch_action");
        assert!(is_incident("ghost") && is_incident("mismatch_payee") && !is_incident("verified") && !is_incident("reversed"));
    }

    #[test]
    fn sources_are_separate_from_agents_and_executors() {
        let src = vec!["bank_*".to_string()];
        assert_eq!(check_reporter(&[], false, "bank", Some("bot")), Err("ledger_not_configured"));
        assert_eq!(check_reporter(&src, false, "bank_stripe", Some("bot")), Ok(()));
        assert_eq!(check_reporter(&src, false, "bank_stripe", None), Ok(()));
        assert_eq!(check_reporter(&src, false, "bank_x", Some("bank_x")), Err("self_report"));
        assert_eq!(check_reporter(&src, false, "gate", Some("bot")), Err("not_a_ledger_source"));
        assert_eq!(check_reporter(&src, true, "bank_stripe", Some("bot")), Err("executor_cannot_confirm"));
    }

    #[test]
    fn message_is_stable() {
        let r = Record { ledger_ref: "pi_1", source: "bank", audit_hash: Some("sha256:ab"), agent: Some("bot"), action: "pay",
                         status: "settled", amount: Some(12.5), currency: Some("eur"), payee_arg: Some("iban"),
                         payee_sha256: Some("cd"), payee_checked: true, verdict: "verified", recorded_at: 7 };
        assert_eq!(r.message(), "amthe-ledger-entry-v1\nledger_ref=pi_1\nsource=bank\naudit_hash=sha256:ab\nagent=bot\naction=pay\nstatus=settled\namount=12.5\ncurrency=EUR\npayee_arg=iban\npayee_sha256=cd\npayee_checked=true\nverdict=verified\nrecorded_at=7");
        assert_eq!(fmt_amount(40.0), "40");
        assert!(valid_ref("pi_3Nx:abc-1.2") && !valid_ref("a b") && valid_currency("eur") && !valid_currency("eu1"));
    }
}
