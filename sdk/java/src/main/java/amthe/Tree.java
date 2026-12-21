// SPDX-License-Identifier: Apache-2.0
package amthe;

import java.math.BigDecimal;
import java.math.BigInteger;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.Base64;
import java.util.HashMap;
import java.util.HashSet;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.regex.Pattern;

/**
 * Trees (nested data) to Amthe relations and back, the same relations and hash as the Python SDK
 * ({@code amthe_compact.tree_to_relations}, {@code relations_to_tree}, {@code tree_hash}) and the
 * TypeScript and Go SDKs. Each element of a list of objects becomes one relation marked
 * {@code tree=<id>}; the server checks the counts ({@code tree_n}) and, with a source, the
 * committed hash ({@code tree_commit}). Whole numbers are of type int, others num.
 *
 * <p>Values are {@code null}, {@link Boolean}, whole numbers ({@link Integer}, {@link Long},
 * {@link BigInteger}), other numbers ({@link Double}, {@link Float}, {@link BigDecimal}),
 * {@link String}, {@link List} and {@link Map} (key order kept with a {@link LinkedHashMap}).
 * {@link #parseJson} reads a document that way. Tested against
 * {@code sdk/typescript/test/tree_vectors.json}.
 */
public final class Tree {
    private Tree() {}

    /** A tree that cannot be sent or read back as asked. */
    public static final class TreeException extends IllegalArgumentException {
        public TreeException(String m) {
            super(m);
        }
    }

    /** The longest value a relation field carries; longer values are split. */
    public static final int WIRE_CHUNK = 250;

    private static final Pattern NAME_OK = Pattern.compile("^[A-Za-z0-9_.\\-]{1,128}$");
    private static final Pattern NONCE = Pattern.compile("^[0-9a-f]{32,128}$");
    private static final Pattern WIRE_QUOTE = Pattern.compile("[\"\\[\\]\\n\\r\\\\]");
    private static final Set<String> RESERVED = Set.of("type", "subject", "object", "modality", "id", "sigma", "tau", "layer", "weight", "coref_with");

    // ---- JSON, as Python reads and writes it -------------------------------------------------

    /** Reads a JSON document: objects as LinkedHashMap, whole numbers as Long or BigInteger, others as Double. */
    public static Object parseJson(String text) {
        P p = new P(text);
        p.ws();
        Object v = p.value();
        p.ws();
        if (p.i != text.length()) throw new TreeException("trailing data after the JSON document");
        return v;
    }

    private static final class P {
        final String s;
        int i;

        P(String s) {
            this.s = s;
        }

        void ws() {
            while (i < s.length() && " \t\n\r".indexOf(s.charAt(i)) >= 0) i++;
        }

        char peek() {
            if (i >= s.length()) throw new TreeException("JSON ends too early");
            return s.charAt(i);
        }

        void expect(char c) {
            if (peek() != c) throw new TreeException("JSON: expected '" + c + "' at " + i);
            i++;
        }

        Object value() {
            char c = peek();
            if (c == '{') {
                i++;
                Map<String, Object> m = new LinkedHashMap<>();
                ws();
                if (peek() == '}') {
                    i++;
                    return m;
                }
                while (true) {
                    ws();
                    String k = string();
                    ws();
                    expect(':');
                    ws();
                    m.put(k, value());
                    ws();
                    if (peek() == ',') {
                        i++;
                        continue;
                    }
                    expect('}');
                    return m;
                }
            }
            if (c == '[') {
                i++;
                List<Object> l = new ArrayList<>();
                ws();
                if (peek() == ']') {
                    i++;
                    return l;
                }
                while (true) {
                    ws();
                    l.add(value());
                    ws();
                    if (peek() == ',') {
                        i++;
                        continue;
                    }
                    expect(']');
                    return l;
                }
            }
            if (c == '"') return string();
            if (s.startsWith("true", i)) {
                i += 4;
                return Boolean.TRUE;
            }
            if (s.startsWith("false", i)) {
                i += 5;
                return Boolean.FALSE;
            }
            if (s.startsWith("null", i)) {
                i += 4;
                return null;
            }
            int start = i;
            while (i < s.length() && "+-0123456789.eE".indexOf(s.charAt(i)) >= 0) i++;
            String num = s.substring(start, i);
            if (num.isEmpty()) throw new TreeException("JSON: unexpected character at " + start);
            try {
                if (num.matches("-?\\d+")) {
                    BigInteger b = new BigInteger(num);
                    return b.bitLength() < 64 ? (Object) b.longValue() : b;
                }
                double d = Double.parseDouble(num);
                if (Double.isInfinite(d)) throw new TreeException("number not representable in JSON: " + num);
                return d;
            } catch (NumberFormatException e) {
                throw new TreeException("JSON: bad number " + num);
            }
        }

