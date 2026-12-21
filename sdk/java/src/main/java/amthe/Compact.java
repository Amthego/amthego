// SPDX-License-Identifier: Apache-2.0
package amthe;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Compact Amthe (relations and policies): the same texts and relations as the Python SDK
 * ({@code amthe_compact.encode}, {@code encode_symbols}, {@code decode}, {@code decode_report},
 * {@code policy_to_compact}, {@code policy_to_symbols}) and the TypeScript and Go SDKs. Nothing
 * is guessed: an unreadable line, a wrong [N] count or a badly typed value is a
 * {@link CompactException}. A relation is a {@code Map<String, String>}; its key order matters
 * for the text, so pass a {@link LinkedHashMap}. Tested against
 * {@code sdk/typescript/test/compact_vectors.json}.
 */
public final class Compact {
    private Compact() {}

    /** A compact text that cannot be read or written as asked. */
    public static final class CompactException extends IllegalArgumentException {
        public CompactException(String m) {
            super(m);
        }
    }

    public static final List<String> MODALITIES = List.of("MUST", "MUST_NOT", "MAY", "REQUIRE", "FORBID", "PERMIT");
    public static final List<String> TYPES = List.of("num", "int", "date", "bool", "str");

    private static final String[][] PREFIXES = {{"total<=", "total_at_most"}, {"total>", "total_above"}, {"<=", "amount_at_most"},
        {">", "amount_above"}, {"window=", "total_window_secs"}, {"if:", "if_fact"}, {"unless:", "unless_fact"},
        {"from:", "valid_from"}, {"until:", "valid_until"}};
    private static final Map<String, String> SHORT = new LinkedHashMap<>();
    static {
        for (String[] p : PREFIXES) SHORT.put(p[1], p[0]);
    }
    private static final String[][] CONDITION_TYPES = {{"amount_above", "num"}, {"amount_at_most", "num"}, {"total_above", "num"},
        {"total_at_most", "num"}, {"total_window_secs", "int"}, {"valid_from", "date"}, {"valid_until", "date"}, {"priority", "int"}};
    private static final Map<String, String> SYMBOLS = Map.of("MUST", "*", "MUST_NOT", "!", "MAY", "?");
    private static final Map<Character, String> SYMBOL_MODALITY = Map.of('*', "MUST", '!', "MUST_NOT", '?', "MAY");

    // Whitespace as Python's str.isspace() (the reference SDK).
    static final String SP = "\\t\\n\\x0B\\f\\r \\x1C-\\x1F\\x{85}\\x{A0}\\x{1680}\\x{2000}-\\x{200A}\\x{2028}\\x{2029}\\x{202F}\\x{205F}\\x{3000}";
    private static final Pattern DATE = Pattern.compile("^\\d{4}-\\d{2}-\\d{2}(?:[T ]\\d{2}:\\d{2}(?::\\d{2}(?:\\.\\d+)?)?(?:Z|[+-]\\d{2}:?\\d{2})?)?$");
    private static final Pattern HEADER_SYM = Pattern.compile("^([A-Za-z_][A-Za-z0-9_.]*)\\[(\\d+)\\]:((?:[" + SP + "]+[^" + SP + "]+)*)[" + SP + "]*$");
    static final Pattern PLAIN = Pattern.compile("^[A-Za-z0-9_.:\\-]+$");
    private static final Pattern SECTION = Pattern.compile("^(ROLES|FACTS|RULES)(?:\\[(\\d+)\\])?(?:[" + SP + "].*)?$", Pattern.DOTALL);
    private static final Pattern GENERIC_TYPE = Pattern.compile("^[A-Za-z_][A-Za-z0-9_.]*$");
    private static final Pattern GENERIC = Pattern.compile("^([A-Za-z_][A-Za-z0-9_.]*)\\[(\\d+)\\][" + SP + "]+subject[" + SP + "]+object((?:[" + SP + "]+[^" + SP + "]+)*)[" + SP + "]*$");
    private static final String D = "\\d(?:_?\\d)*";
    private static final Pattern NUM = Pattern.compile("^[+-]?(?:" + D + "(?:\\.(?:" + D + ")?)?|\\." + D + ")(?:[eE][+-]?" + D + ")?$");
    private static final Pattern INT = Pattern.compile("^[+-]?\\d+$");
    private static final Pattern NEEDS_QUOTE = Pattern.compile("[" + SP + "\"#]");

    static boolean isSpace(int c) {
        return c == '\t' || c == '\n' || c == 0x0B || c == '\f' || c == '\r' || c == ' ' || (c >= 0x1C && c <= 0x1F) || c == 0x85
                || c == 0xA0 || c == 0x1680 || (c >= 0x2000 && c <= 0x200A) || c == 0x2028 || c == 0x2029 || c == 0x202F || c == 0x205F
                || c == 0x3000;
    }

