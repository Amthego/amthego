// SPDX-License-Identifier: Apache-2.0
package amthe;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;

import java.nio.charset.StandardCharsets;
import java.security.PrivateKey;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.function.Consumer;
import org.junit.jupiter.api.Test;

/** Frozen references (2026-12-13): same hashes as Python, TypeScript and Go. */
class SnapshotTest {
    static String reason(ThrowingRunnable r) {
        try { r.run(); return "ok"; } catch (Unauthorized u) { return u.reason; } catch (Exception e) { return e.toString(); }
    }

    interface ThrowingRunnable { void run() throws Exception; }

    @Test
    void sameHashesAsPython() {
        Map<String, Object> inv = new LinkedHashMap<>();
        inv.put("total", 80L);
        inv.put("iban", "FR76");
        assertEquals("b5bc8073cf42f4531a71955788e874610c3e12774834632a3ad5f2efd8e25190", Snapshot.sha256("80".getBytes(StandardCharsets.UTF_8)));
        assertEquals("5f16cd599f06818242aa20be46f94fb2d0b91f4cdbb6653016f936a15af57c51", Snapshot.sha256("80"));
        assertEquals("b5f4d70ab9bb5d5ad13a770e3cf8b24ac5307e0d5a84001cf4cff253897036f7", Snapshot.sha256(80L));
        assertEquals("fd705cd3d3f3299c4de613bec057d16c5af6de9f8caafd2195f2e8116f528811", Snapshot.sha256(inv));
        assertEquals("77d8dd49bd56c0edea380794c770ca545d06db23abf49f52737198597d004a1f",
            Snapshot.sha256(Arrays.asList(1L, "é", null, true, 1.5)));
    }

    final Map<String, Object> book = new HashMap<>(Map.of("F-12", Map.of("total", 80L, "iban", "FR76")));
    final Map<String, Snapshot.Resolver> res = Map.of("invoice_id", ref -> {
        Object x = book.get(ref);
        if (x == null) throw new IllegalStateException("absent");
        return x;
    });

    @Test
    void everyMismatchIsRefused() throws Exception {
        Map<String, Object> args = Snapshot.with(Map.of("invoice_id", "F-12"), res);
        assertEquals("ok", reason(() -> Snapshot.verify(args, res)));
        List<Object[]> cases = new ArrayList<>();
        cases.add(new Object[] {(Consumer<Map<String, Object>>) a -> a.remove("$resolved"), "snapshot_missing:invoice_id"});
        cases.add(new Object[] {(Consumer<Map<String, Object>>) a -> a.put("$resolved", Map.of()), "snapshot_missing:invoice_id"});
        cases.add(new Object[] {(Consumer<Map<String, Object>>) a -> {
            Map<String, Object> s = new HashMap<>((Map<String, Object>) a.get("$resolved"));
            s.put("other", "x");
            a.put("$resolved", s);
        }, "snapshot_unexpected:other"});
        cases.add(new Object[] {(Consumer<Map<String, Object>>) a -> a.put("$resolved", List.of("x")), "snapshot_malformed"});
        cases.add(new Object[] {(Consumer<Map<String, Object>>) a -> a.put("$resolved", Map.of("invoice_id", "00")), "snapshot_changed:invoice_id"});
        cases.add(new Object[] {(Consumer<Map<String, Object>>) a -> a.put("invoice_id", "F-99"), "snapshot_unavailable:invoice_id"});
        cases.add(new Object[] {(Consumer<Map<String, Object>>) a -> a.remove("invoice_id"), "snapshot_arg_missing:invoice_id"});
        for (Object[] c : cases) {
            Map<String, Object> a = new HashMap<>(args);
            @SuppressWarnings("unchecked") Consumer<Map<String, Object>> m = (Consumer<Map<String, Object>>) c[0];
            m.accept(a);
            assertEquals(c[1], reason(() -> Snapshot.verify(a, res)));
        }
        assertThrows(IllegalArgumentException.class, () -> Snapshot.with(Map.of("invoice_id", "F-12", "$resolved", 1), res));
    }