        String string() {
            expect('"');
            StringBuilder b = new StringBuilder();
            while (true) {
                char c = peek();
                i++;
                if (c == '"') return b.toString();
                if (c != '\\') {
                    b.append(c);
                    continue;
                }
                char e = peek();
                i++;
                switch (e) {
                    case 'n' -> b.append('\n');
                    case 'r' -> b.append('\r');
                    case 't' -> b.append('\t');
                    case 'b' -> b.append('\b');
                    case 'f' -> b.append('\f');
                    case 'u' -> {
                        b.append((char) Integer.parseInt(s.substring(i, i + 4), 16));
                        i += 4;
                    }
                    default -> b.append(e);
                }
            }
        }
    }

    static boolean isWhole(Object v) {
        return v instanceof Integer || v instanceof Long || v instanceof Short || v instanceof Byte || v instanceof BigInteger;
    }

    /** A float as Python's repr(). */
    static String pyFloat(double f) {
        if (Double.isNaN(f) || Double.isInfinite(f)) throw new TreeException("number not representable in JSON: " + f);
        if (f == 0) return (1 / f < 0) ? "-0.0" : "0.0";
        BigDecimal bd = new BigDecimal(Double.toString(Math.abs(f))).stripTrailingZeros();
        String digits = bd.unscaledValue().toString();
        int exp = bd.precision() - bd.scale() - 1;
        String out;
        if (exp >= -4 && exp < 16) {
            if (exp >= 0) {
                out = digits.length() <= exp + 1 ? digits + "0".repeat(exp + 1 - digits.length()) + ".0"
                        : digits.substring(0, exp + 1) + "." + digits.substring(exp + 1);
            } else out = "0." + "0".repeat(-exp - 1) + digits;
        } else {
            String m = digits.length() > 1 ? digits.charAt(0) + "." + digits.substring(1) : digits;
            String es = String.valueOf(Math.abs(exp));
            out = m + "e" + (exp < 0 ? "-" : "+") + (es.length() < 2 ? "0" + es : es);
        }
        return f < 0 ? "-" + out : out;
    }

    static String numText(Object n) {
        if (isWhole(n)) return n.toString();
        return pyFloat(((Number) n).doubleValue());
    }

    /** json.dumps(v, ensure_ascii=False, separators=(",", ":")). */
    public static String pyJson(Object v) {
        StringBuilder b = new StringBuilder();
        write(b, v);
        return b.toString();
    }

    @SuppressWarnings("unchecked")
    private static void write(StringBuilder b, Object v) {
        if (v == null) b.append("null");
        else if (v instanceof Boolean x) b.append(x ? "true" : "false");
        else if (v instanceof Number n) b.append(numText(n));
        else if (v instanceof String s) b.append(pyString(s));
        else if (v instanceof List<?> l) {
            b.append('[');
            for (int i = 0; i < l.size(); i++) {
                if (i > 0) b.append(',');
                write(b, l.get(i));
            }
            b.append(']');
        } else if (v instanceof Map<?, ?> m) {
            b.append('{');
            boolean first = true;
            for (Map.Entry<String, Object> e : ((Map<String, Object>) m).entrySet()) {
                if (!first) b.append(',');
                first = false;
                b.append(pyString(e.getKey())).append(':');
                write(b, e.getValue());
            }
            b.append('}');
        } else throw new TreeException("value not representable in JSON: " + v.getClass().getSimpleName());
    }

    private static String pyString(String s) {
        StringBuilder b = new StringBuilder("\"");
        for (char c : s.toCharArray()) {
            switch (c) {
                case '"' -> b.append("\\\"");
                case '\\' -> b.append("\\\\");
                case '\n' -> b.append("\\n");
                case '\r' -> b.append("\\r");
                case '\t' -> b.append("\\t");
                case '\b' -> b.append("\\b");
                case '\f' -> b.append("\\f");
                default -> {
                    if (c < 0x20) b.append(String.format("\\u%04x", (int) c));
                    else b.append(c);
                }
            }
        }
        return b.append('"').toString();
    }

