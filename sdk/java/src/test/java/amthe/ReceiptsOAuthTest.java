// SPDX-License-Identifier: Apache-2.0
package amthe;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.junit.jupiter.api.Assumptions.assumeTrue;

import java.math.BigInteger;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.KeyPair;
import java.security.KeyPairGenerator;
import java.security.Signature;
import java.security.interfaces.ECPublicKey;
import java.security.interfaces.RSAPublicKey;
import java.security.spec.ECGenParameterSpec;
import java.util.ArrayList;
import java.util.Base64;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import org.junit.jupiter.api.Test;

/** Receipts, ledger, OAuth JWTs and the tool guard (2026-12-22), as in the Python, TypeScript and Go SDKs. */
class ReceiptsOAuthTest {
    static final Base64.Encoder B64 = Base64.getUrlEncoder().withoutPadding();

    @Test
    void ledgerAmountIsExact() {
        Map<String, String> ok = Map.of("100.50", "100.5", "1e3", "1000", "-0.0", "0", "0.0000000001", "0.0000000001",
            "100.0000000001", "100.0000000001", "+7", "7", "-2.50e-1", "-0.25", ".5", "0.5", "5.", "5");
        ok.forEach((in, want) -> assertEquals(want, Receipts.ledgerAmount(in), in));
        for (String bad : new String[] {"", "abc", "1e1001", "NaN", "1,5", "."}) {
            assertThrows(IllegalArgumentException.class, () -> Receipts.ledgerAmount(bad), bad);
        }
    }

    static String enc(Object v) {
        return B64.encodeToString(Json.canonicalArgs(v));
    }

    static String jwt(Map<String, Object> header, Map<String, Object> claims, String jca, java.security.PrivateKey key) throws Exception {
        String data = enc(header) + "." + enc(claims);
        Signature s = Signature.getInstance(jca);
        s.initSign(key);
        s.update(data.getBytes(StandardCharsets.US_ASCII));
        return data + "." + B64.encodeToString(s.sign());
    }

    static byte[] unsigned(BigInteger v, int len) {
        byte[] b = v.toByteArray();
        byte[] out = new byte[len];
        int n = Math.min(b.length, len);
        System.arraycopy(b, b.length - n, out, len - n, n);
        return out;
    }

    static String why(ThrowingCall c) {
        try {
            c.run();
            return "ok";
        } catch (OAuth.OAuthException e) {
            return e.reason;
        }
    }

    interface ThrowingCall {
        void run() throws OAuth.OAuthException;
    }

