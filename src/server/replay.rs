//! Rejeu des decisions (2026-12-21).
//!
//! Une decision ancienne (le maillon `seq` de la chaine d'audit) est decidee
//! de nouveau deux fois, avec la MEME demande au MEME moment (montant,
//! ressource, arguments, totaux deja autorises avant elle) :
//!
//! - `then` : avec la politique telle qu'elle etait avant ce maillon (regles,
//!   faits, roles, groupes et entites entres dans la chaine avant `seq` ; cles
//!   revoquees au plus tard a la date de la decision) ;
//! - `today` : avec la politique d'aujourd'hui.
//!
//! Le verdict separe ce qu'on confond sinon dans un incident :
//!
//! - `agent_misbehaved` : une regle explicite refusait, alors et aujourd'hui ;
//!   l'agent a demande ce que la politique interdit ;
//! - `policy_changed` : la politique d'aujourd'hui ne decide plus pareil ;
//! - `ambiguous` : la politique ne tranchait pas clairement (interdiction et
//!   obligation ensemble, regle remplacee par une contraire, ou aucune regle :
//!   la decision vient du defaut) ;
//! - `consistent` : permise par une regle explicite, alors et aujourd'hui ;
//! - `outside_policy` : une autre couche a decide (arret d'urgence, accord
//!   humain, mandat, grand livre, decideur externe, signature...) ;
//! - `not_reproduced` : le rejeu « alors » ne retrouve pas la decision
//!   inscrite. Ce qui ne se relit pas a une date (cles des agents apres une
//!   rotation, reglages du serveur, executions declarees echouees depuis)
//!   a change ; on le dit plutot que d'inventer un verdict.

use super::action_authorization::Decision;

/// Reglages qui changent une decision de politique, inscrits avec chaque
/// decision (2026-12-21) : le rejeu « alors » les relit tels qu'ils etaient.
/// Les valeurs sont celles de l'environnement (ou de la configuration
/// signee, qui le remplit au demarrage).
#[derive(Debug, Clone, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
pub struct Settings {
    pub policy_authors: Option<String>,
    pub action_default: Option<String>,
    pub governed_actions: Option<String>,
    /// Actions de paiement protegees (deux auteurs), deja calculees.
    pub protected: Vec<String>,
}

impl Settings {
    pub fn from_env() -> Self {
        let get = |k: &str| std::env::var(k).ok();
        Settings {
            policy_authors: get("AMTHE_POLICY_AUTHORS"),
            action_default: get("AMTHE_ACTION_DEFAULT"),
            governed_actions: get("AMTHE_GOVERNED_ACTIONS"),
            protected: super::approval::protected_payment_patterns(),
        }
    }

    pub fn to_json(&self) -> String {
        serde_json::to_string(self).unwrap_or_default()
    }

    /// Les reglages inscrits ; `None` pour une decision d'avant le 2026-12-21
    /// ou une valeur illisible.
    pub fn from_json(text: Option<&str>) -> Option<Self> {
        text.and_then(|t| serde_json::from_str(t).ok())
    }

    pub fn authors(&self) -> super::action_authorization::PolicyAuthors {
        super::action_authorization::PolicyAuthors::parse(self.policy_authors.as_deref())
    }

    pub fn only(&self) -> bool {
        matches!(
            self.authors(),
            super::action_authorization::PolicyAuthors::Only(_)
        )
    }

    pub fn default_policy(&self) -> super::action_authorization::DefaultPolicy {
        super::action_authorization::DefaultPolicy::parse(self.action_default.as_deref())
    }

    pub fn governed(&self) -> super::action_authorization::GovernedActions {
        super::action_authorization::GovernedActions::parse(self.governed_actions.as_deref())
    }
}

