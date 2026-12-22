// SPDX-License-Identifier: Apache-2.0
package amthe;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.security.PrivateKey;
import java.util.HashMap;
import java.util.Map;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;

/**
 * Red team 2026-12-22: the online guard (liveStatus) against a hostile or impersonated server.
 * Every answer that is not a fresh, signed, matching "valid" must be refused, within the configured
 * timeout, whatever the server sends.
 */
class GuardOnlineHostileTest {
    static final byte[] SEED = new byte[32];
    static {
        SEED[0] = 22;
    }
    static final PrivateKey KEY = Signing.privateKeyFromSeed(SEED);
    static final PrivateKey OTHER = Signing.privateKeyFromSeed(new byte[32]);

    static Map<String, String> request(BufferedReader r) throws Exception {
        Map<String, String> f = new HashMap<>();
        String line;
        while ((line = r.readLine()) != null && !line.startsWith("---END---")) {
            if (!line.startsWith("INTENT_PAYLOAD [")) continue;
            for (String p : line.substring(16, line.length() - 1).split(", ")) {
                int i = p.indexOf('=');
                if (i > 0) f.put(p.substring(0, i), p.substring(i + 1));
            }
        }
        return f;
    }

    static void serve(Socket c, String mode) throws Exception {
        try (c) {
            if ("silent".equals(mode)) { // accepts, reads nothing, answers nothing
                Thread.sleep(10_000);
                return;
            }
            Map<String, String> req = request(new BufferedReader(new InputStreamReader(c.getInputStream(), StandardCharsets.UTF_8)));
            OutputStream out = c.getOutputStream();
            String status = "valid", nonce = req.get("nonce"), hash = req.get("audit_hash"), purpose = "token_status";
            boolean consume = "true".equals(req.get("consume"));
            PrivateKey signer = KEY;
            switch (mode) {
                case "used" -> status = "used";
                case "bad_signature" -> signer = OTHER;
                case "other_nonce" -> nonce = "0".repeat(32);
                case "other_hash" -> hash = "sha256:" + "cd".repeat(32);
                case "other_purpose" -> purpose = "token_statuz";
                case "unknown_status" -> status = "approved";
                case "strip_consume" -> consume = false;
                case "no_end" -> {
                    out.write("INTENT_PAYLOAD [purpose=token_status]\n".getBytes(StandardCharsets.UTF_8));
                    return;
                }
                case "reflect" -> {
                    out.write(("INTENT_PAYLOAD [purpose=token_status, audit_hash=" + hash + ", nonce=" + nonce
                            + ", consume=true, status=valid]\n---END---\n").getBytes(StandardCharsets.UTF_8));
                    return;
                }
                case "drip" -> {
                    for (int i = 0; i < 600; i++) { // one byte every 100 ms, never the end marker
                        out.write('x');
                        out.flush();
                        Thread.sleep(100);
                    }
                    return;
                }
                case "flood" -> {
                    byte[] junk = "A".repeat(1 << 16).getBytes(StandardCharsets.UTF_8);
                    for (int i = 0; i < 1 << 15; i++) out.write(junk); // up to 2 GiB, never the end marker
                    return;
                }
                default -> {
                    // honest
                }
            }
            String checked = "2026-12-22T00:00:00Z";
            String msg = "amthe-token-status-v1\naudit_hash=" + hash + "\nstatus=" + status + "\nnonce=" + nonce
                    + "\nchecked_at=" + checked + (consume ? "\nconsume=true" : "");
            String sig = Signing.sign(msg.getBytes(StandardCharsets.UTF_8), signer);
            out.write(("#!AMTHE v5.0.0 MODE=A\nMETA [encoder=server]\nINTENT_PAYLOAD [purpose=" + purpose
                    + ", sender=server, receiver=amthe_guard, audit_hash=" + hash + ", nonce=" + nonce + ", status=" + status
                    + ", checked_at=" + checked + (consume ? ", consume=true" : "") + ", signature=" + sig + "]\n---END---\n")
                    .getBytes(StandardCharsets.UTF_8));
        } catch (Exception ignored) {
            // the guard hung up: expected for drip and flood
        }
    }

    @ParameterizedTest
    @CsvSource({"honest,valid", "used,already_used", "bad_signature,status_unavailable", "other_nonce,status_unavailable",
        "other_hash,status_unavailable", "other_purpose,status_unavailable", "unknown_status,status_unavailable",
        "strip_consume,status_unavailable", "no_end,status_unavailable", "reflect,status_unavailable",
        "drip,status_unavailable", "flood,status_unavailable", "silent,status_unavailable"})
    void onlineGuardAgainstAHostileServer(String mode, String want) throws Exception {
        try (ServerSocket ss = new ServerSocket(0, 50, InetAddress.getLoopbackAddress())) {
            Thread server = new Thread(() -> {
                try {
                    serve(ss.accept(), mode);
                } catch (Exception ignored) {
                    // closed
                }
            });
            server.setDaemon(true);
            server.start();
            Guard g = new Guard(Signing.publicHexFromSeed(SEED));
            g.online("127.0.0.1", ss.getLocalPort());
            g.onlineTimeoutMs = 2000;
            Token t = new Token();
            t.agent = "bot";
            t.auditHash = "sha256:" + "ab".repeat(32);
            t.signature = "00".repeat(64);
            long start = System.nanoTime();
            String got = g.liveStatus(t, true);
            long ms = (System.nanoTime() - start) / 1_000_000;
            assertTrue(ms < 4000, mode + " : " + got + " after " + ms + " ms (timeout 2 s)");
            assertEquals(want, got, mode);
        }
    }
}