    // ---- tree <-> relations -----------------------------------------------------------------

    @SuppressWarnings("unchecked")
    private static List<Map<String, Object>> objList(Object v) {
        if (!(v instanceof List<?> l) || l.isEmpty()) return null;
        for (Object o : l) if (!(o instanceof Map)) return null;
        return (List<Map<String, Object>>) v;
    }

    private static String fieldName(String k) {
        if (!NAME_OK.matcher(k).matches()) throw new TreeException("field name not transmissible to the server: " + Compact.jsq(k));
        return RESERVED.contains(k) || k.startsWith("f_") || k.startsWith("tree") ? "f_" + k : k;
    }

    private static String[] wireValue(Object v) {
        if (v == null) return new String[] {"", "null"};
        if (v instanceof Boolean b) return new String[] {b ? "true" : "false", "bool"};
        if (v instanceof Number n) return new String[] {numText(n), isWhole(n) ? "int" : "num"};
        if (v instanceof String s && !WIRE_QUOTE.matcher(s).find()) return new String[] {s, null};
        return new String[] {Base64.getUrlEncoder().withoutPadding().encodeToString(pyJson(v).getBytes(StandardCharsets.UTF_8)), "json"};
    }

    private static void putWire(Map<String, String> rel, List<String> types, String name, Object v) {
        String[] w = wireValue(v);
        int[] cps = w[0].codePoints().toArray();
        List<String> parts = new ArrayList<>();
        for (int i = 0; i < cps.length; i += WIRE_CHUNK) parts.add(new String(cps, i, Math.min(WIRE_CHUNK, cps.length - i)));
        if (parts.isEmpty()) parts.add("");
        rel.put(name, parts.get(0));
        for (int i = 1; i < parts.size(); i++) rel.put("tree_c" + i + "_" + name, parts.get(i));
        String t = parts.size() > 1 ? (w[1] == null ? "str" : w[1]) + "/" + parts.size() : w[1];
        if (t != null) types.add(name + ":" + t);
    }

    private static void putTypes(Map<String, String> rel, List<String> types) {
        List<String> chunks = new ArrayList<>();
        String cur = "";
        for (String t : types) {
            if (!cur.isEmpty() && cur.codePointCount(0, cur.length()) + 1 + t.codePointCount(0, t.length()) > WIRE_CHUNK) {
                chunks.add(cur);
                cur = t;
            } else cur = cur.isEmpty() ? t : cur + " " + t;
        }
        if (!cur.isEmpty()) chunks.add(cur);
        for (int i = 0; i < chunks.size(); i++) rel.put(i == 0 ? "tree_types" : "tree_t" + i, chunks.get(i));
    }

    /** A JSON document to relations marked tree=treeId (no source, no nonce). */
    public static List<Map<String, String>> toRelations(Object data, String treeId) {
        return toRelations(data, treeId, null, null);
    }

    /**
     * A JSON document to relations marked tree=treeId. source: the agent whose committed hash the
     * server checks; nonce: 32 to 128 hex digits. Both may be null.
     */
    @SuppressWarnings("unchecked")
    public static List<Map<String, String>> toRelations(Object data, String treeId, String source, String nonce) {
        if (treeId == null || !NAME_OK.matcher(treeId).matches()) throw new TreeException("invalid tree id: " + treeId);
        List<Map<String, String>> rels = new ArrayList<>();
        Set<String> seen = new HashSet<>();
        List<Map.Entry<String, List<Map<String, Object>>>> lists = new ArrayList<>();
        Map<String, Object> extra = new LinkedHashMap<>();
        String kind;
        if (objList(data) != null) {
            kind = "list";
            lists.add(Map.entry("_", objList(data)));
        } else if (data instanceof Map<?, ?> m) {
            for (Map.Entry<String, Object> e : ((Map<String, Object>) m).entrySet()) {
                List<Map<String, Object>> l = objList(e.getValue());
                if (l != null && NAME_OK.matcher(e.getKey()).matches()) lists.add(Map.entry(e.getKey(), l));
                else extra.put(e.getKey(), e.getValue());
            }
            kind = extra.isEmpty() ? "tables" : "fields";
        } else {
            kind = "value";
            extra.put("v", data);
        }
        Map<String, String> root = new LinkedHashMap<>();
        root.put("type", "tree_root");
        root.put("subject", "tree_root");
        root.put("object", "-");
        root.put("tree", treeId);
        root.put("tree_kind", kind);
        if (source != null) {
            if (!NAME_OK.matcher(source).matches()) throw new TreeException("invalid source name: " + source);
            root.put("tree_source", source);
        }
        if (nonce != null) {
            if (!NONCE.matcher(nonce).matches()) throw new TreeException("nonce: 32 to 128 hex digits");
            root.put("tree_nonce", nonce);
        }
        List<String> rootTypes = new ArrayList<>();
        for (Map.Entry<String, Object> e : extra.entrySet()) putWire(root, rootTypes, fieldName(e.getKey()), e.getValue());
        if (!rootTypes.isEmpty()) putTypes(root, rootTypes);
        int total = 0;
        for (var l : lists) total += l.getValue().size();
        root.put("tree_n", String.valueOf(total));
        rels.add(root);
        for (var l : lists) walk(l.getKey(), l.getValue(), "-", treeId, rels, seen);
        return rels;
    }