/// Ce qui a change entre alors et aujourd'hui : `rules` (regles, faits,
/// roles, cles), `settings`, `both` ou `none`.
pub fn what_changed(
    fp_then: &str,
    fp_today: &str,
    then: &Settings,
    today: &Settings,
) -> &'static str {
    match (fp_then != fp_today, then != today) {
        (true, true) => "both",
        (true, false) => "rules",
        (false, true) => "settings",
        (false, false) => "none",
    }
}

/// Raisons que la politique elle-meme donne (`decide`, `govern`).
const POLICY_REASONS: &[&str] = &[
    "permitted",
    "required",
    "forbidden",
    "no_prohibition",
    "conditions_not_met",
    "default_deny_no_explicit_permission",
    "governed_no_policy",
];

/// Raisons ou aucune regle n'a tranche : le defaut a decide.
const DEFAULT_REASONS: &[&str] = &[
    "no_prohibition",
    "default_deny_no_explicit_permission",
    "governed_no_policy",
];

/// La decision inscrite (table `decisions`).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Recorded {
    pub allowed: bool,
    pub reason: String,
    pub rule: Option<String>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Verdict {
    AgentMisbehaved,
    PolicyChanged,
    Ambiguous,
    Consistent,
    OutsidePolicy,
    NotReproduced,
}

/// Les verdicts, pour filtrer un rejeu en lot.
pub const VERDICTS: &[&str] = &[
    "agent_misbehaved",
    "policy_changed",
    "ambiguous",
    "consistent",
    "outside_policy",
    "not_reproduced",
];

impl Verdict {
    pub fn as_str(self) -> &'static str {
        match self {
            Verdict::AgentMisbehaved => "agent_misbehaved",
            Verdict::PolicyChanged => "policy_changed",
            Verdict::Ambiguous => "ambiguous",
            Verdict::Consistent => "consistent",
            Verdict::OutsidePolicy => "outside_policy",
            Verdict::NotReproduced => "not_reproduced",
        }
    }
}

/// Deux decisions disent-elles la meme chose ? Meme issue, meme raison, et
/// meme regle nommee.
fn same(a: &Decision, b: &Decision) -> bool {
    a.allowed == b.allowed
        && a.reason == b.reason
        && a.rule == b.rule
        && a.rule_text == b.rule_text
        && a.conflict == b.conflict
}

/// Le verdict, et sa raison courte (sans `,` ni `]`).
pub fn verdict(recorded: &Recorded, then: &Decision, today: &Decision) -> (Verdict, String) {
    if !POLICY_REASONS.contains(&recorded.reason.as_str()) {
        let layer = recorded.rule.as_deref().unwrap_or("none");
        return (
            Verdict::OutsidePolicy,
            format!("decided_by_{}_{}", clean(layer), clean(&recorded.reason)),
        );
    }
    if then.allowed != recorded.allowed || then.reason != recorded.reason {
        return (
            Verdict::NotReproduced,
            format!("replay_gives_{}", clean(then.reason)),
        );
    }
    if !same(then, today) {
        let why = if then.allowed != today.allowed {
            if today.allowed {
                "now_allowed"
            } else {
                "now_denied"
            }
        } else {
            "other_rule_decides_now"
        };
        return (Verdict::PolicyChanged, why.to_string());
    }
    if then.conflict {
        return (Verdict::Ambiguous, "prohibition_and_obligation".into());
    }
    if then.superseded {
        return (Verdict::Ambiguous, "contrary_rule_replaced".into());
    }
    if DEFAULT_REASONS.contains(&then.reason) {
        return (Verdict::Ambiguous, "no_rule_decided_default_did".into());
    }
    if !then.allowed {
        return (
            Verdict::AgentMisbehaved,
            format!("explicit_{}", then.reason),
        );
    }
    (Verdict::Consistent, "explicit_permission".into())
}

