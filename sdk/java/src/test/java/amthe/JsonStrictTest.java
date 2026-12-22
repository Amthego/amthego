// SPDX-License-Identifier: Apache-2.0
package amthe;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;

import java.nio.charset.StandardCharsets;
import java.util.Map;
import org.junit.jupiter.api.Test;

/** Red team 2026-12-22: strict JSON grammar, depth limits and Json.parseArgs. */
class JsonStrictTest {
    @Test
    void grammarIsRfc8259() {
        for (String bad : new String[] {"{\"a\":01}", "{\"a\":+1}", "{\"a\":.5}", "{\"a\":5.}", "{\"a\":1e}",
                "{\"a\":\"\\x41\"}", "{\"a\":\"\\u00g0\"}", "{\"a\":\"\\u+041\"}", "{\"a\":\"tab\there\"}", "{\"a\":\"\\"}) {
            assertThrows(IllegalArgumentException.class, () -> Json.parse(bad), bad);
        }
        assertEquals(Map.of("a", -0.5e3), Json.parse("{\"a\":-0.5e3}"));
        assertEquals(Map.of("a", "A/\"\\\n"), Json.parse("{\"a\":\"\\u0041\\/\\\"\\\\\\n\"}"));
    }

    @Test
    void depthIsBoundedInsteadOfOverflowingTheStack() {
        // Before: 10,000 nested arrays (20 KB) threw StackOverflowError.
        String deep = "[".repeat(10_000) + "]".repeat(10_000);
        assertThrows(IllegalArgumentException.class, () -> Json.parse(deep));
        Json.parse("[".repeat(Json.MAX_DEPTH) + "]".repeat(Json.MAX_DEPTH));
        assertThrows(Json.ArgsException.class, () -> Json.parseArgs("[".repeat(101) + "]".repeat(101)));
        Json.parseArgs("[".repeat(100) + "]".repeat(100));
    }

    @Test
    void parseArgsRefusesWhatOtherReadersReadDifferently() {
        for (String bad : new String[] {"{\"a\":1,\"a\":2}", "{\"a\":1,\"\\u0061\":2}", "{\"a\":9007199254740993}",
                "{\"a\":-9007199254740993}", "{\"a\":\"\\ud800\"}", "{\"a\":1} x", ""}) {
            assertThrows(Json.ArgsException.class, () -> Json.parseArgs(bad), bad);
        }
        assertThrows(Json.ArgsException.class, () -> Json.parseArgs(new byte[] {'"', (byte) 0xff, '"'}));
        // 2^53 itself and 9007199254740993.0 (a float literal) read as a double everywhere
        assertEquals(Json.argsSha256(Json.parseArgs("{\"a\":9007199254740992}")),
                Json.argsSha256(Json.parseArgs("{\"a\":9007199254740993.0}")));
        // Json.parse stays as it was for trees: the last value wins
        assertEquals(Map.of("a", 2.0), Json.parse("{\"a\":1,\"a\":2}"));
    }

    @Test
    void argsFromBodyHashesWhatTheToolGets() {
        byte[] body = "{\"order_id\":42,\"amount\":80}".getBytes(StandardCharsets.UTF_8);
        Guard.Call c = new Guard.Call().argsFromBody(body);
        assertEquals(Json.argsSha256(Map.of("amount", 80, "order_id", 42)), Json.argsSha256(c.args));
    }

    @Test
    void amountsTrimAsciiSpaceOnly() {
        assertEquals(Guard.decimal("80"), Guard.decimal(" \t80\n"));
        for (String bad : new String[] {"80\u00a0", "\u200b80", "\u0668\u0660", "\uff18\uff10", "8_0"}) {
            assertNull(Guard.decimal(bad), bad);
        }
    }
}
