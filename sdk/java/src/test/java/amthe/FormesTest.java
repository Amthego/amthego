// SPDX-License-Identifier: Apache-2.0
package amthe;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.junit.jupiter.api.Assertions.fail;

import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.function.Supplier;
import org.junit.jupiter.api.Test;

/** The specialised forms: same text, reading and refusals as Python (scripts/make_formes_vectors.py). */
class FormesTest {
    @SuppressWarnings("unchecked")
    static Map<String, Object> vectors() throws Exception {
        return (Map<String, Object>) Tree.parseJson(Files.readString(Path.of("..", "typescript", "test", "formes_vectors.json")));
    }

    /** Checks a reading against Python's: {"json": ...} or {"error": true}. */
    static void expect(String name, Supplier<Object> fn, Map<String, Object> want, List<String> failures) {
        if (want.containsKey("error")) {
            try {
                Object got = fn.get();
                failures.add(name + ": read " + Formes.J(got) + ", Python refuses");
            } catch (Compact.CompactException e) {
                // refused, as in Python
            } catch (RuntimeException e) {
                failures.add(name + ": " + e + " instead of CompactException");
            }
            return;
        }
        try {
            String got = Formes.J(fn.get());
            if (!got.equals(want.get("json"))) failures.add(name + ": read " + got + ", Python reads " + want.get("json"));
        } catch (RuntimeException e) {
            failures.add(name + ": refused (" + e + "), Python reads " + want.get("json"));
        }
    }

    static void report(List<String> failures) {
        if (!failures.isEmpty()) fail(failures.size() + " differences, first: " + String.join("\n", failures.subList(0, Math.min(5, failures.size()))));
    }

    @Test
    @SuppressWarnings("unchecked")
    void encodeAndReadBack() throws Exception {
        List<String> failures = new ArrayList<>();
        int n = 0, k = 0;
        for (Object o : (List<Object>) vectors().get("encode")) {
            Map<String, Object> e = (Map<String, Object>) o;
            Object data = e.get("data");
            for (Map.Entry<String, Object> f : ((Map<String, Object>) e.get("forms")).entrySet()) {
                String name = "document " + k + " " + f.getKey();
                if (f.getValue() == null) {
                    try {
                        failures.add(name + ": wrote " + Formes.encode(f.getKey(), data) + ", Python refuses");
                    } catch (Compact.CompactException ex) {
                        // refused, as in Python
                    } catch (RuntimeException ex) {
                        failures.add(name + ": " + ex + " instead of CompactException");
                    }
                    continue;
                }
                Map<String, Object> want = (Map<String, Object>) f.getValue();
                String text;
                try {
                    text = Formes.encode(f.getKey(), data);
                } catch (RuntimeException ex) {
                    failures.add(name + ": refused (" + ex + ")");
                    continue;
                }
                if (!text.equals(want.get("text"))) {
                    failures.add(name + ":\n got " + text + "\nwant " + want.get("text"));
                    continue;
                }
                expect(name + " read back", () -> Formes.decode(f.getKey(), text), want, failures);
                n++;
            }
            k++;
        }
        report(failures);
        assertTrue(n > 1000, n + " encodings only");
    }

    @Test
    @SuppressWarnings("unchecked")
    void damagedAndHandWrittenTexts() throws Exception {
        List<String> failures = new ArrayList<>();
        int k = 0;
        for (Object o : (List<Object>) vectors().get("decode")) {
            Map<String, Object> d = (Map<String, Object>) o;
            String form = (String) d.get("form"), text = (String) d.get("text");
            expect("text " + k++ + " (" + form + ") " + Tree.pyJson(text), () -> Formes.decode(form, text), d, failures);
        }
        report(failures);
    }

    @Test
    @SuppressWarnings("unchecked")
    void diffAndApply() throws Exception {
        List<String> failures = new ArrayList<>();
        Map<String, Object> v = vectors();
        int k = 0;
        for (Object o : (List<Object>) v.get("diff")) {
            Map<String, Object> d = (Map<String, Object>) o;
            List<Object> ops = Formes.diff(d.get("old"), d.get("new"));
            if (!Formes.J(ops).equals(d.get("ops"))) failures.add("pair " + k + ": diff " + Formes.J(ops) + ", Python " + d.get("ops"));
            else {
                String got = Formes.J(Formes.apply(d.get("old"), ops));
                if (!got.equals(d.get("result"))) failures.add("pair " + k + ": apply " + got + ", Python " + d.get("result"));
            }
            k++;
        }
        k = 0;
        for (Object o : (List<Object>) v.get("apply")) {
            Map<String, Object> a = (Map<String, Object>) o;
            expect("list " + k++ + " " + Formes.J(a.get("ops")), () -> Formes.apply(a.get("doc"), (List<Object>) a.get("ops")), a, failures);
        }
        report(failures);
    }

    @Test
    void applyKeepsTheDocument() {
        Map<String, Object> doc = new LinkedHashMap<>();
        doc.put("a", new ArrayList<>(List.of(1L, 2L)));
        Object out = Formes.apply(doc, List.of(Map.of("op", "add", "path", "/a/-", "value", 3L)));
        assertEquals("{\"a\":[1,2]}", Formes.J(doc));
        assertEquals("{\"a\":[1,2,3]}", Formes.J(out));
        assertEquals("@conversation\n#user\n\\#titre\nligne",
                Formes.encode("conversation", List.of(Map.of("role", "user", "content", "#titre\nligne"))));
        assertThrows(Compact.CompactException.class, () -> Formes.decode("appels", "@appel\nf(a=1, a=2)"));
    }
}
