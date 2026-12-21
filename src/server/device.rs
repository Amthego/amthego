//! Cle materielle a bouton (FIDO2/WebAuthn, 2026-12-14).
//!
//! Un approbateur peut etre trompe, ou sa session volee : un « oui » envoye
//! depuis son poste ne prouve pas qu'un humain etait la. Avec
//! `AMTHE_APPROVAL_DEVICE`, le oui exige aussi une assertion WebAuthn d'une
//! cle inscrite pour cet approbateur : il faut appuyer sur le bouton.
//!
//! Ce qui est verifie (W3C WebAuthn niveau 2, 7.2) :
//! - `clientDataJSON` : `type` = `webauthn.get`, `origin` = celle inscrite,
//!   `challenge` = base64url(sha256("amthe-device-v1\n" + approval_id + "\n"
//!   + args_sha256)) : la pression vaut pour CETTE demande et ces arguments ;
//! - `authenticatorData` : `rpIdHash` = sha256(rp_id inscrit), drapeau UP
//!   (presence, le bouton), et UV (code ou empreinte) si l'inscription l'exige ;
//!   le compteur doit monter (une cle clonee se voit) ;
//! - la signature sur `authenticatorData || sha256(clientDataJSON)`, en
//!   Ed25519 (EdDSA, COSE -8) ou ES256 (ECDSA P-256, COSE -7).
//!
//! Limite : une cle a bouton prouve qu'un humain a appuye, pas ce qu'il a lu.
//! Une cle a ecran (qui affiche le montant et l'IBAN avant la pression) est
//! plus forte ; ici, l'ecran est celui de l'ordinateur, qui peut mentir.

use base64::Engine;
use sha2::{Digest, Sha256};

/// Algorithme de la cle inscrite.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Alg {
    Ed25519,
    Es256,
}

impl Alg {
    pub fn parse(v: &str) -> Option<Alg> {
        match v.trim().to_ascii_lowercase().as_str() {
            "ed25519" | "eddsa" | "-8" => Some(Alg::Ed25519),
            "es256" | "-7" => Some(Alg::Es256),
            _ => None,
        }
    }
    pub fn name(self) -> &'static str {
        match self {
            Alg::Ed25519 => "ed25519",
            Alg::Es256 => "es256",
        }
    }
}

/// Une cle inscrite pour un approbateur.
#[derive(Debug, Clone, PartialEq)]
pub struct Device {
    pub approver: String,
    pub credential_id: String,
    pub alg: Alg,
    /// Cle publique brute en hex : 32 octets (Ed25519) ou 65 octets SEC1 non
    /// compresses (ES256).
    pub public_key: String,
    pub rp_id: String,
    pub origin: String,
    pub require_uv: bool,
    pub counter: u32,
}

/// La cle publique a-t-elle la bonne forme pour l'algorithme ?
pub fn valid_public_key(alg: Alg, hex_key: &str) -> bool {
    let Ok(bytes) = hex::decode(hex_key.trim()) else {
        return false;
    };
    match alg {
        Alg::Ed25519 => <[u8; 32]>::try_from(bytes.as_slice())
            .ok()
            .and_then(|b| ed25519_dalek::VerifyingKey::from_bytes(&b).ok())
            .is_some(),
        Alg::Es256 => {
            bytes.len() == 65
                && bytes[0] == 4
                && p256::ecdsa::VerifyingKey::from_sec1_bytes(&bytes).is_ok()
        }
    }
}

/// Le defi que la cle doit signer pour une demande.
pub fn challenge(approval_id: &str, args_sha256: Option<&str>) -> String {
    let mut h = Sha256::new();
    h.update(
        format!(
            "amthe-device-v1\n{approval_id}\n{}",
            args_sha256.unwrap_or("")
        )
        .as_bytes(),
    );
    base64::engine::general_purpose::URL_SAFE_NO_PAD.encode(h.finalize())
}

fn b64(v: &str) -> Option<Vec<u8>> {
    let t = v.trim().trim_end_matches('=');
    base64::engine::general_purpose::URL_SAFE_NO_PAD
        .decode(t)
        .ok()
}

