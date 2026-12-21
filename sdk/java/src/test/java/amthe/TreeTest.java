// SPDX-License-Identifier: Apache-2.0
package amthe;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;

import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;

/** Trees: the same relations, hash and read-back as Python (shared vectors). */
class TreeTest {
    static String vectorsText() throws Exception {
        return Files.readString(Path.of("..", "typescript", "test", "tree_vectors.json"));
    }

    @Test
    @SuppressWarnings("unchecked")
    void treesMatchPython() throws Exception {
        List<Object> vs = (List<Object>) Tree.parseJson(vectorsText());
        for (Object o : vs) {
            Map<String, Object> v = (Map<String, Object>) o;
            String id = (String) v.get("tree_id");
            Map<String, Object> opts = (Map<String, Object>) v.get("opts");
            List<Map<String, String>> rels = Tree.toRelations(v.get("data"), id, (String) opts.get("source"), (String) opts.get("nonce"));
            List<Map<String, String>> want = CompactTest.rels(v.get("relations"));
            CompactTest.assertSame(want, rels, id);
            assertEquals(v.get("hash"), Tree.hash(rels, id), id);
            assertEquals(Tree.pyJson(v.get("data")), Tree.pyJson(Tree.fromRelations(want, id)), id);
        }
    }

    @Test
    @SuppressWarnings("unchecked")
    void incompleteTreesAndBadNamesAreRefused() throws Exception {
        Map<String, Object> v = (Map<String, Object>) ((List<Object>) Tree.parseJson(vectorsText())).get(0);
        List<Map<String, String>> missing = new ArrayList<>();
        for (Map<String, String> r : CompactTest.rels(v.get("relations"))) if (!"o2.0".equals(r.get("subject"))) missing.add(r);
        assertThrows(Tree.TreeException.class, () -> Tree.fromRelations(missing, (String) v.get("tree_id")));
        Map<String, Object> bad = new LinkedHashMap<>();
        bad.put("bad name", List.of(Map.of("a", 1)));
        bad.put("x y", 1);
        assertThrows(Tree.TreeException.class, () -> Tree.toRelations(bad, "t"));
        assertThrows(Tree.TreeException.class, () -> Tree.toRelations(Map.of("a", 1), "bad id"));
    }

    @Test
    void floatsAreWrittenAsPythonWritesThem() {
        Map<Double, String> cases = Map.of(12.5, "12.5", 100.0, "100.0", 1e16, "1e+16", 1e-5, "1e-05", 0.0001, "0.0001",
                1234567.0, "1234567.0", -2.75, "-2.75", 0.1, "0.1", 1.5e300, "1.5e+300");
        cases.forEach((f, want) -> assertEquals(want, Tree.pyFloat(f), String.valueOf(f)));
    }
}