    private static void walk(String key, List<Map<String, Object>> objs, String parent, String treeId, List<Map<String, String>> rels, Set<String> seen) {
        if (!NAME_OK.matcher(key).matches()) throw new TreeException("list name not transmissible: " + key);
        for (int i = 0; i < objs.size(); i++) {
            Map<String, Object> o = objs.get(i);
            boolean own = o.get("id") instanceof String s && !s.isEmpty() && !s.contains(".");
            String oid = own ? (String) o.get("id") : !parent.equals("-") ? parent + "." + i : key + "." + i;
            if (!seen.add(oid)) throw new TreeException("duplicate id in the tree: " + oid);
            Map<String, String> rel = new LinkedHashMap<>();
            rel.put("type", key);
            rel.put("subject", oid);
            rel.put("object", parent);
            rel.put("tree", treeId);
            if (own) rel.put("tree_id", "1");
            List<String> types = new ArrayList<>();
            List<Map.Entry<String, List<Map<String, Object>>>> kids = new ArrayList<>();
            for (Map.Entry<String, Object> e : o.entrySet()) {
                if (own && e.getKey().equals("id")) continue;
                List<Map<String, Object>> l = objList(e.getValue());
                if (l != null) {
                    kids.add(Map.entry(e.getKey(), l));
                    continue;
                }
                putWire(rel, types, fieldName(e.getKey()), e.getValue());
            }
            if (!types.isEmpty()) putTypes(rel, types);
            if (!kids.isEmpty()) {
                int n = 0;
                for (var k : kids) n += k.getValue().size();
                rel.put("tree_n", String.valueOf(n));
            }
            rels.add(rel);
            for (var k : kids) walk(k.getKey(), k.getValue(), oid, treeId, rels, seen);
        }
    }

    private static final Set<String> SKIP = Set.of("type", "subject", "object", "tree", "tree_id", "tree_types", "tree_kind", "tree_n", "tree_source", "tree_nonce", "block");

    private static Object fromWire(String v, String t) {
        if (t == null) return v;
        return switch (t) {
            case "json" -> {
                try {
                    yield parseJson(new String(Base64.getUrlDecoder().decode(v.replaceAll("=+$", "")), StandardCharsets.UTF_8));
                } catch (IllegalArgumentException e) {
                    throw new TreeException("unreadable json value");
                }
            }
            case "null" -> null;
            case "bool" -> v.equals("true");
            case "int" -> {
                BigInteger b = new BigInteger(v);
                yield b.bitLength() < 64 ? (Object) b.longValue() : b;
            }
            case "num" -> Double.parseDouble(v);
            default -> v;
        };
    }

    private static Object getWire(Map<String, String> r, String name, String t) {
        String v = r.get(name);
        if (t != null && t.contains("/")) {
            String[] bt = t.split("/", 2);
            int n = Integer.parseInt(bt[1]);
            StringBuilder b = new StringBuilder(v);
            for (int i = 1; i < n; i++) {
                String part = r.get("tree_c" + i + "_" + name);
                if (part == null) throw new TreeException("incomplete long value: " + name + " (" + n + " parts announced)");
                b.append(part);
            }
            v = b.toString();
            t = bt[0].equals("str") ? null : bt[0];
        }
        return fromWire(v, t);
    }