/// Verifie une assertion. Ok(nouveau compteur), ou la raison du refus.
pub fn verify(
    dev: &Device,
    approval_id: &str,
    args_sha256: Option<&str>,
    authenticator_data_b64: &str,
    client_data_b64: &str,
    signature_b64: &str,
) -> Result<u32, &'static str> {
    let auth = b64(authenticator_data_b64).ok_or("device_bad_encoding")?;
    let client = b64(client_data_b64).ok_or("device_bad_encoding")?;
    let sig = b64(signature_b64).ok_or("device_bad_encoding")?;
    if auth.len() < 37 || client.len() > 4096 {
        return Err("device_bad_authenticator_data");
    }
    let cd: serde_json::Value =
        serde_json::from_slice(&client).map_err(|_| "device_bad_client_data")?;
    if cd.get("type").and_then(|v| v.as_str()) != Some("webauthn.get") {
        return Err("device_bad_type");
    }
    if cd
        .get("challenge")
        .and_then(|v| v.as_str())
        .map(|c| c.trim_end_matches('='))
        != Some(challenge(approval_id, args_sha256).as_str())
    {
        return Err("device_wrong_challenge");
    }
    if cd.get("origin").and_then(|v| v.as_str()) != Some(dev.origin.as_str()) {
        return Err("device_wrong_origin");
    }
    if auth[..32] != Sha256::digest(dev.rp_id.as_bytes())[..] {
        return Err("device_wrong_rp_id");
    }
    let flags = auth[32];
    if flags & 0x01 == 0 {
        return Err("device_user_not_present");
    }
    if dev.require_uv && flags & 0x04 == 0 {
        return Err("device_user_not_verified");
    }
    let mut signed = auth.clone();
    signed.extend_from_slice(&Sha256::digest(&client));
    let key = hex::decode(dev.public_key.trim()).map_err(|_| "device_bad_key")?;
    let ok = match dev.alg {
        Alg::Ed25519 => {
            use ed25519_dalek::Verifier;
            let k = <[u8; 32]>::try_from(key.as_slice())
                .ok()
                .and_then(|b| ed25519_dalek::VerifyingKey::from_bytes(&b).ok())
                .ok_or("device_bad_key")?;
            let s = <[u8; 64]>::try_from(sig.as_slice()).map_err(|_| "device_bad_signature")?;
            k.verify(&signed, &ed25519_dalek::Signature::from_bytes(&s))
                .is_ok()
        }
        Alg::Es256 => {
            use p256::ecdsa::signature::Verifier;
            let k =
                p256::ecdsa::VerifyingKey::from_sec1_bytes(&key).map_err(|_| "device_bad_key")?;
            let s =
                p256::ecdsa::DerSignature::from_bytes(&sig).map_err(|_| "device_bad_signature")?;
            k.verify(&signed, &s).is_ok()
        }
    };
    if !ok {
        return Err("device_bad_signature");
    }
    let counter = u32::from_be_bytes([auth[33], auth[34], auth[35], auth[36]]);
    // Compteur : 0 et 0 = cle sans compteur (permis) ; sinon il doit monter.
    if (counter != 0 || dev.counter != 0) && counter <= dev.counter {
        return Err("device_counter_replayed");
    }
    Ok(counter)
}

