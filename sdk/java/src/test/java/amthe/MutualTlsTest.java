// SPDX-License-Identifier: Apache-2.0
package amthe;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.junit.jupiter.api.Assumptions.assumeTrue;

import java.nio.file.Files;
import java.nio.file.Path;
import org.junit.jupiter.api.Test;

/**
 * Mutual TLS against the REAL server (2026-12-21): the server requires a client certificate from
 * its CA and reads the SPIFFE identity in it. Client keys in PKCS#8, SEC1 and PKCS#1. Skipped
 * without amthe_parser or openssl.
 */
class MutualTlsTest {
    static void openssl(Path dir, String... args) throws Exception {
        String[] cmd = new String[args.length + 1];
        cmd[0] = "openssl";
        System.arraycopy(args, 0, cmd, 1, args.length);
        Process p = new ProcessBuilder(cmd).directory(dir.toFile()).redirectErrorStream(true).start();
        String out = new String(p.getInputStream().readAllBytes());
        assertEquals(0, p.waitFor(), String.join(" ", cmd) + "\n" + out);
    }

    static void issue(Path dir, String ca, String name, String keyArgs, String ext) throws Exception {
        Files.writeString(dir.resolve(name + ".ext"), ext + "authorityKeyIdentifier=keyid\nsubjectKeyIdentifier=hash\n");
        if (keyArgs.equals("rsa")) {
            openssl(dir, "genrsa", "-traditional", "-out", name + ".key", "2048");
            openssl(dir, "req", "-new", "-key", name + ".key", "-subj", "/CN=" + name, "-out", name + ".csr");
        } else {
            openssl(dir, "req", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes", "-subj", "/CN=" + name,
                "-keyout", name + ".key", "-out", name + ".csr");
        }
        openssl(dir, "x509", "-req", "-in", name + ".csr", "-CA", ca + ".pem", "-CAkey", ca + ".key", "-CAcreateserial",
            "-days", "2", "-extfile", name + ".ext", "-out", name + ".pem");
    }

    static void ca(Path dir, String name) throws Exception {
        openssl(dir, "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes", "-days", "2",
            "-subj", "/CN=" + name, "-addext", "basicConstraints=critical,CA:TRUE", "-addext", "keyUsage=critical,keyCertSign,cRLSign",
            "-keyout", name + ".key", "-out", name + ".pem");
    }

    static boolean registers(Agent a, Path dir, String cert, String key) {
        System.setProperty("AMTHE_TLS_CLIENT_CERT_PATH", cert == null ? "" : dir.resolve(cert).toString());
        System.setProperty("AMTHE_TLS_CLIENT_KEY_PATH", key == null ? "" : dir.resolve(key).toString());
        try {
            return a.register();
        } catch (Exception e) {
            return false;
        }
    }

    @Test
    void clientCertificateIsRequiredAndSpeaksForOneAgent() throws Exception {
        assumeTrue(Files.exists(LiveTest.BINARY), "cargo build --bin amthe_parser requis");
        Path dir = Files.createTempDirectory("amthe_java_mtls_");
        try {
            ca(dir, "ca");
            ca(dir, "evilca");
        } catch (Exception | AssertionError e) {
            assumeTrue(false, "openssl requis");
        }
        issue(dir, "ca", "server", "ec", "subjectAltName=DNS:localhost\nextendedKeyUsage=serverAuth\n");
        openssl(dir, "pkcs8", "-topk8", "-nocrypt", "-in", "server.key", "-out", "server.p8");
        issue(dir, "ca", "bot", "ec", "subjectAltName=URI:spiffe://acme.org/sa/bot_mtls\nextendedKeyUsage=clientAuth\n");
        openssl(dir, "ec", "-in", "bot.key", "-out", "bot.sec1");
        issue(dir, "ca", "rsa", "rsa", "subjectAltName=URI:spiffe://acme.org/sa/rsa_mtls\nextendedKeyUsage=clientAuth\n");
        issue(dir, "evilca", "evil", "ec", "subjectAltName=URI:spiffe://acme.org/sa/bot_mtls\nextendedKeyUsage=clientAuth\n");
        // One file holding the certificate and its key, as Python's load_cert_chain accepts.
        Files.writeString(dir.resolve("bot_both.pem"), Files.readString(dir.resolve("bot.pem")) + Files.readString(dir.resolve("bot.key")));
        assertTrue(Files.readString(dir.resolve("bot.key")).contains("BEGIN PRIVATE KEY"));
        assertTrue(Files.readString(dir.resolve("bot.sec1")).contains("BEGIN EC PRIVATE KEY"));
        assertTrue(Files.readString(dir.resolve("rsa.key")).contains("BEGIN RSA PRIVATE KEY"));

        int port = LiveTest.freePort();
        Process server = LiveTest.start(dir, port, "AMTHE_TLS_CERT_PATH=" + dir.resolve("server.pem"), "AMTHE_TLS_KEY_PATH=" + dir.resolve("server.p8"),
            "AMTHE_TLS_CLIENT_CA_PATH=" + dir.resolve("ca.pem"), "AMTHE_TLS_REQUIRE_MUTUAL_AUTH=true", "AMTHE_SPIFFE_TRUST_DOMAIN=acme.org");
        try {
            System.setProperty("AMTHE_TLS_CA_PATH", dir.resolve("ca.pem").toString());
            Agent bot = LiveTest.agent(dir, "bot_mtls", port);
            bot.timeoutMs = 4000;
            assertFalse(registers(bot, dir, null, null), "sans certificat client");
            assertFalse(registers(bot, dir, "evil.pem", "evil.key"), "certificat d'une autre autorite");
            assertTrue(registers(bot, dir, "bot.pem", "bot.key"), "PKCS#8");
            assertTrue(registers(bot, dir, "bot.pem", "bot.sec1"), "SEC1");
            assertTrue(registers(bot, dir, "bot_both.pem", null), "certificat et cle dans un seul fichier");
            Agent rsa = LiveTest.agent(dir, "rsa_mtls", port);
            assertTrue(registers(rsa, dir, "rsa.pem", "rsa.key"), "PKCS#1 (RSA)");
            // Another agent, with its own valid key, cannot speak on bot_mtls's connection.
            Agent other = LiveTest.agent(dir, "owner_mtls", port);
            assertFalse(registers(other, dir, "bot.pem", "bot.key"), "identite SPIFFE d'un autre agent");
        } finally {
            System.clearProperty("AMTHE_TLS_CA_PATH");
            System.clearProperty("AMTHE_TLS_CLIENT_CERT_PATH");
            System.clearProperty("AMTHE_TLS_CLIENT_KEY_PATH");
            server.destroy();
            server.waitFor();
        }
    }
}
