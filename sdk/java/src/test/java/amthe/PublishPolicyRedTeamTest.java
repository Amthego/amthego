// SPDX-License-Identifier: Apache-2.0
package amthe;

import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;

import java.nio.file.Files;
import java.security.PrivateKey;
import java.security.SecureRandom;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;

/**
 * Red team (2026-12-22) of verifyReceipt: a receipt must be for THIS exact message, from THIS
 * sender, at THIS policy_seq, signed by THIS server key. Every forgery below must be refused.
 */
class PublishPolicyRedTeamTest {
    static Response wire(String sender, String seq, String rh, String ah, String sig) {
        return new Response("AMTHE v5.0.0\nMETA [status=ok]\nRECEIPT [sender=" + sender + ", policy_seq=" + seq + ", request_hash="
            + rh + ", audit_hash=" + ah + ", signature=" + sig + "]\n---END---\n");
    }

    @Test
    void verifyReceiptRefusesEveryForgery() throws Exception {
        byte[] s1 = new byte[32], s2 = new byte[32];
        new SecureRandom().nextBytes(s1);
        new SecureRandom().nextBytes(s2);
        PrivateKey srv = Signing.privateKeyFromSeed(s1), other = Signing.privateKeyFromSeed(s2);
        String pub = Signing.publicHexFromSeed(s1);
        Agent a = new Agent("owner_rt", Files.createTempDirectory("amthe_rt_").resolve("k.key"));
        Map<String, String> in = new LinkedHashMap<>();
        in.put("policy_seq", "100");
        Message m = a.message("inform", List.of(Map.of("type", "PERFORM", "subject", "bot", "object", "pay", "modality", "MAY")), in);
        String hash = "sha256:" + Json.sha256Hex(Signing.signingBytes(m));
        Message o = a.message("inform", List.of(Map.of("type", "PERFORM", "subject", "bot", "object", "pay", "modality", "MUST_NOT")), in);
        String otherHash = "sha256:" + Json.sha256Hex(Signing.signingBytes(o));
        java.util.function.Function<Object[], Response> rc = x -> wire((String) x[1], (String) x[2], (String) x[3], "sha256:aa",
            Signing.sign(Agent.receiptMessage((String) x[1], (String) x[2], (String) x[3], "sha256:aa"), (PrivateKey) x[0]));
        Response honest = rc.apply(new Object[] {srv, "owner_rt", "100", hash});
        assertNotNull(Agent.verifyReceipt(honest, m, pub));
        assertNull(Agent.verifyReceipt(rc.apply(new Object[] {other, "owner_rt", "100", hash}), m, pub), "autre cle");
        assertNull(Agent.verifyReceipt(rc.apply(new Object[] {srv, "mallory", "100", hash}), m, pub), "autre expediteur");
        assertNull(Agent.verifyReceipt(rc.apply(new Object[] {srv, "owner_rt", "99", hash}), m, pub), "autre policy_seq");
        assertNull(Agent.verifyReceipt(rc.apply(new Object[] {srv, "owner_rt", "100", otherHash}), m, pub), "autre message");
        assertNull(Agent.verifyReceipt(new Response("AMTHE v5.0.0\nMETA [status=ok]\n---END---\n"), m, pub), "sans recu");
        String sig = Wire.first(honest.blocks, "RECEIPT").get("signature");
        for (String bad : List.of(sig.substring(0, 64), "00" + sig.substring(2), "zz")) {
            assertNull(Agent.verifyReceipt(wire("owner_rt", "100", hash, "sha256:aa", bad), m, pub), bad);
        }
        assertNull(Agent.verifyReceipt(wire("owner_rt", "100", hash, "sha256:bb", sig), m, pub), "audit_hash change");
    }
}
