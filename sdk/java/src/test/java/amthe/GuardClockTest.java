// SPDX-License-Identifier: Apache-2.0
package amthe;

import static org.junit.jupiter.api.Assertions.assertEquals;

import java.nio.file.Files;
import java.nio.file.Path;
import java.util.concurrent.Callable;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

/**
 * Manipulated clock (2026-12-22, threat T6): a token never runs twice, and a clock back after an
 * accepted token is refused (clock_went_back), in memory and in replayDir (the clock file shared
 * with the TypeScript and Go guards).
 */
class GuardClockTest {
    static double now;

    static Guard guard(Path dir) {
        Guard g = GuardReplayDirTest.guard(dir);
        g.skew = 5;
        g.clock = () -> now;
        return g;
    }

    static String run(Guard g, Token t) {
        return GuardReplayDirTest.reason((Callable<Object>) () -> g.run(t, "pay", () -> 1, new Guard.Call()));
    }

    static Token token(String rid, long issued) throws Exception {
        return GuardReplayDirTest.token(rid, issued);
    }

    @Test
    void aManipulatedClockNeverRunsATokenTwice(@TempDir Path dir, @TempDir Path bad) throws Exception {
        now = 1066;
        assertEquals("expired", run(guard(null), token("r", 1000)));
        now = 994;
        assertEquals("not_yet_valid", run(guard(null), token("r", 1000)));

        Guard g = guard(null);
        now = 1050;
        assertEquals("ok", run(g, token("A", 1000)));
        now = 1046;
        assertEquals("already_used", run(g, token("A", 1000)));

        Guard d = guard(dir);
        now = 1010;
        assertEquals("ok", run(d, token("A", 1000)));
        long far = 1010 + 2 * 86400;
        now = far;
        assertEquals("ok", run(d, token("F", far - 10)));
        assertEquals(Long.toString(far), Files.readString(dir.resolve("clock")));
        now = 1020;
        assertEquals("clock_went_back", run(d, token("C", 1000)));
        assertEquals("clock_went_back", run(guard(dir), token("C", 1000)), "another process");
        assertEquals("ok", run(guard(null), token("C", 1000)), "without memory: the known limit");

        Files.writeString(bad.resolve("clock"), "1e9");
        assertEquals("replay_store_unavailable", run(guard(bad), token("Z", 1000)));
    }
}