    @Test
    void verifyJwtThreeAlgorithmsClosedByDefault() throws Exception {
        double now = System.currentTimeMillis() / 1000.0;
        Map<String, Object> claims = new LinkedHashMap<>(Map.of("iss", "https://as.example", "aud", List.of("api"), "exp", (long) now + 60,
            "scope", "read pay"));
        OAuth.VerifyOptions opts = new OAuth.VerifyOptions("https://as.example", "api");

        KeyPairGenerator rg = KeyPairGenerator.getInstance("RSA");
        rg.initialize(2048);
        KeyPair rk = rg.generateKeyPair();
        RSAPublicKey rp = (RSAPublicKey) rk.getPublic();
        Map<String, String> rjwk = Map.of("kty", "RSA", "kid", "r1", "n", B64.encodeToString(unsigned(rp.getModulus(), 256)),
            "e", B64.encodeToString(rp.getPublicExponent().toByteArray()));
        String rs = jwt(Map.of("alg", "RS256", "kid", "r1"), claims, "SHA256withRSA", rk.getPrivate());

        KeyPairGenerator eg = KeyPairGenerator.getInstance("EC");
        eg.initialize(new ECGenParameterSpec("secp256r1"));
        KeyPair ek = eg.generateKeyPair();
        ECPublicKey ep = (ECPublicKey) ek.getPublic();
        Map<String, String> ejwk = Map.of("kty", "EC", "crv", "P-256", "kid", "e1",
            "x", B64.encodeToString(unsigned(ep.getW().getAffineX(), 32)), "y", B64.encodeToString(unsigned(ep.getW().getAffineY(), 32)));
        String es = jwt(Map.of("alg", "ES256", "kid", "e1"), claims, "SHA256withECDSAinP1363Format", ek.getPrivate());

        KeyPair ok = KeyPairGenerator.getInstance("Ed25519").generateKeyPair();
        byte[] spki = ok.getPublic().getEncoded();
        Map<String, String> ojwk = Map.of("kty", "OKP", "crv", "Ed25519", "kid", "o1",
            "x", B64.encodeToString(java.util.Arrays.copyOfRange(spki, spki.length - 32, spki.length)));
        String ed = jwt(Map.of("alg", "EdDSA", "kid", "o1"), claims, "Ed25519", ok.getPrivate());

        List<Map<String, String>> keys = List.of(rjwk, ejwk, ojwk);
        for (String t : List.of(rs, es, ed)) OAuth.verifyJwt(t, keys, opts);

        String[] p = ed.split("\\.");
        String none = enc(Map.of("alg", "none")) + "." + p[1] + ".";
        String hs = enc(Map.of("alg", "HS256", "kid", "o1")) + "." + p[1] + "." + p[2];
        String forged = p[0] + "." + enc(Map.of("iss", "https://as.example", "aud", "api", "exp", (long) now + 60, "sub", "mallory")) + "." + p[2];
        String confused = enc(Map.of("alg", "RS256", "kid", "e1")) + "." + p[1] + "." + p[2];
        String expired = jwt(Map.of("alg", "EdDSA", "kid", "o1"), Map.of("iss", "https://as.example", "aud", "api", "exp", (long) now - 120),
            "Ed25519", ok.getPrivate());
        String future = jwt(Map.of("alg", "EdDSA", "kid", "o1"), Map.of("iss", "https://as.example", "aud", "api", "exp", (long) now + 999,
            "nbf", (long) now + 600), "Ed25519", ok.getPrivate());
        String dup = p[0] + "." + B64.encodeToString("{\"iss\":\"https://as.example\",\"aud\":\"api\",\"exp\":9999999999,\"sub\":\"a\",\"sub\":\"b\"}"
            .getBytes(StandardCharsets.UTF_8)) + "." + p[2];
        // A point that is not on the curve.
        Map<String, String> offCurve = new HashMap<>(ejwk);
        offCurve.put("y", B64.encodeToString(unsigned(ep.getW().getAffineY().add(BigInteger.ONE), 32)));

        assertEquals("alg_not_allowed", why(() -> OAuth.verifyJwt(none, keys, opts)));
        assertEquals("alg_not_allowed", why(() -> OAuth.verifyJwt(hs, keys, opts)));
        assertEquals("bad_signature", why(() -> OAuth.verifyJwt(forged, keys, opts)));
        assertEquals("alg_key_mismatch", why(() -> OAuth.verifyJwt(confused, keys, opts)));
        assertEquals("unknown_kid", why(() -> OAuth.verifyJwt(ed, List.of(rjwk), opts)));
        assertEquals("wrong_issuer", why(() -> OAuth.verifyJwt(ed, keys, new OAuth.VerifyOptions("other", "api"))));
        assertEquals("wrong_audience", why(() -> OAuth.verifyJwt(ed, keys, new OAuth.VerifyOptions("https://as.example", "other"))));
        assertEquals("expired", why(() -> OAuth.verifyJwt(expired, keys, opts)));
        assertEquals("not_yet_valid", why(() -> OAuth.verifyJwt(future, keys, opts)));
        assertEquals("insufficient_scope", why(() -> OAuth.verifyJwt(ed, keys, new OAuth.VerifyOptions("https://as.example", "api").requiredScopes("admin"))));
        assertEquals("ok", why(() -> OAuth.verifyJwt(ed, keys, new OAuth.VerifyOptions("https://as.example", "api").requiredScopes("pay"))));
        assertEquals("alg_not_allowed", why(() -> OAuth.verifyJwt(ed, keys, new OAuth.VerifyOptions("https://as.example", "api").algs("RS256"))));
        assertEquals("malformed", why(() -> OAuth.verifyJwt("a.b", keys, opts)));
        assertEquals("malformed", why(() -> OAuth.verifyJwt(dup, keys, opts)));
        assertEquals("unsupported_key", why(() -> OAuth.verifyJwt(es, List.of(offCurve), opts)));
        assertEquals("jwks_url_must_be_https", why(() -> new OAuth.JwksCache("http://as.example/jwks")));
        // The JWKS cache: a kid that appears after a rotation is fetched again.
        OAuth.JwksCache c = new OAuth.JwksCache("https://as.example/jwks");
        List<Map<String, String>> served = new ArrayList<>(List.of(rjwk));
        c.fetch = () -> new String(Json.canonicalArgs(Map.of("keys", served)), StandardCharsets.UTF_8);
        OAuth.verifyJwt(rs, c, opts);
        served.add(ojwk);
        OAuth.verifyJwt(ed, c, opts);
    }

