// SPDX-License-Identifier: Apache-2.0
package amthe;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTimeout;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.math.BigInteger;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;

/**
 * The tree, version 2: same text, same reading, same refusals and same guide as the Python SDK
 * (shared vectors, scripts/make_tree_v2_vectors.py).
 */
class TreeV2Test {
    static Map<String, Object> vectors;

    @BeforeAll
    @SuppressWarnings("unchecked")
    static void load() throws Exception {
        String file = System.getenv("AMTHE_TREE_V2_VECTORS");
        Path path = file != null && !file.isEmpty() ? Path.of(file) : Path.of("..", "..", "conformance", "tree_v2", "vectors.json");
        vectors = (Map<String, Object>) Tree.parseJson(Files.readString(path));
    }

    @SuppressWarnings("unchecked")
    static List<Map<String, Object>> cases(String name) {
        return (List<Map<String, Object>>) vectors.get(name);
    }

    static String same(Object v) {
        return TreeIndentedTest.same(v);
    }

    @Test
    void writesAndReadsAsPython() {
        assertTrue(cases("encode").size() >= 200);
        for (Map<String, Object> c : cases("encode")) {
            Object data = c.get("data");
            for (String level : TreeV2.LEVELS) {
                String text = TreeV2.encode(data, level);
                assertEquals(c.get(level), text, () -> level + " of " + Tree.pyJson(data));
                assertEquals(same(data), same(TreeV2.decode(text)), text);
                assertTrue(TreeV2.isTreeV2(text), text);
                assertEquals(same(data), same(TreeIndented.decode(text)), text);
                assertEquals(c.get("sha256"), Json.argsSha256(TreeV2.decode(text)), text); // one fingerprint, whatever the text
            }
            assertEquals(c.get("columns"), TreeV2.encode(data));
        }
    }

    /** With the last line @end, a text cut anywhere is refused. */
    @Test
    void endTurnsAnyCutIntoAnError() {
        for (Map<String, Object> c : cases("encode")) {
            String text = (String) c.get("columns"), whole = text + "\n@end";
            assertEquals(same(c.get("data")), same(TreeV2.decode(whole, false, null, 50_000_000, true)), whole);
            assertEquals(TreeV2.guide(text), TreeV2.guide(whole));
            for (int i = 0; i < whole.length(); i++) {
                if (i % 7 > 0 && i < whole.length() - 9 && whole.charAt(i) != '\n') continue;
                String cut = whole.substring(0, i);
                assertThrows(TreeIndented.TreeIndentedException.class, () -> TreeV2.decode(cut, false, null, 50_000_000, true), cut);
            }
        }
    }

    @Test
    void readsAndRefusesAsPython() {
        assertTrue(cases("decode").size() >= 400);
        for (Map<String, Object> c : cases("decode")) {
            String text = (String) c.get("text");
            if (c.containsKey("data")) assertEquals(same(c.get("data")), same(TreeV2.decode(text)), text);
            else assertThrows(TreeIndented.TreeIndentedException.class, () -> TreeV2.decode(text), text);
            List<String> warnings = new ArrayList<>();
            if (c.containsKey("lenient")) {
                assertEquals(same(c.get("lenient")), same(TreeV2.decode(text, true, warnings)), text);
                assertEquals(((Number) c.get("warnings")).intValue(), warnings.size(), text + " " + warnings);
            } else {
                assertThrows(TreeIndented.TreeIndentedException.class, () -> TreeV2.decode(text, true, warnings), text);
            }
        }
    }

    @Test
    void guideIsThePythonOne() {
        for (Map<String, Object> c : cases("guide")) assertEquals(c.get("guide"), TreeV2.guide((String) c.get("text")));
    }

    @Test
    void versionOneIsNeverTakenForVersionTwo() {
        for (Map<String, Object> c : cases("encode")) {
            for (String counts : List.of("head", "end", "line")) {
                String text;
                try {
                    text = TreeIndented.encode(c.get("data"), counts, false);
                } catch (TreeIndented.TreeIndentedException e) {
                    continue;
                }
                assertFalse(TreeV2.isTreeV2(text), text);
            }
        }
    }

