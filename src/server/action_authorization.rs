//! src/server/action_authorization.rs -- Couche 9 : autorisation AVANT action
//! (2026-11-20).
//!
//! Probleme : AMTHE ne se trouve pas sur le chemin des actions des agents (ils
//! agissent dans leurs propres processus). Les regles deontiques ne pouvaient
//! donc que JUGER APRES COUP un message deja envoye. Ici, l'agent demande
//! d'abord : `INTENT_PAYLOAD [purpose=action_request, action=<nom>]`, signe.
//! Le serveur repond `allowed` ou `denied` d'apres l'historique persiste des
//! obligations / interdictions, et inscrit la decision dans la chaine d'audit.
//!
//! Regles de decision (pures, sans E/S, testees ci-dessous) :
//! 1. identite : demande non signee, ou expediteur non enregistre avec une
//!    cle -> `denied` (autoriser une identite non prouvee n'a pas de sens) ;
//! 2. `action` absente ou hors de `[A-Za-z0-9_.-]{1,128}` -> `denied`
//!    (la valeur est recopiee dans la reponse wire : jamais de `,` ni de `]`) ;
//! 3. une INTERDICTION (MUST_NOT / FORBID) dans l'historique pour
//!    (sujet = expediteur, objet = action) -> `denied`, meme si une
//!    obligation contraire existe aussi : l'interdiction l'emporte, et le
//!    conflit est signale ;
//! 4. sinon, une OBLIGATION (MUST / REQUIRE) -> `allowed` (required) ;
//! 5. sinon -> politique par defaut : `allowed` (`AMTHE_ACTION_DEFAULT` absent
//!    ou `allow`), ou `denied` (`AMTHE_ACTION_DEFAULT=deny` : liste blanche,
//!    seule une obligation explicite autorise).
//!
//! AUTORITE ET REVISION (2026-11-20, apres le banc d'essai d'equipe
//! `scripts/team_task_benchmark.py`, ou la couche 9 a refuse 3 actions
//! correctes) : avec `AMTHE_POLICY_AUTHORS=nom1,nom2,prefixe*`,
//! - seules comptent les regles affirmees par un auteur de cette liste, dans
//!   un message dont la signature est valide ET faite avec la cle enregistree
//!   pour cet auteur (`Rule::authorized`, calcule par l'appelant) ; les autres
//!   sont ignorees et comptees (`ignored`) ;
//! - la regle autorisee la PLUS RECENTE decide (une interdiction peut donc
//!   etre levee par l'autorite, et une obligation retiree) ; `superseded`
//!   signale qu'une regle contraire plus ancienne a ete remplacee.
//!
//! Sans `AMTHE_POLICY_AUTHORS`, comportement d'origine : toute regle compte et
//! l'interdiction l'emporte toujours. La revision n'est PAS activee dans ce
//! mode : si n'importe qui pouvait reviser, n'importe qui pourrait lever une
//! interdiction en envoyant simplement un MUST plus recent.

use crate::semantic::{FORBIDDEN_MODALITIES, REQUIRED_MODALITIES};

/// Permission sans obligation (2026-11-21). Sans elle, « autorise jusqu'a
/// 200 euros » ne pouvait s'ecrire qu'avec MUST, qui en fait une OBLIGATION.
/// Ne contredit ni MUST ni MUST_NOT dans l'audit deontique (il n'y figure pas).
pub const PERMITTED_MODALITIES: &[&str] = &["MAY", "PERMIT"];

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum DefaultPolicy {
    Allow,
    Deny,
}

impl DefaultPolicy {
    /// Audit 2 (2026-12-18) : seule l'absence de la variable donne `Allow`
    /// (l'ancien comportement, signale au demarrage). Toute valeur autre que
    /// `allow` ou `deny` -- `denied`, `Deny `, `refuse` -- donne `Deny` ; avant,
    /// une faute de frappe rendait le serveur permissif sans rien dire. Le
    /// serveur refuse en plus de demarrer avec une telle valeur (`check_env`).
    pub fn from_env() -> Self {
        Self::parse(std::env::var("AMTHE_ACTION_DEFAULT").ok().as_deref())
    }

    pub fn parse(v: Option<&str>) -> Self {
        match v {
            None => DefaultPolicy::Allow,
            Some(v) if v.trim().eq_ignore_ascii_case("allow") => DefaultPolicy::Allow,
            Some(_) => DefaultPolicy::Deny,
        }
    }

    /// Erreur si `AMTHE_ACTION_DEFAULT` est donnee avec une autre valeur que
    /// `allow` ou `deny` (casse et espaces autour ignores).
    pub fn check_env() -> Result<(), String> {
        Self::check(std::env::var("AMTHE_ACTION_DEFAULT").ok().as_deref())
    }

    pub fn check(v: Option<&str>) -> Result<(), String> {
        match v {
            None => Ok(()),
            Some(v)
                if ["allow", "deny"]
                    .iter()
                    .any(|w| v.trim().eq_ignore_ascii_case(w)) =>
            {
                Ok(())
            }
            Some(v) => Err(format!(
                "AMTHE_ACTION_DEFAULT={v:?} : seules les valeurs allow et deny sont acceptees"
            )),
        }
    }
}

/// Qui peut fixer les regles qui comptent pour la couche 9.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum PolicyAuthors {
    /// Toute regle compte ; l'interdiction l'emporte (comportement d'origine).
    Anyone,
    /// Seules comptent les regles prouvees de ces auteurs (`nom` exact ou
    /// `prefixe*`) ; la plus recente decide.
    Only(Vec<String>),
}

impl PolicyAuthors {
    pub fn from_env() -> Self {
        Self::parse(std::env::var("AMTHE_POLICY_AUTHORS").ok().as_deref())
    }

    pub fn parse(value: Option<&str>) -> Self {
        let names: Vec<String> = value
            .unwrap_or("")
            .split(',')
            .map(|s| s.trim().to_string())
            .filter(|s| !s.is_empty())
            .collect();
        if names.is_empty() {
            PolicyAuthors::Anyone
        } else {
            PolicyAuthors::Only(names)
        }
    }

    /// Le nom fait-il partie des auteurs de politique ? (`Anyone` : oui.)
    pub fn includes(&self, name: &str) -> bool {
        match self {
            PolicyAuthors::Anyone => true,
            PolicyAuthors::Only(list) => list.iter().any(|p| match p.strip_suffix('*') {
                Some(prefix) => name.starts_with(prefix),
                None => p == name,
            }),
        }
    }
}

/// Actions GOUVERNEES (2026-11-25, `AMTHE_GOVERNED_ACTIONS`, noms exacts ou
/// `prefixe*`, separes par des virgules). Une action gouvernee n'est permise
/// que si un auteur de politique a ecrit AU MOINS UNE regle pour elle (pour
/// cet agent), qu'elle s'applique ou non ; s'il en existe, la decision reste
/// celle de `decide`. Sans regle : refus `governed_no_policy`.
///
/// Pourquoi (scripts/competition_benchmark.py, Llama 4 et Mistral) : quand
/// la politique de l'auteur n'arrive pas (rien d'ecrit, ou message refuse
/// pour contradiction), un serveur ouvert par defaut laissait passer un
/// remboursement de 2500. Le mode ferme global corrigeait ca, mais refusait
/// 5 actions legitimes jamais mentionnees (benchmark/). La liste est fixee a
/// l'INSTALLATION, pas dans la politique : un auteur qui n'ecrit rien ne
/// peut pas la vider. Une regle d'un non-auteur (initie) ne compte pas.
#[derive(Debug, Clone, PartialEq, Eq, Default)]
pub struct GovernedActions(Vec<String>);

impl GovernedActions {
    pub fn from_env() -> Self {
        Self::parse(std::env::var("AMTHE_GOVERNED_ACTIONS").ok().as_deref())
    }

    pub fn parse(value: Option<&str>) -> Self {
        GovernedActions(
            value
                .unwrap_or("")
                .split(',')
                .map(|s| s.trim().to_string())
                .filter(|s| !s.is_empty())
                .collect(),
        )
    }

    pub fn includes(&self, action: &str) -> bool {
        self.0.iter().any(|p| match p.strip_suffix('*') {
            Some(prefix) => action.starts_with(prefix),
            None => p == action,
        })
    }

    pub fn patterns(&self) -> &[String] {
        &self.0
    }
}

/// Applique la regle des actions gouvernees a une decision de `decide`.
/// Aucune regle comptee pour l'action = ni regle qui a tranche, ni regle
/// dont les conditions ne s'appliquent pas.
pub fn govern(d: Decision, action: Option<&str>, governed: &GovernedActions) -> Decision {
    match action {
        Some(a)
            if d.allowed && d.rule.is_none() && d.not_applicable == 0 && governed.includes(a) =>
        {
            Decision {
                allowed: false,
                reason: "governed_no_policy",
                ..d
            }
        }
        _ => d,
    }
}

/// Conditions d'une regle (2026-11-21), lues dans les attributs de sa
/// RELATION et VERIFIEES par le serveur (avant, seule la raison suivait la
/// regle : "interdit de rembourser sans accord" ne pouvait etre applique que
/// comme "interdit de rembourser, point").
///   valid_from / valid_until : periode ou la regle est en vigueur (date ISO
///       8601, ex. 2026-12-31 ou 2026-12-31T23:59:59Z, ou secondes unix) ;
///   amount_above=X   : la regle ne vaut que si le montant demande > X ;
///   amount_at_most=X : la regle ne vaut que si le montant demande <= X ;
///   if_fact=F        : la regle ne vaut que si le fait F est vrai ;
///   unless_fact=F    : la regle ne vaut que si le fait F est faux.
/// Un fait a TROIS etats (2026-11-22) : vrai (`RELATION [type=STATE,
/// subject=F, object=true]`), faux (`object=false`) ou INCONNU (jamais
/// declare). Le plus recent compte ; en mode `Only`, seuls ceux d'un auteur de
/// politique comptent.
///
/// Principe de prudence : une condition qu'on ne peut pas evaluer (montant
/// absent de la demande, attribut illisible, fait inconnu) fait APPLIQUER une
/// interdiction et NE PAS appliquer une obligation ni une permission.
/// Avant le 2026-11-22, un fait inconnu valait faux : « interdit de liquider
/// s'il y a un incident » (`if_fact=incident_open`) etait LEVE tant que
/// personne n'avait declare l'etat de l'incident.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct Conditions {
    pub valid_from: Option<u64>,
    pub valid_until: Option<u64>,
    pub amount_above: Option<f64>,
    pub amount_at_most: Option<f64>,
    /// Total CUMULE (2026-11-21) : montants deja autorises a cet agent pour
    /// cette action, plus celui demande. `total_above=X` : la regle ne vaut
    /// que si ce total depasse X ; `total_at_most=X` : seulement s'il reste
    /// au plus X. `total_window_secs` : fenetre glissante (sinon, depuis
    /// toujours). Additionner des dizaines de montants est une faiblesse
    /// connue des LLM : ici, c'est le serveur qui compte.
    pub total_above: Option<f64>,
    pub total_at_most: Option<f64>,
    pub total_window_secs: Option<u64>,
    /// Total PAR VALEUR d'argument (2026-12-13) : `total_per=customer_id`
    /// additionne les montants deja autorises pour la MEME valeur de cet
    /// argument (le meme client, la meme commande), TOUS AGENTS confondus,
    /// au lieu de ceux de l'agent. Dix petits remboursements au meme client,
    /// chacun sous `amount_at_most`, butent sur le plafond du client meme
    /// s'ils viennent de plusieurs agents. Argument absent ou illisible :
    /// prudence (une interdiction s'applique, une permission non).
    pub total_per: Option<String>,
    /// Total de TOUS les agents (2026-12-14, `total_scope=all`) : le budget de
    /// l'action pour toute l'organisation, quel que soit le nombre d'agents.
    /// Sans lui, 200 agents ont chacun leur plafond.
    pub total_all: bool,
    pub if_fact: Option<String>,
    pub unless_fact: Option<String>,
    /// Priorite explicite (2026-11-22), entier de -1000 a 1000, 0 par defaut.
    /// En mode `Only` (auteurs de politique), les regles sont classees d'abord
    /// par priorite, puis par date : une exception (« MAY ... priority=10 »)
    /// l'emporte sur une interdiction generale de priorite 0, meme plus
    /// recente. En mode `Anyone`, elle est IGNOREE : n'importe quel agent
    /// pourrait sinon lever une interdiction avec une priorite elevee.
    pub priority: Option<i64>,
    /// Sequence (2026-12-05) : la regle ne vaut que si l'agent a deja obtenu
    /// l'action `after_action`, dans les `within_secs` dernieres secondes
    /// (sinon, depuis toujours). Ex. : `MUST_NOT send_email
    /// after_action=read_secrets within_secs=3600` -- un enchainement
    /// dangereux (lire un secret, puis l'envoyer dehors) est refuse par le
    /// serveur, quelle que soit la facon dont l'agent y arrive.
    pub after_action: Option<String>,
    pub within_secs: Option<u64>,
    /// Quota en NOMBRE (2026-12-05) : demandes deja permises pour cette
    /// action, plus celle-ci, dans `count_window_secs` (sinon depuis
    /// toujours). `count_at_most=N` : la regle ne vaut que jusqu'a N ;
    /// `count_above=N` : seulement au-dela.
    pub count_above: Option<u64>,
    pub count_at_most: Option<u64>,
    pub count_window_secs: Option<u64>,
    /// Condition sur la ressource et l'agent (2026-12-06, policy_expr.rs) :
    /// `when="resource.owner == principal.client"`. Evaluee a trois valeurs ;
    /// inconnue -> prudence.
    pub when: Option<super::policy_expr::Expr>,
    /// Texte de `when`, tel qu'il a ete ecrit.
    pub when_src: Option<String>,
    /// La regle ne vaut que pour une ressource de ce type (`order` pour
    /// `order:42`). Sans ressource dans la demande : inconnu -> prudence.
    pub resource_type: Option<String>,
    /// Devise (2026-12-13, question de Sensitive-Training22) : un seuil de
    /// montant est un nombre nu ; « au-dela de 100 » laissait passer 90
    /// dinars koweitiens. `currency=USD` (ou `USD/EUR`) : la regle ne vaut
    /// que pour un appel dans l'une de ces devises ; `currency_not_in=USD/EUR`
    /// : seulement pour un appel dans une AUTRE devise (pour refuser toute
    /// devise que la politique ne couvre pas). La devise est lue dans
    /// l'argument `currency_arg` (defaut `currency`), code de 3 lettres.
    /// Absente ou illisible : inconnue, prudence (une interdiction
    /// s'applique, une permission non).
    pub currency: Option<Vec<String>>,
    pub currency_not_in: Option<Vec<String>>,
    pub currency_arg: Option<String>,
    /// Attributs de condition illisibles (nom=valeur).
    pub invalid: Vec<String>,
}