    @Test
    void anInvoiceChangedAfterAuthorizationIsNotPaid() throws Exception {
        byte[] seed = new byte[32];
        seed[0] = 7;
        PrivateKey server = Signing.privateKeyFromSeed(seed);
        Guard g = new Guard(Signing.publicHexFromSeed(seed));
        g.requireProof = false;
        g.clock = () -> 1010;
        int[] paid = {0};
        ThrowingCall call = (args, id, r) -> {
            Token t = new Token();
            t.agent = "bot"; t.action = "pay_invoice"; t.requestId = id; t.issuedAt = 1000; t.expiresAt = 1060;
            t.auditHash = "sha256:" + "0".repeat(64); t.argsSha256 = Json.argsSha256(args);
            t.signature = Signing.sign(t.message(), server);
            Guard.Call c = new Guard.Call().args(args);
            if (r != null) c.resolvers(r);
            return reason(() -> g.run(t, "pay_invoice", () -> ++paid[0], c));
        };
        Map<String, Object> args = Snapshot.with(Map.of("invoice_id", "F-12"), res);
        assertEquals("ok", call.run(args, "r1", res));
        Map<String, Object> later = Snapshot.with(Map.of("invoice_id", "F-12"), res);
        book.put("F-12", Map.of("total", 80L, "iban", "GB33"));
        assertEquals("snapshot_changed:invoice_id", call.run(later, "r2", res));
        assertEquals("already_used", call.run(later, "r2", res));
        assertEquals("snapshot_not_checked", call.run(Snapshot.with(Map.of("invoice_id", "F-12"), res), "r3", null));
        assertEquals("snapshot_missing:invoice_id", call.run(Map.of("invoice_id", "F-12"), "r4", res));
        assertEquals(1, paid[0]);
    }

    /** The args hash of order 42 moved into auditHash keeps the signed text; a guard that allows unbound args
     *  must still refuse it (fuzzing, 2026-12-19). */
    @Test
    void aLineBreakCannotMoveASignedField() throws Exception {
        byte[] seed = new byte[32];
        seed[0] = 9;
        PrivateKey server = Signing.privateKeyFromSeed(seed);
        Guard g = new Guard(Signing.publicHexFromSeed(seed));
        g.requireProof = false;
        g.requireArgs = false;
        g.clock = () -> 1010;
        String h = Json.argsSha256(Map.of("order_id", 42L));
        Token t = new Token();
        t.agent = "bot"; t.action = "refund_order"; t.requestId = "r1"; t.issuedAt = 1000; t.expiresAt = 1060;
        t.auditHash = "sha256:ab"; t.amount = "80"; t.argsSha256 = h;
        t.signature = Signing.sign(t.message(), server);
        Token moved = new Token();
        moved.agent = "bot"; moved.action = "refund_order"; moved.requestId = "r1"; moved.issuedAt = 1000; moved.expiresAt = 1060;
        moved.auditHash = "sha256:ab\namount=80\nargs_sha256=" + h; moved.signature = t.signature;
        assertEquals(new String(t.message(), StandardCharsets.UTF_8), new String(moved.message(), StandardCharsets.UTF_8));
        assertEquals("bad_signature", reason(() -> g.check(moved, "refund_order",
            new Guard.Call().agent("bot").args(Map.of("order_id", 43L)))));
    }

    interface ThrowingCall { String run(Map<String, Object> args, String id, Map<String, Snapshot.Resolver> r) throws Exception; }

    @Test
    void aStepStaysUsedAfterItsTokenExpires() throws Exception {
        // Lost response, retry after expiry: a second token for the same step
        // (other dates) does not run the action again (2026-12-15).
        byte[] seed = new byte[32];
        seed[0] = 9;
        PrivateKey server = Signing.privateKeyFromSeed(seed);
        Guard g = new Guard(Signing.publicHexFromSeed(seed));
        g.requireProof = false;
        g.requireArgs = false;
        g.stepMemory = 3600;
        double[] now = {1010};
        g.clock = () -> now[0];
        int[] runs = {0};
        java.util.function.BiFunction<Long, Long, Token> token = (issued, expires) -> {
            Token t = new Token();
            t.agent = "bot"; t.action = "pay"; t.requestId = "INV-7"; t.issuedAt = issued; t.expiresAt = expires;
            t.auditHash = "sha256:" + String.format("%064d", issued);
            try { t.signature = Signing.sign(t.message(), server); } catch (Exception e) { throw new RuntimeException(e); }
            return t;
        };
        g.run(token.apply(1000L, 1060L), "pay", () -> ++runs[0], new Guard.Call());
        now[0] = 1200;
        assertEquals("already_used", reason(() -> g.run(token.apply(1190L, 1250L), "pay", () -> ++runs[0], new Guard.Call())));
        g.forget("bot", "INV-7");
        g.run(token.apply(1190L, 1250L), "pay", () -> ++runs[0], new Guard.Call());
        assertEquals(2, runs[0]);
    }
}