    @Test
    void isTheFormArbre2() {
        StringBuilder b = new StringBuilder("{\"orders\":[");
        for (int i = 1; i < 5; i++) b.append(i > 1 ? "," : "").append("{\"id\":\"o#\",\"url\":\"https://x.io/o#\",\"country\":\"CA\"}".replace("#", "" + i));
        Object data = Tree.parseJson(b + "]}");
        String text = Auto.encodeAuto(data, null, List.of("arbre2"));
        assertTrue(text.startsWith("#amthe arbre2\n@orders[4] url=https://x.io/{id} country=CA id\no1\n"), text);
        assertEquals(same(data), same(Auto.decodeAuto(text)));
        assertFalse(Auto.candidates(data, null).containsKey("arbre2"), "offered without being asked for");
    }

    /** 1 and 1.0, 0.0 and -0.0 are different numbers: a common value never replaces one by the other. */
    @Test
    void keepsEachNumber() {
        for (String odd : List.of("1.0", "-0.0", "1e5", "12345678901234567890")) {
            for (String most : List.of("1", "0.0", "100000.0", "12345678901234567891")) {
                Object data = Tree.parseJson("[{\"a\":M},{\"a\":M},{\"a\":M},{\"a\":O},{\"a\":M}]".replace("M", most).replace("O", odd));
                for (String level : TreeV2.LEVELS) assertEquals(Tree.pyJson(data), Tree.pyJson(TreeV2.decode(TreeV2.encode(data, level))));
            }
        }
    }

    private static String many(int n, String model) {
        StringBuilder b = new StringBuilder();
        for (int i = 0; i < n; i++) b.append(model.replace("#", "a" + i)).append(' ');
        return b.toString();
    }

    /** A text of one MB costs little: no explosion, no overflow of the stack. */
    @Test
    void hostileTextsCostLittle() {
        for (String text : List.of(
                "@[] " + many(6000, "#=1") + "\n" + ".\n".repeat(25000),
                "@[] " + many(5000, "a.#=1") + "\n" + "a=-\n".repeat(12000),
                "@[] z " + many(1500, "#=" + "{z}".repeat(8)) + "\n" + "x".repeat(50000))) {
            var e = assertTimeout(Duration.ofSeconds(8), () ->
                    assertThrows(TreeIndented.TreeIndentedException.class, () -> TreeV2.decode(text, false, null, 5_000_000)));
            assertTrue(e.getMessage().contains("too much data"), e.getMessage());
        }
        for (String text : List.of("@= " + "[".repeat(200_000), "@[] " + "a{".repeat(200_000), "@[] x=" + "{".repeat(500_001),
                "@" + "a.".repeat(200_000) + "[1] x", "@" + "a,".repeat(200_000) + "[1] x", "@= \"" + "\\".repeat(1_000_001),
                "@[] " + many(20000, "#={a b=1}"), "@= " + "9".repeat(1_000_000))) {
            assertTimeout(Duration.ofSeconds(8), () ->
                    assertThrows(TreeIndented.TreeIndentedException.class, () -> TreeV2.decode(text), text.substring(0, 20)));
        }
        String words = "a".repeat(1_000_000), quoted = "\"" + "\\\"".repeat(300_000) + "\"";
        assertEquals(List.of(Map.of("x", words, "y", "\"".repeat(300_000))), TreeV2.decode("@[1] x y\n" + words + " " + quoted));
        assertTrue(TreeV2.guide("@[1] x y\n" + words + " " + quoted).startsWith("AMTHE tree"));
        assertEquals(200_000, assertTimeout(Duration.ofSeconds(8), () -> (Map<?, ?>) TreeV2.decode("@{} key\n" + many(200_000, "#").replace(' ', '\n'))).size());
    }

    @Test
    void writesOnlyJson() {
        Object deep = 1;
        for (int i = 0; i < 101; i++) deep = List.of(deep);
        for (Object bad : List.of(deep, Double.NaN, Map.of("a", Double.POSITIVE_INFINITY), Map.of(1, 2), List.of(new Object()), BigInteger.TEN.pow(4300))) {
            assertThrows(TreeIndented.TreeIndentedException.class, () -> TreeV2.encode(bad));
        }
        assertTrue(assertThrows(TreeIndented.TreeIndentedException.class, () -> TreeV2.encode(Map.of(), "turbo")).getMessage().contains("unknown level"));
        assertEquals("@ a=1", TreeV2.encode(Map.of("a", 1)));
        assertEquals("@= -" + "9".repeat(4300), TreeV2.encode(new BigInteger("-" + "9".repeat(4300))));
    }
}