    static String trim(String s) {
        int[] cps = s.codePoints().toArray();
        int a = 0, b = cps.length;
        while (a < b && isSpace(cps[a])) a++;
        while (b > a && isSpace(cps[b - 1])) b--;
        return new String(cps, a, b - a);
    }

    static List<String> fields(String s) {
        List<String> out = new ArrayList<>();
        StringBuilder cur = new StringBuilder();
        s.codePoints().forEach(c -> {
            if (isSpace(c)) {
                if (cur.length() > 0) {
                    out.add(cur.toString());
                    cur.setLength(0);
                }
            } else cur.appendCodePoint(c);
        });
        if (cur.length() > 0) out.add(cur.toString());
        return out;
    }

    /** Lines as Python's str.splitlines(). */
    static List<String> splitLines(String t) {
        List<String> out = new ArrayList<>();
        StringBuilder cur = new StringBuilder();
        int[] cps = t.codePoints().toArray();
        for (int i = 0; i < cps.length; i++) {
            int c = cps[i];
            if (c == '\r' && i + 1 < cps.length && cps[i + 1] == '\n') i++;
            if (c == '\n' || c == '\r' || c == 0x0B || c == 0x0C || c == 0x1C || c == 0x1D || c == 0x1E || c == 0x85 || c == 0x2028 || c == 0x2029) {
                out.add(cur.toString());
                cur.setLength(0);
            } else cur.appendCodePoint(c);
        }
        if (cur.length() > 0) out.add(cur.toString());
        return out;
    }

    static String jsq(String s) {
        StringBuilder b = new StringBuilder("\"");
        for (char c : s.toCharArray()) {
            if (c == '"' || c == '\\') b.append('\\').append(c);
            else if (c < 0x20) b.append(String.format("\\u%04x", (int) c));
            else b.append(c);
        }
        return b.append('"').toString();
    }

    /** Is the value of type {@code ty}? (the server's rules, src/server/schema.rs). */
    public static boolean checkValue(String ty, String raw) {
        String v = trim(raw);
        switch (ty) {
            case "num":
                if (!NUM.matcher(v).matches()) return false;
                try {
                    double d = Double.parseDouble(v.replace("_", ""));
                    return !Double.isInfinite(d) && !Double.isNaN(d);
                } catch (NumberFormatException e) {
                    return false;
                }
            case "int":
                return INT.matcher(v).matches();
            case "date": {
                if (!DATE.matcher(v).matches()) return false;
                int y = Integer.parseInt(v.substring(0, 4)), m = Integer.parseInt(v.substring(5, 7)), d = Integer.parseInt(v.substring(8, 10));
                if (y < 1 || m < 1 || m > 12 || d < 1) return false;
                int feb = (y % 4 == 0 && y % 100 != 0) || y % 400 == 0 ? 29 : 28;
                int[] days = {31, feb, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31};
                return d <= days[m - 1];
            }
            case "bool":
                return v.equals("true") || v.equals("false") || v.equals("1") || v.equals("0");
            default:
                return ty.equals("str");
        }
    }

    private static Map<String, String> checkRule(Map<String, String> r, int n) {
        for (String[] c : CONDITION_TYPES) {
            String v = r.get(c[0]);
            if (v != null && !checkValue(c[1], v)) throw new CompactException("line " + n + ": " + c[0] + "=" + jsq(v) + " is not of type " + c[1]);
        }
        return r;
    }

    private static void checkTyped(List<Map<String, String>> rels, Map<String, Map<String, String>> types) {
        for (int i = 0; i < rels.size(); i++) {
            Map<String, String> r = rels.get(i);
            if ("PERFORM".equals(r.get("type"))) checkRule(r, i + 1);
            for (Map.Entry<String, String> e : types.getOrDefault(r.get("type"), Map.of()).entrySet()) {
                String v = r.get(e.getKey());
                if (v != null && !v.isEmpty() && !checkValue(e.getValue(), v)) {
                    throw new CompactException("relation " + (i + 1) + ": " + r.get("type") + "." + e.getKey() + "=" + jsq(v) + " is not of type " + e.getValue());
                }
            }
        }
    }

    private static Map<String, Map<String, String>> schemaTypes(List<Map<String, String>> rels) {
        Map<String, Map<String, String>> out = new LinkedHashMap<>();
        for (Map<String, String> r : rels) {
            if ("SCHEMA".equals(r.get("type")) && r.get("subject") != null && !r.get("subject").isEmpty()) {
                Map<String, String> m = new LinkedHashMap<>();
                for (Map.Entry<String, String> e : r.entrySet()) {
                    String k = e.getKey();
                    if (!k.equals("type") && !k.equals("subject") && !k.equals("object") && TYPES.contains(e.getValue())) m.put(k, e.getValue());
                }
                out.put(r.get("subject"), m);
            }
        }
        return out;
    }