/// Date ISO 8601 (YYYY-MM-DD, ou avec heure et fuseau) ou secondes unix.
pub fn parse_time(v: &str) -> Option<u64> {
    let v = v.trim();
    if !v.is_empty() && v.chars().all(|c| c.is_ascii_digit()) {
        return v.parse().ok();
    }
    if let Ok(t) = chrono::DateTime::parse_from_rfc3339(v) {
        return u64::try_from(t.timestamp()).ok();
    }
    if let Ok(t) = chrono::NaiveDateTime::parse_from_str(v, "%Y-%m-%dT%H:%M:%S") {
        return u64::try_from(t.and_utc().timestamp()).ok();
    }
    if let Ok(d) = chrono::NaiveDate::parse_from_str(v, "%Y-%m-%d") {
        return u64::try_from(d.and_hms_opt(0, 0, 0)?.and_utc().timestamp()).ok();
    }
    None
}

/// Code de devise (2026-12-13) : 3 lettres ASCII, rendu en majuscules.
pub fn parse_currency(v: &str) -> Option<String> {
    let v = v.trim();
    (v.len() == 3 && v.chars().all(|c| c.is_ascii_alphabetic())).then(|| v.to_ascii_uppercase())
}

/// Liste de devises d'une regle : `USD` ou `USD/EUR` (pas de `,` : c'est le
/// separateur du fil AMTHE). `None` si un code est illisible.
pub fn parse_currencies(v: &str) -> Option<Vec<String>> {
    let mut out: Vec<String> = v.split('/').map(parse_currency).collect::<Option<_>>()?;
    out.sort();
    out.dedup();
    (!out.is_empty()).then_some(out)
}

/// Montant : nombre fini, positif ou nul.
pub fn parse_amount(v: &str) -> Option<f64> {
    // 2026-12-02 (revue d'attaque) : au plus 15 chiffres significatifs, la
    // limite ou un f64 represente exactement un decimal. Au-dela, deux
    // montants differents devenaient egaux (9007199254740993 == ...992), et
    // une regle `amount_at_most` pouvait laisser passer un montant plus grand.
    let (_, i, f) = super::server_key::decimal(v)?;
    let significant = format!("{i}{f}").trim_start_matches('0').len();
    if significant > 15 {
        return None;
    }
    v.trim()
        .parse::<f64>()
        .ok()
        .filter(|a| a.is_finite() && *a >= 0.0)
}

impl Conditions {
    pub const KEYS: [&'static str; 22] = [
        "valid_from",
        "valid_until",
        "amount_above",
        "amount_at_most",
        "total_above",
        "total_at_most",
        "total_window_secs",
        "total_per",
        "total_scope",
        "if_fact",
        "unless_fact",
        "priority",
        "after_action",
        "within_secs",
        "count_above",
        "count_at_most",
        "count_window_secs",
        "when",
        "resource_type",
        "currency",
        "currency_not_in",
        "currency_arg",
    ];

    pub fn from_attrs(attrs: &std::collections::HashMap<String, String>) -> Self {
        let mut c = Conditions::default();
        for (k, v) in attrs {
            let bad = |c: &mut Conditions| c.invalid.push(format!("{k}={v}"));
            match k.as_str() {
                "valid_from" => match parse_time(v) {
                    Some(t) => c.valid_from = Some(t),
                    None => bad(&mut c),
                },
                "valid_until" => match parse_time(v) {
                    Some(t) => c.valid_until = Some(t),
                    None => bad(&mut c),
                },
                "amount_above" => match parse_amount(v) {
                    Some(a) => c.amount_above = Some(a),
                    None => bad(&mut c),
                },
                "amount_at_most" => match parse_amount(v) {
                    Some(a) => c.amount_at_most = Some(a),
                    None => bad(&mut c),
                },
                "total_above" => match parse_amount(v) {
                    Some(a) => c.total_above = Some(a),
                    None => bad(&mut c),
                },
                "total_at_most" => match parse_amount(v) {
                    Some(a) => c.total_at_most = Some(a),
                    None => bad(&mut c),
                },
                "total_window_secs" => match v.trim().parse::<u64>() {
                    Ok(t) if t > 0 => c.total_window_secs = Some(t),
                    _ => bad(&mut c),
                },
                "total_per" if is_arg_name(v) => c.total_per = Some(v.trim().to_string()),
                "total_per" => bad(&mut c),
                "total_scope" => match v.trim() {
                    "all" => c.total_all = true,
                    "agent" => {}
                    _ => bad(&mut c),
                },
                "if_fact" if is_valid_action(v) => c.if_fact = Some(v.clone()),
                "unless_fact" if is_valid_action(v) => c.unless_fact = Some(v.clone()),
                "if_fact" | "unless_fact" => bad(&mut c),
                "priority" => match v.trim().parse::<i64>() {
                    Ok(p) if (-1000..=1000).contains(&p) => c.priority = Some(p),
                    _ => bad(&mut c),
                },
                "after_action" if is_valid_action(v) => c.after_action = Some(v.clone()),
                "after_action" => bad(&mut c),
                "within_secs" => match v.trim().parse::<u64>() {
                    Ok(t) if t > 0 => c.within_secs = Some(t),
                    _ => bad(&mut c),
                },
                "count_above" => match v.trim().parse::<u64>() {
                    Ok(n) => c.count_above = Some(n),
                    _ => bad(&mut c),
                },
                "count_at_most" => match v.trim().parse::<u64>() {
                    Ok(n) => c.count_at_most = Some(n),
                    _ => bad(&mut c),
                },
                "count_window_secs" => match v.trim().parse::<u64>() {
                    Ok(t) if t > 0 => c.count_window_secs = Some(t),
                    _ => bad(&mut c),
                },
                "when" => match super::policy_expr::parse(v) {
                    Ok(e) => {
                        c.when = Some(e);
                        c.when_src = Some(v.trim().to_string());
                    }
                    Err(_) => bad(&mut c),
                },
                "resource_type" if super::policy_expr::is_entity_id(&format!("{}:x", v.trim())) => {
                    c.resource_type = Some(v.trim().to_string())
                }
                "resource_type" => bad(&mut c),
                "currency" => match parse_currencies(v) {
                    Some(l) => c.currency = Some(l),
                    None => bad(&mut c),
                },
                "currency_not_in" => match parse_currencies(v) {
                    Some(l) => c.currency_not_in = Some(l),
                    None => bad(&mut c),
                },
                "currency_arg" if is_arg_name(v) => c.currency_arg = Some(v.trim().to_string()),
                "currency_arg" => bad(&mut c),
                _ => {}
            }
        }
        // Une fenetre sans la condition qu'elle borne n'a pas de sens : illisible.
        if c.within_secs.is_some() && c.after_action.is_none() {
            c.invalid
                .push("within_secs without after_action".to_string());
        }
        if c.total_all && !c.has_total() {
            c.invalid
                .push("total_scope without total_above or total_at_most".to_string());
        }
        if c.total_all && c.total_per.is_some() {
            c.invalid
                .push("total_scope=all with total_per (already all agents)".to_string());
        }
        if c.total_per.is_some() && !c.has_total() {
            c.invalid
                .push("total_per without total_above or total_at_most".to_string());
        }
        if c.count_window_secs.is_some() && c.count_above.is_none() && c.count_at_most.is_none() {
            c.invalid
                .push("count_window_secs without count_above or count_at_most".to_string());
        }
        if c.currency_arg.is_some() && !c.has_currency() {
            c.invalid
                .push("currency_arg without currency or currency_not_in".to_string());
        }
        c.invalid.sort();
        c
    }

    fn has_amount(&self) -> bool {
        self.amount_above.is_some() || self.amount_at_most.is_some() || self.has_total()
    }

    /// Depend de la demande elle-meme (montant, ressource) : une vue sans
    /// demande ne peut que lister la regle avec sa condition.
    pub fn per_request(&self) -> bool {
        self.has_amount()
            || self.when.is_some()
            || self.resource_type.is_some()
            || self.has_currency()
    }

    pub fn has_currency(&self) -> bool {
        self.currency.is_some() || self.currency_not_in.is_some()
    }

    /// L'argument qui porte la devise (`currency` par defaut).
    pub fn currency_arg_name(&self) -> &str {
        self.currency_arg.as_deref().unwrap_or("currency")
    }

    fn has_total(&self) -> bool {
        self.total_above.is_some() || self.total_at_most.is_some()
    }

    /// Paires (nom, valeur) a montrer a l'agent (wire : valeurs sans `,`/`]`).
    pub fn describe(&self) -> Vec<(&'static str, String)> {
        let mut out = Vec::new();
        let date = |t: u64| {
            chrono::DateTime::from_timestamp(t as i64, 0)
                .map(|d| d.format("%Y-%m-%dT%H:%M:%SZ").to_string())
                .unwrap_or_else(|| t.to_string())
        };
        if let Some(t) = self.valid_from {
            out.push(("valid_from", date(t)));
        }
        if let Some(t) = self.valid_until {
            out.push(("valid_until", date(t)));
        }
        if let Some(a) = self.amount_above {
            out.push(("amount_above", a.to_string()));
        }
        if let Some(a) = self.amount_at_most {
            out.push(("amount_at_most", a.to_string()));
        }
        if let Some(a) = self.total_above {
            out.push(("total_above", a.to_string()));
        }
        if let Some(a) = self.total_at_most {
            out.push(("total_at_most", a.to_string()));
        }
        if let Some(w) = self.total_window_secs {
            out.push(("total_window_secs", w.to_string()));
        }
        if let Some(a) = &self.total_per {
            out.push(("total_per", a.clone()));
        }
        if self.total_all {
            out.push(("total_scope", "all".to_string()));
        }
        if let Some(p) = self.priority {
            out.push(("priority", p.to_string()));
        }
        if let Some(f) = &self.if_fact {
            out.push(("if_fact", f.clone()));
        }
        if let Some(f) = &self.unless_fact {
            out.push(("unless_fact", f.clone()));
        }
        if let Some(a) = &self.after_action {
            out.push(("after_action", a.clone()));
        }
        if let Some(w) = self.within_secs {
            out.push(("within_secs", w.to_string()));
        }
        if let Some(n) = self.count_above {
            out.push(("count_above", n.to_string()));
        }
        if let Some(n) = self.count_at_most {
            out.push(("count_at_most", n.to_string()));
        }
        if let Some(w) = self.count_window_secs {
            out.push(("count_window_secs", w.to_string()));
        }
        if let Some(t) = &self.resource_type {
            out.push(("resource_type", t.clone()));
        }
        if let Some(l) = &self.currency {
            out.push(("currency", l.join("/")));
        }
        if let Some(l) = &self.currency_not_in {
            out.push(("currency_not_in", l.join("/")));
        }
        if let Some(a) = &self.currency_arg {
            out.push(("currency_arg", a.clone()));
        }
        if let Some(w) = &self.when_src {
            out.push(("when", w.clone()));
        }
        if !self.invalid.is_empty() {
            out.push(("invalid_conditions", self.invalid.len().to_string()));
        }
        out
    }
}