/// Mode `AMTHE_APPROVAL_DEVICE` : `changes` (changement de compte, pays
/// change ou nouvelle valeur), `all` (tout accord), sinon aucun.
pub fn required_for(mode: &str, note: Option<&str>) -> bool {
    match mode {
        "all" => true,
        "changes" => note.unwrap_or("").split(", ").any(|p| {
            matches!(
                p.split_once('=').map(|(k, _)| k),
                Some("replaces" | "country_changed" | "new_values")
            )
        }),
        _ => false,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn enc(b: &[u8]) -> String {
        base64::engine::general_purpose::URL_SAFE_NO_PAD.encode(b)
    }

    fn assertion(rp: &str, origin: &str, ch: &str, flags: u8, counter: u32) -> (Vec<u8>, Vec<u8>) {
        let mut auth = Sha256::digest(rp.as_bytes()).to_vec();
        auth.push(flags);
        auth.extend_from_slice(&counter.to_be_bytes());
        let client = serde_json::json!({"type": "webauthn.get", "challenge": ch, "origin": origin, "crossOrigin": false});
        (auth, serde_json::to_vec(&client).unwrap())
    }

    fn signed(auth: &[u8], client: &[u8]) -> Vec<u8> {
        let mut m = auth.to_vec();
        m.extend_from_slice(&Sha256::digest(client));
        m
    }

    #[test]
    fn an_es256_key_signs_only_this_request_with_the_button_pressed() {
        use p256::ecdsa::signature::Signer;
        let sk = p256::ecdsa::SigningKey::from_slice(&[7u8; 32]).unwrap();
        let pk = hex::encode(sk.verifying_key().to_sec1_point(false).as_bytes());
        assert!(valid_public_key(Alg::Es256, &pk));
        let dev = Device {
            approver: "human_a".into(),
            credential_id: "c1".into(),
            alg: Alg::Es256,
            public_key: pk,
            rp_id: "amthe.example".into(),
            origin: "https://amthe.example".into(),
            require_uv: false,
            counter: 5,
        };
        let h = "ab".repeat(32);
        let ch = challenge("ap1", Some(&h));
        let sign = |auth: &[u8], client: &[u8]| -> String {
            let s: p256::ecdsa::Signature = sk.sign(&signed(auth, client));
            enc(s.to_der().as_bytes())
        };
        let (auth, client) = assertion("amthe.example", "https://amthe.example", &ch, 0x01, 6);
        assert_eq!(
            verify(
                &dev,
                "ap1",
                Some(&h),
                &enc(&auth),
                &enc(&client),
                &sign(&auth, &client)
            ),
            Ok(6)
        );
        // Autre demande, autres arguments : le defi ne correspond plus.
        assert_eq!(
            verify(
                &dev,
                "ap2",
                Some(&h),
                &enc(&auth),
                &enc(&client),
                &sign(&auth, &client)
            ),
            Err("device_wrong_challenge")
        );
        assert_eq!(
            verify(
                &dev,
                "ap1",
                Some(&"cd".repeat(32)),
                &enc(&auth),
                &enc(&client),
                &sign(&auth, &client)
            ),
            Err("device_wrong_challenge")
        );
        // Bouton pas presse.
        let (a0, c0) = assertion("amthe.example", "https://amthe.example", &ch, 0x00, 7);
        assert_eq!(
            verify(&dev, "ap1", Some(&h), &enc(&a0), &enc(&c0), &sign(&a0, &c0)),
            Err("device_user_not_present")
        );
        // Site d'hameconnage : autre origine, autre rp_id.
        let (a1, c1) = assertion("amthe.example", "https://amthe-example.evil", &ch, 0x01, 7);
        assert_eq!(
            verify(&dev, "ap1", Some(&h), &enc(&a1), &enc(&c1), &sign(&a1, &c1)),
            Err("device_wrong_origin")
        );
        let (a2, c2) = assertion("evil.example", "https://amthe.example", &ch, 0x01, 7);
        assert_eq!(
            verify(&dev, "ap1", Some(&h), &enc(&a2), &enc(&c2), &sign(&a2, &c2)),
            Err("device_wrong_rp_id")
        );
        // Compteur qui ne monte pas : cle clonee ou rejeu.
        let (a3, c3) = assertion("amthe.example", "https://amthe.example", &ch, 0x01, 5);
        assert_eq!(
            verify(&dev, "ap1", Some(&h), &enc(&a3), &enc(&c3), &sign(&a3, &c3)),
            Err("device_counter_replayed")
        );
        // Signature d'une autre cle, ou donnees modifiees apres signature.
        let other = p256::ecdsa::SigningKey::from_slice(&[9u8; 32]).unwrap();
        let s: p256::ecdsa::Signature = other.sign(&signed(&auth, &client));
        assert_eq!(
            verify(
                &dev,
                "ap1",
                Some(&h),
                &enc(&auth),
                &enc(&client),
                &enc(s.to_der().as_bytes())
            ),
            Err("device_bad_signature")
        );
        let mut tampered = auth.clone();
        tampered[36] = 99;
        assert_eq!(
            verify(
                &dev,
                "ap1",
                Some(&h),
                &enc(&tampered),
                &enc(&client),
                &sign(&auth, &client)
            ),
            Err("device_bad_signature")
        );
        // UV exige : il faut aussi le code ou l'empreinte.
        let strict = Device {
            require_uv: true,
            ..dev.clone()
        };
        assert_eq!(
            verify(
                &strict,
                "ap1",
                Some(&h),
                &enc(&auth),
                &enc(&client),
                &sign(&auth, &client)
            ),
            Err("device_user_not_verified")
        );
        let (a5, c5) = assertion("amthe.example", "https://amthe.example", &ch, 0x05, 8);
        assert_eq!(
            verify(
                &strict,
                "ap1",
                Some(&h),
                &enc(&a5),
                &enc(&c5),
                &sign(&a5, &c5)
            ),
            Ok(8)
        );
    }

    #[test]
    fn an_ed25519_key_works_too_and_helpers_are_strict() {
        use ed25519_dalek::Signer;
        let sk = ed25519_dalek::SigningKey::from_bytes(&[3u8; 32]);
        let pk = hex::encode(sk.verifying_key().to_bytes());
        assert!(valid_public_key(Alg::Ed25519, &pk));
        assert!(!valid_public_key(Alg::Es256, &pk));
        assert!(!valid_public_key(Alg::Ed25519, "zz"));
        let dev = Device {
            approver: "h".into(),
            credential_id: "c".into(),
            alg: Alg::Ed25519,
            public_key: pk,
            rp_id: "localhost".into(),
            origin: "http://localhost:8080".into(),
            require_uv: false,
            counter: 0,
        };
        let ch = challenge("ap", None);
        let (auth, client) = assertion("localhost", "http://localhost:8080", &ch, 0x01, 0);
        let sig = sk.sign(&signed(&auth, &client));
        assert_eq!(
            verify(
                &dev,
                "ap",
                None,
                &enc(&auth),
                &enc(&client),
                &enc(&sig.to_bytes())
            ),
            Ok(0),
            "cle sans compteur"
        );
        assert_eq!(
            verify(&dev, "ap", None, "!!", &enc(&client), &enc(&sig.to_bytes())),
            Err("device_bad_encoding")
        );
        assert_eq!(Alg::parse("ES256"), Some(Alg::Es256));
        assert_eq!(Alg::parse("-8"), Some(Alg::Ed25519));
        assert_eq!(Alg::parse("rs256"), None);
        assert!(required_for("all", None));
        assert!(required_for(
            "changes",
            Some("new_values=to_iban, replaces=to_iban")
        ));
        assert!(!required_for("changes", Some("above_approved=to_iban")));
        assert!(!required_for("", Some("replaces=to_iban")));
    }
}