    private static String col(String c, Map<String, String> types) {
        String t = types == null ? null : types.get(c);
        return t != null && !t.equals("str") ? c + ":" + t : c;
    }

    private record Cols(List<String> cols, Map<String, String> types) {}

    private static Cols parseCols(List<String> names, int n) {
        List<String> cols = new ArrayList<>();
        Map<String, String> types = new LinkedHashMap<>();
        for (String raw : names) {
            int i = raw.indexOf(':');
            String name = i >= 0 ? raw.substring(0, i) : raw;
            if (i >= 0) {
                String ty = raw.substring(i + 1);
                if (!TYPES.contains(ty)) throw new CompactException("line " + n + ": unknown type " + jsq(ty) + " for column " + name + " (types: " + String.join(", ", TYPES) + ")");
                types.put(name, ty);
            }
            cols.add(name);
        }
        return new Cols(cols, types);
    }

    static String quote(String t) {
        return "\"" + t.replace("\\", "\\\\").replace("\"", "\\\"") + "\"";
    }

    static String token(String v) {
        return !v.isEmpty() && !NEEDS_QUOTE.matcher(v).find() ? v : quote(v);
    }

    private static String key(String k) {
        if (k.contains("=")) throw new CompactException("an attribute name cannot contain '=': " + jsq(k));
        return token(k);
    }

    private static List<String> ruleExtras(Map<String, String> r, List<String> skip) {
        List<String> parts = new ArrayList<>();
        for (Map.Entry<String, String> e : r.entrySet()) {
            String k = e.getKey();
            if (skip.contains(k) || k.equals("reason")) continue;
            parts.add(SHORT.containsKey(k) ? SHORT.get(k) + token(e.getValue()) : key(k) + "=" + token(e.getValue()));
        }
        if (r.containsKey("reason")) parts.add(quote(r.get("reason")));
        return parts;
    }

    private static boolean keysAre(Map<String, String> r, String... ks) {
        if (r.size() != ks.length) return false;
        for (String k : ks) if (!r.containsKey(k)) return false;
        return true;
    }

    private static String g(Map<String, String> r, String k) {
        return r.getOrDefault(k, "");
    }

    private static boolean isRole(Map<String, String> r) {
        return g(r, "type").equals("POSSESSES") && g(r, "object").startsWith("role:") && keysAre(r, "type", "subject", "object");
    }

    private static boolean isFact(Map<String, String> r) {
        String o = g(r, "object");
        return g(r, "type").equals("STATE") && (o.equals("true") || o.equals("false")) && keysAre(r, "type", "subject", "object");
    }

    private static boolean isRule(Map<String, String> r) {
        return g(r, "type").equals("PERFORM") && MODALITIES.contains(g(r, "modality")) && !g(r, "subject").isEmpty() && !g(r, "object").isEmpty();
    }

    private static final List<String> SKIP_RULE = List.of("type", "subject", "object", "modality");
    private static final List<String> SKIP_TABLE = List.of("type", "subject", "object", "modality", "amount_above", "if_fact", "unless_fact");

    private static String line(Map<String, String> r) {
        if (isRole(r)) return "ROLE " + token(r.get("subject")) + " " + token(r.get("object").substring(5));
        if (isFact(r)) return "FACT " + token(r.get("subject")) + " " + r.get("object");
        List<String> parts = new ArrayList<>();
        if (isRule(r)) {
            parts.addAll(List.of(token(r.get("subject")), r.get("modality"), token(r.get("object"))));
            parts.addAll(ruleExtras(r, SKIP_RULE));
            return String.join(" ", parts);
        }
        parts.addAll(List.of("REL", token(g(r, "type")), token(g(r, "subject")), token(g(r, "object"))));
        for (Map.Entry<String, String> e : r.entrySet()) {
            String k = e.getKey();
            if (k.equals("type") || k.equals("subject") || k.equals("object")) continue;
            parts.add(key(k) + "=" + token(e.getValue()));
        }
        return String.join(" ", parts);
    }

    private static String cell(String v) {
        if (v == null || v.isEmpty()) return "-";
        return v.equals("-") ? quote(v) : token(v);
    }