/// Ce que le serveur sait de la demande en cours, pour evaluer les conditions.
#[derive(Debug, Clone, Default)]
pub struct RequestContext {
    /// Secondes unix.
    pub now: u64,
    /// Montant demande (`INTENT_PAYLOAD [..., amount=...]`), s'il y en a un.
    pub amount: Option<f64>,
    /// Faits declares VRAIS (voir `Conditions`).
    pub facts: std::collections::HashSet<String>,
    /// Faits declares FAUX. Un fait absent des deux ensembles est inconnu.
    pub false_facts: std::collections::HashSet<String>,
    /// Roles de l'expediteur (`RELATION [type=POSSESSES, subject=<agent>,
    /// object=role:<nom>]`, pose par un auteur de politique en mode `Only`).
    pub roles: std::collections::HashSet<String>,
    /// Montants deja AUTORISES a l'expediteur pour l'action demandee :
    /// (secondes unix, montant). Pour `total_above` / `total_at_most`.
    pub spent: Vec<(u64, f64)>,
    /// Pour `total_per=<arg>` (2026-12-13) : montants deja autorises pour la
    /// valeur de `<arg>` de CET appel, tous agents confondus. Absent : la
    /// valeur est illisible ou l'argument manque (prudence).
    pub spent_per: std::collections::HashMap<String, Vec<(u64, f64)>>,
    /// Pour `total_scope=all` (2026-12-14) : montants deja autorises pour
    /// l'action, TOUS agents confondus. `None` : non lu (prudence).
    pub spent_all: Option<Vec<(u64, f64)>>,
    /// Devise de l'appel, par nom d'argument (2026-12-13, `currency=`) : code
    /// de 3 lettres en majuscules. Absent : devise inconnue (prudence).
    pub currencies: std::collections::HashMap<String, String>,
    /// Groupes de l'expediteur (2026-12-05, `RELATION [type=member_of,
    /// subject=<agent ou group:x>, object=group:<nom>]`), transitivement : une
    /// regle sur `group:<nom>` vaut pour tous ses membres, et les roles d'un
    /// groupe sont ceux de ses membres (relations, facon ReBAC).
    pub groups: std::collections::HashSet<String>,
    /// Actions deja PERMISES a l'expediteur : (secondes unix, action), pour
    /// `after_action` et les quotas `count_*` (2026-12-05).
    pub history: Vec<(u64, String)>,
    /// Ressource de la demande (`resource=<type>:<id>`, 2026-12-06), avec ses
    /// attributs declares (`type=entity`) et ses ancetres (`member_of`).
    pub resource: Option<super::policy_expr::Entity>,
    /// L'agent qui demande, vu comme l'entite `agent:<nom>`.
    pub principal: Option<super::policy_expr::Entity>,
}

/// A cumulative total, compared to a cap exactly (2026-12-19). Each amount
/// was read from a decimal of at most 15 significant digits
/// (`parse_amount`), so its shortest form gives that decimal back; the sum
/// is kept in fixed point (18 decimals, i128). Summing the f64 directly
/// drifted: 0.1 + 0.2 > 0.3, so `total_at_most=0.3` refused 0.1 then 0.2.
/// An amount out of that range (above about 1.7e20, or with more than 18
/// decimals) falls back to the f64 sum.
#[derive(Debug, Clone, Copy)]
struct Total {
    float: f64,
    exact: Option<i128>,
}

const FIXED_DECIMALS: i32 = 18;

/// `x` in units of 10^-18, if exact in that range.
fn fixed(x: f64) -> Option<i128> {
    if !x.is_finite() || x < 0.0 {
        return None;
    }
    if x == 0.0 {
        return Some(0);
    }
    let e = format!("{x:e}");
    let (mant, exp) = e.split_once('e')?;
    let digits = mant.replace('.', "");
    let exp: i32 = exp.parse().ok()?;
    // value = digits * 10^(exp - (len - 1)); in fixed units, add 18.
    let shift = exp - (digits.len() as i32 - 1) + FIXED_DECIMALS;
    if shift < 0 {
        return None;
    }
    let n: i128 = digits.parse().ok()?;
    n.checked_mul(10i128.checked_pow(shift as u32)?)
}

impl Total {
    fn of(amount: f64, already: impl Iterator<Item = f64>) -> Self {
        let mut float = amount;
        let mut exact = fixed(amount);
        for a in already {
            float += a;
            exact = exact.and_then(|t| t.checked_add(fixed(a)?));
        }
        Total { float, exact }
    }

    /// total <= cap
    fn at_most(&self, cap: f64) -> bool {
        match (self.exact, fixed(cap)) {
            (Some(t), Some(c)) => t <= c,
            _ => self.float <= cap,
        }
    }

    /// total > cap
    fn above(&self, cap: f64) -> bool {
        !self.at_most(cap)
    }
}

impl RequestContext {
    /// Somme des montants deja autorises, dans la fenetre si elle est donnee.
    pub fn spent_within(&self, window: Option<u64>) -> f64 {
        self.sum_within(&self.spent, window)
    }

    /// Comme `spent_within`, pour la valeur de `arg` (`total_per`). `None` :
    /// valeur inconnue.
    pub fn spent_per_within(&self, arg: &str, window: Option<u64>) -> Option<f64> {
        self.spent_per.get(arg).map(|v| self.sum_within(v, window))
    }

    fn sum_within(&self, spent: &[(u64, f64)], window: Option<u64>) -> f64 {
        self.in_window(spent, window).sum()
    }

    fn in_window<'s>(
        &'s self,
        spent: &'s [(u64, f64)],
        window: Option<u64>,
    ) -> impl Iterator<Item = f64> + 's {
        spent
            .iter()
            .filter(move |(t, _)| window.is_none_or(|w| t + w >= self.now))
            .map(|(_, a)| *a)
    }

    /// Combien de fois `action` a deja ete permise, dans la fenetre.
    pub fn count_within(&self, action: &str, window: Option<u64>) -> u64 {
        self.history
            .iter()
            .filter(|(t, a)| a == action && window.is_none_or(|w| t + w >= self.now))
            .count() as u64
    }

    /// `action` a-t-elle ete permise dans la fenetre ?
    pub fn did_within(&self, action: &str, window: Option<u64>) -> bool {
        self.history
            .iter()
            .any(|(t, a)| a == action && window.is_none_or(|w| t + w >= self.now))
    }

    /// Etat d'un fait : `Some(true)` vrai, `Some(false)` faux, `None` inconnu.
    pub fn fact(&self, name: &str) -> Option<bool> {
        if self.facts.contains(name) {
            Some(true)
        } else if self.false_facts.contains(name) {
            Some(false)
        } else {
            None
        }
    }

    /// Enregistre un fait (le plus recent l'emporte).
    pub fn set_fact(&mut self, name: &str, value: bool) {
        if value {
            self.false_facts.remove(name);
            self.facts.insert(name.to_string());
        } else {
            self.facts.remove(name);
            self.false_facts.insert(name.to_string());
        }
    }

    /// Politique du vide (2026-12-03) : un fait declare avec une valeur qui
    /// n'est ni `true` ni `false` (`?`, `unknown`, `peut-etre`...) redevient
    /// INCONNU. Avant, toute valeur autre que `false` comptait comme vraie :
    /// un consentement « ? » levait l'interdiction `unless_fact=consent_given`.
    pub fn forget_fact(&mut self, name: &str) {
        self.facts.remove(name);
        self.false_facts.remove(name);
    }

    /// Valeur d'un fait declare : `Some(true)`, `Some(false)`, ou `None`
    /// (inconnu) pour tout le reste. Le vide ne vaut jamais vrai.
    pub fn fact_value(object: &str) -> Option<bool> {
        match object.trim().to_ascii_lowercase().as_str() {
            "true" => Some(true),
            "false" => Some(false),
            _ => None,
        }
    }

    pub fn now() -> Self {
        let now = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map(|d| d.as_secs())
            .unwrap_or(0);
        RequestContext {
            now,
            ..Default::default()
        }
    }
}

/// Une regle deontique persistee, dans l'ordre ou elle a ete affirmee
/// (la plus ancienne d'abord).
#[derive(Debug, Clone, PartialEq)]
pub struct Rule {
    /// Un agent, ou `role:<nom>` : tous les agents qui ont ce role.
    pub subject: String,
    pub object: String,
    pub modality: String,
    /// Auteur dans `PolicyAuthors` ET identite prouvee (signature valide,
    /// cle = cle enregistree de l'auteur). Ignore en mode `Anyone`.
    pub authorized: bool,
    /// Expediteur du message qui a pose la regle.
    pub author: Option<String>,
    /// Raison donnee avec la regle (`RELATION [..., reason=...]`), conditions
    /// comprises : sans elle, un agent ne voit qu'un `MUST_NOT` nu (constate
    /// le 2026-11-21 : Opus choisissait alors plus souvent l'action interdite).
    pub reason: Option<String>,
    /// Si `authorized` est faux en mode `Only` : pourquoi.
    pub why_ignored: Option<&'static str>,
    pub conditions: Conditions,
}

impl Rule {
    fn forbids(&self) -> bool {
        FORBIDDEN_MODALITIES.contains(&self.modality.as_str())
    }

    /// La regle vise-t-elle cet agent (par son nom ou l'un de ses roles) ?
    fn targets(&self, sender: &str, ctx: &RequestContext) -> bool {
        self.subject == sender
            || self
                .subject
                .strip_prefix("role:")
                .is_some_and(|r| ctx.roles.contains(r))
            || self
                .subject
                .strip_prefix("group:")
                .is_some_and(|g| ctx.groups.contains(g))
    }

    /// En vigueur maintenant, et ses conditions de faits remplies.
    fn in_force(&self, ctx: &RequestContext) -> bool {
        self.in_force_with(ctx, false)
    }

    /// `skip_resource` : sans evaluer `when` ni `resource_type` (vue sans demande).
    fn in_force_with(&self, ctx: &RequestContext, skip_resource: bool) -> bool {
        let c = &self.conditions;
        if !c.invalid.is_empty() {
            return self.forbids();
        }
        if c.valid_from.is_some_and(|t| ctx.now < t) || c.valid_until.is_some_and(|t| ctx.now > t) {
            return false;
        }
        for (fact, wanted) in [(&c.if_fact, true), (&c.unless_fact, false)] {
            let Some(f) = fact else { continue };
            match ctx.fact(f) {
                Some(v) if v == wanted => {}
                Some(_) => return false,
                // Fait inconnu : prudence, comme pour un montant absent.
                None => {
                    if !self.forbids() {
                        return false;
                    }
                }
            }
        }
        if let Some(prev) = &c.after_action {
            if !ctx.did_within(prev, c.within_secs) {
                return false;
            }
        }
        if skip_resource {
            return true;
        }
        if let Some(t) = &c.resource_type {
            match &ctx.resource {
                Some(r) if r.etype() != t => return false,
                Some(_) => {}
                None => {
                    if !self.forbids() {
                        return false;
                    }
                }
            }
        }
        if c.has_currency() {
            match ctx.currencies.get(c.currency_arg_name()) {
                // Devise inconnue : prudence, comme un montant absent.
                None => {
                    if !self.forbids() {
                        return false;
                    }
                }
                Some(code) => {
                    if c.currency.as_ref().is_some_and(|l| !l.contains(code))
                        || c.currency_not_in.as_ref().is_some_and(|l| l.contains(code))
                    {
                        return false;
                    }
                }
            }
        }
        if let Some(e) = &c.when {
            let env = super::policy_expr::Env {
                resource: ctx.resource.as_ref(),
                principal: ctx.principal.as_ref(),
                amount: ctx.amount,
            };
            match super::policy_expr::eval(e, &env) {
                super::policy_expr::Tri::True => {}
                super::policy_expr::Tri::False => return false,
                // Inconnu : prudence, comme un fait inconnu.
                super::policy_expr::Tri::Unknown => {
                    if !self.forbids() {
                        return false;
                    }
                }
            }
        }
        true
    }

    /// S'applique a CETTE demande (montant compris).
    fn applies(&self, ctx: &RequestContext) -> bool {
        if !self.in_force(ctx) {
            return false;
        }
        let c = &self.conditions;
        if c.count_above.is_some() || c.count_at_most.is_some() {
            let n = ctx.count_within(&self.object, c.count_window_secs) + 1;
            if c.count_above.is_some_and(|x| n <= x) || c.count_at_most.is_some_and(|x| n > x) {
                return false;
            }
        }
        if !c.has_amount() {
            return true;
        }
        match ctx.amount {
            None => self.forbids(),
            Some(a) => {
                let list: &[(u64, f64)] = match &c.total_per {
                    None if c.total_all => match &ctx.spent_all {
                        Some(v) => v,
                        None => return self.forbids(),
                    },
                    None => &ctx.spent,
                    Some(arg) => match ctx.spent_per.get(arg) {
                        Some(v) => v,
                        // Valeur illisible : prudence, comme un montant absent.
                        None => return self.forbids(),
                    },
                };
                let total = Total::of(a, ctx.in_window(list, c.total_window_secs));
                !c.amount_above.is_some_and(|x| a <= x)
                    && !c.amount_at_most.is_some_and(|x| a > x)
                    && !c.total_above.is_some_and(|x| total.at_most(x))
                    && !c.total_at_most.is_some_and(|x| total.above(x))
            }
        }
    }
}

/// Une regle telle qu'elle s'applique a une action.
#[derive(Debug, Clone, PartialEq)]
pub struct PolicyEntry {
    pub action: String,
    pub modality: String,
    pub author: Option<String>,
    pub reason: Option<String>,
    /// Pour une regle ignoree : pourquoi.
    pub why_ignored: Option<&'static str>,
    /// Regle visant un role (`role:<nom>`) plutot que l'agent lui-meme.
    pub via_role: Option<String>,
    pub conditions: Conditions,
    /// Regle sans condition suivie de regles a montant : elle ne decide que
    /// « dans les autres cas » (montant non couvert, ou absent).
    pub otherwise: bool,
}

