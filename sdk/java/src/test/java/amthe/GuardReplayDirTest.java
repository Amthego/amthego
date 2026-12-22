// SPDX-License-Identifier: Apache-2.0
package amthe;

import static org.junit.jupiter.api.Assertions.assertArrayEquals;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.nio.file.Files;
import java.nio.file.Path;
import java.security.PrivateKey;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.Callable;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.atomic.AtomicInteger;
import org.junit.jupiter.api.Test;

/**
 * Single use on disk (2026-12-22), like the Go guard: with replayDir (AMTHE_REPLAY_DIR) a token
 * runs once, even across guards (processes) and after a restart.
 */
class GuardReplayDirTest {
    static final byte[] SEED = new byte[32];
    static {
        SEED[0] = 11;
    }
    static final PrivateKey SERVER = Signing.privateKeyFromSeed(SEED);
    static final String SERVER_HEX = Signing.publicHexFromSeed(SEED);

    static Token token(String requestId, long issuedAt) throws Exception {
        Token t = new Token();
        t.agent = "bot"; t.action = "pay"; t.requestId = requestId; t.issuedAt = issuedAt; t.expiresAt = issuedAt + 60;
        t.auditHash = "sha256:" + "0".repeat(64);
        t.signature = Signing.sign(t.message(), SERVER);
        return t;
    }

    static Guard guard(Path dir) {
        Guard g = new Guard(SERVER_HEX);
        g.requireProof = false;
        g.requireArgs = false;
        g.replayDir = dir == null ? null : dir.toString();
        return g;
    }

    static String reason(Callable<?> c) {
        try {
            c.call();
            return "ok";
        } catch (Unauthorized e) {
            return e.reason;
        } catch (Exception e) {
            return e.toString();
        }
    }

    static long now() {
        return System.currentTimeMillis() / 1000;
    }

    @Test
    void aRestartedGuardStillRefusesAUsedToken() throws Exception {
        Path d = Files.createTempDirectory("amthe_replay_");
        Token t = token("r1", now());
        assertEquals("ok", reason(() -> guard(d).run(t, "pay", () -> 1, null)));
        assertEquals("already_used", reason(() -> guard(d).run(t, "pay", () -> 1, null)));
        // Without a directory the same case ran again: the gap this closes.
        assertEquals("ok", reason(() -> guard(null).run(t, "pay", () -> 1, null)));
        try (var s = Files.list(d)) {
            assertEquals(1, s.filter(p -> p.getFileName().toString().matches("[0-9a-f]{64}")).count());
        }
    }

    @Test
    void forgetAndExpiredMemory() throws Exception {
        Path d = Files.createTempDirectory("amthe_replay_");
        Token t = token("r1", now());
        Guard g = guard(d);
        g.stepMemory = 0;
        g.run(t, "pay", () -> 1, null);
        g.forget("bot", "r1");
        try (var s = Files.list(d)) {
            assertEquals(0, s.filter(p -> p.getFileName().toString().matches("[0-9a-f]{64}")).count());
        }
        Guard again = guard(d);
        again.stepMemory = 0;
        assertEquals("ok", reason(() -> again.run(t, "pay", () -> 1, null)));
        // Long after expiry, a new token for the same step takes the expired file over.
        long later = now() + 3600;
        Guard g2 = guard(d);
        g2.stepMemory = 0;
        g2.clock = () -> later;
        assertEquals("ok", reason(() -> g2.run(token("r1", later), "pay", () -> 1, null)));
    }

    @Test
    void anUnusableDirectoryClosesTheGuard() throws Exception {
        Path f = Files.createTempFile("amthe_replay_", ".txt");
        int[] ran = {0};
        assertEquals("replay_store_unavailable",
                reason(() -> guard(f.resolve("sub")).run(token("r1", now()), "pay", () -> ++ran[0], null)));
        assertEquals(0, ran[0]);
    }

    @Test
    void manyGuardsAtOnceRunTheTokenOnce() throws Exception {
        Path d = Files.createTempDirectory("amthe_replay_");
        Token t = token("concurrent", now());
        AtomicInteger runs = new AtomicInteger();
        CountDownLatch go = new CountDownLatch(1);
        ExecutorService pool = Executors.newFixedThreadPool(16);
        List<Future<String>> outs = new ArrayList<>();
        for (int i = 0; i < 16; i++) {
            Guard g = guard(d); // one guard each: no shared memory, like separate processes
            outs.add(pool.submit(() -> {
                go.await();
                return reason(() -> g.run(t, "pay", runs::incrementAndGet, null));
            }));
        }
        go.countDown();
        int ok = 0;
        for (Future<String> o : outs) {
            String r = o.get();
            assertTrue(r.equals("ok") || r.equals("already_used"), r);
            if (r.equals("ok")) ok++;
        }
        pool.shutdown();
        assertEquals(1, ok);
        assertEquals(1, runs.get());
    }

    @Test
    void onlineFromTheEnvironment() {
        assertArrayEquals(new Object[] {"10.0.0.5", 6200}, Guard.onlineFromEnv("10.0.0.5:6200"));
        assertArrayEquals(new Object[] {"127.0.0.1", 6200}, Guard.onlineFromEnv("6200"));
        assertArrayEquals(new Object[] {"127.0.0.1", 6200}, Guard.onlineFromEnv(":6200"));
        assertNull(Guard.onlineFromEnv(" "));
        for (String bad : List.of("host:abc", "host:0", "host:70000", "host:")) {
            assertEquals("invalid-AMTHE_GUARD_ONLINE.invalid", Guard.onlineFromEnv(bad)[0], bad);
        }
        // An online guard that cannot reach its server never runs the action.
        Guard g = guard(null).online("127.0.0.1", 1);
        int[] ran = {0};
        assertEquals("status_unavailable", reason(() -> g.run(token("r9", now()), "pay", () -> ++ran[0], null)));
        assertEquals(0, ran[0]);
    }
}