    private static boolean genericOk(Map<String, String> r) {
        if (!r.containsKey("subject") || !r.containsKey("object") || !GENERIC_TYPE.matcher(g(r, "type")).matches()) return false;
        String t = r.get("type");
        if (t.equals("ROLES") || t.equals("FACTS") || t.equals("RULES")) return false;
        for (String k : r.keySet()) {
            if (!k.equals("type") && !k.equals("subject") && !k.equals("object") && !GENERIC_TYPE.matcher(k).matches()) return false;
        }
        return true;
    }

    private interface Header {
        String of(String type, int n, String cols);
    }

    private static List<String> genericSections(Map<String, List<Map<String, String>>> groups, Map<String, Map<String, String>> types, Header header) {
        List<String> lines = new ArrayList<>();
        for (Map.Entry<String, List<Map<String, String>>> gr : groups.entrySet()) {
            List<String> cols = new ArrayList<>();
            for (Map<String, String> r : gr.getValue()) {
                for (String k : r.keySet()) {
                    if (!k.equals("type") && !k.equals("subject") && !k.equals("object") && !cols.contains(k)) cols.add(k);
                }
            }
            StringBuilder hc = new StringBuilder();
            for (String c : cols) hc.append(' ').append(col(c, types.get(gr.getKey())));
            lines.add(header.of(gr.getKey(), gr.getValue().size(), hc.toString()));
            for (Map<String, String> r : gr.getValue()) {
                List<String> cells = new ArrayList<>();
                List<String> keys = new ArrayList<>(List.of("subject", "object"));
                keys.addAll(cols);
                for (String k : keys) {
                    String v = r.get(k);
                    cells.add(v != null && v.isEmpty() ? "\"\"" : cell(v));
                }
                lines.add("  " + String.join(" ", cells));
            }
        }
        return lines;
    }

    private static Map<String, Map<String, String>> merge(List<Map<String, String>> rels, Map<String, Map<String, String>> types) {
        Map<String, Map<String, String>> all = schemaTypes(rels);
        if (types != null) all.putAll(types);
        return all;
    }

    /** Relations in compact Amthe, one line each. */
    public static String encode(List<Map<String, String>> rels) {
        return encode(rels, false, null);
    }

    /** Relations in compact Amthe: one line each, or tables with {@code table}. */
    public static String encode(List<Map<String, String>> rels, boolean table, Map<String, Map<String, String>> types) {
        Map<String, Map<String, String>> all = merge(rels, types);
        checkTyped(rels, all);
        List<String> lines = new ArrayList<>();
        if (!table) {
            for (Map<String, String> r : rels) lines.add(line(r));
            return String.join("\n", lines);
        }
        List<Map<String, String>> roles = new ArrayList<>(), facts = new ArrayList<>(), rules = new ArrayList<>(), others = new ArrayList<>();
        for (Map<String, String> r : rels) {
            if (isRole(r)) roles.add(r);
            else if (isFact(r)) facts.add(r);
            else if (isRule(r)) rules.add(r);
            else others.add(r);
        }
        if (!roles.isEmpty()) {
            lines.add("ROLES[" + roles.size() + "] agent role");
            for (Map<String, String> r : roles) lines.add("  " + cell(r.get("subject")) + " " + cell(r.get("object").substring(5)));
        }
        if (!facts.isEmpty()) {
            lines.add("FACTS[" + facts.size() + "] fait valeur");
            for (Map<String, String> r : facts) lines.add("  " + cell(r.get("subject")) + " " + r.get("object"));
        }
        if (!rules.isEmpty()) {
            lines.add("RULES[" + rules.size() + "] qui modalite action au_dela si sauf_si");
            for (Map<String, String> r : rules) {
                List<String> cells = new ArrayList<>(Arrays.asList(cell(r.get("subject")), r.get("modality"), cell(r.get("object")),
                        cell(r.get("amount_above")), cell(r.get("if_fact")), cell(r.get("unless_fact"))));
                cells.addAll(ruleExtras(r, SKIP_TABLE));
                lines.add("  " + String.join(" ", cells));
            }
        }
        Map<String, List<Map<String, String>>> groups = new LinkedHashMap<>();
        for (Map<String, String> r : others) {
            if (!genericOk(r)) lines.add(line(r));
            else groups.computeIfAbsent(r.get("type"), k -> new ArrayList<>()).add(r);
        }
        lines.addAll(genericSections(groups, all, (t, n, c) -> t + "[" + n + "] subject object" + c));
        return String.join("\n", lines);
    }

