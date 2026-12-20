//! Adresse d'un service dont le serveur depend (2026-12-18, audit 2) : coffre
//! Vault, temoin externe. Analysee comme une URL, pas comparee par prefixe :
//! avant, `http://127.0.0.1.attacker.example` et `http://127.0.0.1@evil.com`
//! passaient pour « la machine elle-meme », et le jeton du coffre partait en
//! clair vers un autre hote.
//!
//! Regle : `https://` vers n'importe quel hote ; `http://` seulement vers
//! `127.0.0.1`, `::1` ou `localhost` exactement. Jamais d'identifiants dans
//! l'URL, de requete ni de fragment.

/// L'adresse, sans `/` final, ou la raison du refus.
pub fn check(raw: &str, what: &str) -> Result<String, String> {
    let base = raw.trim().trim_end_matches('/');
    let url = reqwest::Url::parse(base).map_err(|e| format!("{what} : adresse illisible ({e})"))?;
    if !url.username().is_empty() || url.password().is_some() {
        return Err(format!("{what} : pas d'identifiants dans l'adresse"));
    }
    if url.query().is_some() || url.fragment().is_some() {
        return Err(format!("{what} : ni requete ni fragment dans l'adresse"));
    }
    // L'analyseur normalise l'hote (IPv4 en decimal pointe, IPv6 entre crochets,
    // domaine en minuscules) : la comparaison exacte suffit.
    let host = url
        .host_str()
        .ok_or_else(|| format!("{what} : hote manquant"))?;
    let local = matches!(host, "127.0.0.1" | "[::1]" | "localhost");
    match url.scheme() {
        "https" => Ok(base.to_string()),
        "http" if local => Ok(base.to_string()),
        "http" => Err(format!(
            "{what} doit etre en https (http seulement vers 127.0.0.1, ::1 ou localhost)"
        )),
        s => Err(format!("{what} : schema {s:?} refuse (https)")),
    }
}

#[cfg(test)]
mod tests {
    use super::check;

    #[test]
    fn only_https_or_the_machine_itself() {
        for ok in [
            "https://vault.example.com",
            "https://vault.example.com:8200/",
            "http://127.0.0.1:8200",
            "http://localhost:8200",
            "http://[::1]:8200",
            "http://LOCALHOST",
        ] {
            assert!(check(ok, "x").is_ok(), "{ok}");
        }
        for bad in [
            "http://127.0.0.1.attacker.example",
            "http://127.0.0.1@evil.com",
            "http://localhost.evil.com",
            "http://localhostevil.com",
            "http://user:pw@127.0.0.1",
            "http://127.0.0.2",
            "http://10.0.0.1",
            "ftp://127.0.0.1",
            "127.0.0.1:8200",
            "",
            "https://v.example.com/?x=1",
            "http://127.0.0.1#a",
            "http://0x7f000001",
            "http://2130706433",
        ] {
            let r = check(bad, "x");
            // 0x7f000001 et 2130706433 sont normalises en 127.0.0.1 par l'analyseur
            // d'URL : la meme machine, donc acceptes. Tout le reste est refuse.
            if bad.contains("0x7f") || bad.contains("2130706433") {
                assert!(r.is_ok(), "{bad}");
            } else {
                assert!(r.is_err(), "{bad}");
            }
        }
        assert_eq!(
            check("https://v.example.com/", "x").unwrap(),
            "https://v.example.com"
        );
    }
}
