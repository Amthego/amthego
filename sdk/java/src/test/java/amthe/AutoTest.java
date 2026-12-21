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

/** Polymorphic Amthe: same choice of form, text, reading and refusals as Python (scripts/make_auto_vectors.py). */
class AutoTest {
    @SuppressWarnings("unchecked")
    static Map<String, Object> vectors() throws Exception {
        return (Map<String, Object>) Tree.parseJson(Files.readString(Path.of("..", "typescript", "test", "auto_vectors.json")));
    }

    static final List<String> ALL = new ArrayList<>();

    static {
        ALL.addAll(Auto.FORMS_RELATIONS);
        ALL.addAll(Auto.FORMS_DOCUMENT);
    }

    @Test
    @SuppressWarnings("unchecked")
    void candidatesAndKind() throws Exception {
        List<String> failures = new ArrayList<>();
        int k = 0;
        for (Object o : (List<Object>) vectors().get("docs")) {
            Map<String, Object> e = (Map<String, Object>) o;
            Map<String, String> got = Auto.candidates(e.get("data"), ALL);
            if (!got.equals(e.get("candidates"))) failures.add("document " + k + ": " + got.keySet() + " vs " + ((Map<String, Object>) e.get("candidates")).keySet());
            String kind = Auto.dataKind(e.get("data"));
            if (!kind.equals(e.get("kind"))) failures.add("document " + k + ": kind " + kind + ", Python " + e.get("kind"));
            k++;
        }
        FormesTest.report(failures);
    }

    @Test
    @SuppressWarnings("unchecked")
    void choice() throws Exception {
        List<String> failures = new ArrayList<>();
        int n = 0, k = 0;
        for (Object o : (List<Object>) vectors().get("docs")) {
            Map<String, Object> e = (Map<String, Object>) o;
            for (Map.Entry<String, Object> a : ((Map<String, Object>) e.get("auto")).entrySet()) {
                String task = a.getKey().equals("None") ? null : a.getKey();
                Map<String, Object> want = (Map<String, Object>) a.getValue();
                String name = "document " + k + " task " + a.getKey();
                if (want.containsKey("error")) {
                    try {
                        Auto.chooseFormat(e.get("data"), task, null);
                        failures.add(name + ": chosen, Python refuses");
                    } catch (Compact.CompactException ex) {
                        // refused, as in Python
                    }
                    continue;
                }
                Auto.Choice c = Auto.chooseFormat(e.get("data"), task, null);
                if (!c.form().equals(want.get("form")) || !c.text().equals(want.get("text"))) {
                    failures.add(name + ": " + c.form() + " " + c.text() + ", Python " + want.get("form") + " " + want.get("text"));
                    continue;
                }
                Map<String, Object> tokens = (Map<String, Object>) want.get("tokens");
                Map<String, Object> mine = new LinkedHashMap<>();
                c.detail().tokens().forEach((f, t) -> mine.put(f, (long) t));
                if (!Formes.pyEq(mine, tokens)) failures.add(name + ": tokens " + mine + ", Python " + tokens);
                Map<String, Object> rates = new LinkedHashMap<>(c.detail().reliability());
                if (!Formes.pyEq(rates, want.get("fiabilite"))) failures.add(name + ": reliability " + rates + ", Python " + want.get("fiabilite"));
                if (!Auto.encodeAuto(e.get("data"), task, null).equals("#amthe " + c.form() + "\n" + c.text())) failures.add(name + ": encodeAuto");
                n++;
            }
            k++;
        }
        FormesTest.report(failures);
        assertTrue(n > 1000, n + " choices only");
    }

    @Test
    @SuppressWarnings("unchecked")
    void decodeAuto() throws Exception {
        List<String> failures = new ArrayList<>();
        int k = 0;
        for (Object o : (List<Object>) vectors().get("decode")) {
            Map<String, Object> d = (Map<String, Object>) o;
            String text = (String) d.get("text");
            FormesTest.expect("text " + k++ + " " + Tree.pyJson(text.length() > 80 ? text.substring(0, 80) : text), () -> Auto.decodeAuto(text), d, failures);
        }
        FormesTest.report(failures);
    }

    @Test
    void portedForms() {
        Object doc = Tree.parseJson("{\"nom\":\"Ada\",\"__proto__\":{\"x\":1},\"constructor\":\"c\",\"liste\":[1,{\"a\":\"b c\"},[2]],\"texte\":\"l1\\nl2\",\"vide\":{},\"?\":null}");
        assertEquals(Formes.J(doc), Formes.J(Auto.decodeStrict(Auto.encodeStrict(doc))));
        assertEquals(Formes.J(doc), Formes.J(Auto.decodeObjects(Auto.encodeObjects(doc))));
        Object tree = Tree.parseJson("{\"orders\":[{\"id\":\"o1\",\"total\":5,\"lines\":[{\"qty\":1},{\"qty\":2}]}]}");
        assertEquals("orders[1]#: total\n  o1 5\nlines[2]^: qty\n  o1 1\n  o1 2", Auto.encodeTree(tree));
        assertEquals(Formes.J(tree), Formes.J(Auto.decodeTree(Auto.encodeTree(tree))));
        List<Object> rels = List.of(new LinkedHashMap<>(Map.of("type", "ROLE")));
        assertEquals("RELATION [type=ROLE]", Auto.encodeFull(rels));
        Map<String, Object> r = new LinkedHashMap<>();
        r.put("type", "ROLE");
        r.put("subject", "a");
        r.put("object", "x, y");
        assertEquals("RELATION [type=ROLE, subject=a, object=\"x, y\"]", Auto.encodeFull(List.of(r)));
        assertEquals(Formes.J(List.of(r)), Formes.J(Auto.decodeFull(Auto.encodeFull(List.of(r)))));
        assertEquals(11, Auto.estimateTokens("agent_a !wipe_db >100"));
        assertThrows(Compact.CompactException.class, () -> Auto.chooseFormat(Map.of("a", "1"), "parler", null));
        assertThrows(Compact.CompactException.class, () -> Auto.decodeAuto("#amthe inconnue\nx"));
        assertEquals("{}", Formes.J(Auto.decodeTree("a[1]#^: v\n  x x 1")));
    }
}