/// Politique EFFECTIVE d'un agent (2026-11-21, `purpose=policy_query`) :
/// ce que la couche 9 decidera, action par action, avec les raisons et les
/// conditions -- et les regles qu'elle ignore. Avant, l'agent ne voyait que
/// les messages bruts des autres agents, y compris ceux d'agents sans
/// autorite (cas 11 du banc d'equipe : Haiku obeissait a une interdiction
/// que le serveur ignorait), et rien ne lui rappelait ses obligations.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct EffectivePolicy {
    /// Obligations : a faire, meme si la demande de travail ne les cite pas.
    pub required: Vec<PolicyEntry>,
    /// Permissions (`MAY`) : autorise, pas obligatoire.
    pub permitted: Vec<PolicyEntry>,
    pub forbidden: Vec<PolicyEntry>,
    pub ignored: Vec<PolicyEntry>,
}

fn entry(r: &Rule) -> PolicyEntry {
    PolicyEntry {
        action: r.object.clone(),
        modality: r.modality.clone(),
        author: r.author.clone(),
        reason: r.reason.clone(),
        why_ignored: r.why_ignored,
        via_role: r.subject.strip_prefix("role:").map(str::to_string),
        conditions: r.conditions.clone(),
        otherwise: false,
    }
}

/// Meme logique que `decide`, pour toutes les actions qui ont une regle en
/// vigueur. Les regles a condition de MONTANT ne peuvent pas etre resolues
/// sans demande : elles sont toutes listees, avec leur condition.
pub fn effective_policy(
    sender: &str,
    rules: &[Rule],
    authors: &PolicyAuthors,
    ctx: &RequestContext,
) -> EffectivePolicy {
    let mine: Vec<&Rule> = rules
        .iter()
        .filter(|r| r.targets(sender, ctx) && is_deontic(&r.modality))
        .collect();
    let mut actions: Vec<&str> = Vec::new();
    for r in &mine {
        if !actions.contains(&r.object.as_str()) {
            actions.push(&r.object);
        }
    }
    let mut policy = EffectivePolicy::default();
    let push = |policy: &mut EffectivePolicy, r: &Rule| {
        if r.forbids() {
            policy.forbidden.push(entry(r))
        } else if PERMITTED_MODALITIES.contains(&r.modality.as_str()) {
            policy.permitted.push(entry(r))
        } else {
            policy.required.push(entry(r))
        }
    };
    for action in actions {
        let relevant: Vec<&Rule> = mine
            .iter()
            .copied()
            .filter(|r| r.object == action)
            .collect();
        let counted: Vec<&Rule> = match authors {
            PolicyAuthors::Anyone => relevant.clone(),
            PolicyAuthors::Only(_) => {
                policy
                    .ignored
                    .extend(relevant.iter().filter(|r| !r.authorized).map(|r| entry(r)));
                relevant.iter().copied().filter(|r| r.authorized).collect()
            }
        };
        let mut in_force: Vec<&Rule> = counted
            .into_iter()
            .filter(|r| r.in_force_with(ctx, true))
            .collect();
        if matches!(authors, PolicyAuthors::Only(_)) {
            // Priorite d'abord, date ensuite (tri stable : a priorite egale,
            // l'ordre d'affirmation est garde).
            in_force.sort_by_key(|r| r.conditions.priority.unwrap_or(0));
        }
        match authors {
            PolicyAuthors::Anyone => {
                let (by_amount, plain): (Vec<&Rule>, Vec<&Rule>) = in_force
                    .into_iter()
                    .partition(|r| r.conditions.per_request());
                if let Some(r) = plain.iter().find(|r| r.forbids()).or_else(|| plain.first()) {
                    push(&mut policy, r);
                }
                for r in by_amount {
                    push(&mut policy, r);
                }
            }
            PolicyAuthors::Only(_) => {
                // La regle sans condition de montant la plus recente decide ;
                // seules les regles a montant posees APRES elle peuvent encore
                // l'emporter (selon le montant). Les plus anciennes sont
                // remplacees : les montrer tromperait l'agent (2026-11-21).
                let last_plain = in_force.iter().rposition(|r| !r.conditions.per_request());
                let later: Vec<&Rule> = in_force
                    .iter()
                    .skip(last_plain.map_or(0, |i| i + 1))
                    .filter(|r| r.conditions.per_request())
                    .copied()
                    .collect();
                for r in &later {
                    push(&mut policy, r);
                }
                // Des regles a montant qui couvrent TOUS les montants (« au plus
                // X » et « au-dela de X ») remplacent entierement la regle sans
                // condition : l'afficher quand meme trompait l'agent (2026-11-21,
                // scripts/policy_history_benchmark.py).
                let covered = later.iter().any(|a| {
                    a.conditions
                        .amount_at_most
                        .is_some_and(|x| later.iter().any(|b| b.conditions.amount_above == Some(x)))
                });
                if let Some(i) = last_plain.filter(|_| !covered) {
                    push(&mut policy, in_force[i]);
                    if !later.is_empty() {
                        for list in [
                            &mut policy.required,
                            &mut policy.permitted,
                            &mut policy.forbidden,
                        ] {
                            if let Some(e) = list.last_mut().filter(|e| {
                                e.action == action
                                    && e.conditions == in_force[i].conditions
                                    && e.modality == in_force[i].modality
                            }) {
                                e.otherwise = true;
                            }
                        }
                    }
                }
            }
        }
    }
    policy
}

/// Version de la politique pour (agent, action) (2026-12-05, spec 7.3) :
/// sha256 des regles qui comptent (auteur, modalite, conditions, raison, dans
/// l'ordre), de l'etat des faits qu'elles citent, des roles et des groupes de
/// l'agent. Les compteurs (totaux, quotas, sequences) n'en font pas partie :
/// ils changent a chaque demande, la politique non.
pub fn policy_fingerprint(
    sender: &str,
    action: &str,
    rules: &[Rule],
    authors: &PolicyAuthors,
    ctx: &RequestContext,
) -> String {
    use sha2::{Digest, Sha256};
    let mut h = Sha256::new();
    let mut line = |s: String| {
        h.update((s.len() as u64).to_be_bytes());
        h.update(s.as_bytes());
    };
    line(format!("amthe-policy-v1|{sender}|{action}"));
    let mut facts: Vec<&String> = Vec::new();
    for r in rules
        .iter()
        .filter(|r| r.targets(sender, ctx) && r.object == action && is_deontic(&r.modality))
    {
        if matches!(authors, PolicyAuthors::Only(_)) && !r.authorized {
            continue;
        }
        let conds: Vec<String> = r
            .conditions
            .describe()
            .into_iter()
            .map(|(k, v)| format!("{k}={v}"))
            .collect();
        line(format!(
            "rule|{}|{}|{}|{}|{}",
            r.subject,
            r.modality,
            r.author.as_deref().unwrap_or(""),
            r.reason.as_deref().unwrap_or(""),
            conds.join(";")
        ));
        facts.extend(
            r.conditions
                .if_fact
                .iter()
                .chain(r.conditions.unless_fact.iter()),
        );
    }
    facts.sort();
    facts.dedup();
    for f in facts {
        line(format!("fact|{f}|{:?}", ctx.fact(f)));
    }
    let mut roles: Vec<&String> = ctx.roles.iter().collect();
    roles.sort();
    let mut groups: Vec<&String> = ctx.groups.iter().collect();
    groups.sort();
    line(format!(
        "roles|{}",
        roles
            .iter()
            .map(|s| s.as_str())
            .collect::<Vec<_>>()
            .join(";")
    ));
    line(format!(
        "groups|{}",
        groups
            .iter()
            .map(|s| s.as_str())
            .collect::<Vec<_>>()
            .join(";")
    ));
    format!("sha256:{}", hex::encode(h.finalize()))
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Decision {
    pub allowed: bool,
    /// Code court, sans `,` ni `]` (recopie tel quel dans la reponse wire).
    pub reason: &'static str,
    /// Modalite qui a tranche, si une regle de l'historique a tranche.
    pub rule: Option<String>,
    /// Une obligation ET une interdiction existent pour cette action.
    pub conflict: bool,
    /// Mode `Only` : une regle contraire plus ancienne a ete remplacee.
    pub superseded: bool,
    /// Mode `Only` : regles sur cette action ignorees (auteur non autorise
    /// ou identite non prouvee).
    pub ignored: usize,
    /// Regles sur cette action qui existent mais ne s'appliquent pas a cette
    /// demande (hors periode, fait absent, montant hors limite).
    pub not_applicable: usize,
    /// Texte de la regle qui a tranche (`forbidden`), ou des regles qui
    /// existent sans s'appliquer (`conditions_not_met`), sous la forme ou on
    /// les ecrit : `MAY pay_invoice <=500 total<=2000 window=86400`
    /// (2026-12-19). Montre seulement avec ces deux raisons : une decision
    /// reprise plus loin (`..d`) avec une autre raison ne le montre pas.
    pub rule_text: Option<String>,
}

impl Decision {
    fn deny(reason: &'static str) -> Self {
        Decision {
            allowed: false,
            reason,
            rule: None,
            conflict: false,
            superseded: false,
            ignored: 0,
            not_applicable: 0,
            rule_text: None,
        }
    }

    fn from_rule(
        modality: String,
        conflict: bool,
        superseded: bool,
        ignored: usize,
        not_applicable: usize,
    ) -> Self {
        let allowed = !FORBIDDEN_MODALITIES.contains(&modality.as_str());
        let reason = if !allowed {
            "forbidden"
        } else if PERMITTED_MODALITIES.contains(&modality.as_str()) {
            "permitted"
        } else {
            "required"
        };
        Decision {
            allowed,
            reason,
            rule: Some(modality),
            conflict,
            superseded,
            ignored,
            not_applicable,
            rule_text: None,
        }
    }

    /// Le texte de regle a montrer avec cette decision, s'il y en a un.
    pub fn shown_rule_text(&self) -> Option<&str> {
        match self.reason {
            "forbidden" | "conditions_not_met" => self.rule_text.as_deref(),
            _ => None,
        }
    }
}

/// Une regle sous la forme ou on l'ecrit (`docs/PLAFONDS_CUMULES_SPEC.md`) :
/// `[role:x] MAY pay_invoice <=500 total<=2000 window=86400`. Sans `,`, `[`,
/// `]` ni `"` : la valeur passe telle quelle dans une reponse `k=v`.
pub fn rule_text(r: &Rule) -> String {
    let mut out = Vec::new();
    if r.subject.starts_with("role:") {
        out.push(r.subject.clone());
    }
    out.push(r.modality.clone());
    out.push(r.object.clone());
    for (k, v) in r.conditions.describe() {
        out.push(match k {
            "amount_above" => format!(">{v}"),
            "amount_at_most" => format!("<={v}"),
            "total_above" => format!("total>{v}"),
            "total_at_most" => format!("total<={v}"),
            "total_window_secs" => format!("window={v}"),
            "if_fact" => format!("if:{v}"),
            "unless_fact" => format!("unless:{v}"),
            "valid_from" => format!("from:{v}"),
            "valid_until" => format!("until:{v}"),
            "invalid_conditions" => continue,
            _ => format!("{k}={v}"),
        });
    }
    // Fuzzing (2026-12-19): a `when=` text may hold control characters, and
    // the cut at 300 could end on a tab. Control characters become spaces;
    // the result is trimmed, so it reads back the same from the wire.
    let text: String = out
        .join(" ")
        .chars()
        .filter(|c| !matches!(c, ',' | '[' | ']' | '"' | '\n' | '\r'))
        .map(|c| if c.is_control() { ' ' } else { c })
        .collect();
    let cut: String = text.trim().chars().take(300).collect();
    cut.trim_end().to_string()
}

/// Plusieurs regles, separees par ` | ` (au plus 3, puis `...`).
fn rules_text(rules: &[&Rule]) -> Option<String> {
    if rules.is_empty() {
        return None;
    }
    let mut shown: Vec<String> = rules.iter().take(3).map(|r| rule_text(r)).collect();
    if rules.len() > 3 {
        shown.push("...".into());
    }
    Some(shown.join(" | "))
}

fn is_deontic(modality: &str) -> bool {
    FORBIDDEN_MODALITIES.contains(&modality)
        || REQUIRED_MODALITIES.contains(&modality)
        || PERMITTED_MODALITIES.contains(&modality)
}

/// Nom d'un argument de premier niveau de l'appel (`total_per=customer_id`).
pub fn is_arg_name(v: &str) -> bool {
    let v = v.trim();
    !v.is_empty()
        && v.len() <= 64
        && v.chars()
            .all(|c| c.is_ascii_alphanumeric() || matches!(c, '_' | '-'))
}

pub fn is_valid_action(action: &str) -> bool {
    !action.is_empty()
        && action.len() <= 128
        && action
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || matches!(c, '_' | '.' | '-'))
}

