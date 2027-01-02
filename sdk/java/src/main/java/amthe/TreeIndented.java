// SPDX-License-Identifier: Apache-2.0
package amthe;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.function.Consumer;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * The indented Amthe tree: the same text and the same reading as the Python SDK
 * ({@code amthe_compact.encode_tree_indented}, {@code decode_tree_indented}) and the TypeScript
 * and Go SDKs. Numbers are written as Python writes them. Values are those of {@link Tree}
 * (Map, List, whole numbers, Double, String, Boolean, null). Tested against
 * {@code sdk/typescript/test/tree_indented_vectors.json}.
 */
public final class TreeIndented {
    private TreeIndented() {}

    /** An indented tree that cannot be written or read as asked. */
    public static final class TreeIndentedException extends IllegalArgumentException {
        public TreeIndentedException(String m) {
            super(m);
        }
    }

    /** The key of an unknown value (the "speaking void"), distinct from null: {"$unknown": {...}}. */
    public static final String UNKNOWN = "$unknown";

    private static final String SP = Compact.SP;
    private static final Pattern IKEY_OK = Pattern.compile("^[A-Za-z0-9_.\\-]+$");
    private static final Pattern ITABLE_OK = Pattern.compile("^[A-Za-z_][A-Za-z0-9_.]*$");
    private static final Pattern IBLOCK = Pattern.compile("^\\|(\\d+)$");
    private static final Pattern NUMLIKE = Pattern.compile("^[+-]?\\d+(?:\\.\\d+)?(?:[eE][+-]?\\d+)?$");
    private static final Pattern LEAD_ZERO = Pattern.compile("^[+-]?0\\d.*", Pattern.DOTALL);
    private static final Pattern HEAD = Pattern.compile("^@([A-Za-z_][A-Za-z0-9_.]*)(?:\\[(\\d+)\\])?(?:\\^([A-Za-z0-9_.,-]+))?:((?:[" + SP + "]+[^" + SP + "]+)*)[" + SP + "]*$");
    private static final Pattern INLINE_Q = Pattern.compile("[" + SP + "\",\\[\\]{}:\\\\]");
    private static final Pattern CELL_Q = Pattern.compile("[" + SP + "\"#=]");
    private static final Pattern END = Pattern.compile("^@end(?:[" + SP + "].*)?$", Pattern.DOTALL);
    private static final Pattern SLASH_N = Pattern.compile("^/\\d+$");
    private static final Pattern COUNT_TAG = Pattern.compile("\\[\\d+\\]");

    private static TreeIndentedException err(String m) {
        return new TreeIndentedException(m);
    }

    private static String js(String s) {
        return Tree.pyJson(s);
    }