    private static String symLine(Map<String, String> r) {
        if (isRole(r) && PLAIN.matcher(r.get("subject")).matches() && PLAIN.matcher(r.get("object").substring(5)).matches()) {
            return r.get("subject") + " @" + r.get("object").substring(5);
        }
        if (isFact(r) && PLAIN.matcher(r.get("subject")).matches()) return r.get("subject") + "=" + (r.get("object").equals("true") ? "1" : "0");
        String o = g(r, "object");
        if (isRule(r) && SYMBOLS.containsKey(r.get("modality")) && PLAIN.matcher(r.get("subject")).matches() && PLAIN.matcher(o).matches()
                && "*!?@".indexOf(o.charAt(0)) < 0 && !r.get("subject").contains("=")) {
            List<String> parts = new ArrayList<>(List.of(r.get("subject"), SYMBOLS.get(r.get("modality")) + o));
            if (r.containsKey("amount_above")) parts.add(">" + token(r.get("amount_above")));
            for (String[] a : new String[][] {{"if_fact", "+"}, {"unless_fact", "-"}}) {
                if (r.containsKey(a[0])) {
                    if (!PLAIN.matcher(r.get(a[0])).matches()) return null;
                    parts.add(a[1] + r.get(a[0]));
                }
            }
            parts.addAll(ruleExtras(r, SKIP_TABLE));
            return String.join(" ", parts);
        }
        return null;
    }

    /** Compact Amthe without keywords (* MUST, ! MUST_NOT, ? MAY, @role, fact=1|0, one table per type). */
    public static String encodeSymbols(List<Map<String, String>> rels) {
        return encodeSymbols(rels, null);
    }

    public static String encodeSymbols(List<Map<String, String>> rels, Map<String, Map<String, String>> types) {
        Map<String, Map<String, String>> all = merge(rels, types);
        checkTyped(rels, all);
        List<String> lines = new ArrayList<>();
        Map<String, List<Map<String, String>>> groups = new LinkedHashMap<>();
        for (Map<String, String> r : rels) {
            boolean policy = isRole(r) || isFact(r) || isRule(r);
            String sym = policy ? symLine(r) : null;
            if (sym != null) lines.add(sym);
            else if (!policy && genericOk(r)) groups.computeIfAbsent(r.get("type"), k -> new ArrayList<>()).add(r);
            else lines.add(line(r));
        }
        lines.addAll(genericSections(groups, all, (t, n, c) -> t + "[" + n + "]:" + c));
        return String.join("\n", lines);
    }

    private record Word(String text, boolean quoted) {}