    @Test
    void liveReceiptsLedgerOAuthAndToolGuard() throws Exception {
        assumeTrue(Files.exists(LiveTest.BINARY), "cargo build --bin amthe_parser requis");
        Path dir = Files.createTempDirectory("amthe_java_rc_");
        int port = LiveTest.freePort();
        Process server = LiveTest.start(dir, port, "AMTHE_SERVER_NAME=acme", "AMTHE_EXECUTORS=gate_*", "AMTHE_LEDGER_SOURCES=ledger_*",
            "AMTHE_LEDGER_ACTIONS=ship_*");
        try {
            String key = Files.readString(dir.resolve("amthe_adn.db.server_key.pub")).strip();
            Agent owner = LiveTest.agent(dir, "owner_rc", port), bot = LiveTest.agent(dir, "bot_rc", port),
                gate = LiveTest.agent(dir, "gate_rc", port), bank = LiveTest.agent(dir, "ledger_rc", port),
                // A ledger mismatch stops bot_rc (on purpose): OAuth and tools use bot_oa.
                oa = LiveTest.agent(dir, "bot_oa", port);
            for (Agent a : List.of(owner, bot, gate, bank, oa)) assertTrue(a.register());
            owner.sendRelations(List.of(
                Map.of("type", "PERFORM", "subject", "bot_rc", "object", "pay_invoice", "modality", "MAY"),
                Map.of("type", "PERFORM", "subject", "bot_oa", "object", "refund_order", "modality", "MAY", "amount_at_most", "100")));

            Token tok = bot.authorize("pay_invoice", new Agent.Options().amount("499")
                .args(Map.of("iban", "FR7630006000011234567890189", "currency", "EUR")));
            assertEquals("pending", bot.executionStatus(tok.auditHash, null, key).get("status"));
            assertThrows(ControlDenied.class, () -> bot.reportExecution(tok.auditHash, "ok", null, null, null));
            Map<String, String> rc = gate.reportExecution(tok.auditHash, "ok", Map.of("paid", true), null, key);
            assertEquals("ok", rc.get("status"));
            assertEquals(Receipts.resultSha256(Map.of("paid", true)), rc.get("result_sha256"));
            Map<String, String> changed = new HashMap<>(rc);
            changed.put("status", "failed");
            assertEquals("bad_receipt_hash", assertThrows(ControlDenied.class, () -> Receipts.verifyExecutionReceipt(changed, key)).reason);
            assertThrows(ControlDenied.class, () -> gate.reportExecution(tok.auditHash, "ok", null, null, null));

            String ref = "pi_" + UUID.randomUUID();
            Map<String, String> out = bank.reportLedger(ref, "pay_invoice", "settled", tok.auditHash, "499", "eur", "iban",
                "fr7630006000011234567890189", key);
            assertEquals("verified", out.get("verdict"));
            assertEquals("true", out.get("payee_checked"));
            assertEquals("bot_rc", out.get("agent"));
            Map<String, String> ghost = new HashMap<>(out);
            ghost.put("verdict", "ghost");
            assertEquals("bad_entry_hash", assertThrows(ControlDenied.class, () -> Receipts.verifyLedgerEntry(ghost, key)).reason);
            Map<String, String> st = bot.executionStatus(tok.auditHash, null, key);
            assertEquals("ok", st.get("status"));
            assertEquals("verified", st.get("ledger"));
            Token t2 = bot.authorize("pay_invoice", new Agent.Options().amount("100.0000000001"));
            assertThrows(ControlDenied.class, () -> bot.reportLedger("pi_" + UUID.randomUUID(), "pay_invoice", "settled", t2.auditHash,
                "100.0000000001", null, null, null, null));
            assertEquals("mismatch_amount", bank.reportLedger("pi_" + UUID.randomUUID(), "pay_invoice", "settled", t2.auditHash,
                "100.0000000002", null, null, null, null).get("verdict"));
            assertEquals("ghost", bank.reportLedger("pi_" + UUID.randomUUID(), "pay_invoice", "settled", null, null, null, null, null, null)
                .get("verdict"));

            // OAuth access JWT signed by the server key.
            String aud = "https://billing.example/api";
            Agent.OAuthGrant grant = oa.authorizeOAuth("refund_order", aud, new Agent.Options().amount("80").bindKey(true)
                .args(Map.of("order_id", 42)).resource("order:17"));
            assertThrows(ActionDenied.class, () -> oa.authorizeOAuth("wipe_db", aud, null));
            Map<String, Object> cl = OAuth.verifyJwt(grant.accessToken(), List.of(OAuth.serverJwk(key)),
                new OAuth.VerifyOptions("acme", aud).algs("EdDSA"));
            assertEquals("bot_oa", cl.get("sub"));
            assertEquals(grant.token().auditHash, cl.get("jti"));
            Map<?, ?> d = (Map<?, ?>) ((List<?>) cl.get("authorization_details")).get(0);
            assertEquals(List.of("amthe_action", List.of("refund_order"), "80", grant.token().argsSha256, "order:17"),
                List.of(d.get("type"), d.get("actions"), d.get("amount"), d.get("args_sha256"), d.get("resource")));
            OAuth.verifyAmtheAccessToken(grant.accessToken(), key, aud, "acme", "refund_order", "80.0");
            assertEquals("wrong_action", why(() -> OAuth.verifyAmtheAccessToken(grant.accessToken(), key, aud, "acme", "wipe_db", null)));
            assertEquals("wrong_amount", why(() -> OAuth.verifyAmtheAccessToken(grant.accessToken(), key, aud, "acme", null, "81")));
            assertEquals("wrong_audience", why(() -> OAuth.verifyAmtheAccessToken(grant.accessToken(), key, "https://other.example", "acme", null, null)));
            assertEquals("wrong_issuer", why(() -> OAuth.verifyAmtheAccessToken(grant.accessToken(), key, aud, "other", null, null)));

            // Tool guard: a tool runs only with a verified token.
            List<String> ran = new ArrayList<>();
            ToolGuard tg = new ToolGuard(oa, new Guard(key));
            ToolGuard.Tool refund = tg.guard("refund_order", "amount", json -> {
                ran.add(json);
                return "refunded";
            });
            assertEquals("refunded", refund.call("{\"order_id\":42,\"amount\":80}"));
            assertEquals(List.of("{\"amount\":80,\"order_id\":42}"), ran);
            String refusal = refund.call("{\"order_id\":42,\"amount\":500}");
            assertTrue(refusal.startsWith("Refused by Amthego: action \"refund_order\", reason conditions_not_met, rule \"MAY refund_order <=100\""), refusal);
            assertTrue(refusal.endsWith("The tool was not run."), refusal);
            assertTrue(refund.call("{\"order_id\":42}").contains("reason missing_amount"));
            assertTrue(refund.call("[1]").contains("reason arguments_illisibles"));
            assertTrue(refund.call("{\"amount\":1,\"amount\":2}").contains("reason arguments_illisibles"));
            ToolGuard.Tool raise = tg.guard("refund_order", "amount", json -> "x", true);
            assertEquals("conditions_not_met", assertThrows(ActionDenied.class, () -> raise.call("{\"amount\":500}")).reason);
            assertTrue(tg.guard("wipe_db", null, json -> "x").call("{}").contains("reason default_deny_no_explicit_permission"));
            // A guard that trusts another server key: the token does not pass.
            byte[] other = KeyPairGenerator.getInstance("Ed25519").generateKeyPair().getPublic().getEncoded();
            String otherHex = java.util.HexFormat.of().formatHex(java.util.Arrays.copyOfRange(other, other.length - 32, other.length));
            String wrong = new ToolGuard(oa, new Guard(otherHex)).guard("refund_order", "amount", json -> "x").call("{\"amount\":1}");
            assertTrue(wrong.contains("reason jeton_invalide:bad_signature"), wrong);
            // Server gone: closed.
            Agent down = LiveTest.agent(dir, "bot_oa", LiveTest.freePort());
            assertTrue(new ToolGuard(down, new Guard(key)).guard("refund_order", "amount", json -> "x").call("{\"amount\":1}")
                .contains("amthe_indisponible"));
            assertEquals(1, ran.size());
        } finally {
            server.destroy();
        }
    }

