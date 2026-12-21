// SPDX-License-Identifier: Apache-2.0
package amthe;

import static org.junit.jupiter.api.Assertions.assertEquals;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;

/**
 * Keys that are special in JavaScript (__proto__, constructor, toString, hasOwnProperty) are
 * plain keys in Amthe: same text and same reading as the Python and TypeScript SDKs
 * (sdk/typescript/test/own.test.ts).
 */
class SpecialKeysTest {
    static final List<String> DOCS = List.of(
            "{\"__proto__\":\"x\",\"n\":1}",
            "{\"t\":[{\"__proto__\":\"v\",\"k\":1}]}",
            "{\"__proto__\":[{\"id\":1},{\"id\":2}]}",
            "{\"a\":{\"__proto__\":1,\"b\":2}}",
            "{\"t\":[{\"k\":1,\"__proto__\":\"a\\nb\"}]}",
            "{\"t\":[{\"k\":1},{\"k\":2,\"__proto__\":{\"x\":1}}]}",
            "{\"constructor\":\"c\",\"toString\":{\"valueOf\":1},\"hasOwnProperty\":[{\"prototype\":2}]}");

    @Test
    void treeRoundTrips() {
        for (String d : DOCS) {
            Object doc = Tree.parseJson(d);
            assertEquals(Tree.pyJson(doc), Tree.pyJson(Tree.fromRelations(Tree.toRelations(doc, "t1"), "t1")), d);
            assertEquals(Tree.pyJson(doc), Tree.pyJson(TreeIndented.decode(TreeIndented.encode(doc))), d);
        }
    }

    static Map<String, String> rel(String... kv) {
        Map<String, String> m = new LinkedHashMap<>();
        for (int i = 0; i + 1 < kv.length; i += 2) m.put(kv[i], kv[i + 1]);
        return m;
    }

    static void assertSameOrder(List<Map<String, String>> want, List<Map<String, String>> got) {
        assertEquals(want, got);
        for (int i = 0; i < want.size(); i++) assertEquals(new ArrayList<>(want.get(i).keySet()), new ArrayList<>(got.get(i).keySet()));
    }

    @Test
    void compact() {
        assertSameOrder(List.of(rel("type", "PERFORM", "subject", "agent", "object", "refund", "modality", "MAY", "__proto__", "5", "max", "3")),
                Compact.decode("agent MAY refund __proto__=5 max=3"));
        List<Map<String, String>> in = List.of(rel("type", "ship", "subject", "o1", "object", "c1"),
                rel("type", "ship", "subject", "o2", "object", "c2", "__proto__", "7"));
        String text = Compact.encode(in, true, null);
        assertEquals("ship[2] subject object __proto__\n  o1 c1 -\n  o2 c2 7", text);
        assertSameOrder(in, Compact.decode(text));
        assertSameOrder(List.of(rel("type", "ship", "subject", "o1", "object", "c1", "__proto__", "3")),
                Compact.decode("ship[1]: __proto__:int\n  o1 c1 3"));
    }

    @Test
    void wireFields() {
        Map<String, String> f = Wire.splitFields("a=1, __proto__=x, constructor=y");
        assertEquals(List.of("a", "__proto__", "constructor"), new ArrayList<>(f.keySet()));
        assertEquals("x", f.get("__proto__"));
    }
}