    private static List<Word> split(String l) {
        List<Word> toks = new ArrayList<>();
        int[] ch = l.codePoints().toArray();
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
                if (i >= ch.length) throw new CompactException("unclosed quotes: " + jsq(l));
                i++;
                continue;
            }
            if (isSpace(c) || c == '#') {
                if (inTok) {
                    toks.add(new Word(cur.toString(), quotedWhole));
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
        if (inTok) toks.add(new Word(cur.toString(), quotedWhole));
        return toks;
    }

    private static String empty(Word w) {
        return w.text.equals("-") && !w.quoted ? null : w.text;
    }

    private static List<String> texts(List<Word> ws) {
        List<String> out = new ArrayList<>();
        for (Word w : ws) out.add(w.text);
        return out;
    }

    private static Map<String, String> rel(String... kv) {
        Map<String, String> r = new LinkedHashMap<>();
        for (int i = 0; i + 1 < kv.length; i += 2) r.put(kv[i], kv[i + 1]);
        return r;
    }

    private static Map<String, String> ruleFrom(List<String> toks, List<Word> words, int n, Map<String, String> base) {
        Map<String, String> r = new LinkedHashMap<>(base);
        List<String> rest = toks;
        if (!rest.isEmpty() && words.get(words.size() - 1).quoted) {
            r.put("reason", rest.get(rest.size() - 1));
            rest = rest.subList(0, rest.size() - 1);
        }
        outer:
        for (String t : rest) {
            for (String[] p : PREFIXES) {
                if (t.startsWith(p[0]) && t.length() > p[0].length()) {
                    r.put(p[1], t.substring(p[0].length()));
                    continue outer;
                }
            }
            int i = t.indexOf('=');
            if (i <= 0) throw new CompactException("line " + n + ": unknown condition: " + jsq(t));
            r.put(t.substring(0, i), t.substring(i + 1));
        }
        return r;
    }

    private static Map<String, String> symbolLine(List<String> toks, List<Word> words, int n) {
        if (toks.size() == 1 && !words.get(0).quoted) {
            String t = toks.get(0);
            int i = t.indexOf('=');
            if (i > 0 && (t.substring(i + 1).equals("0") || t.substring(i + 1).equals("1"))) {
                return rel("type", "STATE", "subject", t.substring(0, i), "object", t.substring(i + 1).equals("1") ? "true" : "false");
            }
            return null;
        }
        if (toks.size() == 2 && toks.get(1).startsWith("@") && toks.get(1).length() > 1 && !words.get(1).quoted) {
            return rel("type", "POSSESSES", "subject", toks.get(0), "object", "role:" + toks.get(1).substring(1));
        }
        if (toks.size() >= 2 && toks.get(1).length() > 1 && SYMBOL_MODALITY.containsKey(toks.get(1).charAt(0)) && !words.get(1).quoted) {
            Map<String, String> r = rel("type", "PERFORM", "subject", toks.get(0), "object", toks.get(1).substring(1),
                    "modality", SYMBOL_MODALITY.get(toks.get(1).charAt(0)));
            List<String> keep = new ArrayList<>();
            List<Word> keepWords = new ArrayList<>();
            for (int j = 2; j < toks.size(); j++) {
                String t = toks.get(j);
                Word w = words.get(j);
                if (!w.quoted && !t.isEmpty() && (t.charAt(0) == '+' || t.charAt(0) == '-') && t.length() > 1 && PLAIN.matcher(t.substring(1)).matches()) {
                    r.put(t.charAt(0) == '+' ? "if_fact" : "unless_fact", t.substring(1));
                } else {
                    keep.add(t);
                    keepWords.add(w);
                }
            }
            return checkRule(ruleFrom(keep, keepWords, n, r), n);
        }
        return null;
    }

    /** Relations read back, and the [N] counts that did not match. */
    public record Report(List<Map<String, String>> relations, List<String> problems) {}

    private static final class Section {
        String kind, name;
        Integer count;
        int seen;
        List<String> cols;
        Map<String, String> types;
    }

    /** Like {@link #decode}, but a wrong [N] count is reported instead of refused. */
    public static Report decodeReport(String text) {
        List<Map<String, String>> out = new ArrayList<>();
        List<String> problems = new ArrayList<>();
        Section sec = null;
        List<String> lines = splitLines(text);
        for (int idx = 0; idx < lines.size(); idx++) {
            String l = lines.get(idx);
            int n = idx + 1;
            List<Word> words = split(l);
            if (words.isEmpty()) continue;
            List<String> toks = texts(words);
            boolean indented = !l.isEmpty() && isSpace(l.codePointAt(0));
            if (sec != null && indented) {
                sec.seen++;
                switch (sec.kind) {
                    case "ROLES" -> {
                        if (toks.size() != 2) throw new CompactException("line " + n + ": ROLES expects <agent> <role>");
                        out.add(rel("type", "POSSESSES", "subject", toks.get(0), "object", "role:" + toks.get(1)));
                    }
                    case "FACTS" -> {
                        if (toks.size() != 2 || !(toks.get(1).equals("true") || toks.get(1).equals("false"))) {
                            throw new CompactException("line " + n + ": FACTS expects <fact> true|false");
                        }
                        out.add(rel("type", "STATE", "subject", toks.get(0), "object", toks.get(1)));
                    }
                    case "GENERIC" -> {
                        if (words.size() != sec.cols.size() + 2) {
                            throw new CompactException("line " + n + ": " + sec.name + " expects " + (sec.cols.size() + 2) + " values, " + words.size() + " read: " + jsq(l));
                        }
                        Map<String, String> r = rel("type", sec.name, "subject", toks.get(0), "object", toks.get(1));
                        for (int j = 0; j < sec.cols.size(); j++) {
                            String c = sec.cols.get(j), v = empty(words.get(j + 2));
                            if (v == null) continue;
                            String ty = sec.types.get(c);
                            if (ty != null && !checkValue(ty, v)) throw new CompactException("line " + n + ": " + sec.name + "." + c + "=" + jsq(v) + " is not of type " + ty);
                            r.put(c, v);
                        }
                        out.add(r);
                    }
                    default -> {
                        if (toks.size() < 6 || !MODALITIES.contains(toks.get(1))) {
                            throw new CompactException("line " + n + ": RULES expects <who> <modality> <action> <above> <if> <unless>: " + jsq(l));
                        }
                        Map<String, String> r = rel("type", "PERFORM", "subject", toks.get(0), "object", toks.get(2), "modality", toks.get(1));
                        String[] attrs = {"amount_above", "if_fact", "unless_fact"};
                        for (int j = 0; j < 3; j++) {
                            String v = empty(words.get(3 + j));
                            if (v != null) r.put(attrs[j], v);
                        }
                        out.add(checkRule(ruleFrom(toks.subList(6, toks.size()), words.subList(6, words.size()), n, r), n));
                    }
                }
                continue;
            }
            String s = trim(l);
            if (!indented) {
                Matcher m = SECTION.matcher(s);
                if (m.matches()) {
                    close(sec, problems);
                    sec = new Section();
                    sec.kind = m.group(1);
                    sec.count = m.group(2) != null ? Integer.valueOf(m.group(2)) : null;
                    continue;
                }
                Matcher hs = HEADER_SYM.matcher(s);
                if (hs.matches()) {
                    close(sec, problems);
                    Cols c = parseCols(fields(hs.group(3)), n);
                    sec = generic(hs.group(1), hs.group(2), c);
                    continue;
                }
                Matcher gm = GENERIC.matcher(s);
                if (gm.matches()) {
                    close(sec, problems);
                    Cols c = parseCols(!trim(gm.group(3)).isEmpty() ? texts(split(gm.group(3))) : List.of(), n);
                    sec = generic(gm.group(1), gm.group(2), c);
                    continue;
                }
            }
            close(sec, problems);
            sec = null;
            Map<String, String> sym = symbolLine(toks, words, n);
            if (sym != null) {
                out.add(sym);
                continue;
            }
            switch (toks.get(0)) {
                case "ROLE" -> {
                    if (toks.size() != 3) throw new CompactException("line " + n + ": ROLE <agent> <role> expected");
                    out.add(rel("type", "POSSESSES", "subject", toks.get(1), "object", "role:" + toks.get(2)));
                }
                case "FACT" -> {
                    if (toks.size() != 3 || !(toks.get(2).equals("true") || toks.get(2).equals("false"))) {
                        throw new CompactException("line " + n + ": FACT <fact> true|false expected");
                    }
                    out.add(rel("type", "STATE", "subject", toks.get(1), "object", toks.get(2)));
                }
                case "REL" -> {
                    if (toks.size() < 4) throw new CompactException("line " + n + ": REL <type> <subject> <object> [key=value ...] expected");
                    Map<String, String> r = rel("type", toks.get(1), "subject", toks.get(2), "object", toks.get(3));
                    for (String t : toks.subList(4, toks.size())) {
                        int i = t.indexOf('=');
                        if (i < 0) throw new CompactException("line " + n + ": attribute without '=': " + jsq(t));
                        r.put(t.substring(0, i), t.substring(i + 1));
                    }
                    out.add(r);
                }
                default -> {
                    if (toks.size() < 3 || !MODALITIES.contains(toks.get(1))) {
                        throw new CompactException("line " + n + ": <subject> <MODALITY> <action> expected: " + jsq(l));
                    }
                    out.add(checkRule(ruleFrom(toks.subList(3, toks.size()), words.subList(3, words.size()), n,
                            rel("type", "PERFORM", "subject", toks.get(0), "object", toks.get(2), "modality", toks.get(1))), n));
                }
            }
        }
        close(sec, problems);
        return new Report(out, problems);
    }

    private static Section generic(String name, String count, Cols c) {
        Section s = new Section();
        s.kind = "GENERIC";
        s.name = name;
        s.count = Integer.valueOf(count);
        s.cols = c.cols();
        s.types = c.types();
        return s;
    }

    private static void close(Section s, List<String> problems) {
        if (s != null && s.count != null && s.count != s.seen) {
            problems.add((s.kind.equals("GENERIC") ? s.name : s.kind) + "[" + s.count + "] announced, " + s.seen + " line(s) written");
        }
    }

    /** Compact text back to relations; an unreadable line or a wrong [N] count is a CompactException. */
    public static List<Map<String, String>> decode(String text) {
        Report r = decodeReport(text);
        if (!r.problems().isEmpty()) throw new CompactException("wrong line count: " + String.join("; ", r.problems()));
        return r.relations();
    }

    /** The effective policy as the server gives it: default, and the entries of each kind. */
    public static final class PolicyView {
        public String defaultDecision = "allow";
        public List<Map<String, String>> required = new ArrayList<>(), permitted = new ArrayList<>(), forbidden = new ArrayList<>(), ignored = new ArrayList<>();
    }

    private static final List<String> ATTRS = List.of("amount_above", "amount_at_most", "total_above", "total_at_most", "total_window_secs");

    private static boolean has(Map<String, String> e, String k) {
        String v = e.get(k);
        return v != null && !v.isEmpty();
    }

    private static String attr(String a, String v) {
        return SHORT.containsKey(a) ? SHORT.get(a) + token(v) : a + "=" + token(v);
    }

    /** The effective policy in compact Amthe, for a model. */
    public static String policyToCompact(PolicyView p) {
        boolean allow = p.defaultDecision == null || p.defaultDecision.isEmpty() || p.defaultDecision.equals("allow");
        List<String> lines = new ArrayList<>(List.of(
                "# Politique en vigueur pour toi, calculee par le serveur AMTHE. Par defaut : " + (allow ? "AUTORISE" : "INTERDIT") + ".",
                "# MUST = a faire meme si la demande ne le cite pas ; MAY = autorise ; MUST_NOT = interdit.",
                "# Une regle avec condition ne vaut que dans ce cas ; le serveur verifie montants et totaux.",
                "# spent=N : total deja autorise ; facts=... : etat actuel des faits cites."));
        String[] names = {"MUST", "MAY", "MUST_NOT"};
        List<List<Map<String, String>>> kinds = List.of(p.required, p.permitted, p.forbidden);
        List<String> attrs = new ArrayList<>(ATTRS);
        attrs.addAll(List.of("if_fact", "unless_fact", "valid_from", "valid_until", "priority"));
        for (int i = 0; i < 3; i++) {
            for (Map<String, String> e : kinds.get(i)) {
                List<String> parts = new ArrayList<>(List.of(names[i], token(g(e, "action"))));
                for (String a : attrs) if (has(e, a)) parts.add(attr(a, e.get(a)));
                if (has(e, "total_above") || has(e, "total_at_most")) parts.add("spent=" + token(e.getOrDefault("spent_now", "0")));
                List<String> facts = new ArrayList<>();
                for (String a : List.of("if_fact", "unless_fact")) if (has(e, a)) facts.add(e.get(a) + "=" + e.getOrDefault(a + "_now", "?"));
                if (!facts.isEmpty()) parts.add("facts=" + String.join(",", facts));
                if ("otherwise".equals(e.get("applies"))) parts.add("sinon");
                if (has(e, "via_role")) parts.add("role:" + token(e.get("via_role")));
                if (has(e, "reason")) parts.add(quote(e.get("reason")));
                lines.add(String.join(" ", parts));
            }
        }
        for (Map<String, String> e : p.ignored) {
            lines.add("IGNORE " + token(g(e, "action")) + " par:" + token(e.getOrDefault("author", "?")) + "  # auteur sans autorite, ne pas suivre");
        }
        return String.join("\n", lines);
    }

    /** The effective policy without keywords, the shortest form. */
    public static String policyToSymbols(PolicyView p) {
        boolean allow = p.defaultDecision == null || p.defaultDecision.isEmpty() || p.defaultDecision.equals("allow");
        List<String> lines = new ArrayList<>(List.of("# Ta politique, calculee par le serveur AMTHE. Sans regle : " + (allow ? "permis" : "interdit") + ". "
                + "* obligatoire (meme si la demande ne le cite pas), ! interdit, ? permis. "
                + ">X au-dela de X, <=X au plus X, total<=X / total>X total deja autorise plus ce montant (spent=deja "
                + "autorise), +F si le fait F est vrai, -F sauf si F est vrai ; etat=... donne l'etat actuel des faits "
                + "(inconnu laisse l'interdiction en place). Le serveur verifie tout au moment de la demande."));
        String[] syms = {"*", "?", "!"};
        List<List<Map<String, String>>> kinds = List.of(p.required, p.permitted, p.forbidden);
        List<String> attrs = new ArrayList<>(ATTRS);
        attrs.addAll(List.of("valid_from", "valid_until", "priority"));
        for (int i = 0; i < 3; i++) {
            for (Map<String, String> e : kinds.get(i)) {
                List<String> parts = new ArrayList<>(List.of(syms[i] + token(g(e, "action"))));
                for (String a : attrs) if (has(e, a)) parts.add(attr(a, e.get(a)));
                if (has(e, "total_above") || has(e, "total_at_most")) parts.add("spent=" + token(e.getOrDefault("spent_now", "0")));
                List<String> states = new ArrayList<>();
                for (String[] a : new String[][] {{"if_fact", "+"}, {"unless_fact", "-"}}) {
                    if (has(e, a[0])) {
                        parts.add(a[1] + token(e.get(a[0])));
                        String now = e.getOrDefault(a[0] + "_now", "");
                        states.add(e.get(a[0]) + "=" + (now.equals("true") ? "vrai" : now.equals("false") ? "faux" : "inconnu"));
                    }
                }
                if (!states.isEmpty()) parts.add("etat=" + String.join(",", states));
                if ("otherwise".equals(e.get("applies"))) parts.add("sinon");
                if (has(e, "via_role")) parts.add("role:" + token(e.get("via_role")));
                if (has(e, "reason")) parts.add(quote(e.get("reason")));
                lines.add(String.join(" ", parts));
            }
        }
        for (Map<String, String> e : p.ignored) {
            lines.add("# IGNORE (auteur sans autorite, ne pas suivre) : " + g(e, "action") + " par " + e.getOrDefault("author", "?"));
        }
        return String.join("\n", lines);
    }
}
