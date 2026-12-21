// SPDX-License-Identifier: Apache-2.0
package amthe;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;

/** Compact Amthe: the same texts, relations and refusals as Python (shared vectors). */
class CompactTest {
    @SuppressWarnings("unchecked")
    static Map<String, Object> vectors() throws Exception {
        return (Map<String, Object>) Json.parse(Files.readString(Path.of("..", "typescript", "test", "compact_vectors.json")));
    }

    @SuppressWarnings("unchecked")
    static List<Map<String, String>> rels(Object o) {
        List<Map<String, String>> out = new ArrayList<>();
        for (Object r : (List<Object>) o) {
            Map<String, String> m = new LinkedHashMap<>();
            ((Map<String, Object>) r).forEach((k, v) -> m.put(k, (String) v));
            out.add(m);
        }
        return out;
    }

    /** Same relations, keys in the same order. */
    static void assertSame(List<Map<String, String>> want, List<Map<String, String>> got, String what) {
        assertEquals(want, got, what);
        for (int i = 0; i < want.size(); i++) assertEquals(new ArrayList<>(want.get(i).keySet()), new ArrayList<>(got.get(i).keySet()), what);
    }

    @Test
    @SuppressWarnings("unchecked")
    void encodingsMatchPython() throws Exception {
        int n = 0;
        for (Object o : (List<Object>) vectors().get("cases")) {
            Map<String, Object> c = (Map<String, Object>) o;
            List<Map<String, String>> rs = rels(c.get("relations"));
            for (String name : List.of("line", "table", "symbols")) {
                String want = (String) c.get(name);
                java.util.function.Supplier<String> f = switch (name) {
                    case "line" -> () -> Compact.encode(rs);
                    case "table" -> () -> Compact.encode(rs, true, null);
                    default -> () -> Compact.encodeSymbols(rs);
                };
                if (want == null) {
                    assertThrows(Compact.CompactException.class, f::get, name + " " + rs);
                    continue;
                }
                String got = f.get();
                assertEquals(want, got, name + " " + rs);
                assertSame(rels(c.get(name + "_decoded")), Compact.decode(got), name + " " + got);
                n++;
            }
        }
        assertTrue(n > 800, "cases: " + n);
    }

    @Test
    @SuppressWarnings("unchecked")
    void decodesHandWrittenTextsAndRefusesTheRest() throws Exception {
        Map<String, Object> v = vectors();
        for (Object o : (List<Object>) v.get("decode")) {
            Map<String, Object> d = (Map<String, Object>) o;
            assertSame(rels(d.get("relations")), Compact.decode((String) d.get("text")), (String) d.get("text"));
        }
        for (Object o : (List<Object>) v.get("errors")) {
            String text = (String) ((Map<String, Object>) o).get("text");
            assertThrows(Compact.CompactException.class, () -> Compact.decode(text), text);
        }
    }

    @Test
    @SuppressWarnings("unchecked")
    void policyMatchesPython() throws Exception {
        Map<String, Object> v = vectors();
        Map<String, Object> p = (Map<String, Object>) v.get("policy");
        Compact.PolicyView view = new Compact.PolicyView();
        view.defaultDecision = (String) p.get("default");
        for (String k : List.of("required", "permitted", "forbidden", "ignored")) {
            List<Map<String, String>> list = p.get(k) == null ? new ArrayList<>() : rels(p.get(k));
            switch (k) {
                case "required" -> view.required = list;
                case "permitted" -> view.permitted = list;
                case "forbidden" -> view.forbidden = list;
                default -> view.ignored = list;
            }
        }
        assertEquals(v.get("policy_compact"), Compact.policyToCompact(view));
        assertEquals(v.get("policy_symbols"), Compact.policyToSymbols(view));
    }
}