    /** The inverse of {@link #toRelations} (relations in the order they were sent); checks the tree_n counts. treeId null takes them all. */
    @SuppressWarnings("unchecked")
    public static Object fromRelations(List<Map<String, String>> rels, String treeId) {
        List<Map<String, String>> mine = new ArrayList<>();
        for (Map<String, String> r : rels) if (treeId == null || treeId.equals(r.get("tree"))) mine.add(r);
        Map<String, Map<String, Object>> nodes = new HashMap<>();
        Map<String, Object> root = new LinkedHashMap<>();
        String kind = null;
        Map<String, Object> extra = new LinkedHashMap<>();
        for (Map<String, String> r : mine) {
            StringBuilder all = new StringBuilder(r.getOrDefault("tree_types", ""));
            for (int i = 1; r.containsKey("tree_t" + i); i++) all.append(' ').append(r.get("tree_t" + i));
            Map<String, String> types = new HashMap<>();
            for (String t : Compact.fields(all.toString())) {
                int j = t.indexOf(':');
                if (j > 0) types.put(t.substring(0, j), t.substring(j + 1));
            }
            Map<String, Object> o = new LinkedHashMap<>();
            if ("1".equals(r.get("tree_id"))) o.put("id", r.get("subject"));
            for (String k : r.keySet()) {
                if (SKIP.contains(k) || k.startsWith("tree_c") || k.startsWith("tree_t")) continue;
                o.put(k.startsWith("f_") ? k.substring(2) : k, getWire(r, k, types.get(k)));
            }
            String rk = r.get("tree_kind");
            if (rk != null && !rk.isEmpty()) {
                kind = rk;
                extra = o;
                continue;
            }
            nodes.put(r.get("subject"), o);
            Map<String, Object> parent = "-".equals(r.get("object")) ? root : nodes.get(r.get("object"));
            if (parent == null) throw new TreeException("unknown parent " + r.get("object") + " for " + r.get("subject"));
            ((List<Object>) parent.computeIfAbsent(r.get("type"), x -> new ArrayList<>())).add(o);
        }
        Map<String, Integer> kids = new HashMap<>();
        for (Map<String, String> r : mine) {
            String rk = r.get("tree_kind");
            if (rk == null || rk.isEmpty()) kids.merge(r.get("object"), 1, Integer::sum);
        }
        for (Map<String, String> r : mine) {
            String n = r.get("tree_n");
            if (n == null) continue;
            String rk = r.get("tree_kind");
            int got = kids.getOrDefault(rk != null && !rk.isEmpty() ? "-" : r.get("subject"), 0);
            if (!String.valueOf(got).equals(n)) throw new TreeException("incomplete tree: " + r.get("subject") + " announces " + n + " child(ren), " + got + " read");
        }
        if ("value".equals(kind)) return extra.get("v");
        if ("list".equals(kind)) return root.getOrDefault("_", new ArrayList<>());
        Map<String, Object> out = new LinkedHashMap<>(extra);
        out.putAll(root);
        return out;
    }

    /** The canonical hash of a tree's relations (amthe_compact.tree_hash, tree_check::canonical_hash on the server). */
    public static String hash(List<Map<String, String>> rels, String treeId) {
        List<String> lines = new ArrayList<>();
        for (Map<String, String> r : rels) {
            if (!treeId.equals(r.get("tree"))) continue;
            List<String> keys = new ArrayList<>();
            for (String k : r.keySet()) if (!k.equals("block")) keys.add(k);
            keys.sort(Tree::byCodePoint);
            List<String> parts = new ArrayList<>();
            for (String k : keys) parts.add(k + "=" + r.get(k));
            lines.add(String.join("\u001f", parts));
        }
        try {
            byte[] d = MessageDigest.getInstance("SHA-256").digest(String.join("\u001e", lines).getBytes(StandardCharsets.UTF_8));
            return "sha256:" + HexFormat.of().formatHex(d);
        } catch (java.security.NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }

    private static int byCodePoint(String a, String b) {
        int[] x = a.codePoints().toArray(), y = b.codePoints().toArray();
        for (int i = 0; i < Math.min(x.length, y.length); i++) if (x[i] != y[i]) return Integer.compare(x[i], y[i]);
        return Integer.compare(x.length, y.length);
    }
}