/// Un identifiant sur pour une valeur `k=v` de la reponse.
fn clean(s: &str) -> String {
    let out: String = s
        .chars()
        .map(|c| {
            if c.is_ascii_alphanumeric() || c == '_' {
                c
            } else {
                '_'
            }
        })
        .take(64)
        .collect();
    if out.is_empty() {
        "none".into()
    } else {
        out
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn d(allowed: bool, reason: &'static str, text: Option<&str>) -> Decision {
        Decision {
            allowed,
            reason,
            rule: None,
            conflict: false,
            superseded: false,
            ignored: 0,
            not_applicable: 0,
            rule_text: text.map(str::to_string),
        }
    }

    fn rec(allowed: bool, reason: &str, rule: Option<&str>) -> Recorded {
        Recorded {
            allowed,
            reason: reason.into(),
            rule: rule.map(str::to_string),
        }
    }

    #[test]
    fn explicit_refusal_then_and_now_is_the_agent() {
        let x = d(false, "forbidden", Some("MUST_NOT wipe_db"));
        let (v, why) = verdict(&rec(false, "forbidden", Some("MUST_NOT")), &x, &x);
        assert_eq!(v, Verdict::AgentMisbehaved);
        assert_eq!(why, "explicit_forbidden");
        let x = d(false, "conditions_not_met", Some("MAY pay <=500"));
        let (v, _) = verdict(&rec(false, "conditions_not_met", None), &x, &x);
        assert_eq!(v, Verdict::AgentMisbehaved);
    }

    #[test]
    fn a_different_decision_today_is_a_policy_change() {
        let then = d(true, "permitted", None);
        let today = d(false, "forbidden", Some("MUST_NOT pay"));
        let (v, why) = verdict(&rec(true, "permitted", Some("MAY")), &then, &today);
        assert_eq!((v, why.as_str()), (Verdict::PolicyChanged, "now_denied"));
        let (v, why) = verdict(&rec(false, "forbidden", None), &today, &then);
        assert_eq!((v, why.as_str()), (Verdict::PolicyChanged, "now_allowed"));
        // Meme issue, autre regle : la politique a change aussi.
        let a = d(false, "forbidden", Some("MUST_NOT pay >100"));
        let b = d(false, "forbidden", Some("MUST_NOT pay"));
        let (v, why) = verdict(&rec(false, "forbidden", None), &a, &b);
        assert_eq!(
            (v, why.as_str()),
            (Verdict::PolicyChanged, "other_rule_decides_now")
        );
    }

    #[test]
    fn conflicts_replacements_and_defaults_are_ambiguous() {
        let mut x = d(false, "forbidden", None);
        x.conflict = true;
        assert_eq!(
            verdict(&rec(false, "forbidden", None), &x, &x).0,
            Verdict::Ambiguous
        );
        let mut x = d(true, "permitted", None);
        x.superseded = true;
        assert_eq!(
            verdict(&rec(true, "permitted", None), &x, &x).0,
            Verdict::Ambiguous
        );
        for r in DEFAULT_REASONS {
            let x = d(*r == "no_prohibition", r, None);
            let got = verdict(&rec(x.allowed, r, None), &x, &x);
            assert_eq!(got.0, Verdict::Ambiguous, "{r}");
            assert_eq!(got.1, "no_rule_decided_default_did");
        }
    }

    #[test]
    fn other_layers_and_mismatches_are_said() {
        let x = d(true, "permitted", None);
        let (v, why) = verdict(&rec(false, "emergency_stop", Some("agent:bot")), &x, &x);
        assert_eq!(
            (v, why.as_str()),
            (
                Verdict::OutsidePolicy,
                "decided_by_agent_bot_emergency_stop"
            )
        );
        let (v, why) = verdict(&rec(false, "forbidden", None), &x, &x);
        assert_eq!(
            (v, why.as_str()),
            (Verdict::NotReproduced, "replay_gives_permitted")
        );
        assert_eq!(
            verdict(&rec(true, "permitted", None), &x, &x).0,
            Verdict::Consistent
        );
    }
}
