// SPDX-License-Identifier: Apache-2.0
package amthe;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;
import org.junit.jupiter.api.Test;

/** The indented tree: the same text, reading and refusals as Python (shared vectors). */
class TreeIndentedTest {
    @SuppressWarnings("unchecked")
    static Map<String, Object> vectors() throws Exception {
        return (Map<String, Object>) Tree.parseJson(Files.readString(Path.of("..", "typescript", "test", "tree_indented_vectors.json")));
    }

    /** The same value whatever the key order (a read-back puts tables after root fields). */
    @SuppressWarnings("unchecked")
    static Object sorted(Object v) {
        if (v instanceof Map<?, ?> m) {
            Map<String, Object> out = new TreeMap<>();
            ((Map<String, Object>) m).forEach((k, x) -> out.put(k, sorted(x)));
            return out;
        }
        if (v instanceof List<?> l) {
            List<Object> out = new ArrayList<>();
            for (Object x : l) out.add(sorted(x));
            return out;
        }
        return v;
    }

    static String same(Object v) {
        return Tree.pyJson(sorted(v));
    }

    @Test
    @SuppressWarnings("unchecked")
    void documentsMatchPython() throws Exception {
        List<Object> enc = (List<Object>) vectors().get("encode");
        assertTrue(enc.size() >= 20);
        for (Object o : enc) {
            Map<String, Object> c = (Map<String, Object>) o;
            Object data = c.get("data");
            String name = (String) c.get("name");
            String[][] forms = {{"head", "head", ""}, {"end", "end", ""}, {"line", "line", ""}, {"root_lines", "head", "r"}};
            for (String[] f : forms) {
                String got = TreeIndented.encode(data, f[1], !f[2].isEmpty());
                assertEquals(c.get(f[0]), got, name + " " + f[0]);
                assertEquals(same(data), same(TreeIndented.decode(got)), name + " read back " + f[0]);
            }
        }
    }

    @Test
    @SuppressWarnings("unchecked")
    void lenientReadingAndRefusals() throws Exception {
        Map<String, Object> v = vectors();
        for (Object o : (List<Object>) v.get("lenient")) {
            Map<String, Object> c = (Map<String, Object>) o;
            Map<String, Object> opts = (Map<String, Object>) c.getOrDefault("opts", Map.of());
            List<String> warnings = new ArrayList<>();
            Object got = TreeIndented.decode((String) c.get("text"), Boolean.TRUE.equals(opts.get("lenient")), warnings, (List<String>) opts.get("headers"));
            assertEquals(same(c.get("data")), same(got), (String) c.get("name"));
            assertEquals(((Number) c.get("warnings")).intValue(), warnings.size(), c.get("name") + " " + warnings);
        }
        for (Object o : (List<Object>) v.get("errors")) {
            Map<String, Object> c = (Map<String, Object>) o;
            Map<String, Object> opts = (Map<String, Object>) c.getOrDefault("opts", Map.of());
            assertThrows(TreeIndented.TreeIndentedException.class,
                    () -> TreeIndented.decode((String) c.get("text"), Boolean.TRUE.equals(opts.get("lenient")), null, (List<String>) opts.get("headers")),
                    (String) c.get("name"));
        }
    }

    @Test
    void headersOfASample() {
        Object sample = Tree.parseJson("{\"orders\":[{\"id\":\"o1\",\"status\":\"partial\",\"lines\":[{\"item\":\"gpu\",\"qty\":2}]}]}");
        assertEquals(List.of("@orders: id status", "@lines^orders: item qty"), TreeIndented.headers(sample));
    }
}