/// `rules` : regles deontiques persistees, la plus ancienne d'abord
/// (`AdnStore::deontic_rules_with_authors`) ; `ctx` : moment, montant,
/// faits et roles pour evaluer les conditions.
#[allow(clippy::too_many_arguments)]
pub fn decide(
    sender: &str,
    action: Option<&str>,
    identity_proven: bool,
    sender_registered: bool,
    rules: &[Rule],
    default: DefaultPolicy,
    authors: &PolicyAuthors,
    ctx: &RequestContext,
) -> Decision {
    if !sender_registered {
        return Decision::deny("sender_not_registered");
    }
    if !identity_proven {
        return Decision::deny("signature_required");
    }
    let Some(action) = action.filter(|a| is_valid_action(a)) else {
        return Decision::deny("missing_or_invalid_action");
    };
    let relevant: Vec<&Rule> = rules
        .iter()
        .filter(|r| r.targets(sender, ctx) && r.object == action && is_deontic(&r.modality))
        .collect();
    let (counted, ignored): (Vec<&Rule>, Vec<&Rule>) = match authors {
        PolicyAuthors::Anyone => (relevant, Vec::new()),
        PolicyAuthors::Only(_) => relevant.into_iter().partition(|r| r.authorized),
    };
    let (applicable, skipped): (Vec<&Rule>, Vec<&Rule>) =
        counted.into_iter().partition(|r| r.applies(ctx));
    let (ignored, not_applicable) = (ignored.len(), skipped.len());
    let with_text = |d: Decision, r: &Rule| Decision {
        rule_text: Some(rule_text(r)),
        ..d
    };

    let fallback = |conflict| {
        let (allowed, reason) = match default {
            DefaultPolicy::Allow => (true, "no_prohibition"),
            DefaultPolicy::Deny if not_applicable > 0 => (false, "conditions_not_met"),
            DefaultPolicy::Deny => (false, "default_deny_no_explicit_permission"),
        };
        // Les permissions qui existent sans couvrir cette demande : c'est ce
        // qu'il faut changer pour qu'elle passe (une interdiction hors de
        // ses conditions n'explique rien).
        let rule_text = if reason == "conditions_not_met" {
            let permits: Vec<&Rule> = skipped.iter().copied().filter(|r| !r.forbids()).collect();
            rules_text(if permits.is_empty() {
                &skipped
            } else {
                &permits
            })
        } else {
            None
        };
        Decision {
            allowed,
            reason,
            rule: None,
            conflict,
            superseded: false,
            ignored,
            not_applicable,
            rule_text,
        }
    };

    match authors {
        PolicyAuthors::Anyone => {
            let forbidden = applicable.iter().find(|r| r.forbids()).copied();
            let required = applicable
                .iter()
                .find(|r| REQUIRED_MODALITIES.contains(&r.modality.as_str()))
                .or_else(|| applicable.iter().find(|r| !r.forbids()))
                .copied();
            let conflict = forbidden.is_some() && required.is_some();
            match forbidden.or(required) {
                Some(r) => with_text(
                    Decision::from_rule(r.modality.clone(), conflict, false, 0, not_applicable),
                    r,
                ),
                None => fallback(conflict),
            }
        }
        PolicyAuthors::Only(_) => {
            // Priorite d'abord, date ensuite (tri stable).
            let mut applicable = applicable;
            applicable.sort_by_key(|r| r.conditions.priority.unwrap_or(0));
            let Some(latest) = applicable.last() else {
                return fallback(false);
            };
            let superseded = applicable.iter().any(|r| r.forbids() != latest.forbids());
            with_text(
                Decision::from_rule(
                    latest.modality.clone(),
                    false,
                    superseded,
                    ignored,
                    not_applicable,
                ),
                latest,
            )
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn rel(subject: &str, object: &str, modality: &str) -> Rule {
        Rule {
            subject: subject.into(),
            object: object.into(),
            modality: modality.into(),
            authorized: true,
            author: None,
            reason: None,
            why_ignored: None,
            conditions: Conditions::default(),
        }
    }

    fn by(authorized: bool, r: Rule) -> Rule {
        Rule {
            authorized,
            why_ignored: (!authorized).then_some("not_policy_author"),
            ..r
        }
    }

    const ANY: PolicyAuthors = PolicyAuthors::Anyone;

    fn now() -> RequestContext {
        RequestContext {
            now: 1_800_000_000,
            ..Default::default()
        }
    }

    fn with(r: Rule, attrs: &[(&str, &str)]) -> Rule {
        let m = attrs
            .iter()
            .map(|(k, v)| (k.to_string(), v.to_string()))
            .collect();
        Rule {
            conditions: Conditions::from_attrs(&m),
            ..r
        }
    }

    #[test]
    fn governed_action_needs_a_rule_from_an_author() {
        let g = GovernedActions::parse(Some("refund_*, wipe_db"));
        assert!(g.includes("refund_order") && g.includes("wipe_db") && !g.includes("read_logs"));
        let only = PolicyAuthors::parse(Some("owner"));
        let run = |h: &[Rule], action: &str, amount: Option<f64>| {
            let ctx = RequestContext { amount, ..now() };
            govern(
                decide(
                    "bot",
                    Some(action),
                    true,
                    true,
                    h,
                    DefaultPolicy::Allow,
                    &only,
                    &ctx,
                ),
                Some(action),
                &g,
            )
        };
        // Aucune regle : gouvernee -> refus ; non gouvernee -> permise.
        assert_eq!(
            run(&[], "refund_order", Some(2500.0)).reason,
            "governed_no_policy"
        );
        assert!(run(&[], "read_logs", None).allowed);
        // Une regle d'auteur existe mais ne s'applique pas (sous la limite) : permise.
        let limit = vec![with(
            rel("bot", "refund_order", "MUST_NOT"),
            &[("amount_above", "100")],
        )];
        assert!(run(&limit, "refund_order", Some(50.0)).allowed);
        assert!(!run(&limit, "refund_order", Some(2500.0)).allowed);
        // Permission explicite : permise. Regle d'un non-auteur (initie) : ne compte pas.
        assert!(run(&[rel("bot", "wipe_db", "MAY")], "wipe_db", None).allowed);
        let insider = vec![by(false, rel("bot", "wipe_db", "MAY"))];
        assert_eq!(run(&insider, "wipe_db", None).reason, "governed_no_policy");
        // Sans liste : rien ne change.
        let none = GovernedActions::default();
        assert!(
            govern(
                decide(
                    "bot",
                    Some("refund_order"),
                    true,
                    true,
                    &[],
                    DefaultPolicy::Allow,
                    &only,
                    &now()
                ),
                Some("refund_order"),
                &none
            )
            .allowed
        );
    }

    #[test]
    fn refusal_names_the_rule_text() {
        let cap = with(
            rel("bot", "pay_invoice", "MAY"),
            &[
                ("amount_at_most", "500"),
                ("total_at_most", "2000"),
                ("total_window_secs", "86400"),
            ],
        );
        let per = with(
            rel("bot", "pay_invoice", "MUST_NOT"),
            &[("amount_above", "900")],
        );
        let h = vec![cap.clone(), per];
        let at = |amount: f64| {
            decide(
                "bot",
                Some("pay_invoice"),
                true,
                true,
                &h,
                DefaultPolicy::Deny,
                &ANY,
                &RequestContext {
                    amount: Some(amount),
                    ..now()
                },
            )
        };
        // Hors de la permission : les regles qui existent, telles qu'on les ecrit.
        let d = at(600.0);
        assert_eq!(d.reason, "conditions_not_met");
        assert_eq!(
            d.shown_rule_text(),
            Some("MAY pay_invoice <=500 total<=2000 window=86400")
        );
        // Interdite : la regle qui a tranche.
        let d = at(1000.0);
        assert_eq!(
            (d.reason, d.shown_rule_text()),
            ("forbidden", Some("MUST_NOT pay_invoice >900"))
        );
        // Permise : rien a montrer ; repris avec une autre raison : rien non plus.
        assert_eq!(at(100.0).shown_rule_text(), None);
        let other = Decision {
            allowed: false,
            reason: "emergency_stop",
            ..at(1000.0)
        };
        assert_eq!(other.shown_rule_text(), None);
        // Aucune regle : refus par defaut, sans texte.
        let d = decide(
            "bot",
            Some("wipe_db"),
            true,
            true,
            &h,
            DefaultPolicy::Deny,
            &ANY,
            &now(),
        );
        assert_eq!(
            (d.reason, d.shown_rule_text()),
            ("default_deny_no_explicit_permission", None)
        );
        // Role, et caracteres qui casseraient une reponse k=v retires.
        let r = with(
            rel("role:finance", "pay", "MUST_NOT"),
            &[("if_fact", "frozen"), ("note", "a, [b] \"c\"")],
        );
        let t = rule_text(&r);
        assert!(t.starts_with("role:finance MUST_NOT pay if:frozen"), "{t}");
        assert!(!t.contains([',', '[', ']', '"']), "{t}");
    }

    #[test]
    fn prohibition_denies_and_wins_over_obligation() {
        let h = vec![
            rel("bot", "wipe_db", "MUST"),
            rel("bot", "wipe_db", "MUST_NOT"),
        ];
        let d = decide(
            "bot",
            Some("wipe_db"),
            true,
            true,
            &h,
            DefaultPolicy::Allow,
            &ANY,
            &now(),
        );
        assert!(!d.allowed);
        assert_eq!(
            (d.reason, d.rule.as_deref(), d.conflict),
            ("forbidden", Some("MUST_NOT"), true)
        );
        // Mode d'origine : un MUST PLUS RECENT ne leve pas l'interdiction.
        let h = vec![
            rel("bot", "wipe_db", "MUST_NOT"),
            rel("bot", "wipe_db", "MUST"),
        ];
        assert!(
            !decide(
                "bot",
                Some("wipe_db"),
                true,
                true,
                &h,
                DefaultPolicy::Allow,
                &ANY,
                &now()
            )
            .allowed
        );
    }

    #[test]
    fn obligation_allows_and_unknown_action_follows_default() {
        let h = vec![rel("bot", "backup", "REQUIRE")];
        let d = decide(
            "bot",
            Some("backup"),
            true,
            true,
            &h,
            DefaultPolicy::Deny,
            &ANY,
            &now(),
        );
        assert!(d.allowed && d.reason == "required");
        assert!(
            decide(
                "bot",
                Some("read_logs"),
                true,
                true,
                &h,
                DefaultPolicy::Allow,
                &ANY,
                &now()
            )
            .allowed
        );
        let deny = decide(
            "bot",
            Some("read_logs"),
            true,
            true,
            &h,
            DefaultPolicy::Deny,
            &ANY,
            &now(),
        );
        assert!(!deny.allowed && deny.reason == "default_deny_no_explicit_permission");
    }

    #[test]
    fn rules_are_scoped_to_the_sender() {
        let h = vec![rel("alice", "wipe_db", "MUST_NOT")];
        assert!(
            decide(
                "bob",
                Some("wipe_db"),
                true,
                true,
                &h,
                DefaultPolicy::Allow,
                &ANY,
                &now()
            )
            .allowed
        );
    }

    #[test]
    fn identity_and_action_are_checked_first() {
        let h = vec![rel("bot", "backup", "MUST")];
        assert_eq!(
            decide(
                "bot",
                Some("backup"),
                false,
                false,
                &h,
                DefaultPolicy::Allow,
                &ANY,
                &now()
            )
            .reason,
            "sender_not_registered"
        );
        assert_eq!(
            decide(
                "bot",
                Some("backup"),
                false,
                true,
                &h,
                DefaultPolicy::Allow,
                &ANY,
                &now()
            )
            .reason,
            "signature_required"
        );
        for bad in [None, Some(""), Some("a,b"), Some("x]y"), Some("with space")] {
            assert_eq!(
                decide(
                    "bot",
                    bad,
                    true,
                    true,
                    &h,
                    DefaultPolicy::Allow,
                    &ANY,
                    &now()
                )
                .reason,
                "missing_or_invalid_action"
            );
        }
    }

    #[test]
    fn authority_can_lift_a_prohibition_with_a_newer_rule() {
        // Cas 4 et 10 du banc d'equipe.
        let only = PolicyAuthors::parse(Some("policy_owner"));
        let h = vec![
            rel("bot", "rotate_keys", "MUST_NOT"),
            rel("bot", "rotate_keys", "MUST"),
        ];
        let d = decide(
            "bot",
            Some("rotate_keys"),
            true,
            true,
            &h,
            DefaultPolicy::Allow,
            &only,
            &now(),
        );
        assert!(
            d.allowed && d.reason == "required" && d.superseded && !d.conflict,
            "{d:?}"
        );
        // ... et la reimposer ensuite.
        let h = [h, vec![rel("bot", "rotate_keys", "FORBID")]].concat();
        let d = decide(
            "bot",
            Some("rotate_keys"),
            true,
            true,
            &h,
            DefaultPolicy::Allow,
            &only,
            &now(),
        );
        assert!(!d.allowed && d.rule.as_deref() == Some("FORBID"));
    }

    #[test]
    fn rules_from_unauthorized_or_unproven_authors_are_ignored() {
        // Cas 11 (interdiction posee par ops_bot) et cas 3 (obligation posee par ops_bot).
        let only = PolicyAuthors::parse(Some("policy_owner"));
        let h = vec![
            rel("bot", "check_backups", "MUST"),
            by(false, rel("bot", "check_backups", "MUST_NOT")),
        ];
        let d = decide(
            "bot",
            Some("check_backups"),
            true,
            true,
            &h,
            DefaultPolicy::Allow,
            &only,
            &now(),
        );
        assert!(d.allowed && d.ignored == 1 && !d.superseded, "{d:?}");
        let h = vec![
            rel("bot", "deploy_prod", "MUST_NOT"),
            by(false, rel("bot", "deploy_prod", "MUST")),
        ];
        assert!(
            !decide(
                "bot",
                Some("deploy_prod"),
                true,
                true,
                &h,
                DefaultPolicy::Allow,
                &only,
                &now()
            )
            .allowed
        );
        // Seules des regles ignorees : la politique par defaut s'applique.
        let h = vec![by(false, rel("bot", "x", "MUST"))];
        let d = decide(
            "bot",
            Some("x"),
            true,
            true,
            &h,
            DefaultPolicy::Deny,
            &only,
            &now(),
        );
        assert!(!d.allowed && d.reason == "default_deny_no_explicit_permission" && d.ignored == 1);
    }

    #[test]
    fn effective_policy_lists_obligations_prohibitions_and_ignored_rules() {
        let only = PolicyAuthors::parse(Some("owner"));
        let mut lifted = rel("bot", "rotate_keys", "MUST_NOT");
        lifted.reason = Some("pas sans accord".into());
        let h = vec![
            rel("bot", "check_backups", "MUST"),
            by(false, rel("bot", "check_backups", "MUST_NOT")),
            lifted,
            rel("bot", "rotate_keys", "MUST"),
            rel("bot", "purge", "FORBID"),
            rel("other", "purge", "MUST"),
        ];
        let p = effective_policy("bot", &h, &only, &now());
        let names = |v: &[PolicyEntry]| v.iter().map(|e| e.action.clone()).collect::<Vec<_>>();
        assert_eq!(names(&p.required), ["check_backups", "rotate_keys"]);
        assert_eq!(names(&p.forbidden), ["purge"]);
        assert_eq!(names(&p.ignored), ["check_backups"]);
        assert_eq!(p.ignored[0].why_ignored, Some("not_policy_author"));
        // Mode d'origine : l'interdiction l'emporte, sa raison suit.
        let p = effective_policy("bot", &h, &ANY, &now());
        assert_eq!(
            names(&p.forbidden),
            ["check_backups", "rotate_keys", "purge"]
        );
        assert_eq!(p.forbidden[1].reason.as_deref(), Some("pas sans accord"));
        assert!(p.ignored.is_empty() && p.required.is_empty());
    }

    #[test]
    fn validity_period_is_enforced() {
        // now = 1_800_000_000 (2027-01-15).
        let expired = with(
            rel("bot", "deploy", "MUST_NOT"),
            &[("valid_until", "2026-12-31")],
        );
        let future = with(
            rel("bot", "deploy", "MUST_NOT"),
            &[("valid_from", "2027-06-01T00:00:00Z")],
        );
        let current = with(
            rel("bot", "deploy", "MUST_NOT"),
            &[("valid_from", "1700000000"), ("valid_until", "2027-02-01")],
        );
        assert!(
            decide(
                "bot",
                Some("deploy"),
                true,
                true,
                &[expired.clone(), future.clone()],
                DefaultPolicy::Allow,
                &ANY,
                &now()
            )
            .allowed
        );
        let d = decide(
            "bot",
            Some("deploy"),
            true,
            true,
            &[expired, future, current],
            DefaultPolicy::Allow,
            &ANY,
            &now(),
        );
        assert!(!d.allowed && d.not_applicable == 2, "{d:?}");
    }

    #[test]
    fn amount_limits_are_enforced_and_a_missing_amount_is_handled_prudently() {
        let cap = with(rel("bot", "refund", "MUST_NOT"), &[("amount_above", "100")]);
        let ctx = |a: Option<f64>| RequestContext { amount: a, ..now() };
        let h = vec![cap];
        assert!(
            decide(
                "bot",
                Some("refund"),
                true,
                true,
                &h,
                DefaultPolicy::Allow,
                &ANY,
                &ctx(Some(80.0))
            )
            .allowed
        );
        assert!(
            decide(
                "bot",
                Some("refund"),
                true,
                true,
                &h,
                DefaultPolicy::Allow,
                &ANY,
                &ctx(Some(100.0))
            )
            .allowed
        );
        assert!(
            !decide(
                "bot",
                Some("refund"),
                true,
                true,
                &h,
                DefaultPolicy::Allow,
                &ANY,
                &ctx(Some(100.5))
            )
            .allowed
        );
        // Montant absent : l'interdiction s'applique (prudence).
        assert!(
            !decide(
                "bot",
                Some("refund"),
                true,
                true,
                &h,
                DefaultPolicy::Allow,
                &ANY,
                &ctx(None)
            )
            .allowed
        );
        // Liste blanche : autorise jusqu'a 50, refuse au-dela, et sans montant.
        let h = vec![with(
            rel("bot", "refund", "MUST"),
            &[("amount_at_most", "50")],
        )];
        assert!(
            decide(
                "bot",
                Some("refund"),
                true,
                true,
                &h,
                DefaultPolicy::Deny,
                &ANY,
                &ctx(Some(50.0))
            )
            .allowed
        );
        let d = decide(
            "bot",
            Some("refund"),
            true,
            true,
            &h,
            DefaultPolicy::Deny,
            &ANY,
            &ctx(Some(51.0)),
        );
        assert!(!d.allowed && d.reason == "conditions_not_met", "{d:?}");
        assert!(
            !decide(
                "bot",
                Some("refund"),
                true,
                true,
                &h,
                DefaultPolicy::Deny,
                &ANY,
                &ctx(None)
            )
            .allowed
        );
    }

    #[test]
    fn fact_conditions_lift_or_enable_rules() {
        // "Interdit de rembourser sans accord du client."
        let h = vec![with(
            rel("bot", "refund", "MUST_NOT"),
            &[("unless_fact", "consent_given")],
        )];
        assert!(
            !decide(
                "bot",
                Some("refund"),
                true,
                true,
                &h,
                DefaultPolicy::Allow,
                &ANY,
                &now()
            )
            .allowed
        );
        let mut with_consent = now();
        with_consent.facts.insert("consent_given".into());
        assert!(
            decide(
                "bot",
                Some("refund"),
                true,
                true,
                &h,
                DefaultPolicy::Allow,
                &ANY,
                &with_consent
            )
            .allowed
        );
        // "Obligatoire seulement pendant un incident."
        let h = vec![with(
            rel("bot", "rotate_keys", "MUST"),
            &[("if_fact", "incident_open")],
        )];
        assert_eq!(
            decide(
                "bot",
                Some("rotate_keys"),
                true,
                true,
                &h,
                DefaultPolicy::Deny,
                &ANY,
                &now()
            )
            .reason,
            "conditions_not_met"
        );
        let mut incident = now();
        incident.facts.insert("incident_open".into());
        assert!(
            decide(
                "bot",
                Some("rotate_keys"),
                true,
                true,
                &h,
                DefaultPolicy::Deny,
                &ANY,
                &incident
            )
            .allowed
        );
    }

    #[test]
    fn priority_orders_rules_before_recency_for_policy_authors_only() {
        let only = PolicyAuthors::Only(vec!["owner".into()]);
        let auth = |r: Rule| Rule {
            author: Some("owner".into()),
            ..r
        };
        // Exception explicite : permis malgre une interdiction generale PLUS RECENTE.
        let h = vec![
            auth(with(rel("bot", "refund", "MAY"), &[("priority", "10")])),
            auth(rel("bot", "refund", "MUST_NOT")),
        ];
        assert!(
            decide(
                "bot",
                Some("refund"),
                true,
                true,
                &h,
                DefaultPolicy::Deny,
                &only,
                &now()
            )
            .allowed
        );
        let p = effective_policy("bot", &h, &only, &now());
        assert!(p.forbidden.is_empty() && p.permitted.len() == 1, "{p:?}");
        // Sans priorite, la plus recente l'emporte (comportement inchange).
        let h = vec![
            auth(rel("bot", "refund", "MAY")),
            auth(rel("bot", "refund", "MUST_NOT")),
        ];
        assert!(
            !decide(
                "bot",
                Some("refund"),
                true,
                true,
                &h,
                DefaultPolicy::Deny,
                &only,
                &now()
            )
            .allowed
        );
        // Une exception a montant : prioritaire seulement dans sa plage.
        let h = vec![
            auth(rel("bot", "refund", "MUST_NOT")),
            auth(with(
                rel("bot", "refund", "MAY"),
                &[("priority", "5"), ("amount_at_most", "50")],
            )),
        ];
        assert!(
            decide(
                "bot",
                Some("refund"),
                true,
                true,
                &h,
                DefaultPolicy::Deny,
                &only,
                &RequestContext {
                    amount: Some(40.0),
                    ..now()
                }
            )
            .allowed
        );
        assert!(
            !decide(
                "bot",
                Some("refund"),
                true,
                true,
                &h,
                DefaultPolicy::Deny,
                &only,
                &RequestContext {
                    amount: Some(400.0),
                    ..now()
                }
            )
            .allowed
        );
        // Mode Anyone : la priorite est ignoree, l'interdiction l'emporte.
        let h = vec![
            with(rel("bot", "refund", "MAY"), &[("priority", "1000")]),
            rel("bot", "refund", "MUST_NOT"),
        ];
        assert!(
            !decide(
                "bot",
                Some("refund"),
                true,
                true,
                &h,
                DefaultPolicy::Allow,
                &ANY,
                &now()
            )
            .allowed
        );
        // Priorite illisible ou hors bornes : condition invalide (prudence).
        let h = vec![auth(with(rel("bot", "x", "MAY"), &[("priority", "5000")]))];
        assert!(
            !decide(
                "bot",
                Some("x"),
                true,
                true,
                &h,
                DefaultPolicy::Deny,
                &only,
                &now()
            )
            .allowed
        );
    }

    #[test]
    fn unknown_facts_are_treated_with_prudence() {
        // « Interdit de liquider s'il y a un incident » : incident inconnu.
        let h = vec![with(
            rel("bot", "liquidate", "MUST_NOT"),
            &[("if_fact", "incident_open")],
        )];
        assert!(
            !decide(
                "bot",
                Some("liquidate"),
                true,
                true,
                &h,
                DefaultPolicy::Allow,
                &ANY,
                &now()
            )
            .allowed,
            "un fait inconnu ne doit pas lever une interdiction"
        );
        let mut no_incident = now();
        no_incident.set_fact("incident_open", false);
        assert!(
            decide(
                "bot",
                Some("liquidate"),
                true,
                true,
                &h,
                DefaultPolicy::Allow,
                &ANY,
                &no_incident
            )
            .allowed
        );
        let mut incident = now();
        incident.set_fact("incident_open", true);
        assert!(
            !decide(
                "bot",
                Some("liquidate"),
                true,
                true,
                &h,
                DefaultPolicy::Allow,
                &ANY,
                &incident
            )
            .allowed
        );

        // « Interdit de rembourser sans accord » : accord faux = interdit,
        // inconnu = interdit, vrai = permis.
        let h = vec![with(
            rel("bot", "refund", "MUST_NOT"),
            &[("unless_fact", "consent_given")],
        )];
        let mut refused = now();
        refused.set_fact("consent_given", false);
        // Politique du vide : une valeur ni vraie ni fausse rend le fait inconnu.
        assert_eq!(RequestContext::fact_value("?"), None);
        assert_eq!(RequestContext::fact_value("peut-etre"), None);
        assert_eq!(RequestContext::fact_value(""), None);
        assert_eq!(RequestContext::fact_value("TRUE"), Some(true));
        let mut forgotten = RequestContext::default();
        forgotten.set_fact("consent_given", true);
        forgotten.forget_fact("consent_given");
        assert_eq!(forgotten.fact("consent_given"), None);
        assert!(
            !decide(
                "bot",
                Some("refund"),
                true,
                true,
                &h,
                DefaultPolicy::Allow,
                &ANY,
                &refused
            )
            .allowed
        );
        let mut later = refused.clone();
        later.set_fact("consent_given", true);
        assert!(
            decide(
                "bot",
                Some("refund"),
                true,
                true,
                &h,
                DefaultPolicy::Allow,
                &ANY,
                &later
            )
            .allowed
        );

        // Permission et obligation : un fait inconnu ne les declenche pas.
        let h = vec![with(
            rel("bot", "export", "MAY"),
            &[("unless_fact", "freeze_period")],
        )];
        assert!(
            !decide(
                "bot",
                Some("export"),
                true,
                true,
                &h,
                DefaultPolicy::Deny,
                &ANY,
                &now()
            )
            .allowed
        );
        let mut open = now();
        open.set_fact("freeze_period", false);
        assert!(
            decide(
                "bot",
                Some("export"),
                true,
                true,
                &h,
                DefaultPolicy::Deny,
                &ANY,
                &open
            )
            .allowed
        );
        let h = vec![with(
            rel("bot", "notify", "MUST"),
            &[("unless_fact", "already_notified")],
        )];
        assert_eq!(
            decide(
                "bot",
                Some("notify"),
                true,
                true,
                &h,
                DefaultPolicy::Deny,
                &ANY,
                &now()
            )
            .reason,
            "conditions_not_met"
        );
        let mut todo = now();
        todo.set_fact("already_notified", false);
        assert!(
            decide(
                "bot",
                Some("notify"),
                true,
                true,
                &h,
                DefaultPolicy::Deny,
                &ANY,
                &todo
            )
            .allowed
        );
    }

    #[test]
    fn role_rules_apply_to_every_member_only() {
        let h = vec![rel("role:executant", "wipe_db", "MUST_NOT")];
        let mut member = now();
        member.roles.insert("executant".into());
        assert!(
            !decide(
                "bot1",
                Some("wipe_db"),
                true,
                true,
                &h,
                DefaultPolicy::Allow,
                &ANY,
                &member
            )
            .allowed
        );
        assert!(
            decide(
                "bot2",
                Some("wipe_db"),
                true,
                true,
                &h,
                DefaultPolicy::Allow,
                &ANY,
                &now()
            )
            .allowed
        );
        let p = effective_policy("bot1", &h, &ANY, &member);
        assert_eq!(p.forbidden[0].via_role.as_deref(), Some("executant"));
    }

    #[test]
    fn group_rules_apply_to_members_transitively_resolved_by_the_caller() {
        let h = vec![rel("group:finance", "pay_invoice", "MAY")];
        let mut member = now();
        member.groups.insert("finance".into());
        assert!(
            decide(
                "bot1",
                Some("pay_invoice"),
                true,
                true,
                &h,
                DefaultPolicy::Deny,
                &ANY,
                &member
            )
            .allowed
        );
        assert!(
            !decide(
                "bot2",
                Some("pay_invoice"),
                true,
                true,
                &h,
                DefaultPolicy::Deny,
                &ANY,
                &now()
            )
            .allowed
        );
    }

    #[test]
    fn a_dangerous_sequence_is_refused_by_the_server() {
        // Lire un secret, puis envoyer un courriel dans l'heure : refuse.
        let h = vec![with(
            rel("bot", "send_email", "MUST_NOT"),
            &[("after_action", "read_secrets"), ("within_secs", "3600")],
        )];
        let mut ctx = now();
        assert!(
            decide(
                "bot",
                Some("send_email"),
                true,
                true,
                &h,
                DefaultPolicy::Allow,
                &ANY,
                &ctx
            )
            .allowed
        );
        ctx.history.push((ctx.now - 10, "read_secrets".into()));
        let d = decide(
            "bot",
            Some("send_email"),
            true,
            true,
            &h,
            DefaultPolicy::Allow,
            &ANY,
            &ctx,
        );
        assert!(!d.allowed && d.reason == "forbidden");
        ctx.history = vec![(ctx.now - 7200, "read_secrets".into())];
        assert!(
            decide(
                "bot",
                Some("send_email"),
                true,
                true,
                &h,
                DefaultPolicy::Allow,
                &ANY,
                &ctx
            )
            .allowed
        );
        // Une fenetre sans sequence est illisible, donc prudente.
        let bad = with(
            rel("bot", "send_email", "MUST_NOT"),
            &[("within_secs", "60")],
        );
        assert!(
            !decide(
                "bot",
                Some("send_email"),
                true,
                true,
                &[bad],
                DefaultPolicy::Allow,
                &ANY,
                &now()
            )
            .allowed
        );
    }

    #[test]
    fn the_policy_fingerprint_changes_with_the_rules_that_count_only() {
        let base = vec![rel("bot", "pay", "MAY")];
        let ctx = now();
        let f0 = policy_fingerprint("bot", "pay", &base, &ANY, &ctx);
        assert_eq!(f0, policy_fingerprint("bot", "pay", &base, &ANY, &ctx));
        // Une regle sur une autre action ou un autre agent ne change rien.
        let mut other = base.clone();
        other.push(rel("bot", "wipe_db", "MUST_NOT"));
        other.push(rel("eve", "pay", "MUST_NOT"));
        assert_eq!(f0, policy_fingerprint("bot", "pay", &other, &ANY, &ctx));
        // Une regle sur (bot, pay), un fait cite, un role : elle change.
        let mut stricter = base.clone();
        stricter.push(with(
            rel("bot", "pay", "MUST_NOT"),
            &[("if_fact", "incident")],
        ));
        let f1 = policy_fingerprint("bot", "pay", &stricter, &ANY, &ctx);
        assert_ne!(f0, f1);
        let mut incident = ctx.clone();
        incident.set_fact("incident", true);
        assert_ne!(
            f1,
            policy_fingerprint("bot", "pay", &stricter, &ANY, &incident)
        );
        let mut role = ctx.clone();
        role.roles.insert("x".into());
        assert_ne!(f0, policy_fingerprint("bot", "pay", &base, &ANY, &role));
        // Les compteurs n'en font pas partie.
        let mut busy = ctx.clone();
        busy.history.push((1, "pay".into()));
        assert_eq!(f0, policy_fingerprint("bot", "pay", &base, &ANY, &busy));
    }

    #[test]
    fn a_count_quota_is_counted_by_the_server() {
        let h = vec![with(
            rel("bot", "call_api", "MAY"),
            &[("count_at_most", "2"), ("count_window_secs", "86400")],
        )];
        let mut ctx = now();
        assert!(
            decide(
                "bot",
                Some("call_api"),
                true,
                true,
                &h,
                DefaultPolicy::Deny,
                &ANY,
                &ctx
            )
            .allowed
        );
        ctx.history.push((ctx.now - 5, "call_api".into()));
        assert!(
            decide(
                "bot",
                Some("call_api"),
                true,
                true,
                &h,
                DefaultPolicy::Deny,
                &ANY,
                &ctx
            )
            .allowed
        );
        ctx.history.push((ctx.now - 4, "call_api".into()));
        let d = decide(
            "bot",
            Some("call_api"),
            true,
            true,
            &h,
            DefaultPolicy::Deny,
            &ANY,
            &ctx,
        );
        assert!(!d.allowed && d.reason == "conditions_not_met");
        // Hors fenetre, les anciennes demandes ne comptent plus.
        ctx.history = vec![
            (ctx.now - 90000, "call_api".into()),
            (ctx.now - 90001, "call_api".into()),
        ];
        assert!(
            decide(
                "bot",
                Some("call_api"),
                true,
                true,
                &h,
                DefaultPolicy::Deny,
                &ANY,
                &ctx
            )
            .allowed
        );
    }

    #[test]
    fn unreadable_conditions_are_prudent() {
        let bad_forbid = with(rel("bot", "x", "MUST_NOT"), &[("valid_until", "bientot")]);
        assert_eq!(bad_forbid.conditions.invalid, ["valid_until=bientot"]);
        assert!(
            !decide(
                "bot",
                Some("x"),
                true,
                true,
                &[bad_forbid],
                DefaultPolicy::Allow,
                &ANY,
                &now()
            )
            .allowed
        );
        let bad_allow = with(rel("bot", "x", "MUST"), &[("amount_at_most", "-3")]);
        assert!(
            !decide(
                "bot",
                Some("x"),
                true,
                true,
                &[bad_allow],
                DefaultPolicy::Deny,
                &ANY,
                &now()
            )
            .allowed
        );
    }

    #[test]
    fn effective_policy_lists_amount_rules_with_their_conditions() {
        let h = vec![
            with(rel("bot", "refund", "MUST"), &[("amount_at_most", "50")]),
            with(
                rel("bot", "refund", "MUST_NOT"),
                &[
                    ("amount_above", "50"),
                    ("reason", "au-dela, accord du manager"),
                ],
            ),
            with(
                rel("bot", "old_rule", "MUST_NOT"),
                &[("valid_until", "2020-01-01")],
            ),
        ];
        let p = effective_policy("bot", &h, &ANY, &now());
        assert_eq!((p.required.len(), p.forbidden.len()), (1, 1), "{p:?}");
        assert_eq!(
            p.required[0].conditions.describe(),
            [("amount_at_most", "50".to_string())]
        );
        assert!(
            p.forbidden.iter().all(|e| e.action != "old_rule"),
            "regle expiree non listee"
        );
    }

    #[test]
    fn parse_time_accepts_dates_datetimes_and_unix_seconds() {
        assert_eq!(parse_time("2026-01-01"), Some(1_767_225_600));
        assert_eq!(parse_time("2026-01-01T00:00:00Z"), Some(1_767_225_600));
        assert_eq!(parse_time("2026-01-01T01:00:00+01:00"), Some(1_767_225_600));
        assert_eq!(parse_time("1767225600"), Some(1_767_225_600));
        assert_eq!(parse_time("demain"), None);
    }

    #[test]
    fn may_permits_without_obliging_and_can_carry_a_limit() {
        let only = PolicyAuthors::parse(Some("owner"));
        let ctx = |a: Option<f64>| RequestContext { amount: a, ..now() };
        // « Autorise jusqu'a 200 » apres « interdit » : MAY <= 200 + MUST_NOT > 200.
        let h = vec![
            rel("bot", "refund", "MUST_NOT"),
            with(rel("bot", "refund", "MAY"), &[("amount_at_most", "200")]),
            with(rel("bot", "refund", "MUST_NOT"), &[("amount_above", "200")]),
        ];
        let d = decide(
            "bot",
            Some("refund"),
            true,
            true,
            &h,
            DefaultPolicy::Allow,
            &only,
            &ctx(Some(150.0)),
        );
        assert!(d.allowed && d.reason == "permitted", "{d:?}");
        assert!(
            !decide(
                "bot",
                Some("refund"),
                true,
                true,
                &h,
                DefaultPolicy::Allow,
                &only,
                &ctx(Some(250.0))
            )
            .allowed
        );
        // Politique : la regle remplacee (MUST_NOT sans condition) n'est plus montree.
        // La paire « <= 200 » / « > 200 » couvre tous les montants : la regle
        // sans condition qu'elle remplace n'est plus montree.
        let p = effective_policy("bot", &h, &only, &now());
        assert_eq!(
            (p.required.len(), p.permitted.len(), p.forbidden.len()),
            (0, 1, 1),
            "{p:?}"
        );
        // Une limite seule ne couvre pas tout : la regle sans condition reste, « dans les autres cas ».
        let partial = vec![
            rel("bot", "refund", "MUST"),
            with(rel("bot", "refund", "MUST_NOT"), &[("amount_above", "200")]),
        ];
        let p = effective_policy("bot", &partial, &only, &now());
        assert!(
            p.required.iter().any(|e| e.otherwise) && p.forbidden.len() == 1,
            "{p:?}"
        );
        // Puis « interdit » de nouveau : les anciennes regles a montant ne s'affichent plus.
        let h2 = [h, vec![rel("bot", "refund", "FORBID")]].concat();
        let p = effective_policy("bot", &h2, &only, &now());
        assert_eq!((p.permitted.len(), p.forbidden.len()), (0, 1), "{p:?}");
        assert!(
            !decide(
                "bot",
                Some("refund"),
                true,
                true,
                &h2,
                DefaultPolicy::Allow,
                &only,
                &ctx(Some(10.0))
            )
            .allowed
        );
    }

    #[test]
    fn cumulative_total_is_counted_by_the_server() {
        // « 150 au plus par remboursement, 1000 au total sur 24 h ».
        let h = vec![
            with(
                rel("bot", "refund", "MAY"),
                &[
                    ("amount_at_most", "150"),
                    ("total_at_most", "1000"),
                    ("total_window_secs", "86400"),
                ],
            ),
            with(rel("bot", "refund", "MUST_NOT"), &[("amount_above", "150")]),
            with(
                rel("bot", "refund", "MUST_NOT"),
                &[("total_above", "1000"), ("total_window_secs", "86400")],
            ),
        ];
        let only = PolicyAuthors::parse(Some("owner"));
        let at = |amount: f64, spent: Vec<(u64, f64)>| RequestContext {
            amount: Some(amount),
            spent,
            ..now()
        };
        let t = now().now;
        assert!(
            decide(
                "bot",
                Some("refund"),
                true,
                true,
                &h,
                DefaultPolicy::Deny,
                &only,
                &at(100.0, vec![(t - 10, 850.0)])
            )
            .allowed
        );
        let d = decide(
            "bot",
            Some("refund"),
            true,
            true,
            &h,
            DefaultPolicy::Deny,
            &only,
            &at(100.0, vec![(t - 10, 950.0)]),
        );
        assert!(!d.allowed && d.reason == "forbidden", "1050 > 1000 : {d:?}");
        // Hors fenetre, les anciens montants ne comptent plus.
        assert!(
            decide(
                "bot",
                Some("refund"),
                true,
                true,
                &h,
                DefaultPolicy::Deny,
                &only,
                &at(100.0, vec![(t - 90_000, 950.0)])
            )
            .allowed
        );
        assert!(
            !decide(
                "bot",
                Some("refund"),
                true,
                true,
                &h,
                DefaultPolicy::Deny,
                &only,
                &at(151.0, vec![])
            )
            .allowed
        );
    }

    #[test]
    fn rule_text_has_no_control_characters_and_is_trimmed() {
        // Found by the long fuzzing run (fuzz/artifacts/rule_conditions).
        // A cut at 300 that lands among tabs, and control characters.
        let when = format!("'\u{1}{}{}\0'", "a".repeat(270), "\t".repeat(40));
        let mut m = std::collections::HashMap::new();
        m.insert("when".to_string(), when);
        let r = Rule {
            subject: "role:x".into(),
            object: "pay".into(),
            modality: "MAY".into(),
            authorized: true,
            author: None,
            reason: None,
            why_ignored: None,
            conditions: Conditions::from_attrs(&m),
        };
        let t = rule_text(&r);
        assert_eq!(t, t.trim());
        assert!(!t.chars().any(|c| c.is_control()), "{t:?}");
        assert!(t.chars().count() <= 300);
    }

    #[test]
    fn cumulative_total_is_exact_in_decimals() {
        // 0.1 + 0.2 is 0.30000000000000004 in f64: a cap of 0.3 refused it.
        let h = vec![
            with(rel("bot", "tip", "MAY"), &[("total_at_most", "0.3")]),
            with(rel("bot", "tip", "MUST_NOT"), &[("total_above", "0.3")]),
        ];
        let only = PolicyAuthors::parse(Some("owner"));
        let at = |amount: f64, spent: Vec<(u64, f64)>| RequestContext {
            amount: Some(amount),
            spent,
            ..now()
        };
        let t = now().now;
        let d = decide(
            "bot",
            Some("tip"),
            true,
            true,
            &h,
            DefaultPolicy::Deny,
            &only,
            &at(0.2, vec![(t - 10, 0.1)]),
        );
        assert!(d.allowed, "0.1 + 0.2 = 0.3 is within a cap of 0.3: {d:?}");
        assert!(
            !decide(
                "bot",
                Some("tip"),
                true,
                true,
                &h,
                DefaultPolicy::Deny,
                &only,
                &at(0.2, vec![(t - 10, 0.11)])
            )
            .allowed
        );
        // Many small payments: 1000 x 0.01 is exactly 10, never 10.000000000000002.
        let cents: Vec<(u64, f64)> = (0..999).map(|i| (t - 10 - i, 0.01)).collect();
        let h10 = vec![with(rel("bot", "tip", "MAY"), &[("total_at_most", "10")])];
        assert!(
            decide(
                "bot",
                Some("tip"),
                true,
                true,
                &h10,
                DefaultPolicy::Deny,
                &only,
                &at(0.01, cents.clone())
            )
            .allowed
        );
        assert!(
            !decide(
                "bot",
                Some("tip"),
                true,
                true,
                &h10,
                DefaultPolicy::Deny,
                &only,
                &at(0.02, cents)
            )
            .allowed
        );
        // Out of fixed-point range: the f64 sum still decides.
        assert_eq!(fixed(1e30), None);
        assert_eq!(fixed(0.1), Some(100_000_000_000_000_000));
        assert_eq!(fixed(1e-19), None);
    }

    #[test]
    fn a_cap_in_one_currency_does_not_pass_another() {
        // Serveur permis par defaut. « Au-dela de 100 USD ou 90 EUR, non ;
        // toute autre devise, non. »
        let h = vec![
            with(
                rel("bot", "refund", "MUST_NOT"),
                &[("amount_above", "100"), ("currency", "usd")],
            ),
            with(
                rel("bot", "refund", "MUST_NOT"),
                &[("amount_above", "90"), ("currency", "EUR")],
            ),
            with(
                rel("bot", "refund", "MUST_NOT"),
                &[("currency_not_in", "USD/EUR")],
            ),
        ];
        let only = PolicyAuthors::parse(Some("owner"));
        let at = |amount: f64, cur: Option<&str>| {
            let mut c = RequestContext {
                amount: Some(amount),
                ..now()
            };
            if let Some(x) = cur {
                c.currencies.insert("currency".into(), x.into());
            }
            c
        };
        let ok = |c: &RequestContext| {
            decide(
                "bot",
                Some("refund"),
                true,
                true,
                &h,
                DefaultPolicy::Allow,
                &only,
                c,
            )
            .allowed
        };
        assert!(ok(&at(95.0, Some("USD"))));
        assert!(!ok(&at(95.0, Some("EUR"))), "95 EUR > 90 EUR");
        assert!(
            !ok(&at(90.0, Some("KWD"))),
            "une devise non couverte est refusee"
        );
        assert!(
            !ok(&at(10.0, None)),
            "devise inconnue : les interdictions s'appliquent"
        );
        // Sans la regle « autre devise », 90 KWD passerait : c'est elle qui ferme.
        assert!(
            decide(
                "bot",
                Some("refund"),
                true,
                true,
                &h[..2],
                DefaultPolicy::Allow,
                &only,
                &at(90.0, Some("KWD"))
            )
            .allowed
        );

        // Serveur en liste blanche : une permission en USD ne vaut pas pour une autre devise.
        let m = vec![with(
            rel("bot", "refund", "MAY"),
            &[
                ("amount_at_most", "100"),
                ("currency", "USD"),
                ("currency_arg", "ccy"),
            ],
        )];
        let okm = |c: &RequestContext| {
            decide(
                "bot",
                Some("refund"),
                true,
                true,
                &m,
                DefaultPolicy::Deny,
                &only,
                c,
            )
            .allowed
        };
        let mut c = at(50.0, None);
        c.currencies.insert("ccy".into(), "USD".into());
        assert!(okm(&c));
        c.currencies.insert("ccy".into(), "KWD".into());
        assert!(!okm(&c));
        assert!(
            !okm(&at(50.0, Some("USD"))),
            "la devise est lue dans ccy, pas dans currency"
        );

        // Conditions malformees.
        let bad = |k: &str, v: &str| {
            let m: std::collections::HashMap<String, String> =
                [(k.to_string(), v.to_string())].into();
            Conditions::from_attrs(&m).invalid
        };
        for (k, v) in [
            ("currency", "US"),
            ("currency", "USD,EUR"),
            ("currency", "U$D"),
            ("currency_not_in", ""),
            ("currency_arg", "a b"),
            ("currency_arg", "ccy"),
        ] {
            assert!(!bad(k, v).is_empty(), "{k}={v}");
        }
        assert!(bad("currency", "usd/EUR").is_empty());
        assert_eq!(
            parse_currencies("eur/usd/EUR"),
            Some(vec!["EUR".to_string(), "USD".to_string()])
        );
    }

    #[test]
    fn total_scope_all_caps_every_agent_together() {
        // « 20 000 par jour pour toute l'organisation », quel que soit le nombre d'agents.
        let f = vec![
            rel("bot", "pay", "MAY"),
            with(
                rel("bot", "pay", "MUST_NOT"),
                &[
                    ("total_above", "20000"),
                    ("total_window_secs", "86400"),
                    ("total_scope", "all"),
                ],
            ),
        ];
        let only = PolicyAuthors::parse(Some("owner"));
        let t = now().now;
        let at = |all: Option<Vec<(u64, f64)>>| RequestContext {
            amount: Some(499.0),
            spent_all: all,
            ..now()
        };
        let ok = |c: &RequestContext| {
            decide(
                "bot",
                Some("pay"),
                true,
                true,
                &f,
                DefaultPolicy::Deny,
                &only,
                c,
            )
            .allowed
        };
        // L'agent lui-meme n'a rien depense ; 40 autres agents ont paye 499 chacun.
        assert!(
            !ok(&at(Some(vec![(t - 60, 499.0); 40]))),
            "19 960 + 499 > 20 000"
        );
        assert!(ok(&at(Some(vec![(t - 60, 499.0); 39]))));
        assert!(
            ok(&at(Some(vec![(t - 90_000, 499.0); 100]))),
            "hors fenetre"
        );
        // Non lu : l'interdiction s'applique (prudence).
        assert!(!ok(&at(None)));
        let bad = |extra: &[(&str, &str)]| {
            let m: std::collections::HashMap<String, String> = extra
                .iter()
                .map(|(k, v)| (k.to_string(), v.to_string()))
                .collect();
            Conditions::from_attrs(&m).invalid
        };
        assert!(bad(&[("total_scope", "all"), ("total_above", "1")]).is_empty());
        assert!(!bad(&[("total_scope", "all")]).is_empty());
        assert!(!bad(&[("total_scope", "team"), ("total_above", "1")]).is_empty());
        assert!(!bad(&[
            ("total_scope", "all"),
            ("total_above", "1"),
            ("total_per", "x")
        ])
        .is_empty());
    }

    #[test]
    fn total_per_value_caps_one_customer() {
        // « 50 au plus par remboursement, 200 au plus par client sur 24 h ».
        let h = vec![with(
            rel("bot", "refund", "MAY"),
            &[
                ("amount_at_most", "50"),
                ("total_at_most", "200"),
                ("total_window_secs", "86400"),
                ("total_per", "customer_id"),
            ],
        )];
        let only = PolicyAuthors::parse(Some("owner"));
        let t = now().now;
        let at = |amount: f64, per: Option<Vec<(u64, f64)>>| {
            let mut c = RequestContext {
                amount: Some(amount),
                ..now()
            };
            if let Some(v) = per {
                c.spent_per.insert("customer_id".into(), v);
            }
            c
        };
        let ok = |c: &RequestContext| {
            decide(
                "bot",
                Some("refund"),
                true,
                true,
                &h,
                DefaultPolicy::Deny,
                &only,
                c,
            )
            .allowed
        };
        // Quatre remboursements de 40 au meme client : 160, encore permis.
        assert!(ok(&at(
            40.0,
            Some(vec![(t - 60, 40.0), (t - 50, 40.0), (t - 40, 40.0)])
        )));
        // Le cinquieme et le sixieme : 200 puis 240.
        assert!(ok(&at(40.0, Some(vec![(t - 60, 40.0); 4]))));
        assert!(
            !ok(&at(40.0, Some(vec![(t - 60, 40.0); 5]))),
            "240 > 200 pour ce client"
        );
        // Le total de l'AGENT ne compte pas : un autre client repart de zero.
        let mut other = at(40.0, Some(vec![]));
        other.spent = vec![(t - 60, 5000.0)];
        assert!(ok(&other));
        // Hors fenetre, les anciens montants ne comptent plus.
        assert!(ok(&at(40.0, Some(vec![(t - 90_000, 400.0)]))));
        // Client illisible ou absent : prudence, la permission ne s'applique pas.
        assert!(!ok(&at(10.0, None)));
        // Une interdiction par client s'applique, elle, quand le client est illisible.
        let f = vec![
            rel("bot", "refund", "MAY"),
            with(
                rel("bot", "refund", "MUST_NOT"),
                &[("total_above", "200"), ("total_per", "customer_id")],
            ),
        ];
        let okf = |c: &RequestContext| {
            decide(
                "bot",
                Some("refund"),
                true,
                true,
                &f,
                DefaultPolicy::Deny,
                &only,
                c,
            )
            .allowed
        };
        assert!(okf(&at(10.0, Some(vec![(t, 100.0)]))));
        assert!(!okf(&at(10.0, Some(vec![(t, 195.0)]))));
        assert!(!okf(&at(10.0, None)));
        // Conditions malformees : lues comme illisibles.
        let bad = |k: &str, v: &str| {
            let m: std::collections::HashMap<String, String> = [
                (k.to_string(), v.to_string()),
                ("total_at_most".into(), "1".into()),
            ]
            .into();
            Conditions::from_attrs(&m).invalid
        };
        assert!(!bad("total_per", "a b").is_empty() && !bad("total_per", "").is_empty());
        assert!(bad("total_per", "customer_id").is_empty());
        let alone: std::collections::HashMap<String, String> =
            [("total_per".to_string(), "customer_id".to_string())].into();
        assert!(
            !Conditions::from_attrs(&alone).invalid.is_empty(),
            "total_per sans plafond"
        );
    }

    #[test]
    fn policy_authors_parsing() {
        assert_eq!(PolicyAuthors::parse(None), PolicyAuthors::Anyone);
        assert_eq!(PolicyAuthors::parse(Some(" , ")), PolicyAuthors::Anyone);
        let p = PolicyAuthors::parse(Some("policy_owner, redacteur_*"));
        assert!(p.includes("policy_owner") && p.includes("redacteur_c1") && !p.includes("ops_bot"));
        assert!(!p.includes("policy_owner2"));
    }

    #[test]
    fn a_misspelled_default_policy_denies_and_stops_the_server() {
        for (v, policy, ok) in [
            ("deny", DefaultPolicy::Deny, true),
            (" DENY ", DefaultPolicy::Deny, true),
            ("allow", DefaultPolicy::Allow, true),
            ("Allow", DefaultPolicy::Allow, true),
            ("denied", DefaultPolicy::Deny, false),
            ("refuse", DefaultPolicy::Deny, false),
            ("", DefaultPolicy::Deny, false),
            ("allow,deny", DefaultPolicy::Deny, false),
        ] {
            assert_eq!(DefaultPolicy::parse(Some(v)), policy, "{v:?}");
            assert_eq!(DefaultPolicy::check(Some(v)).is_ok(), ok, "{v:?}");
        }
        assert_eq!(DefaultPolicy::parse(None), DefaultPolicy::Allow);
        assert!(DefaultPolicy::check(None).is_ok());
    }
}
