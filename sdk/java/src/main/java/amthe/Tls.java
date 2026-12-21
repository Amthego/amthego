// SPDX-License-Identifier: Apache-2.0
package amthe;

import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.GeneralSecurityException;
import java.security.KeyFactory;
import java.security.KeyStore;
import java.security.PrivateKey;
import java.security.SecureRandom;
import java.security.cert.Certificate;
import java.security.cert.CertificateFactory;
import java.security.spec.PKCS8EncodedKeySpec;
import java.util.ArrayList;
import java.util.List;
import javax.net.ssl.KeyManagerFactory;
import javax.net.ssl.SSLContext;
import javax.net.ssl.TrustManagerFactory;

/**
 * TLS to the AMTHE server, as in the Python, TypeScript and Go SDKs: AMTHE_TLS_CA_PATH (trusted
 * certificates), AMTHE_TLS_SERVER_NAME (localhost) and, for mutual TLS (2026-12-21),
 * AMTHE_TLS_CLIENT_CERT_PATH with AMTHE_TLS_CLIENT_KEY_PATH (without it, the key is read from the
 * certificate file, as Python's load_cert_chain does). The client key is PEM: PKCS#8 ("PRIVATE
 * KEY"), SEC1 ("EC PRIVATE KEY") or PKCS#1 ("RSA PRIVATE KEY"), unencrypted.
 */
final class Tls {
    private Tls() {}

    static final String EC = "1.2.840.10045.2.1", RSA = "1.2.840.113549.1.1.1", RSA_PSS = "1.2.840.113549.1.1.10";
    static final String ED448 = "1.3.101.113";

    /** The SSL context for the settings, or null when AMTHE_TLS_CA_PATH is unset (plain TCP). */
    static SSLContext context() throws IOException, GeneralSecurityException {
        String ca = Agent.setting("AMTHE_TLS_CA_PATH");
        if (ca == null || ca.isEmpty()) return null;
        KeyStore trust = KeyStore.getInstance(KeyStore.getDefaultType());
        trust.load(null, null);
        List<Certificate> cas = certificates(Path.of(ca));
        if (cas.isEmpty()) throw new IOException(ca + " : aucun certificat lisible");
        for (int i = 0; i < cas.size(); i++) trust.setCertificateEntry("ca" + i, cas.get(i));
        TrustManagerFactory tmf = TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm());
        tmf.init(trust);

        KeyManagerFactory kmf = null;
        String cert = Agent.setting("AMTHE_TLS_CLIENT_CERT_PATH");
        if (cert != null && !cert.isEmpty()) {
            String keyPath = Agent.setting("AMTHE_TLS_CLIENT_KEY_PATH");
            Path keyFile = Path.of(keyPath != null && !keyPath.isEmpty() ? keyPath : cert);
            List<Certificate> chain = certificates(Path.of(cert));
            if (chain.isEmpty()) throw new IOException(cert + " : aucun certificat lisible");
            PrivateKey key = privateKey(Files.readString(keyFile, StandardCharsets.US_ASCII), keyFile);
            char[] pw = new char[0];
            KeyStore ks = KeyStore.getInstance("PKCS12");
            ks.load(null, null);
            ks.setKeyEntry("client", key, pw, chain.toArray(new Certificate[0]));
            kmf = KeyManagerFactory.getInstance(KeyManagerFactory.getDefaultAlgorithm());
            kmf.init(ks, pw);
        }
        SSLContext ctx = SSLContext.getInstance("TLS");
        ctx.init(kmf == null ? null : kmf.getKeyManagers(), tmf.getTrustManagers(), new SecureRandom());
        return ctx;
    }

    static List<Certificate> certificates(Path file) throws IOException, GeneralSecurityException {
        byte[] data = Files.readAllBytes(file);
        String text = new String(data, StandardCharsets.US_ASCII);
        List<Certificate> out = new ArrayList<>();
        CertificateFactory cf = CertificateFactory.getInstance("X.509");
        if (!text.contains("-----BEGIN CERTIFICATE-----")) {
            try {
                out.addAll(cf.generateCertificates(new ByteArrayInputStream(data)));
            } catch (GeneralSecurityException e) {
                // not DER either: no certificate
            }
            return out;
        }
        // Only the CERTIFICATE blocks: a file may also hold the key, as Python accepts.
        int at = 0;
        while ((at = text.indexOf("-----BEGIN CERTIFICATE-----", at)) >= 0) {
            int end = text.indexOf("-----END CERTIFICATE-----", at);
            if (end < 0) throw new IOException(file + " : certificat PEM incomplet");
            byte[] der = KeyFile.pemBody(text.substring(at, end + 25), "CERTIFICATE");
            out.add(cf.generateCertificate(new ByteArrayInputStream(der)));
            at = end;
        }
        return out;
    }

    /** A PEM private key: PKCS#8, SEC1 (EC) or PKCS#1 (RSA). */
    static PrivateKey privateKey(String pem, Path file) throws IOException, GeneralSecurityException {
        byte[] pkcs8;
        if (pem.contains("-----BEGIN PRIVATE KEY-----")) {
            pkcs8 = KeyFile.pemBody(pem, "PRIVATE KEY");
        } else if (pem.contains("-----BEGIN EC PRIVATE KEY-----")) {
            byte[] sec1 = KeyFile.pemBody(pem, "EC PRIVATE KEY");
            byte[] curve = null;
            for (KeyFile.Der d : KeyFile.parse(sec1).children()) {
                if (d.tag() == 0xa0) curve = d.content();
            }
            if (curve == null) throw new IOException(file + " : cle EC sans courbe");
            pkcs8 = KeyFile.tlv(0x30, KeyFile.integer(0), KeyFile.tlv(0x30, KeyFile.oid(EC), curve), KeyFile.tlv(0x04, sec1));
        } else if (pem.contains("-----BEGIN RSA PRIVATE KEY-----")) {
            byte[] pkcs1 = KeyFile.pemBody(pem, "RSA PRIVATE KEY");
            pkcs8 = KeyFile.tlv(0x30, KeyFile.integer(0), KeyFile.tlv(0x30, KeyFile.oid(RSA), new byte[] {5, 0}), KeyFile.tlv(0x04, pkcs1));
        } else if (pem.contains("-----BEGIN ENCRYPTED PRIVATE KEY-----")) {
            throw new IOException(file + " : cle client chiffree : fournir une cle PEM non chiffree, lisible par ce seul utilisateur");
        } else {
            throw new IOException(file + " : cle privee PEM attendue (PRIVATE KEY, EC PRIVATE KEY ou RSA PRIVATE KEY)");
        }
        String oid = KeyFile.parse(pkcs8).children().get(1).children().get(0).oid();
        String alg = switch (oid) {
            case EC -> "EC";
            case RSA -> "RSA";
            case RSA_PSS -> "RSASSA-PSS";
            case KeyFile.ED25519 -> "Ed25519";
            case ED448 -> "Ed448";
            default -> throw new IOException(file + " : algorithme de cle non pris en charge : " + oid);
        };
        return KeyFactory.getInstance(alg).generatePrivate(new PKCS8EncodedKeySpec(pkcs8));
    }
}
