// SPDX-License-Identifier: Apache-2.0
package amthe;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.function.Function;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Polymorphic Amthe: an exact port of {@code choose_format}, {@code encode_auto} and
 * {@code decode_auto} ({@code sdk/python/amthe_compact.py}, and the TypeScript and Go SDKs),
 * with the forms the Java SDK still lacked:
 *
 * <ul>
 *   <li>complet: {@code RELATION [type=..., ...]}, the server's wire format
 *   <li>arbre_ids: {@code list[N]#^:} with parent ids (documents, older form)
 *   <li>objets: {@code key: value}, indented, no JSON (irregular data)
 *   <li>strict: {@code key: value}, JSON values (the form models write best)
 * </ul>
 *
 * <p>Polymorphic Amthe tries every form able to represent the data, keeps those that read back
 * identical and takes the cheapest in tokens (or the most reliable measured when a model reads or
 * writes). The text starts with {@code #amthe <form>}. Same text and same reading as Python:
 * tested against {@code sdk/typescript/test/auto_vectors.json}. Errors are {@link
 * Compact.CompactException}.
 */
public final class Auto {
    private Auto() {}

    private static final String SP = Compact.SP;
    private static final Pattern BLOCK = Pattern.compile("([A-Z_][A-Za-z0-9_]*)[" + SP + "]*\\[([^\\n]*)\\][" + SP + "]*");
    private static final Pattern TREE_HEAD = Pattern.compile("([A-Za-z_][A-Za-z0-9_.]*)\\[(\\d+)\\](#?)(\\^?):((?:[" + SP + "]+[^" + SP + "]+)*)[" + SP + "]*");
    private static final Pattern NUMLIKE = Pattern.compile("[+-]?\\d+(?:\\.\\d+)?(?:[eE][+-]?\\d+)?");
    private static final Pattern LEAD_ZERO = Pattern.compile("^[+-]?0\\d");
    private static final Pattern TREE_Q = Pattern.compile("[" + SP + "\"#]");
    private static final Pattern WORDS = Pattern.compile("[" + SP + "]+");
    private static final Pattern IBLOCK = Pattern.compile("\\|(\\d+)");
    private static final Pattern KEY_SEP = Pattern.compile("^([^\\n]*?):(?: |$)");
    private static final Pattern QUOTED_FIELD = Pattern.compile("^\"(?:[^\"\\\\]|\\\\[^\\n])*\":");
    private static final Pattern BARE_FIELD = Pattern.compile("^[^ ][^\\n]*?:(?: |$)");
    private static final Pattern TOKEN = Pattern.compile(" ?[A-Za-z]+| ?\\p{Nd}{1,3}|[^" + SP + "A-Za-z\\p{Nd}]+|[" + SP + "]+");
    private static final Pattern HEADER = Pattern.compile("^[" + SP + "]*#amthe ([\\p{L}\\p{N}_]+)\\n");
    private static final Set<String> RELATION_BLOCKS = Set.of("RELATION", "VERIFICATION", "EMERGENCE_REPORT", "SEMANTIC_WARNING", "POLICY_RULE",
            "POLICY_IGNORED", "APPROVAL", "AGENT", "SIMULATION", "APPROVER", "PAIR", "VOTE", "CONFIRM");

    private static Compact.CompactException err(String m) {
        return new Compact.CompactException(m);
    }

    private static String js(String s) {
        return Tree.pyJson(s);
    }

    @SuppressWarnings("unchecked")
    private static Map<String, Object> obj(Object v) {
        return v instanceof Map<?, ?> m ? (Map<String, Object>) m : null;
    }

    @SuppressWarnings("unchecked")
    private static List<Object> list(Object v) {
        return v instanceof List<?> l ? (List<Object>) l : null;
    }

    /** Python's str() of a value read back. */
    private static String pyStr(Object v) {
        if (v == null) return "None";
        if (v instanceof Boolean x) return x ? "True" : "False";
        if (v instanceof String s) return s;
        return Formes.J(v);
    }

    private static boolean finite(Object v) {
        if (v instanceof Double || v instanceof Float) {
            double d = ((Number) v).doubleValue();
            return !Double.isNaN(d) && !Double.isInfinite(d);
        }
        List<Object> l = list(v);
        if (l != null) {
            for (Object e : l) if (!finite(e)) return false;
            return true;
        }
        Map<String, Object> o = obj(v);
        if (o != null) for (Object e : o.values()) if (!finite(e)) return false;
        return true;
    }

    private static <A, R> Function<A, R> guarded(Function<A, R> fn) {
        return a -> {
            try {
                return fn.apply(a);
            } catch (TreeIndented.TreeIndentedException | Tree.TreeException | NumberFormatException e) {
                throw err(e.getMessage());
            }
        };
    }

    // ------------------------------------------------------------ complet

    private static String quoteIfNeeded(String v) {
        return v.contains(",") || v.contains("]") ? "\"" + v.replace("\"", "\\\"") + "\"" : v;
    }

    /** Relations as {@code RELATION [key=value, ...]} blocks, the server's wire format. */
    public static String encodeFull(Object rels) {
        List<Object> l = list(rels);
        if (l == null) throw err("complet : liste de relations attendue");
        StringBuilder b = new StringBuilder();
        for (Object r : l) {
            Map<String, Object> o = obj(r);
            if (o == null) throw err("complet : chaque relation est un objet");
            List<String> parts = new ArrayList<>();
            for (Map.Entry<String, Object> e : o.entrySet()) {
                if (e.getValue() == null) continue;
                if (!(e.getValue() instanceof String s)) throw err("complet : valeur texte attendue pour " + js(e.getKey()));
                parts.add(e.getKey() + "=" + quoteIfNeeded(s));
            }
            b.append("RELATION [").append(String.join(", ", parts)).append("]\n");
        }
        return b.toString().replaceAll("\\n+$", "");
    }

    private static List<String> splitTopLevel(String value) {
        List<String> parts = new ArrayList<>();
        StringBuilder cur = new StringBuilder();
        boolean in = false;
        for (int i = 0; i < value.length(); i++) {
            char c = value.charAt(i);
            if (c == '"') {
                in = !in;
                cur.append(c);
            } else if (c == ',' && !in) {
                parts.add(Compact.trim(cur.toString()));
                cur.setLength(0);
            } else cur.append(c);
        }
        if (cur.length() > 0) parts.add(Compact.trim(cur.toString()));
        parts.removeIf(String::isEmpty);
        return parts;
    }

    /** The relations of a wire-format text (the inverse of {@link #encodeFull}). */
    public static List<Object> decodeFull(String text) {
        List<Object> rels = new ArrayList<>();
        for (String line0 : Compact.splitLines(text)) {
            String line = Compact.trim(line0);
            if (line.isEmpty() || line.startsWith("#!") || line.equals("---END---")) continue;
            Matcher m = BLOCK.matcher(line);
            if (!m.matches() || !RELATION_BLOCKS.contains(m.group(1))) continue;
            Map<String, Object> r = new LinkedHashMap<>();
            for (String part : splitTopLevel(m.group(2))) {
                int at = part.indexOf('=');
                if (at < 0) continue;
                String key = Compact.trim(part.substring(0, at));
                String val = Compact.trim(part.substring(at + 1));
                if (val.length() >= 2 && val.startsWith("\"") && val.endsWith("\"")) val = val.substring(1, val.length() - 1);
                if (!key.equals("block")) r.put(key, val);
            }
            rels.add(r);
        }
        return rels;
    }

    // ------------------------------------------------------------ arbre_ids

    private static String treeCell(Object v) {
        if (v == null) return "null";
        if (v instanceof Boolean b) return b ? "true" : "false";
        if (v instanceof Number) {
            if (!finite(v)) throw err("nombre non representable en JSON : " + v);
            return Tree.numText(v);
        }
        if (v instanceof List || v instanceof Map) {
            if (!finite(v)) throw err("nombre non representable en JSON");
            return Compact.quote(Formes.J(v)) + "~";
        }
        String s = (String) v;
        if (List.of("", "-", "null", "true", "false").contains(s) || NUMLIKE.matcher(s).matches() || TREE_Q.matcher(s).find() || s.endsWith("~")) {
            return Compact.quote(s);
        }
        return s;
    }

    private static Object treeValue(String[] w) {
        String text = w[0];
        if (w[1] != null) return text;
        if (text.endsWith("~") && text.length() > 1) {
            try {
                return Formes.loads(text.substring(0, text.length() - 1));
            } catch (RuntimeException e) {
                throw err("valeur JSON illisible : " + js(text));
            }
        }
        if (text.equals("null")) return null;
        if (text.equals("true") || text.equals("false")) return text.equals("true");
        if (NUMLIKE.matcher(text).matches()) {
            if (LEAD_ZERO.matcher(text).find()) return text;
            if (text.charAt(0) == '+') throw err("nombre illisible : " + js(text));
            return Tree.parseJson(text);
        }
        return text;
    }

    @SuppressWarnings("unchecked")
    private static List<Map.Entry<String, List<Map<String, Object>>>> childLists(Map<String, Object> o) {
        List<Map.Entry<String, List<Map<String, Object>>>> out = new ArrayList<>();
        for (Map.Entry<String, Object> e : o.entrySet()) {
            if (e.getValue() instanceof List<?> l && !l.isEmpty() && l.stream().allMatch(x -> x instanceof Map)) {
                out.add(Map.entry(e.getKey(), (List<Map<String, Object>>) l));
            }
        }
        return out;
    }

    private record Row(Map<String, Object> o, String parent) {}

    /** A tree {list: [objects...]} as "list[N]#^: columns" sections (the arbre_ids form). */
    public static String encodeTree(Object data) {
        Map<String, Object> root = obj(data);
        if (root == null || !root.values().stream().allMatch(v -> v instanceof List)) throw err("encodeTree attend {nom: [objets]} a la racine");
        List<String> order = new ArrayList<>();
        Map<String, Boolean> ownId = new HashMap<>(), nested = new HashMap<>();
        Map<String, List<String>> cols = new HashMap<>();
        for (Map.Entry<String, Object> e : root.entrySet()) shape(e.getKey(), list(e.getValue()), false, order, ownId, nested, cols);
        Map<String, List<Row>> rows = new HashMap<>();
        for (String k : order) rows.put(k, new ArrayList<>());
        for (Map.Entry<String, Object> e : root.entrySet()) assign(e.getKey(), list(e.getValue()), null, ownId, rows);
        List<String> lines = new ArrayList<>();
        for (String key : order) {
            boolean isOwn = ownId.get(key), isNested = nested.get(key);
            List<String> c = new ArrayList<>();
            for (String x : cols.get(key)) if (!(isOwn && x.equals("id"))) c.add(x);
            List<Row> rs = rows.get(key);
            StringBuilder head = new StringBuilder(key + "[" + rs.size() + "]" + (isOwn ? "#" : "") + (isNested ? "^" : "") + ":");
            for (String x : c) head.append(' ').append(x);
            lines.add(head.toString());
            for (Row r : rs) {
                List<String> cells = new ArrayList<>();
                if (isOwn) cells.add(treeCell(r.o.get("id")));
                if (isNested) cells.add(r.parent != null ? treeCell(r.parent) : "\"\"");
                for (String x : c) cells.add(r.o.containsKey(x) ? treeCell(r.o.get(x)) : "-");
                lines.add("  " + String.join(" ", cells));
            }
        }
        return String.join("\n", lines);
    }

    private static void shape(String key, List<Object> objs, boolean isNested, List<String> order, Map<String, Boolean> ownId, Map<String, Boolean> nested,
            Map<String, List<String>> cols) {
        if (!ownId.containsKey(key)) {
            order.add(key);
            ownId.put(key, true);
            nested.put(key, false);
            cols.put(key, new ArrayList<>());
        }
        nested.put(key, nested.get(key) || isNested);
        for (Object x : objs) {
            Map<String, Object> o = obj(x);
            if (o == null) throw err(key + " : une liste d'objets est attendue");
            if (!(o.get("id") instanceof String id && !id.isEmpty() && !id.contains("."))) ownId.put(key, false);
            List<Map.Entry<String, List<Map<String, Object>>>> kids = childLists(o);
            Set<String> kidKeys = new java.util.HashSet<>();
            for (var k : kids) kidKeys.add(k.getKey());
            List<String> c = cols.get(key);
            for (String k : o.keySet()) if (!kidKeys.contains(k) && !c.contains(k)) c.add(k);
            for (var k : kids) shape(k.getKey(), new ArrayList<>(k.getValue()), true, order, ownId, nested, cols);
        }
    }

    private static void assign(String key, List<Object> objs, String parent, Map<String, Boolean> ownId, Map<String, List<Row>> rows) {
        for (int i = 0; i < objs.size(); i++) {
            Map<String, Object> o = obj(objs.get(i));
            String oid = ownId.get(key) ? (String) o.get("id") : parent != null ? parent + "." + i : String.valueOf(i);
            rows.get(key).add(new Row(o, parent));
            for (var k : childLists(o)) assign(k.getKey(), new ArrayList<>(k.getValue()), oid, ownId, rows);
        }
    }

    private record Sec(String key, int n, boolean own, boolean nested, List<String> cols, List<Map.Entry<Integer, List<String[]>>> rows) {}

    private record Link(String key, Map<String, Object> obj, String parent, int n) {}

    /** Reads {@link #encodeTree}'s text back; a wrong line, line count or parent is refused. */
    public static Object decodeTree(String text) {
        return guarded(Auto::decodeTree0).apply(text);
    }

    private static Object decodeTree0(String text) {
        List<Sec> sections = new ArrayList<>();
        Sec cur = null;
        List<String> all = Compact.splitLines(text);
        for (int idx = 0; idx < all.size(); idx++) {
            String line = all.get(idx);
            int n = idx + 1;
            if (Compact.trim(line).isEmpty()) continue;
            if (!Compact.isSpace(line.codePointAt(0))) {
                Matcher m = TREE_HEAD.matcher(Compact.trim(line));
                if (!m.matches()) throw err("line " + n + ": section header expected: " + js(line));
                List<String> cs = new ArrayList<>();
                for (String x : WORDS.split(m.group(5))) if (!x.isEmpty()) cs.add(x);
                cur = new Sec(m.group(1), Integer.parseInt(m.group(2)), !m.group(3).isEmpty(), !m.group(4).isEmpty(), cs, new ArrayList<>());
                sections.add(cur);
                continue;
            }
            if (cur == null) throw err("line " + n + ": data line outside a section");
            cur.rows.add(Map.entry(n, TreeIndented.words(line)));
        }
        Map<String, Map<String, Object>> nodes = new HashMap<>();
        List<Link> links = new ArrayList<>();
        Map<String, Object> root = new LinkedHashMap<>();
        for (Sec sec : sections) {
            if (sec.rows.size() != sec.n) throw err(sec.key + "[" + sec.n + "] announced, " + sec.rows.size() + " line(s) written");
            int width = sec.cols.size() + (sec.own ? 1 : 0) + (sec.nested ? 1 : 0);
            Map<String, Integer> pos = new HashMap<>();
            for (Map.Entry<Integer, List<String[]>> row : sec.rows) {
                int n = row.getKey();
                List<String[]> words = row.getValue();
                if (words.size() != width) throw err("line " + n + ": " + sec.key + " expects " + width + " values, " + words.size() + " read");
                int i = 0;
                Map<String, Object> o = new LinkedHashMap<>();
                String parent = null;
                if (sec.own) {
                    o.put("id", treeValue(words.get(0)));
                    i = 1;
                }
                if (sec.nested) {
                    String[] w = words.get(i);
                    if (!(w[0].isEmpty() && w[1] != null)) parent = pyStr(treeValue(w));
                    i += 1;
                }
                for (int k = 0; k < sec.cols.size(); k++) {
                    String[] w = words.get(i + k);
                    if (!(w[0].equals("-") && w[1] == null)) o.put(sec.cols.get(k), treeValue(w));
                }
                String pk = parent == null ? "\u0000root" : parent;
                int k = pos.getOrDefault(pk, 0);
                pos.put(pk, k + 1);
                String oid = sec.own ? pyStr(o.get("id")) : parent != null ? parent + "." + k : String.valueOf(k);
                if (nodes.containsKey(oid)) throw err("line " + n + ": duplicate id " + js(oid));
                nodes.put(oid, o);
                links.add(new Link(sec.key, o, parent, n));
            }
        }
        for (Link l : links) {
            if (l.parent == null) append(root, l.key, l.obj);
            else if (nodes.containsKey(l.parent)) append(nodes.get(l.parent), l.key, l.obj);
            else throw err("line " + l.n + ": unknown parent " + js(l.parent));
        }
        return root;
    }

    private static void append(Map<String, Object> o, String key, Map<String, Object> kid) {
        if (!o.containsKey(key)) {
            List<Object> l = new ArrayList<>();
            l.add(kid);
            o.put(key, l);
            return;
        }
        List<Object> l = list(o.get(key));
        if (l == null) throw err(key + " : une liste est attendue");
        l.add(kid);
    }

    // ------------------------------------------------------------ objets / strict

    private static String okey(String k) {
        if (k.isEmpty() || k.contains(": ") || k.contains("\n") || k.contains("\r") || k.endsWith(":") || "-\"?= \t".indexOf(k.charAt(0)) >= 0
                || " \t".indexOf(k.charAt(k.length() - 1)) >= 0 || k.contains("#")) return js(k);
        return k;
    }

    private static String osimple(Object v) {
        Map<String, Object> o = obj(v);
        if (o != null) return o.isEmpty() ? "{}" : TreeIndented.isUnknown(v) ? TreeIndented.inline(v) : null;
        List<Object> l = list(v);
        if (l != null) {
            if (l.isEmpty()) return "[]";
            for (Object x : l) if (TreeIndented.scalarOut(x) == null && !(x instanceof String)) return null;
            return TreeIndented.inline(v);
        }
        return null;
    }

    private static boolean container(Object v) {
        return v instanceof Map || v instanceof List;
    }

    private static final class ObjWriter {
        final boolean json;
        final List<String> lines = new ArrayList<>();

        ObjWriter(boolean json) {
            this.json = json;
        }

        @SuppressWarnings("unchecked")
        String dumps(Object v) {
            if (!finite(v)) throw err("nombre non representable en JSON");
            if (TreeIndented.isUnknown(v)) {
                Map<String, Object> d = (Map<String, Object>) ((Map<String, Object>) v).get(TreeIndented.UNKNOWN);
                return "?" + (d.isEmpty() ? "" : Formes.J(d));
            }
            return Formes.J(v);
        }

        String scalarCell(Object v, String ind, List<String> extra) {
            if (!finite(v)) throw err("nombre non representable en JSON");
            if (json) return dumps(v);
            List<List<String>> blocks = new ArrayList<>();
            String c = TreeIndented.cell(v, blocks);
            for (List<String> part : blocks) for (String t : part) extra.add(ind + "  " + (t.isEmpty() ? "|" : "| " + t));
            return c;
        }

        String simpleOf(Object v) {
            if (json) {
                Map<String, Object> o = obj(v);
                if (o != null && !o.isEmpty() && !TreeIndented.isUnknown(v)) return null;
                List<Object> l = list(v);
                if (l != null && !l.isEmpty()) for (Object x : l) if (container(x)) return null;
                return container(v) ? dumps(v) : null;
            }
            if (container(v) && !finite(v)) throw err("nombre non representable en JSON");
            return osimple(v);
        }

        void field(String k, Object v, String ind) {
            String simple = simpleOf(v);
            if (simple != null) {
                lines.add(ind + okey(k) + ": " + simple);
            } else if (obj(v) != null) {
                lines.add(ind + okey(k) + ":");
                writeObj(obj(v), ind + "  ");
            } else if (list(v) != null) {
                lines.add(ind + okey(k) + ":");
                items(list(v), ind + "  ");
            } else {
                List<String> extra = new ArrayList<>();
                String c = scalarCell(v, ind, extra);
                lines.add(ind + okey(k) + ": " + c);
                lines.addAll(extra);
            }
        }

        void writeObj(Map<String, Object> o, String ind) {
            for (Map.Entry<String, Object> e : o.entrySet()) field(e.getKey(), e.getValue(), ind);
        }

        void items(List<Object> seq, String ind) {
            for (Object x : seq) {
                Map<String, Object> o = Auto.obj(x);
                if (o != null && !o.isEmpty() && !TreeIndented.isUnknown(x)) {
                    boolean first = true;
                    for (Map.Entry<String, Object> e : o.entrySet()) {
                        if (first) {
                            int before = lines.size();
                            field(e.getKey(), e.getValue(), ind + "  ");
                            lines.set(before, ind + "- " + lines.get(before).substring(ind.length() + 2));
                            first = false;
                        } else field(e.getKey(), e.getValue(), ind + "  ");
                    }
                } else if (list(x) != null && !list(x).isEmpty() && simpleOf(x) == null) {
                    lines.add(ind + "-");
                    items(list(x), ind + "  ");
                } else {
                    String simple = container(x) ? simpleOf(x) : null;
                    if (simple != null) lines.add(ind + "- " + simple);
                    else {
                        List<String> extra = new ArrayList<>();
                        String c = scalarCell(x, ind, extra);
                        lines.add(ind + "- " + c);
                        lines.addAll(extra);
                    }
                }
            }
        }

        String write(Object data) {
            Map<String, Object> o = obj(data);
            List<Object> l = list(data);
            if (o != null && !o.isEmpty() && !(json && TreeIndented.isUnknown(data))) writeObj(o, "");
            else if (l != null && !l.isEmpty() && simpleOf(data) == null) items(l, "");
            else {
                String simple = container(data) ? simpleOf(data) : null;
                if (simple == null && !finite(data)) throw err("nombre non representable en JSON");
                return "= " + (simple != null ? simple : json ? dumps(data) : TreeIndented.inline(data));
            }
            return String.join("\n", lines);
        }
    }

    private static int indent(String ln) {
        int i = 0;
        while (i < ln.length() && ln.charAt(i) == ' ') i++;
        return i;
    }

    private static String lstrip(String ln) {
        return ln.substring(indent(ln));
    }

    private static String head60(String s) {
        return s.length() > 60 ? s.substring(0, 60) : s;
    }

    private static final class ObjReader {
        final boolean json;
        final String[] lines;
        int pos = 0;

        ObjReader(String text, boolean json) {
            this.lines = text.split("\n", -1);
            this.json = json;
        }

        Object valueOf(String raw0, int n) {
            String raw = Compact.trim(raw0);
            if (!raw.isEmpty() && "[{".indexOf(raw.charAt(0)) >= 0 && !json) raw = String.join("", TreeIndented.rawTokens(raw));
            if (json) {
                if (raw.startsWith("?")) {
                    Object details;
                    try {
                        details = Compact.trim(raw.substring(1)).isEmpty() ? new LinkedHashMap<String, Object>() : Formes.loads(raw.substring(1));
                    } catch (RuntimeException e) {
                        throw err("line " + n + ": unreadable unknown value: " + js(head60(raw)) + " (" + e.getMessage() + ")");
                    }
                    if (obj(details) == null) throw err("line " + n + ": details of an unknown value: JSON object expected");
                    return TreeIndented.unknown(obj(details));
                }
                if (!IBLOCK.matcher(raw).matches()) {
                    try {
                        return Formes.loads(raw);
                    } catch (RuntimeException e) {
                        throw err("line " + n + ": JSON value expected: " + js(head60(raw)) + " (" + e.getMessage() + ")");
                    }
                }
            }
            if (!raw.isEmpty() && "\"[{?|".indexOf(raw.charAt(0)) < 0 && TreeIndented.rawTokens(raw).size() > 1) return raw;
            if (raw.isEmpty()) return "";
            TreeIndented.Cell c = TreeIndented.cellIn(raw);
            if (c.block() < 0) return c.value();
            List<String> part = new ArrayList<>();
            for (int b = 0; b < c.block(); b++) {
                if (pos >= lines.length) throw err("line " + n + ": incomplete '|' block");
                String body = lstrip(lines[pos]);
                if (body.equals("|")) part.add("");
                else if (body.startsWith("| ")) part.add(body.substring(2));
                else throw err("line " + (pos + 1) + ": '|' block line expected");
                pos++;
            }
            return String.join("\n", part);
        }

        String[] splitKey(String body, int n) {
            if (body.startsWith("\"")) {
                int[] cps = body.codePoints().toArray();
                TreeIndented.Parsed p = TreeIndented.parseInline(cps, 0);
                if (!(p.value() instanceof String key) || p.end() >= cps.length || cps[p.end()] != ':') throw err("line " + n + ": 'key: value' expected");
                return new String[] {key, new String(cps, p.end() + 1, cps.length - p.end() - 1)};
            }
            Matcher m = KEY_SEP.matcher(body);
            if (!m.find() || m.group(1).isEmpty() || "-\"?= \t".indexOf(m.group(1).charAt(0)) >= 0) throw err("line " + n + ": 'key: value' expected: " + js(body));
            return new String[] {m.group(1), body.substring(m.end())};
        }

        void skipBlank() {
            while (pos < lines.length && Compact.trim(lines[pos]).isEmpty()) pos++;
        }

        Object block(int ind) {
            skipBlank();
            if (pos >= lines.length || indent(lines[pos]) != ind) throw err("line " + (pos + 1) + ": block indented by " + ind + " spaces expected");
            return lstrip(lines[pos]).startsWith("-") ? items(ind) : readObj(ind, null);
        }

        Map<String, Object> readObj(int ind, String firstBody) {
            Map<String, Object> out = new LinkedHashMap<>();
            for (;;) {
                String body;
                int n;
                if (firstBody != null) {
                    body = firstBody;
                    n = pos;
                    firstBody = null;
                } else {
                    skipBlank();
                    if (pos >= lines.length || indent(lines[pos]) < ind) return out;
                    if (indent(lines[pos]) > ind) throw err("line " + (pos + 1) + ": unexpected indentation");
                    body = lines[pos].substring(ind);
                    if (body.startsWith("-")) return out;
                    pos++;
                    n = pos;
                }
                String[] kr = splitKey(body, n);
                if (out.containsKey(kr[0])) throw err("line " + n + ": duplicate key " + js(kr[0]));
                out.put(kr[0], Compact.trim(kr[1]).isEmpty() ? block(ind + 2) : valueOf(kr[1], n));
            }
        }

        List<Object> items(int ind) {
            List<Object> out = new ArrayList<>();
            for (;;) {
                skipBlank();
                if (pos >= lines.length || indent(lines[pos]) != ind || !lines[pos].substring(ind).startsWith("-")) {
                    if (pos < lines.length && !Compact.trim(lines[pos]).isEmpty() && indent(lines[pos]) > ind) {
                        throw err("line " + (pos + 1) + ": unexpected indentation");
                    }
                    return out;
                }
                String body = lines[pos].substring(ind + 1);
                pos++;
                int n = pos;
                if (Compact.trim(body).isEmpty()) out.add(block(ind + 2));
                else if (!body.startsWith(" ")) throw err("line " + n + ": '-' followed by a space expected");
                else {
                    body = body.substring(1);
                    boolean looksField = body.startsWith("\"") ? QUOTED_FIELD.matcher(body).find()
                            : !body.isEmpty() && "\"[{?".indexOf(body.charAt(0)) < 0 && BARE_FIELD.matcher(body).find();
                    out.add(looksField ? readObj(ind + 2, body) : valueOf(body, n));
                }
            }
        }

        Object read(String text) {
            String body = text.replaceAll("^\\n+|\\n+$", "");
            if (body.startsWith("= ")) {
                if (json) return valueOf(body.substring(2), 1);
                return TreeIndented.parseInline(Compact.trim(body.substring(2)).codePoints().toArray(), 0).value();
            }
            if (Compact.trim(body).isEmpty()) return new LinkedHashMap<String, Object>();
            Object result = lstrip(body).startsWith("-") ? items(0) : readObj(0, null);
            skipBlank();
            if (pos < lines.length) throw err("line " + (pos + 1) + ": extra text");
            return result;
        }
    }

    /** A JSON document in the "objets" form (key: value, indented), without loss. */
    public static String encodeObjects(Object data) {
        return guarded((Object d) -> new ObjWriter(false).write(d)).apply(data);
    }

    /** Reads the "objets" form back. */
    public static Object decodeObjects(String text) {
        return guarded((String t) -> new ObjReader(t, false).read(t)).apply(text);
    }

    /** The "strict" form: the structure of "objets", each value written in JSON. */
    public static String encodeStrict(Object data) {
        return guarded((Object d) -> new ObjWriter(true).write(d)).apply(data);
    }

    /** Reads the "strict" form back (also the older name "objets_json"). */
    public static Object decodeStrict(String text) {
        return guarded((String t) -> new ObjReader(t, true).read(t)).apply(text);
    }

    // ------------------------------------------------------------ choosing the form

    /** Tokens of a text, close to BPE tokenizers (the same estimate as Python). */
    public static int estimateTokens(String text) {
        Matcher m = TOKEN.matcher(text);
        int n = 0;
        while (m.find()) n++;
        return n;
    }

    public static final List<String> FORMS_RELATIONS = List.of("complet", "lignes", "tableau", "symboles");
    public static final List<String> FORMS_DOCUMENT;
    private static final List<String> ORDER;

    static {
        List<String> d = new ArrayList<>(List.of("arbre", "arbre_n", "arbre_ids", "objets", "strict"));
        d.addAll(Formes.FORMS);
        FORMS_DOCUMENT = List.copyOf(d);
        List<String> o = new ArrayList<>(FORMS_RELATIONS);
        o.addAll(FORMS_DOCUMENT);
        ORDER = List.copyOf(o);
    }

    /** Measured (successes, trials) of each form when a model reads or writes: see docs/BENCHMARK_AMTHE.md. */
    public static final Map<String, Map<String, int[]>> RELIABILITY = Map.of(
            "relations/lire", Map.of("lignes", new int[] {26, 48}, "symboles", new int[] {25, 48}, "complet", new int[] {22, 48}, "tableau", new int[] {18, 48}),
            "relations/ecrire", Map.of("complet", new int[] {24, 48}, "symboles", new int[] {21, 48}, "lignes", new int[] {17, 48}, "tableau", new int[] {15, 48}),
            "tabulaire/lire", Map.of("arbre_n", new int[] {108, 144}, "arbre", new int[] {99, 144}, "arbre_ids", new int[] {85, 144}),
            "tabulaire/ecrire", Map.of("arbre_n", new int[] {107, 120}, "arbre", new int[] {80, 120}),
            "irregulier/ecrire", Map.of("strict", new int[] {48, 48}, "relationnel", new int[] {40, 48}, "mixte", new int[] {37, 48}, "objets", new int[] {29, 48},
                    "arbre_n", new int[] {25, 48}),
            "irregulier/lire", Map.of("arbre", new int[] {519, 525}, "arbre_n", new int[] {517, 525}));

    private static List<Map<String, String>> rels(Object d) {
        List<Object> l = list(d);
        if (l == null) throw err("liste de relations attendue");
        List<Map<String, String>> out = new ArrayList<>();
        for (Object x : l) {
            Map<String, Object> o = obj(x);
            if (o == null) throw err("chaque relation est un objet");
            Map<String, String> r = new LinkedHashMap<>();
            for (Map.Entry<String, Object> e : o.entrySet()) {
                if (!(e.getValue() instanceof String s)) throw err("valeur texte attendue pour " + js(e.getKey()));
                r.put(e.getKey(), s);
            }
            out.add(r);
        }
        return out;
    }

    private static final Map<String, Function<Object, String>> ENCODE = new HashMap<>();
    private static final Map<String, Function<String, Object>> DECODE = new HashMap<>();

    static {
        ENCODE.put("complet", Auto::encodeFull);
        ENCODE.put("lignes", d -> Compact.encode(rels(d)));
        ENCODE.put("tableau", d -> Compact.encode(rels(d), true, null));
        ENCODE.put("symboles", d -> Compact.encodeSymbols(rels(d)));
        ENCODE.put("arbre", guarded(d -> TreeIndented.encode(d)));
        ENCODE.put("arbre_n", guarded(d -> TreeIndented.encode(d, "line", false)));
        ENCODE.put("arbre_ids", guarded(Auto::encodeTree));
        ENCODE.put("objets", Auto::encodeObjects);
        ENCODE.put("strict", Auto::encodeStrict);
        ENCODE.put("arbre2", guarded(d -> TreeV2.encode(d))); // only if forms asks for it: a reader up to 0.2.19 does not know it
        ENCODE.putAll(Formes.ENCODERS);
        Function<String, Object> relsBack = t -> new ArrayList<Object>(Compact.decode(t));
        DECODE.put("complet", t -> decodeFull(t));
        DECODE.put("lignes", relsBack);
        DECODE.put("tableau", relsBack);
        DECODE.put("symboles", relsBack);
        DECODE.put("arbre", guarded(t -> TreeIndented.decode(t)));
        DECODE.put("arbre_n", guarded(t -> TreeIndented.decode(t)));
        DECODE.put("arbre_ids", Auto::decodeTree);
        DECODE.put("objets", Auto::decodeObjects);
        DECODE.put("strict", Auto::decodeStrict);
        DECODE.put("objets_json", Auto::decodeStrict);
        DECODE.put("arbre2", guarded(t -> TreeIndented.decode(t)));
        DECODE.putAll(Formes.DECODERS);
    }

    private static boolean isRelations(Object data) {
        List<Object> l = list(data);
        if (l == null || l.isEmpty()) return false;
        for (Object x : l) {
            Map<String, Object> o = obj(x);
            if (o == null) return false;
            for (String k : List.of("type", "subject", "object")) if (!(o.get(k) instanceof String)) return false;
            for (Object v : o.values()) if (!(v instanceof String)) return false;
        }
        return true;
    }

    /** The text of {@code form} if it reads back identical, else null (a form that cannot represent the data). */
    private static String roundTrip(String form, Object data) {
        try {
            String text = ENCODE.get(form).apply(data);
            return Formes.pyEq(DECODE.get(form).apply(text), data) ? text : null;
        } catch (RuntimeException | StackOverflowError e) {
            return null;
        }
    }

    /** {form: text} for each Amthe form that represents this data without loss (read back identical). */
    public static Map<String, String> candidates(Object data, List<String> forms) {
        List<String> pool = forms != null && !forms.isEmpty() ? forms : isRelations(data) ? ORDER : FORMS_DOCUMENT;
        Map<String, String> out = new LinkedHashMap<>();
        for (String f : pool) {
            if (!ENCODE.containsKey(f)) continue;
            String text = roundTrip(f, data);
            if (text != null) out.put(f, text);
        }
        return out;
    }

    /** Kind of data: relations, a specialised form, tabulaire or irregulier. */
    public static String dataKind(Object data) {
        if (isRelations(data)) return "relations";
        for (String form : List.of("changements", "appels", "conversation", "serie", "graphe", "matrice")) {
            if (roundTrip(form, data) != null) return form;
        }
        int j, t;
        try {
            t = estimateTokens(TreeIndented.encode(data));
            j = estimateTokens(Formes.J(data));
        } catch (RuntimeException e) {
            return "irregulier";
        }
        return j != 0 && (double) (j - t) / j >= 0.25 ? "tabulaire" : "irregulier";
    }

    /** Why a form was chosen: kind of data, task, measured reliability and estimated tokens of each candidate. */
    public record FormatDetail(String kind, String task, Map<String, Double> reliability, Map<String, Integer> tokens) {}

    /** The chosen form, its text and why. */
    public record Choice(String form, String text, FormatDetail detail) {}

    /**
     * The Amthe form for this data. task null (between machines): the cheapest in tokens. "lire" or
     * "ecrire" (a model reads or writes): the most reliable measured, and within 2 points, the
     * cheapest. forms null: the default pool for the kind of data.
     */
    public static Choice chooseFormat(Object data, String task, List<String> forms) {
        String kind = dataKind(data);
        List<String> pool = forms;
        if (pool == null) {
            if (kind.equals("relations")) {
                List<String> p = new ArrayList<>(FORMS_RELATIONS);
                p.add("arbre");
                p.add("arbre_n");
                pool = p;
            } else pool = FORMS_DOCUMENT;
        }
        Map<String, String> cands = candidates(data, pool);
        if (cands.isEmpty()) throw err("no AMTHE form represents this data without loss");
        List<String> names = new ArrayList<>(cands.keySet());
        names.sort((a, b) -> Integer.compare(ORDER.indexOf(a), ORDER.indexOf(b)));
        Map<String, Integer> costs = new LinkedHashMap<>();
        for (String f : names) costs.put(f, estimateTokens(cands.get(f)));
        Function<List<String>, String> cheapest = fs -> {
            String best = fs.get(0);
            for (String f : fs.subList(1, fs.size())) {
                int cf = costs.get(f), cb = costs.get(best);
                if (cf < cb || (cf == cb && ORDER.indexOf(f) < ORDER.indexOf(best))) best = f;
            }
            return best;
        };
        if (task == null) {
            String best = cheapest.apply(names);
            return new Choice(best, cands.get(best), new FormatDetail(kind, null, Map.of(), costs));
        }
        if (!task.equals("lire") && !task.equals("ecrire")) throw err("unknown task: " + js(task) + " (read or write)");
        Map<String, int[]> table = RELIABILITY.getOrDefault(kind + "/" + task, Map.of());
        Map<String, Double> rates = new LinkedHashMap<>();
        for (String f : names) {
            int[] c = table.get(f);
            if (c != null) rates.put(f, c[1] != 0 ? (double) c[0] / c[1] : 0.0);
        }
        List<String> choice = names;
        if (!rates.isEmpty()) {
            double top = rates.values().stream().mapToDouble(Double::doubleValue).max().getAsDouble();
            choice = new ArrayList<>();
            for (Map.Entry<String, Double> e : rates.entrySet()) if (e.getValue() >= top - 0.02) choice.add(e.getKey());
        }
        String best = cheapest.apply(choice);
        return new Choice(best, cands.get(best), new FormatDetail(kind, task, rates, costs));
    }

    /** Polymorphic Amthe: the form {@link #chooseFormat} picks, after a {@code #amthe <form>} line. */
    public static String encodeAuto(Object data, String task, List<String> forms) {
        Choice c = chooseFormat(data, task, forms);
        return "#amthe " + c.form + "\n" + c.text;
    }

    /** {@link #encodeAuto} between machines (the cheapest form). */
    public static String encodeAuto(Object data) {
        return encodeAuto(data, null, null);
    }

    /** Reads a text written by {@link #encodeAuto}. */
    public static Object decodeAuto(String text) {
        return decodeAuto(text, false, null);
    }

    /**
     * Reads a text written by {@link #encodeAuto} ({@code #amthe <form>} first). Without that line:
     * an indented tree if it starts with "@", the wire format if it contains "RELATION [". lenient
     * and warnings apply to the indented tree.
     */
    public static Object decodeAuto(String text, boolean lenient, List<String> warnings) {
        // Nothing is trimmed after the header: the end of the text may be data.
        Matcher m = HEADER.matcher(text);
        String form, body;
        if (m.find()) {
            form = m.group(1);
            body = text.substring(m.end());
        } else {
            body = Compact.trim(text);
            if (body.startsWith("@")) form = "arbre";
            else if (body.contains("RELATION [")) form = "complet";
            else throw err("unknown AMTHE form: '#amthe <form>' is missing");
        }
        if (!DECODE.containsKey(form)) throw err("unknown AMTHE form: " + js(form));
        final String b = body;
        try {
            if (form.equals("arbre") || form.equals("arbre_n") || form.equals("arbre2")) return guarded((String t) -> TreeIndented.decode(t, lenient, warnings, null)).apply(b);
            return DECODE.get(form).apply(b);
        } catch (StackOverflowError e) {
            throw err("document trop profond");
        }
    }
}