    /** An unknown value with optional details. */
    public static Map<String, Object> unknown(Map<String, Object> details) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put(UNKNOWN, details == null ? new LinkedHashMap<>() : details);
        return m;
    }

    public static boolean isUnknown(Object v) {
        return v instanceof Map<?, ?> m && m.size() == 1 && m.get(UNKNOWN) instanceof Map;
    }

    @SuppressWarnings("unchecked")
    private static List<Map<String, Object>> objList(Object v) {
        if (!(v instanceof List<?> l) || l.isEmpty()) return null;
        for (Object o : l) if (!(o instanceof Map)) return null;
        return (List<Map<String, Object>>) v;
    }

    private static List<Map.Entry<String, List<Map<String, Object>>>> kidsOf(Map<String, Object> o) {
        List<Map.Entry<String, List<Map<String, Object>>>> out = new ArrayList<>();
        for (Map.Entry<String, Object> e : o.entrySet()) {
            List<Map<String, Object>> l = objList(e.getValue());
            if (l != null && ITABLE_OK.matcher(e.getKey()).matches()) out.add(Map.entry(e.getKey(), l));
        }
        return out;
    }

    static String scalarOut(Object v) {
        if (v == null) return "null";
        if (v instanceof Boolean b) return b ? "true" : "false";
        if (v instanceof Number n) return Tree.numText(n);
        return null;
    }

    @SuppressWarnings("unchecked")
    static String inline(Object v) {
        String out = scalarOut(v);
        if (out != null) return out;
        if (isUnknown(v)) {
            Map<String, Object> d = (Map<String, Object>) ((Map<String, Object>) v).get(UNKNOWN);
            return "?" + (d.isEmpty() ? "" : inline(d));
        }
        if (v instanceof List<?> l) {
            List<String> parts = new ArrayList<>();
            for (Object e : l) parts.add(inline(e));
            return "[" + String.join(",", parts) + "]";
        }
        if (v instanceof Map<?, ?> m) {
            List<String> parts = new ArrayList<>();
            for (Map.Entry<String, Object> e : ((Map<String, Object>) m).entrySet()) parts.add(iname(e.getKey()) + ":" + inline(e.getValue()));
            return "{" + String.join(",", parts) + "}";
        }
        String s = (String) v;
        if (s.isEmpty() || s.equals("null") || s.equals("true") || s.equals("false") || NUMLIKE.matcher(s).matches() || s.charAt(0) == '?'
                || INLINE_Q.matcher(s).find()) return js(s);
        return s;
    }

    private static Object scalarIn(String text, boolean quoted) {
        if (quoted) return text;
        if (text.equals("null")) return null;
        if (text.equals("true") || text.equals("false")) return text.equals("true");
        if (NUMLIKE.matcher(text).matches() && !LEAD_ZERO.matcher(text).matches()) {
            if (text.charAt(0) == '+') throw err("nombre illisible : " + js(text));
            return Tree.parseJson(text);
        }
        return text;
    }

    record Parsed(Object value, int end) {}

    static Parsed parseInline(int[] s, int i) {
        String str = new String(s, 0, s.length);
        if (i >= s.length) throw err("valeur en ligne incomplete : " + js(str));
        int ch = s[i];
        if (ch == '?' && (i + 1 == s.length || ",]}{".indexOf(s[i + 1]) >= 0)) {
            if (i + 1 < s.length && s[i + 1] == '{') {
                Parsed d = parseInline(s, i + 1);
                Map<String, Object> m = new LinkedHashMap<>();
                m.put(UNKNOWN, d.value);
                return new Parsed(m, d.end);
            }
            return new Parsed(unknown(null), i + 1);
        }
        if (ch == '"') {
            int j = i + 1;
            while (j < s.length && s[j] != '"') j += s[j] == '\\' ? 2 : 1;
            if (j >= s.length) throw err("guillemets mal fermes : " + js(str));
            String lit = new String(s, i, j + 1 - i);
            Object v;
            try {
                v = Tree.parseJson(lit);
            } catch (RuntimeException e) {
                throw err("chaine illisible : " + lit);
            }
            return new Parsed(v, j + 1);
        }
        if (ch == '[' || ch == '{') {
            int close = ch == '[' ? ']' : '}';
            List<Object> arr = new ArrayList<>();
            Map<String, Object> obj = new LinkedHashMap<>();
            i++;
            if (i < s.length && s[i] == close) return new Parsed(ch == '[' ? arr : obj, i + 1);
            while (true) {
                if (ch == '{') {
                    Object key;
                    if (i < s.length && s[i] == '"') {
                        Parsed k = parseInline(s, i);
                        key = k.value;
                        i = k.end;
                    } else {
                        int j = i;
                        while (j < s.length && ":,]}".indexOf(s[j]) < 0) j++;
                        key = new String(s, i, j - i);
                        i = j;
                    }
                    if (!(key instanceof String ks) || i >= s.length || s[i] != ':') throw err("« cle:valeur » attendu : " + js(str));
                    Parsed val = parseInline(s, i + 1);
                    obj.put(ks, val.value);
                    i = val.end;
                } else {
                    Parsed val = parseInline(s, i);
                    arr.add(val.value);
                    i = val.end;
                }
                if (i < s.length && s[i] == ',') {
                    i++;
                    continue;
                }
                if (i < s.length && s[i] == close) return new Parsed(ch == '[' ? arr : obj, i + 1);
                throw err("« , » ou « " + (char) close + " » attendu : " + js(str));
            }
        }
        int j = i;
        while (j < s.length && ",]}".indexOf(s[j]) < 0) j++;
        String word = new String(s, i, j - i);
        if (word.isEmpty()) throw err("valeur vide en ligne : " + js(str));
        return new Parsed(scalarIn(word, false), j);
    }

    static String cell(Object v, List<List<String>> blocks) {
        String out = scalarOut(v);
        if (out != null) return out;
        if (v instanceof List || v instanceof Map) return inline(v);
        String s = (String) v;
        if (s.contains("\n")) {
            List<String> part = List.of(s.split("\n", -1));
            blocks.add(part);
            return "|" + part.size();
        }
        if (List.of("", "-", ".", "null", "true", "false").contains(s) || NUMLIKE.matcher(s).matches() || CELL_Q.matcher(s).find()
                || "[{|@/?".indexOf(s.charAt(0)) >= 0) return Compact.quote(s);
        return s;
    }

    static String iname(String k) {
        return IKEY_OK.matcher(k).matches() ? k : js(k);
    }

    record Cell(Object value, int block) {}

    static Cell cellIn(String raw) {
        Matcher m = IBLOCK.matcher(raw);
        if (m.matches()) return new Cell(null, Integer.parseInt(m.group(1)));
        if (raw.startsWith("[") || raw.startsWith("{") || raw.equals("?") || raw.startsWith("?{")) {
            int[] cps = raw.codePoints().toArray();
            Parsed p = parseInline(cps, 0);
            if (p.end != cps.length) throw err("texte en trop apres la valeur en ligne : " + js(raw));
            return new Cell(p.value, -1);
        }
        List<String[]> ws = words(raw);
        return new Cell(ws.isEmpty() ? "" : scalarIn(ws.get(0)[0], ws.get(0)[1] != null), -1);
    }

    /** Words of a line: {text, non-null if wholly quoted}; "#" outside quotes starts a comment. */
    static List<String[]> words(String line) {
        List<String[]> toks = new ArrayList<>();
        int[] ch = line.codePoints().toArray();
        StringBuilder cur = new StringBuilder();
        boolean quotedWhole = false, inTok = false;
        int i = 0;
        while (i < ch.length) {
            int c = ch[i];
            if (c == '"') {
                if (!inTok) {
                    inTok = true;
                    quotedWhole = true;
                }
                i++;
                while (i < ch.length && ch[i] != '"') {
                    if (ch[i] == '\\' && i + 1 < ch.length) i++;
                    cur.appendCodePoint(ch[i]);
                    i++;
                }
                if (i >= ch.length) throw err("guillemets mal fermes : " + js(line));
                i++;
                continue;
            }
            if (Compact.isSpace(c) || c == '#') {
                if (inTok) {
                    toks.add(new String[] {cur.toString(), quotedWhole ? "q" : null});
                    cur.setLength(0);
                    quotedWhole = false;
                    inTok = false;
                }
                if (c == '#') break;
                i++;
                continue;
            }
            if (!inTok) {
                inTok = true;
                quotedWhole = false;
            } else if (quotedWhole) quotedWhole = false;
            cur.appendCodePoint(c);
            i++;
        }
        if (inTok) toks.add(new String[] {cur.toString(), quotedWhole ? "q" : null});
        return toks;
    }

    static String[] named(String tok) {
        if (tok.startsWith("\"")) {
            int[] cps = tok.codePoints().toArray();
            Parsed p;
            try {
                p = parseInline(cps, 0);
            } catch (TreeIndentedException e) {
                throw err("« nom=valeur » attendu : " + js(tok));
            }
            if (!(p.value instanceof String name) || p.end >= cps.length || cps[p.end] != '=') throw err("« nom=valeur » attendu : " + js(tok));
            return new String[] {name, new String(cps, p.end + 1, cps.length - p.end - 1)};
        }
        int at = tok.indexOf('=');
        if (at <= 0) throw err("« nom=valeur » attendu : " + js(tok));
        return new String[] {tok.substring(0, at), tok.substring(at + 1)};
    }

    private static boolean isNamed(String tok) {
        if (tok.startsWith("\"")) {
            try {
                int[] cps = tok.codePoints().toArray();
                Parsed p = parseInline(cps, 0);
                return p.value instanceof String && p.end < cps.length && cps[p.end] == '=';
            } catch (TreeIndentedException e) {
                return false;
            }
        }
        int at = tok.indexOf('=');
        return at > 0 && IKEY_OK.matcher(tok.substring(0, at)).matches();
    }

    static List<String> rawTokens(String line) {
        List<String> out = new ArrayList<>();
        StringBuilder cur = new StringBuilder();
        boolean quoted = false;
        int depth = 0;
        int[] rs = line.codePoints().toArray();
        int i = 0;
        while (i < rs.length) {
            int ch = rs[i];
            if (depth > 0 && !quoted && Compact.isSpace(ch)) {
                int prev = 0;
                int[] c = cur.codePoints().toArray();
                for (int k = c.length - 1; k >= 0; k--) {
                    if (!Compact.isSpace(c[k])) {
                        prev = c[k];
                        break;
                    }
                }
                int j = i;
                while (j < rs.length && Compact.isSpace(rs[j])) j++;
                int nxt = j < rs.length ? rs[j] : 0;
                if ((prev != 0 && "[{,:".indexOf(prev) >= 0) || (nxt != 0 && "]},:".indexOf(nxt) >= 0)) {
                    i = j;
                    continue;
                }
                throw err("espace dans une valeur en ligne (mettre le texte entre guillemets) : " + js(line));
            }
            int last = cur.length() > 0 ? cur.codePointBefore(cur.length()) : 0;
            if (!quoted && (ch == '[' || ch == '{') && (depth > 0 || cur.length() == 0 || last == '=' || last == '?')) depth++;
            else if (!quoted && (ch == ']' || ch == '}') && depth > 0) depth--;
            if (quoted) {
                cur.appendCodePoint(ch);
                if (ch == '\\' && i + 1 < rs.length) {
                    cur.appendCodePoint(rs[i + 1]);
                    i += 2;
                    continue;
                }
                if (ch == '"') quoted = false;
            } else if (ch == '"') {
                quoted = true;
                cur.appendCodePoint(ch);
            } else if (Compact.isSpace(ch)) {
                if (cur.length() > 0) {
                    out.add(cur.toString());
                    cur.setLength(0);
                }
            } else cur.appendCodePoint(ch);
            i++;
        }
        if (quoted) throw err("guillemets mal fermes : " + js(line));
        if (cur.length() > 0) out.add(cur.toString());
        return out;
    }

    /** A JSON document as an indented Amthe tree, counts in the headers. */
    public static String encode(Object data) {
        return encode(data, "head", false);
    }

    /**
     * A JSON document as an indented Amthe tree, without loss. counts: "head" ([N] in the headers),
     * "end" (an @end line) or "line" (/N on each parent line); rootLines writes each root field on
     * its own line.
     */
    @SuppressWarnings("unchecked")
    public static String encode(Object data, String counts, boolean rootLines) {
        if (counts == null) counts = "head";
        if (!List.of("head", "end", "line").contains(counts)) throw err("counts : head, end ou line, pas " + counts);
        List<String> head = new ArrayList<>();
        List<Map.Entry<String, List<Map<String, Object>>>> tables = new ArrayList<>();
        List<Map.Entry<String, Object>> fields = new ArrayList<>();
        if (objList(data) != null) {
            head.add("@@list");
            tables.add(Map.entry("_", objList(data)));
        } else if (data instanceof Map<?, ?> dm) {
            Map<String, Object> o = (Map<String, Object>) dm;
            Set<String> kids = new LinkedHashSet<>();
            for (var k : kidsOf(o)) kids.add(k.getKey());
            for (Map.Entry<String, Object> e : o.entrySet()) {
                if (kids.contains(e.getKey())) tables.add(Map.entry(e.getKey(), objList(e.getValue())));
                else fields.add(new java.util.AbstractMap.SimpleEntry<>(e.getKey(), e.getValue()));
            }
            if (tables.isEmpty() && fields.isEmpty()) return "@@= {}";
        } else return "@@= " + inline(data);

        List<String> order = new ArrayList<>();
        Map<String, List<String>> parents = new HashMap<>();
        Map<String, Integer> countOf = new HashMap<>();
        Map<String, List<String>> dense = new HashMap<>();
        Map<String, List<String>> kidsByList = new HashMap<>();
        final String root = "\u0000root";
        for (var t : tables) kidsByList.computeIfAbsent(root, k -> new ArrayList<>()).add(t.getKey());
        for (var t : tables) shape(t.getKey(), t.getValue(), root, order, parents, countOf, dense, kidsByList);

        List<String> lines = new ArrayList<>(head);
        if (!fields.isEmpty() && rootLines) {
            for (var f : fields) {
                List<List<String>> blocks = new ArrayList<>();
                emit(lines, "@@ ", List.of(iname(f.getKey()) + "=" + cell(f.getValue(), blocks)), blocks, -1);
            }
        } else if (!fields.isEmpty()) {
            List<List<String>> blocks = new ArrayList<>();
            List<String> cells = new ArrayList<>();
            for (var f : fields) cells.add(iname(f.getKey()) + "=" + cell(f.getValue(), blocks));
            emit(lines, "@@ ", cells, blocks, -1);
        }
        for (String key : order) {
            List<String> ps = parents.get(key);
            String tag = ps.size() == 1 && ps.get(0).equals(root) ? "" : "^" + String.join(",", ps.stream().map(p -> p.equals(root) ? "." : p).toList());
            String n = counts.equals("head") ? "[" + countOf.get(key) + "]" : "";
            StringBuilder cols = new StringBuilder();
            for (String c : dense.getOrDefault(key, List.of())) cols.append(' ').append(c);
            lines.add("@" + key + n + tag + ":" + cols);
        }
        for (var t : tables) rows(t.getKey(), t.getValue(), root, 0, counts, dense, kidsByList, lines);
        if (counts.equals("end")) {
            StringBuilder b = new StringBuilder("@end");
            for (String k : order) b.append(' ').append(k).append('=').append(countOf.get(k));
            lines.add(b.toString());
        } else if (counts.equals("line")) lines.add("@end");
        return String.join("\n", lines);
    }

    private static void shape(String key, List<Map<String, Object>> objs, String parent, List<String> order, Map<String, List<String>> parents,
            Map<String, Integer> countOf, Map<String, List<String>> dense, Map<String, List<String>> kidsByList) {
        if (!countOf.containsKey(key)) {
            order.add(key);
            countOf.put(key, 0);
            parents.put(key, new ArrayList<>());
        }
        if (!parents.get(key).contains(parent)) parents.get(key).add(parent);
        for (Map<String, Object> o : objs) {
            countOf.merge(key, 1, Integer::sum);
            var kids = kidsOf(o);
            Set<String> kidNames = new LinkedHashSet<>();
            for (var k : kids) kidNames.add(k.getKey());
            List<String> cols = new ArrayList<>();
            for (String k : o.keySet()) if (!kidNames.contains(k) && IKEY_OK.matcher(k).matches()) cols.add(k);
            List<String> d = dense.get(key);
            if (d == null) dense.put(key, cols);
            else dense.put(key, new ArrayList<>(d.stream().filter(cols::contains).toList()));
            for (var k : kids) {
                List<String> l = kidsByList.computeIfAbsent(key, x -> new ArrayList<>());
                if (!l.contains(k.getKey())) l.add(k.getKey());
                shape(k.getKey(), k.getValue(), key, order, parents, countOf, dense, kidsByList);
            }
        }
    }

    private static void emit(List<String> lines, String prefix, List<String> cells, List<List<String>> blocks, int depth) {
        lines.add(prefix + String.join(" ", cells));
        for (List<String> part : blocks) for (String t : part) lines.add("  ".repeat(depth + 1) + (t.isEmpty() ? "|" : "| " + t));
    }

    private static void rows(String key, List<Map<String, Object>> objs, String parent, int depth, String counts, Map<String, List<String>> dense,
            Map<String, List<String>> kidsByList, List<String> lines) {
        String tag = kidsByList.getOrDefault(parent, List.of()).size() > 1 ? key + "> " : "";
        List<String> cols = dense.getOrDefault(key, List.of());
        for (Map<String, Object> o : objs) {
            var kids = kidsOf(o);
            Set<String> kidNames = new LinkedHashSet<>();
            for (var k : kids) kidNames.add(k.getKey());
            List<List<String>> blocks = new ArrayList<>();
            List<String> cells = new ArrayList<>();
            for (String c : cols) cells.add(cell(o.get(c), blocks));
            for (Map.Entry<String, Object> e : o.entrySet()) {
                if (!cols.contains(e.getKey()) && !kidNames.contains(e.getKey())) cells.add(iname(e.getKey()) + "=" + cell(e.getValue(), blocks));
            }
            if (counts.equals("line") && !kids.isEmpty()) {
                if (cells.isEmpty()) cells.add(".");
                int total = 0;
                for (var k : kids) total += k.getValue().size();
                cells.add("/" + total);
            }
            emit(lines, "  ".repeat(depth) + tag, cells.isEmpty() ? List.of(".") : cells, blocks, depth);
            for (var k : kids) rows(k.getKey(), k.getValue(), key, depth + 1, counts, dense, kidsByList, lines);
        }
    }

    private static String headName(String line) {
        return Compact.trim(line).split(":", 2)[0].split("\\[", 2)[0].split("\\^", 2)[0];
    }

    private static String withExpectedHeaders(String text, List<String> headers, List<String> warnings) {
        List<String> lines = new ArrayList<>(List.of(text.split("\n", -1)));
        Set<String> declared = new LinkedHashSet<>();
        for (String l : lines) {
            String t = Compact.trim(l);
            if (t.startsWith("@") && !t.startsWith("@@")) declared.add(headName(l));
        }
        List<String> missing = new ArrayList<>();
        for (String raw : headers) {
            String h = Compact.trim(raw);
            if (!h.startsWith("@") || h.startsWith("@@")) throw err("en-tete attendu illisible : " + js(h));
            if (!declared.contains(headName(h))) missing.add(h);
        }
        if (missing.isEmpty()) return text;
        int at = 0;
        while (at < lines.size() && (Compact.trim(lines.get(at)).isEmpty() || Compact.trim(lines.get(at)).startsWith("@"))) at++;
        if (warnings != null) for (String h : missing) warnings.add("en-tete absent, fourni par l'appelant : " + h);
        lines.addAll(at, missing);
        return String.join("\n", lines);
    }

    /** The header lines of a sample document's tree, without [N] (to pass to {@link #decode}). */
    public static List<String> headers(Object sample) {
        List<String> out = new ArrayList<>();
        for (String l : encode(sample).split("\n", -1)) {
            if (l.startsWith("@") && !l.startsWith("@@") && !l.startsWith("@end")) out.add(COUNT_TAG.matcher(l).replaceFirst(""));
        }
        return out;
    }

    /** Reads an indented tree strictly. */
    public static Object decode(String text) {
        return decode(text, false, null, null);
    }

    private static final class Head {
        Integer n;
        List<String> cols;
    }

    private static final class Entry {
        int depth, seen, line;
        Map<String, Object> obj;
        String key;
        Integer expected;
    }

    /**
     * An indented Amthe tree back to a JSON document, without ever guessing. lenient accepts, for a
     * text a model wrote, a wrong [N], missing last columns and another indentation; warnings
     * receives what was tolerated (may be null); headers are the expected headers (a missing one is
     * added, with a warning; one present is never replaced; may be null). A tree of version 2
     * ({@link TreeV2}) is recognized by its first line and read too.
     */
    @SuppressWarnings("unchecked")
    public static Object decode(String text, boolean lenient, List<String> warnings, List<String> headers) {
        if (headers != null && !headers.isEmpty()) text = withExpectedHeaders(text, headers, warnings);
        else if (TreeV2.isTreeV2(text)) return TreeV2.decode(text, lenient, warnings);
        Map<String, Head> heads = new LinkedHashMap<>();
        Map<String, List<String>> kidsByList = new HashMap<>();
        List<String> rootKeys = new ArrayList<>();
        Map<String, Object> root = new LinkedHashMap<>();
        List<Entry> stack = new ArrayList<>();
        Map<String, Integer> seen = new HashMap<>();
        String asList = null;
        Object value = null;
        boolean ended = false;
        List<Integer> widths = new ArrayList<>(List.of(0));
        String[] lines = text.split("\n", -1);
        if (lenient) {
            for (int k = 0; k < lines.length; k++) {
                String line = lines[k];
                int a = 0;
                while (a < line.length() && (line.charAt(a) == ' ' || line.charAt(a) == '\t')) a++;
                lines[k] = line.substring(0, a).replace("\t", "    ") + line.substring(a);
            }
        }
        int[] i = {0};
        while (i[0] < lines.length) {
            String line = lines[i[0]];
            int n = i[0] + 1;
            i[0]++;
            if (Compact.trim(line).isEmpty()) continue;
            if (ended) throw err("ligne " + n + " : contenu apres « @end »");
            if (END.matcher(line).matches()) {
                ended = true;
                List<String> fs = Compact.fields(Compact.trim(line));
                for (String tok : fs.subList(1, fs.size())) {
                    int at = tok.indexOf('=');
                    String name = at < 0 ? tok : tok.substring(0, at), num = at < 0 ? "" : tok.substring(at + 1);
                    if (at < 0 || !num.matches("\\d+")) throw err("ligne " + n + " : « @end nom=nombre ... » attendu : " + js(tok));
                    Head h = heads.get(name);
                    if (h == null) throw err("ligne " + n + " : liste inconnue dans « @end » : " + js(name));
                    if (h.n != null && h.n != Integer.parseInt(num)) throw err("ligne " + n + " : " + name + " compte deux fois, differemment");
                    h.n = Integer.parseInt(num);
                }
                continue;
            }
            if (line.startsWith("@@")) {
                String rest = line.substring(2);
                if (Compact.trim(rest).equals("list")) asList = "list";
                else if (rest.startsWith("=")) {
                    int[] body = Compact.trim(rest.substring(1)).codePoints().toArray();
                    int j = 0;
                    if (body.length > 0) {
                        Parsed p = parseInline(body, 0);
                        value = p.value;
                        j = p.end;
                    }
                    if (body.length == 0 || j != body.length) throw err("ligne " + n + " : valeur de racine illisible : " + js(line));
                    asList = "value";
                } else fill(root, rawTokens(Compact.trim(rest)), List.of(), n, lines, i);
                continue;
            }
            if (line.startsWith("@")) {
                Matcher m = HEAD.matcher(Compact.trim(line));
                if (!m.matches()) throw err("ligne " + n + " : en-tete illisible : " + js(line));
                String key = m.group(1);
                Head h = new Head();
                h.n = m.group(2) != null ? Integer.valueOf(m.group(2)) : null;
                h.cols = Compact.fields(m.group(4) == null ? "" : m.group(4));
                heads.put(key, h);
                for (String p : m.group(3) != null ? m.group(3).split(",", -1) : new String[] {"."}) {
                    if (p.equals(".")) rootKeys.add(key);
                    else kidsByList.computeIfAbsent(p, x -> new ArrayList<>()).add(key);
                }
                continue;
            }
            int indent = 0;
            while (indent < line.length() && line.charAt(indent) == ' ') indent++;
            int depth;
            if (!lenient) {
                if (indent % 2 != 0) throw err("ligne " + n + " : indentation impaire");
                depth = indent / 2;
            } else {
                boolean popped = false;
                while (widths.size() > 1 && indent < widths.get(widths.size() - 1)) {
                    widths.remove(widths.size() - 1);
                    popped = true;
                }
                int top = widths.get(widths.size() - 1);
                if (indent > top && popped) throw err("ligne " + n + " : indentation incoherente");
                if (indent > top) widths.add(indent);
                else if (indent != top) throw err("ligne " + n + " : indentation incoherente");
                depth = widths.size() - 1;
            }
            while (!stack.isEmpty() && stack.get(stack.size() - 1).depth >= depth) close(stack.remove(stack.size() - 1), lenient, warnings);
            if (depth > 0 && (stack.isEmpty() || stack.get(stack.size() - 1).depth != depth - 1)) throw err("ligne " + n + " : element sans parent (indentation)");
            List<String> cands = stack.isEmpty() ? rootKeys : kidsByList.getOrDefault(stack.get(stack.size() - 1).key, List.of());
            List<String> toks = new ArrayList<>(rawTokens(Compact.trim(line)));
            Integer expected = null;
            if (!toks.isEmpty() && SLASH_N.matcher(toks.get(toks.size() - 1)).matches()) {
                expected = Integer.valueOf(toks.remove(toks.size() - 1).substring(1));
                if (toks.isEmpty()) toks.add(".");
            }
            String key;
            if (cands.size() > 1) {
                if (toks.isEmpty() || !toks.get(0).endsWith(">") || !cands.contains(toks.get(0).substring(0, toks.get(0).length() - 1))) {
                    throw err("ligne " + n + " : « nom> » attendu parmi " + Tree.pyJson(cands));
                }
                String t = toks.remove(0);
                key = t.substring(0, t.length() - 1);
            } else if (cands.size() == 1) key = cands.get(0);
            else throw err("ligne " + n + " : aucune liste d'enfants declaree ici");
            List<String> cols = heads.get(key).cols;
            if (toks.size() == 1 && toks.get(0).equals(".") && cols.isEmpty()) toks.clear();
            if (!lenient && toks.size() < cols.size()) throw err("ligne " + n + " : " + key + " attend " + cols.size() + " valeurs");
            int npos = cols.size();
            if (lenient) {
                npos = toks.size();
                for (int k = 0; k < toks.size(); k++) {
                    if (isNamed(toks.get(k))) {
                        npos = k;
                        break;
                    }
                }
                Set<String> namedSet = new LinkedHashSet<>();
                for (String t : toks.subList(npos, toks.size())) if (isNamed(t)) namedSet.add(named(t)[0]);
                List<String> missingCols = new ArrayList<>();
                for (int k = npos; k < cols.size(); k++) if (!namedSet.contains(cols.get(k))) missingCols.add(cols.get(k));
                if (!missingCols.isEmpty() && warnings != null) warnings.add("ligne " + n + " : " + key + " sans " + String.join(", ", missingCols) + " (colonnes absentes)");
            }
            Map<String, Object> obj = new LinkedHashMap<>();
            fill(obj, toks, cols.subList(0, Math.min(npos, cols.size())), n, lines, i);
            Map<String, Object> holder = stack.isEmpty() ? root : stack.get(stack.size() - 1).obj;
            if (!(holder.get(key) instanceof List)) holder.put(key, new ArrayList<>());
            ((List<Object>) holder.get(key)).add(obj);
            seen.merge(key, 1, Integer::sum);
            if (!stack.isEmpty()) stack.get(stack.size() - 1).seen++;
            Entry e = new Entry();
            e.depth = depth;
            e.obj = obj;
            e.key = key;
            e.expected = expected;
            e.line = n;
            stack.add(e);
        }
        while (!stack.isEmpty()) close(stack.remove(stack.size() - 1), lenient, warnings);
        for (Map.Entry<String, Head> e : heads.entrySet()) {
            int got = seen.getOrDefault(e.getKey(), 0);
            Integer hn = e.getValue().n;
            if (hn != null && got != hn) {
                String msg = e.getKey() + "[" + hn + "] annonce, " + got + " element(s) ecrit(s)";
                if (!lenient) throw err(msg);
                if (warnings != null) warnings.add(msg);
            }
        }
        if ("value".equals(asList)) {
            if (!root.isEmpty() || !heads.isEmpty()) throw err("« @@= » : la racine est une valeur, rien d'autre n'est attendu");
            return value;
        }
        if ("list".equals(asList)) {
            for (String k : root.keySet()) if (!k.equals("_")) throw err("« @@list » : seule la liste « _ » est attendue");
            return root.getOrDefault("_", new ArrayList<>());
        }
        return root;
    }

    private static void close(Entry e, boolean lenient, List<String> warnings) {
        if (e.expected != null && !e.expected.equals(e.seen)) {
            String msg = "ligne " + e.line + " : /" + e.expected + " annonce, " + e.seen + " enfant(s) ecrit(s)";
            if (!lenient) throw err(msg);
            if (warnings != null) warnings.add(msg);
        }
    }

    private static void fill(Map<String, Object> obj, List<String> toks, List<String> cols, int n, String[] lines, int[] i) {
        List<Map.Entry<Consumer<String>, Integer>> pending = new ArrayList<>();
        int m = Math.min(cols.size(), toks.size());
        for (int k = 0; k < m; k++) {
            String c = cols.get(k);
            Cell v = cellIn(toks.get(k));
            obj.put(c, v.value);
            if (v.block >= 0) pending.add(Map.entry(x -> obj.put(c, x), v.block));
        }
        for (int k = cols.size(); k < toks.size(); k++) {
            String[] nv = named(toks.get(k));
            Cell v = nv[1].isEmpty() ? new Cell("", -1) : cellIn(nv[1]);
            obj.put(nv[0], v.value);
            if (v.block >= 0) pending.add(Map.entry(x -> obj.put(nv[0], x), v.block));
        }
        for (var p : pending) {
            List<String> part = new ArrayList<>();
            for (int k = 0; k < p.getValue(); k++) {
                if (i[0] >= lines.length) throw err("ligne " + n + " : bloc « | » incomplet");
                String body = lines[i[0]].replaceFirst("^ +", "");
                if (body.equals("|")) part.add("");
                else if (body.startsWith("| ")) part.add(body.substring(2));
                else throw err("ligne " + (i[0] + 1) + " : ligne de bloc « | » attendue : " + js(lines[i[0]]));
                i[0]++;
            }
            p.getKey().accept(String.join("\n", part));
        }
    }
}