    /** Required evidence (2026-12-22): declared by its source only, compared with the arguments, voided. */
    @Test
    void liveRequiredEvidence() throws Exception {
        assumeTrue(Files.exists(LiveTest.BINARY), "cargo build --bin amthe_parser requis");
        Path dir = Files.createTempDirectory("amthe_java_ev_");
        int port = LiveTest.freePort();
        Process server = LiveTest.start(dir, port, "AMTHE_EVIDENCE_SOURCES=invoice:reader_*",
            "AMTHE_EVIDENCE_REQUIRED=deliver_*:invoice(invoice_id;to_iban,amount)");
        try {
            String key = Files.readString(dir.resolve("amthe_adn.db.server_key.pub")).strip();
            Agent owner = LiveTest.agent(dir, "owner_ev", port), co = LiveTest.agent(dir, "owner_ev2", port),
                bot = LiveTest.agent(dir, "bot_ev", port), reader = LiveTest.agent(dir, "reader_ev", port);
            for (Agent a : List.of(owner, co, bot, reader)) assertTrue(a.register());
            List<Map<String, String>> rule = List.of(Map.of("type", "PERFORM", "subject", "bot_ev", "object", "deliver_order",
                "modality", "MAY", "amount_at_most", "1000"));
            owner.publishPolicy(rule, key, 3);
            co.publishPolicy(rule, key, 3);
            assertThrows(PolicyNotConfirmed.class, () -> owner.publishPolicy(rule, "00".repeat(32), 1));
            String inv = "F-" + UUID.randomUUID();
            String iban = "FR7630006000011234567890189";
            java.util.function.IntFunction<String[]> tryPay = amount -> {
                try {
                    bot.authorize("deliver_order", new Agent.Options().amount(String.valueOf(amount))
                        .args(Map.of("invoice_id", inv, "to_iban", iban, "amount", amount)));
                    return new String[] {"allowed", null};
                } catch (ActionDenied e) {
                    return new String[] {e.reason, e.rule};
                } catch (Exception e) {
                    throw new IllegalStateException(e);
                }
            };
            assertEquals("evidence_missing", tryPay.apply(500)[0]);
            assertEquals("not_authorized", assertThrows(ControlDenied.class,
                () -> bot.submitEvidence("invoice", inv, Map.of("to_iban", iban, "amount", 500), null, null)).reason);
            reader.submitEvidence("invoice", inv, Map.of("to_iban", iban, "amount", 500), null, null);
            assertEquals(List.of("evidence_mismatch", "evidence:invoice.amount"), List.of(tryPay.apply(900)));
            assertEquals("allowed", tryPay.apply(500)[0]);
            reader.voidEvidence("invoice", inv, "facture annulee");
            assertTrue(!"allowed".equals(tryPay.apply(500)[0]));
        } finally {
            server.destroy();
        }
    }
}
