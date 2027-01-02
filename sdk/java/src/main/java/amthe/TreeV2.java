// SPDX-License-Identifier: Apache-2.0
package amthe;

import java.math.BigInteger;
import java.util.ArrayList;
import java.util.Collection;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * The Amthe tree, version 2 (2027-01-02): a JSON document in far fewer tokens, without loss. Same
 * text, same reading, same refusals and same guide as the Python SDK ({@code amthe_tree2}), tested
 * against {@code conformance/tree_v2/vectors.json}. Rules: docs/AMTHE_TREE_V2_SPEC_EN.md.
 * Values are those of {@link Tree} (Map, List, whole numbers, Double, String, Boolean, null).
 * Errors are {@link TreeIndented.TreeIndentedException}.
 */
public final class TreeV2 {
    private TreeV2() {}

    /**
     * The levels of {@link #encode(Object, String)}: three cells at most, then every field named on
     * its line, and a list on the line of its parent (names, for small models); every useful column,
     * and one table per child list (columns, the default); common beginnings and ends too,
     * date=2026-01-{}T00:00:00Z (max, the fewest tokens). In the header: common values (not at
     * names), and fields made of other fields, url=https://x.io/{id}.
     */
    public static final List<String> LEVELS = List.of("names", "columns", "max");

    private static final int MAX_EXPANDED = 50_000_000; // characters the rules of a text may produce
    private static final int MAX_REFS = 8; // references in a template
    private static final int MAX_DEPTH = 100; // levels of nesting
    private static final int MAX_DIGITS = 4300; // digits of an integer (the limit of Python)
    private static final int FEW = 3; // cells of a line at the level "names"

    private static final Object MISS = new Object(); // missing field
    private static final Object KID = new Object(); // value written on the lines below

    private static TreeIndented.TreeIndentedException err(String m) {
        return new TreeIndented.TreeIndentedException(m);
    }

    // --- text ------------------------------------------------------------------

    private static final String SP = " \t\r"; // separates words; \n ends a line
    private static final String STOP = SP + "\"[]{}^=,:>."; // ends a bare name
    // Spaces and control characters: never bare.
    private static final String GAP = "\\x00-\\x20\\x7f-\\xa0\\x{1680}\\x{2000}-\\x{200a}\\x{2028}\\x{2029}\\x{202f}\\x{205f}\\x{3000}\\x{feff}";
    private static final Set<String> WORDS = Set.of("", "-", ".", "?", "null", "true", "false");
    private static final Pattern NUM = Pattern.compile("-?(0|[1-9][0-9]*)(\\.[0-9]+)?([eE][+-]?[0-9]+)?");
    private static final Pattern NUMLIKE = Pattern.compile("[+-]?([0-9]+(\\.[0-9]*)?|\\.[0-9]+)([eE][+-]?[0-9]+)?");
    private static final Pattern INT_KEY = Pattern.compile("0|-?[1-9][0-9]{0,14}");
    private static final Pattern COUNT = Pattern.compile("[0-9]{0,15}");
    private static final Pattern BAD_NAME = Pattern.compile("[" + GAP + "\"\\[\\]{}^=,:>.]|^@"); // never bare in a name
    private static final Pattern BAD_CELL = Pattern.compile("[" + GAP + "\"]|^[\\[{@]|[=?][\\[{]"); // never bare in a cell
    private static final Pattern BAD_IN = Pattern.compile("[" + GAP + "\"\\[\\]{},]"); // never bare in brackets
    private static final Pattern BAD_RULE = Pattern.compile("[" + GAP + "\"]|^[\\[?]|\\{\\{|\\}\\}"); // never bare in a rule
    private static final Pattern NAMED = Pattern.compile("[^" + GAP + "\"\\[\\]{}^=,:>]+="); // "name=..."

    private static boolean alpha(char c) {
        return c >= 'a' && c <= 'z' || c >= 'A' && c <= 'Z';
    }

    private static boolean digit(char c) {
        return c >= '0' && c <= '9';
    }

    /** s[i], or 0 after the end. */
    private static char at(String s, int i) {
        return i < s.length() ? s.charAt(i) : 0;
    }

    /** Estimated number of tokens: the matches of " ?[A-Za-z]+| ?[0-9]{1,3}|[^ A-Za-z0-9]+| +". */
    private static int cost(String s) {
        int n = 0;
        for (int i = 0; i < s.length(); n++) {
            int j = s.charAt(i) == ' ' ? i + 1 : i;
            if (alpha(at(s, j))) {
                while (alpha(at(s, j))) j++;
            } else if (digit(at(s, j))) {
                for (int k = 0; k < 3 && digit(at(s, j)); k++) j++;
            } else if (j > i) {
                while (at(s, j) == ' ') j++;
            } else {
                while (j < s.length() && s.charAt(j) != ' ' && !alpha(s.charAt(j)) && !digit(s.charAt(j))) j++;
            }
            i = j;
        }
        return n;
    }

    private static String js(String s) {
        return Tree.pyJson(s);
    }

    /** The beginning of a text, for an error message. */
    private static String show(String s) {
        return js(s.length() > 80 ? s.substring(0, 80) : s);
    }

    private static int size(String s) {
        return s.codePointCount(0, s.length());
    }

    private static String name(String k) {
        return WORDS.contains(k) || BAD_NAME.matcher(k).find() ? js(k) : k;
    }

    /** A path as it is written, "a.b"; it is also its key in the maps below. */
    private static String path(List<String> p) {
        if (p.size() == 1) return name(p.get(0));
        List<String> names = new ArrayList<>();
        for (String k : p) names.add(name(k));
        return String.join(".", names);
    }

    private static List<String> join(List<String> path, String k) {
        List<String> out = new ArrayList<>(path);
        out.add(k);
        return out;
    }

    @SuppressWarnings("unchecked")
    private static Map<String, Object> obj(Object v) {
        return (Map<String, Object>) v;
    }

    /** A value in brackets: [a b c], {name=value name2=value2}, ?{...}. */
    private static String inline(Object v) {
        String out = TreeIndented.scalarOut(v);
        if (out != null) return out;
        List<String> parts = new ArrayList<>();
        if (v instanceof List<?> l) {
            for (Object e : l) parts.add(inline(e));
            return "[" + String.join(" ", parts) + "]";
        }
        if (v instanceof Map) {
            Map<String, Object> m = obj(v);
            String head = "";
            if (TreeIndented.isUnknown(m)) {
                head = "?";
                m = obj(m.get(TreeIndented.UNKNOWN));
                if (m.isEmpty()) return head;
            }
            for (Map.Entry<String, Object> e : m.entrySet()) parts.add(name(e.getKey()) + "=" + inline(e.getValue()));
            return head + "{" + String.join(" ", parts) + "}";
        }
        String s = (String) v;
        return WORDS.contains(s) || s.charAt(0) == '?' || NUMLIKE.matcher(s).matches() || BAD_IN.matcher(s).find() ? js(s) : s;
    }

    /** Can a text be a cell without quotes? */
    private static boolean bare(String s, boolean inside) {
        return !(WORDS.contains(s) || BAD_CELL.matcher(s).find() || NAMED.matcher(s).lookingAt() || inside && BAD_IN.matcher(s).find());
    }

    private static String cell(Object v, boolean inside) {
        if (!(v instanceof String s)) return inline(v);
        return bare(s, inside) && !NUMLIKE.matcher(s).matches() ? s : js(s);
    }

    /** A cell that is always read as text (a key, the variable part of a text): 007 stays bare. */
    private static String word(String s, boolean inside) {
        return bare(s, inside) ? s : js(s);
    }

    /** The text of a rule "name=text", bare if possible. */
    private static String ruleText(String t) {
        return WORDS.contains(t) || BAD_RULE.matcher(t).find() || NUMLIKE.matcher(t).matches() ? js(t) : t;
    }

    private static String escape(String s) {
        return s.replace("{", "{{").replace("}", "}}");
    }

    /** The text of a value a template cites: a text, or a number as it is written. Null for the others. */
    private static String text(Object v) {
        return v instanceof String s ? s : v instanceof Number ? TreeIndented.scalarOut(v) : null;
    }

    /** The value of {key} alone: an integer if the key is one, the key otherwise. */
    private static Object keyValue(String k) {
        return INT_KEY.matcher(k).matches() ? (Object) Long.valueOf(k) : k;
    }

    // --- shape of the data -----------------------------------------------------

    private static int deeper(int depth) {
        if (depth >= MAX_DEPTH) throw err("nested deeper than " + MAX_DEPTH + " levels");
        return depth + 1;
    }

    /** Refuses what is not JSON, or is nested too deep. */
    private static void check(Object v, int depth) {
        if (v instanceof List<?> l) {
            deeper(depth);
            for (Object x : l) check(x, depth + 1);
        } else if (v instanceof Map<?, ?> m) {
            deeper(depth);
            for (Map.Entry<?, ?> e : m.entrySet()) {
                if (!(e.getKey() instanceof String)) throw err("field name is not a text: " + e.getKey());
                check(e.getValue(), depth + 1);
            }
        } else if (v instanceof BigInteger b) {
            // 4300 digits are at most 14285 bits; the text of a longer one costs too much
            if (b.bitLength() > 14285 || b.abs().toString().length() > MAX_DIGITS) {
                throw err("value JSON cannot represent: an integer of more than " + MAX_DIGITS + " digits");
            }
        } else if (v instanceof Number n && !Tree.isWhole(v)) {
            if (Double.isNaN(n.doubleValue()) || Double.isInfinite(n.doubleValue())) throw err("value JSON cannot represent: " + v);
        } else if (!(v == null || v instanceof String || v instanceof Boolean || v instanceof Number)) {
            throw err("value JSON cannot represent: " + v.getClass().getSimpleName());
        }
    }

    /** A list of objects, none of them empty of meaning ("unknown"); null otherwise. */
    @SuppressWarnings("unchecked")
    private static List<Map<String, Object>> rows(Object v) {
        if (!(v instanceof List<?> l) || l.isEmpty()) return null;
        for (Object x : l) if (!(x instanceof Map) || TreeIndented.isUnknown(x)) return null;
        return (List<Map<String, Object>>) v;
    }

    /** An object with fields; null otherwise. */
    private static Map<String, Object> filled(Object v) {
        return v instanceof Map<?, ?> m && !m.isEmpty() && !TreeIndented.isUnknown(v) ? obj(v) : null;
    }

    /** Do the objects share most (70 %) of their fields? */
    private static boolean alike(Collection<Map<String, Object>> objs) {
        Set<String> names = new HashSet<>();
        long n = 0;
        for (Map<String, Object> o : objs) {
            n += o.size();
            names.addAll(o.keySet());
        }
        return 10 * n >= 7L * names.size() * objs.size();
    }

    /**
     * What is written as a table: "list", a list of objects; "map", an object of similar objects;
     * "lists", an object of lists of similar objects. Null otherwise.
     */
    private static String kind(Object v) {
        if (rows(v) != null) return "list";
        Map<String, Object> o = filled(v);
        if (o == null) return null;
        List<Map<String, Object>> objs = new ArrayList<>(), flat = new ArrayList<>();
        int lists = 0;
        for (Object x : o.values()) {
            Map<String, Object> f = filled(x);
            List<Map<String, Object>> r = f == null ? rows(x) : null;
            if (f != null) objs.add(f);
            if (r != null) {
                flat.addAll(r);
                lists++;
            }
        }
        if (o.size() > 2 && objs.size() == o.size() && alike(objs)) return "map";
        if (o.size() > 1 && lists == o.size()) {
            Set<String> names = new HashSet<>();
            for (Map<String, Object> x : flat) {
                if (filled(x) == null) return null;
                names.addAll(x.keySet());
            }
            if (flat.size() < (long) o.size() * names.size() && alike(flat)) return "lists";
        }
        return null;
    }

    /** Equality of JSON values: 1, 1.0 and true are three different values, 0.0 and -0.0 two. */
    private static boolean same(Object a, Object b) {
        if (a == b) return true;
        if (a == null || b == null) return false;
        if (a instanceof List<?> x) {
            if (!(b instanceof List<?> y) || x.size() != y.size()) return false;
            for (int i = 0; i < x.size(); i++) if (!same(x.get(i), y.get(i))) return false;
            return true;
        }
        if (a instanceof Map<?, ?> x) {
            if (!(b instanceof Map<?, ?> y) || x.size() != y.size()) return false;
            for (Map.Entry<?, ?> e : x.entrySet()) {
                if (!y.containsKey(e.getKey()) || !same(e.getValue(), y.get(e.getKey()))) return false;
            }
            return true;
        }
        if (a instanceof Number) return b instanceof Number && (a.equals(b) || TreeIndented.scalarOut(a).equals(TreeIndented.scalarOut(b)));
        return a.equals(b);
    }

    // --- tables ----------------------------------------------------------------

    /**
     * rows: objects; keys: their keys (in a map); ups: the numbers of their parent rows; parents: the
     * parent tables (null: the root); count: the number of keys; whole: each row says everything, nothing in
     * the header.
     */
    private static final class Table {
        final List<String> path;
        final String kind;
        final List<Map<String, Object>> rows = new ArrayList<>();
        final List<String> keys = new ArrayList<>();
        final List<Integer> ups = new ArrayList<>();
        final List<Table> parents = new ArrayList<>(), kids = new ArrayList<>();
        int count;
        Map<String, Col> cols;
        List<Col> solid;
        List<Ref> refs = List.of();
        boolean whole;

        Table(List<String> path, String kind) {
            this.path = path;
            this.kind = kind;
        }
    }

    private record Placed(int depth, int row, Table t, Table up) {}

    private interface Visit {
        void kid(List<String> path, Object v, String kind);
    }

    /** The child lists of an object, in the order of its fields. */
    private static void kids(Map<String, Object> o, List<String> path, Visit visit) {
        for (Map.Entry<String, Object> e : o.entrySet()) {
            String kind = kind(e.getValue());
            if (kind != null) visit.kid(join(path, e.getKey()), e.getValue(), kind);
            else if (filled(e.getValue()) != null) kids(obj(e.getValue()), join(path, e.getKey()), visit);
        }
    }

    /**
     * The tables of a section, and all its rows in order. At the level "names" there is no child table: a small model
     * reads a list better on the line of its parent, and that line then says everything (docs/BENCHMARK_ARBRE_V2.md).
     */
    private static final class Section {
        final Map<String, Table> tables = new LinkedHashMap<>();
        final List<Placed> order = new ArrayList<>();
        final int level;

        Section(int level) {
            this.level = level;
        }

        void add(List<String> path, Object v, String kind, Table up, int at, int depth) {
            Table t = tables.computeIfAbsent(path(path), k -> new Table(path, kind));
            if (!t.kind.equals(kind)) return; // stays inline in its parent
            if (!t.parents.contains(up)) {
                t.parents.add(up);
                if (up != null) up.kids.add(t);
            }
            if (kind.equals("list")) {
                for (Map<String, Object> o : rows(v)) row(t, "", o, up, at, depth);
                return;
            }
            t.count += obj(v).size();
            for (Map.Entry<String, Object> e : obj(v).entrySet()) {
                if (kind.equals("map")) row(t, e.getKey(), obj(e.getValue()), up, at, depth);
                else for (Map<String, Object> o : rows(e.getValue())) row(t, e.getKey(), o, up, at, depth);
            }
        }

        void row(Table t, String key, Map<String, Object> o, Table up, int at, int depth) {
            int i = t.rows.size();
            t.rows.add(o);
            t.keys.add(key);
            t.ups.add(at);
            order.add(new Placed(depth, i, t, up));
            TreeV2.kids(o, List.of(), (p, x, k) -> {
                if (level > 0) add(p, x, k, t, i, depth + 1);
                else t.whole = true;
            });
        }
    }

    /** A value without its child lists; MISS for an object that held nothing else. */
    private static Object strip(Object v, List<String> path, Map<String, Table> tables) {
        String kind = kind(v);
        if (kind != null) {
            Table t = tables.get(path(path));
            return t != null && t.kind.equals(kind) ? KID : v;
        }
        Map<String, Object> o = filled(v);
        if (o == null) return v;
        Map<String, Object> out = new LinkedHashMap<>();
        for (Map.Entry<String, Object> e : o.entrySet()) {
            Object x = strip(e.getValue(), join(path, e.getKey()), tables);
            if (x != KID && x != MISS) out.put(e.getKey(), x);
        }
        return out.isEmpty() ? MISS : out;
    }

    // --- columns ---------------------------------------------------------------

    private enum Mode {
        OPT, // name=value, on the line
        DEF, // common value, in the header
        POS, // a cell
        TPL, // template made of other values, in the header
        PART, // a cell, the variable part of a text whose beginning and end are in the header
        IN // inside an object written inline
    }

    /**
     * A field of a table. vals: its values by row number; alive: the rows where its object exists;
     * cells: the text of its cell. An object written in columns has its fields in kids.
     */
    private static final class Col {
        final List<String> path;
        final String id, name;
        final Map<Integer, Map<String, Object>> alive;
        Map<Integer, Object> vals = new LinkedHashMap<>();
        Map<Integer, String> cells = new LinkedHashMap<>();
        Map<String, Col> kids; // null: not an object written in columns
        List<Col> solid;
        Mode mode;
        String rule;
        Map<Integer, Object> want = Map.of();
        int price;
        boolean cited;

        Col(List<String> path, Map<Integer, Map<String, Object>> alive) {
            this.path = path;
            this.id = TreeV2.path(path);
            this.name = name(path.get(path.size() - 1));
            this.alive = alive;
        }

        boolean cell() {
            return mode == Mode.POS || mode == Mode.PART;
        }

        void use(Mode mode, int price, String rule, Map<Integer, Object> want) {
            this.mode = mode;
            this.price = price;
            this.rule = rule;
            this.want = want;
        }
    }

    /**
     * The fields of a series of objects. An object present in at least half of the rows, with nearly
     * always the same fields, is written in columns.
     */
    private static Map<String, Col> fields(Map<Integer, Map<String, Object>> objs, List<String> path, Map<String, Table> tables, List<Col> flat) {
        Map<String, Col> cols = new LinkedHashMap<>();
        for (Map.Entry<Integer, Map<String, Object>> r : objs.entrySet()) {
            for (Map.Entry<String, Object> e : r.getValue().entrySet()) {
                cols.computeIfAbsent(e.getKey(), k -> new Col(join(path, k), objs)).vals.put(r.getKey(), e.getValue());
            }
        }
        for (Col c : cols.values()) {
            Map<Integer, Map<String, Object>> subs = new LinkedHashMap<>();
            boolean whole = true;
            for (Map.Entry<Integer, Object> e : c.vals.entrySet()) {
                Map<String, Object> o = filled(e.getValue());
                if (o != null) subs.put(e.getKey(), o);
                else if (e.getValue() != null) whole = false;
            }
            whole = whole && objs.size() > 1 && 2L * subs.size() >= objs.size();
            if (whole) {
                for (Map<String, Object> o : subs.values()) {
                    if (kind(o) != null) {
                        whole = false;
                        break;
                    }
                }
            }
            if (whole && alike(subs.values())) {
                c.kids = fields(subs, c.path, tables, flat);
            } else {
                leaf(c, tables);
                flat.add(c);
            }
        }
        return cols;
    }

    private static void leaf(Col c, Map<String, Table> tables) {
        Map<Integer, Object> old = c.vals;
        c.kids = null;
        c.vals = new LinkedHashMap<>();
        for (Map.Entry<Integer, Object> e : old.entrySet()) {
            Object v = strip(e.getValue(), c.path, tables);
            if (v != MISS) c.vals.put(e.getKey(), v);
        }
        setCells(c);
    }

    private static void setCells(Col c) {
        c.cells = new LinkedHashMap<>();
        for (Map.Entry<Integer, Object> e : c.vals.entrySet()) {
            if (e.getValue() != KID) c.cells.put(e.getKey(), cell(e.getValue(), c.path.size() > 1));
        }
    }

    private static boolean inWord(char c) {
        return c > 0x7f || alpha(c) || digit(c);
    }

    /** Are the last j characters a unit next to a number in every text, as in 12px or 00Z? */
    private static boolean unit(List<String> vs, int j) {
        String first = vs.get(0);
        return alpha(first.charAt(first.length() - j)) && vs.stream().allMatch(v -> v.length() > j && digit(v.charAt(v.length() - j - 1)));
    }

    /** The beginning and the end all the texts share, never cut inside a word (12px: two words). */
    private static String[] affix(List<String> vs) {
        String first = vs.get(0);
        int len = first.length(), i = len, j = len;
        for (String v : vs) {
            int k = 0;
            while (k < i && k < v.length() && v.charAt(k) == first.charAt(k)) k++;
            i = k;
        }
        while (i > 0 && inWord(first.charAt(i - 1))) i--;
        for (String v : vs) {
            int k = 0;
            while (k < j && i + k < v.length() && v.charAt(v.length() - 1 - k) == first.charAt(len - 1 - k)) k++;
            j = k;
        }
        while (j > 0 && inWord(first.charAt(len - j)) && !unit(vs, j)) j--;
        return new String[] {first.substring(0, i), first.substring(len - j)};
    }

    /** A rule must be true for at least three rows out of four. */
    private static boolean holds(int n, Col c) {
        return 4L * n >= 3L * c.alive.size();
    }

    /** Cost of the rows that contradict a rule. */
    private static int exceptions(Col c, Map<Integer, Object> want) {
        int named = cost(" " + c.name + "="), n = 0;
        for (Map.Entry<Integer, String> e : c.cells.entrySet()) {
            if (!want.containsKey(e.getKey()) || !same(c.vals.get(e.getKey()), want.get(e.getKey()))) n += named + cost(" " + e.getValue());
        }
        for (int i : want.keySet()) if (!c.vals.containsKey(i)) n += named + 1;
        return n;
    }

    /**
     * The cheapest writing of a field, templates aside. kinds: 0, named on every row; 1, or a column;
     * 2, or once in the header, if all the rows have the same value; 3, or a column without its common
     * beginning and end.
     */
    private static void choose(Col c, int kinds) {
        int total = 0, cells = c.cells.size(), rows = c.alive.size();
        for (String x : c.cells.values()) total += cost(" " + x);
        c.use(Mode.OPT, cost(" " + c.name + "=") * cells + total, null, Map.of());
        int column = cost(" " + c.name) + rows - cells;
        if (kinds > 0 && column + total <= c.price) c.use(Mode.POS, column + total, null, Map.of());
        Object v = cells > 0 ? c.vals.get(c.cells.keySet().iterator().next()) : Map.of();
        if (kinds > 1 && rows > 1 && cells == rows && !(v instanceof Map<?, ?> m && m.isEmpty()) && c.vals.values().stream().allMatch(x -> same(v, x))) {
            String text = v instanceof String s ? ruleText(escape(s)) : inline(v);
            Map<Integer, Object> want = new LinkedHashMap<>();
            for (int i : c.alive.keySet()) want.put(i, v);
            int p = cost(" " + c.id + "=" + text);
            if (p <= c.price) c.use(Mode.DEF, p, text, want);
        }
        if (kinds < 3 || cells < 3 || 2L * cells <= rows) return;
        List<String> texts = new ArrayList<>();
        for (Object x : c.vals.values()) {
            if (!(x instanceof String s)) return;
            texts.add(s);
        }
        String[] ends = affix(texts);
        Map<Integer, String> parts = new LinkedHashMap<>();
        String text = ruleText(escape(ends[0]) + "{}" + escape(ends[1]));
        int p = column + cost(" " + c.id + "=" + text);
        for (Map.Entry<Integer, Object> e : c.vals.entrySet()) {
            String s = (String) e.getValue(), core = s.substring(ends[0].length(), s.length() - ends[1].length());
            if (core.isEmpty()) return;
            String w = word(core, c.path.size() > 1);
            parts.put(e.getKey(), w);
            p += cost(" " + w);
        }
        if (p < c.price) {
            c.use(Mode.PART, p, text, Map.of());
            c.cells = parts;
        }
    }

    /** A value a template can cite: a field of the row, its key, or those of the parent row. */
    private static final class Ref {
        final String name;
        final Col col;
        final Map<Integer, Object> vals;
        final Map<Integer, String> texts = new LinkedHashMap<>();

        Ref(String name, Col col, Map<Integer, Object> vals) {
            this.name = name;
            this.col = col;
            this.vals = vals;
        }
    }

    /** The fields of a table a template can cite, and its key. */
    private static List<Ref> ownRefs(Table t, List<Col> flat) {
        List<Ref> out = new ArrayList<>();
        for (Col c : flat) {
            if (c.mode == Mode.DEF || c.mode == Mode.TPL || !t.kind.equals("list") && c.id.equals("key")) continue;
            Ref r = new Ref(c.id, c, c.vals);
            for (Map.Entry<Integer, Object> e : c.vals.entrySet()) {
                String s = text(e.getValue());
                if (s != null) r.texts.put(e.getKey(), s);
            }
            out.add(r);
        }
        if (!t.kind.equals("list")) {
            Ref r = new Ref("key", null, new HashMap<>());
            for (int i = 0; i < t.keys.size(); i++) {
                r.vals.put(i, keyValue(t.keys.get(i)));
                r.texts.put(i, t.keys.get(i));
            }
            out.add(r);
        }
        return out;
    }

    /** All that the templates of a table can cite, with the fields of the parent row. */
    private static List<Ref> refs(Table t) {
        List<Ref> refs = new ArrayList<>(t.refs);
        Table up = t.parents.get(0);
        if (t.parents.size() == 1 && up != null) {
            for (Ref r : up.refs) {
                Ref x = new Ref("^" + r.name, null, new HashMap<>());
                for (int i = 0; i < t.ups.size(); i++) {
                    String s = r.texts.get(t.ups.get(i));
                    if (s == null) continue;
                    x.vals.put(i, r.vals.get(t.ups.get(i)));
                    x.texts.put(i, s);
                }
                refs.add(x);
            }
        }
        refs.removeIf(r -> new HashSet<>(r.texts.values()).size() < 2);
        return refs;
    }

    /** A piece of a template: a text, or a reference. */
    private record Piece(String text, Ref ref) {}

    private static final class Model {
        int ok;
        String rule;
        final Map<Integer, Object> want = new LinkedHashMap<>();
        final List<Ref> used = new ArrayList<>();
    }

    /** A field written with other values of the row; null if nothing fits. */
    private static Model template(Col c, List<Ref> refs) {
        Map<Integer, String> texts = new HashMap<>();
        List<Integer> idx = new ArrayList<>();
        for (Map.Entry<Integer, Object> e : c.vals.entrySet()) {
            String s = text(e.getValue());
            if (s == null || size(s) < 2) continue;
            texts.put(e.getKey(), s);
            idx.add(e.getKey());
        }
        if (idx.size() < 2 || !holds(idx.size(), c)) return null;
        List<Integer> some = new ArrayList<>();
        for (int k = 0; k < idx.size(); k += Math.max(1, idx.size() / 16)) some.add(idx.get(k));
        Model best = null;
        Set<Integer> tried = new HashSet<>();
        for (int p : List.of(idx.get(0), idx.get(idx.size() / 2), idx.get(idx.size() - 1))) {
            if (!tried.add(p)) continue;
            String whole = texts.get(p);
            List<Ref> all = new ArrayList<>(), here = new ArrayList<>();
            for (Ref r : refs) {
                String x = r.texts.get(p);
                if (x != null && size(x) > 1 && whole.contains(x)) all.add(r);
            }
            all.sort((a, b) -> Integer.compare(size(b.texts.get(p)), size(a.texts.get(p))));
            Set<String> seen = new HashSet<>();
            for (Ref r : all) {
                if (seen.contains(r.texts.get(p)) || r.col == c || r.col != null && r.col.mode == Mode.TPL) continue;
                int n = 0;
                for (int i : some) {
                    String x = r.texts.get(i);
                    if (x != null && !x.isEmpty() && texts.get(i).contains(x)) n++;
                }
                if (2 * n < some.size()) continue;
                seen.add(r.texts.get(p));
                here.add(r);
            }
            if (here.size() > 4) here = here.subList(0, 4);
            for (boolean once : new boolean[] {true, false}) { // each value cited once, then everywhere
                List<Piece> parts = List.of(new Piece(whole, null));
                for (Ref r : here) parts = cite(parts, r, r.texts.get(p), once);
                Model m = new Model();
                StringBuilder rule = new StringBuilder();
                for (Piece y : parts) {
                    if (y.ref != null) m.used.add(y.ref);
                    rule.append(y.ref != null ? "{" + y.ref.name + "}" : escape(y.text));
                }
                if (m.used.isEmpty() || m.used.size() > MAX_REFS) continue;
                boolean alias = parts.size() == 1 && same(m.used.get(0).vals.get(p), c.vals.get(p));
                if (!(c.vals.get(p) instanceof String) && !alias) continue;
                for (int i : c.alive.keySet()) {
                    Object v = alias ? m.used.get(0).vals.get(i) : null;
                    if (!alias) v = filled(parts, i);
                    else if (!m.used.get(0).texts.containsKey(i)) continue;
                    if (v == null) continue;
                    m.want.put(i, v);
                    if (c.cells.containsKey(i) && same(v, c.vals.get(i))) m.ok++;
                }
                if (holds(m.ok, c) && (best == null || m.ok > best.ok)) {
                    m.rule = alias ? rule.toString() : parts.size() == 1 ? js(rule.toString()) : ruleText(rule.toString());
                    best = m;
                }
            }
        }
        return best;
    }

    /** Replaces a text by its reference, once or everywhere. */
    private static List<Piece> cite(List<Piece> parts, Ref r, String x, boolean once) {
        List<Piece> out = new ArrayList<>();
        boolean done = false;
        for (Piece y : parts) {
            int from = 0;
            for (int k; y.ref == null && !(once && done) && (k = y.text.indexOf(x, from)) >= 0; from = k + x.length()) {
                if (k > from) out.add(new Piece(y.text.substring(from, k), null));
                out.add(new Piece(null, r));
                done = true;
            }
            if (y.ref != null) out.add(y);
            else if (from < y.text.length()) out.add(from == 0 ? y : new Piece(y.text.substring(from), null));
        }
        return out;
    }

    /** The text a template gives the i-th row; null if a value it cites is not there. */
    private static String filled(List<Piece> parts, int i) {
        StringBuilder b = new StringBuilder();
        for (Piece y : parts) {
            String s = y.ref == null ? y.text : y.ref.texts.get(i);
            if (s == null) return null;
            b.append(s);
        }
        return b.toString();
    }

    /** The columns of a table, and the cheapest writing of each. */
    private static void columns(Table t, Map<String, Table> tables, int level) {
        List<Col> flat = new ArrayList<>();
        Map<Integer, Map<String, Object>> rows = new LinkedHashMap<>();
        for (int i = 0; i < t.rows.size(); i++) rows.put(i, t.rows.get(i));
        t.cols = fields(rows, List.of(), tables, flat);
        for (Col c : flat) choose(c, level > 0 ? level + 1 : 0);
        List<Col> some = level > 0 ? flat : flat.stream().filter(c -> c.path.size() == 1).toList(); // "names": nothing inside the objects
        t.refs = ownRefs(t, some);
        if (rows.size() > 1 && !t.whole) {
            List<Ref> refs = refs(t);
            for (int k = some.size() - 1; k >= 0; k--) {
                Col c = some.get(k);
                Model m = c.cited ? null : template(c, refs);
                if (m == null) continue;
                int p = cost(" " + c.id + "=" + m.rule) + exceptions(c, m.want);
                if (p >= c.price) continue;
                if (c.mode == Mode.PART) setCells(c);
                c.use(Mode.TPL, p, m.rule, m.want);
                for (Ref r : m.used) if (r.col != null) r.col.cited = true;
            }
        }
        if (level == 0) { // three cells at most (the key is one), of simple fields
            int few = t.kind.equals("list") ? 0 : 1;
            for (Col c : some) {
                if (few >= FEW || c.mode != Mode.OPT || !c.vals.values().stream().allMatch(v -> v == null || v instanceof String || v instanceof Number || v instanceof Boolean)) continue;
                choose(c, 1);
                if (c.mode == Mode.POS) few++;
            }
        }
        t.solid = settle(t.cols, tables, level);
        List<Ref> refs = new ArrayList<>();
        for (Ref r : t.refs) if (r.col == null || r.col.mode != Mode.TPL && r.col.mode != Mode.IN) refs.add(r);
        t.refs = refs;
    }

    /** The fields written in the header, objects included. */
    private static List<Col> settle(Map<String, Col> cols, Map<String, Table> tables, int level) {
        List<Col> out = new ArrayList<>();
        for (Col c : cols.values()) {
            if (c.kids != null) {
                c.solid = settle(c.kids, tables, level);
                if (c.solid.isEmpty()) { // a field a template cites stays visible on the line
                    for (Col k : c.kids.values()) {
                        if (!k.cited) continue;
                        k.mode = Mode.POS;
                        c.solid.add(k);
                    }
                }
                if (c.solid.isEmpty()) { // no field in a column: object written inline
                    for (Col k : c.kids.values()) k.mode = Mode.IN;
                    leaf(c, tables);
                    choose(c, level > 0 ? 2 : 0);
                } else {
                    c.mode = c.solid.stream().anyMatch(Col::cell) ? Mode.POS : Mode.DEF;
                }
            }
            if (c.mode != Mode.OPT) out.add(c);
        }
        return out;
    }

    // --- writer ----------------------------------------------------------------

    /** The columns and the rules of a header. */
    private static void headOf(List<Col> cols, List<String> names, List<String> rules) {
        for (Col c : cols) {
            if (c.kids != null) {
                List<String> inner = new ArrayList<>();
                headOf(c.solid, inner, rules);
                if (!inner.isEmpty()) names.add(c.name + "{" + String.join(" ", inner) + "}");
            } else if (c.cell()) {
                names.add(c.name);
            }
            if (c.rule != null) rules.add(c.id + "=" + c.rule);
        }
    }

    /** The cells, then the "name=value", of an object of the i-th row. */
    private static List<String> rowOf(Map<String, Col> cols, List<Col> solid, Map<String, Object> o, int i) {
        List<String> cells = new ArrayList<>(), named = new ArrayList<>();
        for (Col c : solid) {
            Object v = c.vals.get(i);
            boolean there = c.vals.containsKey(i);
            if (c.kids != null) {
                List<String> inner = filled(v) == null ? null : rowOf(c.kids, c.solid, obj(v), i);
                if (c.mode == Mode.POS) cells.add(inner != null ? "{" + String.join(" ", inner) + "}" : there ? "null" : "-");
                else if (inner == null) named.add(c.name + (there ? "=null" : "=-"));
                else for (String w : inner) named.add(c.name + "." + w);
            } else if (c.cell()) {
                cells.add(c.cells.getOrDefault(i, "-"));
            } else if (!there) {
                if (c.want.containsKey(i)) named.add(c.name + "=-");
            } else if (v != KID && !(c.want.containsKey(i) && same(v, c.want.get(i)))) {
                named.add(c.name + "=" + c.cells.get(i));
            }
        }
        for (String k : o.keySet()) {
            Col c = cols.get(k);
            if (c.mode == Mode.OPT && c.cells.containsKey(i)) named.add(c.name + "=" + c.cells.get(i));
        }
        cells.addAll(named);
        return cells;
    }

    /** A root table and its child lists: the headers, then the rows. */
    private static void section(Root root, int level, List<String> lines) {
        Section s = new Section(level);
        s.add(root.path, root.value, root.kind, null, 0, 0);
        for (Table t : s.tables.values()) {
            columns(t, level > 0 ? s.tables : Map.of(), level);
            // in quotes if it begins like @end: a text cut there would look whole
            StringBuilder head = new StringBuilder("@").append(path(t.path).replaceFirst("^end[^.]*", "\"$0\""));
            if (!t.kind.equals("list")) head.append('{').append(t.count).append('}');
            if (!t.kind.equals("map")) head.append('[').append(t.rows.size()).append(']');
            if (t.parents.size() > 1 || t.parents.get(0) != null) {
                List<String> ups = new ArrayList<>();
                for (Table p : t.parents) ups.add(p == null ? "." : p.path.isEmpty() ? "@" : path(p.path));
                head.append('^').append(String.join(",", ups));
            }
            List<String> names = new ArrayList<>(), words = new ArrayList<>(List.of(head.toString()));
            if (!t.kind.equals("list")) names.add("key");
            headOf(t.solid, names, words);
            words.addAll(names); // the rules first: read better than last
            lines.add(String.join(" ", words));
        }
        for (Placed p : s.order) {
            List<String> words = new ArrayList<>();
            if (!p.t.kind.equals("list")) words.add(word(p.t.keys.get(p.row), false));
            words.addAll(rowOf(p.t.cols, p.t.solid, p.t.rows.get(p.row), p.row));
            String line = words.isEmpty() ? "." : String.join(" ", words);
            if (p.up != null && p.up.kids.size() > 1) line = path(p.t.path) + "> " + line;
            lines.add(" ".repeat(p.depth) + line);
        }
    }

    private record Root(List<String> path, Object value, String kind) {}

    /** Takes the tables (even in nested objects) out of the root, and gives its simple fields. */
    private static Map<String, Object> splitRoot(Map<String, Object> o, List<String> path, List<Root> roots) {
        Map<String, Object> rest = new LinkedHashMap<>();
        for (Map.Entry<String, Object> e : o.entrySet()) {
            List<String> p = join(path, e.getKey());
            String kind = kind(e.getValue());
            if (kind != null) {
                roots.add(new Root(p, e.getValue(), kind));
            } else if (filled(e.getValue()) != null) {
                int before = roots.size();
                Map<String, Object> left = splitRoot(obj(e.getValue()), p, roots);
                if (!left.isEmpty() || roots.size() == before) rest.put(e.getKey(), left);
            } else {
                rest.put(e.getKey(), e.getValue());
            }
        }
        return rest;
    }

    /** A JSON document as an Amthe tree, version 2, without loss (level "columns"). */
    public static String encode(Object data) {
        return encode(data, "columns");
    }

    /** A JSON document as an Amthe tree, version 2, without loss. level: one of {@link #LEVELS}. */
    public static String encode(Object data, String level) {
        int n = level == null ? -1 : LEVELS.indexOf(level);
        if (n < 0) throw err("unknown level: " + level + ", one of " + String.join(", ", LEVELS));
        check(data, 0);
        List<Root> roots = new ArrayList<>();
        Map<String, Object> rest = Map.of();
        String kind = kind(data);
        if (kind != null) roots.add(new Root(List.of(), data, kind));
        else if (filled(data) != null) rest = splitRoot(obj(data), List.of(), roots);
        else return "@= " + inline(data);
        List<String> lines = new ArrayList<>();
        if (!rest.isEmpty()) {
            StringBuilder b = new StringBuilder("@");
            for (Map.Entry<String, Object> e : rest.entrySet()) b.append(' ').append(name(e.getKey())).append('=').append(cell(e.getValue(), false));
            lines.add(b.toString());
        }
        for (Root r : roots) section(r, n, lines);
        return String.join("\n", lines);
    }

    // --- reader ----------------------------------------------------------------

    /** Is s[i] a space or the end of the text? */
    private static boolean gap(String s, int i) {
        return i >= s.length() || SP.indexOf(s.charAt(i)) >= 0;
    }

    /** The first position from i that is not a space. */
    private static int skip(String s, int i) {
        while (i < s.length() && gap(s, i)) i++;
        return i;
    }

    private static String trim(String s) {
        int a = skip(s, 0), b = s.length();
        while (b > a && gap(s, b - 1)) b--;
        return s.substring(a, b);
    }

    private record Read<T>(T value, int next) {}

    /** The quoted text that begins at i. */
    private static Read<String> string(String s, int i) {
        int j = i + 1;
        while (j < s.length() && s.charAt(j) != '"') j += s.charAt(j) == '\\' ? 2 : 1;
        if (j >= s.length()) throw err("unclosed quotes: " + show(s.substring(i)));
        try {
            return new Read<>((String) Json.parse(s.substring(i, j + 1)), j + 1);
        } catch (IllegalArgumentException e) {
            throw err("unreadable string: " + show(s.substring(i, j + 1)));
        }
    }

    /** The position after the bracket that closes the one at i. */
    private static int closing(String s, int i) {
        StringBuilder want = new StringBuilder();
        for (int j = i; j < s.length(); j++) {
            char c = s.charAt(j);
            if (c == '"') {
                j = string(s, j).next - 1;
            } else if (c == '[' || c == '{') {
                want.append((char) (c + 2)); // ']' is '[' + 2, '}' is '{' + 2
            } else if (c == ']' || c == '}') {
                if (want.charAt(want.length() - 1) != c) break;
                want.setLength(want.length() - 1);
                if (want.length() == 0) return j + 1;
            }
        }
        throw err("unbalanced brackets: " + show(s.substring(i)));
    }

    private static Object atom(String w) {
        if (w.equals("null")) return null;
        if (w.equals("true") || w.equals("false")) return w.equals("true");
        if (!NUM.matcher(w).matches()) return w;
        if (w.indexOf('.') < 0 && w.indexOf('e') < 0 && w.indexOf('E') < 0) {
            if (w.length() < 19) return Long.valueOf(w);
            if (w.length() - (w.charAt(0) == '-' ? 1 : 0) <= MAX_DIGITS) {
                BigInteger b = new BigInteger(w);
                return b.bitLength() < 64 ? (Object) b.longValue() : b;
            }
        } else {
            double d = Double.parseDouble(w);
            if (!Double.isInfinite(d)) return d;
        }
        throw err("number too large: " + show(w));
    }

    /** A bare or quoted name from i; a null value if there is none. */
    private static Read<String> readName(String s, int i) {
        if (at(s, i) == '"') return string(s, i);
        int j = i;
        while (j < s.length() && STOP.indexOf(s.charAt(j)) < 0) j++;
        return new Read<>(j == i ? null : s.substring(i, j), j);
    }

    /** A path "a.b" from i; a null value if there is none. */
    private static Read<List<String>> tryPath(String s, int i) {
        List<String> p = new ArrayList<>();
        while (true) {
            Read<String> k = readName(s, i);
            if (k.value == null) return new Read<>(null, i);
            p.add(k.value);
            if (at(s, k.next) != '.') return new Read<>(p, k.next);
            if (p.size() >= MAX_DEPTH) throw err("nested deeper than " + MAX_DEPTH + " levels");
            i = k.next + 1;
        }
    }

    private static Read<List<String>> readPath(String s, int i) {
        Read<List<String>> p = tryPath(s, i);
        if (p.value == null) throw err("name expected: " + show(s.substring(p.next)));
        return p;
    }

    /** An inline value from i. Also reads the v1 writing: [a,b], {k:v}. */
    private static Read<Object> value(String s, int i, int depth) {
        char c = at(s, i);
        if (c == '?' && (gap(s, i + 1) || ",]}{".indexOf(s.charAt(i + 1)) >= 0)) {
            Read<Object> d = at(s, i + 1) == '{' ? value(s, i + 1, deeper(depth)) : new Read<>(new LinkedHashMap<String, Object>(), i + 1);
            return new Read<>(TreeIndented.unknown(obj(d.value)), d.next);
        }
        if (c == '"') {
            Read<String> v = string(s, i);
            return new Read<>(v.value, v.next);
        }
        if (c == '[' || c == '{') {
            List<Object> list = new ArrayList<>();
            Map<String, Object> m = new LinkedHashMap<>();
            deeper(depth);
            i++;
            while (true) {
                while (i < s.length() && (s.charAt(i) == ',' || gap(s, i))) i++;
                if (i >= s.length()) throw err("'" + (char) (c + 2) + "' expected: " + show(s));
                if (s.charAt(i) == c + 2) return new Read<>(c == '[' ? list : m, i + 1);
                if (c == '[') {
                    Read<Object> v = value(s, i, depth + 1);
                    list.add(v.value);
                    i = v.next;
                    continue;
                }
                String k;
                if (s.charAt(i) == '"') {
                    Read<String> q = string(s, i);
                    k = q.value;
                    i = q.next;
                } else {
                    int j = i;
                    while (j < s.length() && !gap(s, j) && ",:=\"[]{}".indexOf(s.charAt(j)) < 0) j++;
                    k = s.substring(i, j);
                    i = j;
                }
                if (at(s, i) != '=' && at(s, i) != ':') throw err("'name=value' expected: " + show(s));
                if (m.containsKey(k)) throw err("field written twice: " + show(k));
                Read<Object> v = value(s, skip(s, i + 1), depth + 1);
                m.put(k, v.value);
                i = v.next;
            }
        }
        int j = i;
        while (j < s.length() && !gap(s, j) && ",]}\"[{".indexOf(s.charAt(j)) < 0) j++;
        if (j == i) throw err("value expected: " + show(s));
        return new Read<>(atom(s.substring(i, j)), j);
    }

    /** The value of a cell; MISS for "-". */
    private static Object readCell(String w) {
        if (w.equals("-")) return MISS;
        char c = w.charAt(0);
        if (c == '"' || c == '[' || c == '{' || w.equals("?") || w.startsWith("?{")) {
            Read<Object> v = value(w, 0, 0);
            ended(w, v.next);
            return v.value;
        }
        return atom(readWord(w));
    }

    /** A cell that is always a text. */
    private static String readWord(String w) {
        if (w.indexOf('"') < 0) return w;
        if (w.charAt(0) != '"') ended(w, 0);
        Read<String> v = string(w, 0);
        ended(w, v.next);
        return v.value;
    }

    private static void ended(String w, int next) {
        if (next != w.length()) throw err("unexpected text next to a value: " + show(w));
    }

    /** The words of a line; "...", [...] and {...} keep their spaces. */
    private static List<String> split(String s, String seps) {
        List<String> out = new ArrayList<>();
        for (int i = 0; i < s.length(); ) {
            if (seps.indexOf(s.charAt(i)) >= 0) {
                i++;
                continue;
            }
            int a = i;
            while (i < s.length() && seps.indexOf(s.charAt(i)) < 0) {
                char c = s.charAt(i);
                if (c == '"') i = string(s, i).next;
                else if ((c == '[' || c == '{') && (i == a || s.charAt(i - 1) == '=' || s.charAt(i - 1) == '?')) i = closing(s, i);
                else i++;
            }
            out.add(s.substring(a, i));
        }
        return out;
    }

    private record Named(List<String> path, String text) {}

    /** "name=value": the path, and the text of the value; null for another word. */
    private static Named named(String w) {
        if (w.indexOf('=') < 0) return null;
        Read<List<String>> p;
        try {
            p = tryPath(w, 0);
        } catch (TreeIndented.TreeIndentedException e) {
            return null;
        }
        return p.value == null || at(w, p.next) != '=' ? null : new Named(p.value, w.substring(p.next + 1));
    }

    /** A piece of a rule: 't' a text, 'r' {name}, '^' {^name}, '{' {}. */
    private record Part(char kind, String text) {}

    /** Reads "a{b.c}d{^e}"; {{ and }} are braces. */
    private static List<Part> readModel(String s) {
        List<Part> parts = new ArrayList<>();
        StringBuilder buf = new StringBuilder();
        for (int i = 0; i < s.length(); ) {
            char c = s.charAt(i);
            if ((c == '{' || c == '}') && at(s, i + 1) == c) {
                buf.append(c);
                i += 2;
            } else if (c == '{') {
                char kind = '{';
                String id = "";
                int j = i + 1;
                if (at(s, j) != '}') {
                    kind = at(s, j) == '^' ? '^' : 'r';
                    Read<List<String>> p = readPath(s, kind == '^' ? j + 1 : j);
                    id = path(p.value);
                    j = p.next;
                }
                if (at(s, j) != '}') throw err("'}' expected in a rule: " + show(s));
                if (buf.length() > 0) parts.add(new Part('t', buf.toString()));
                buf.setLength(0);
                parts.add(new Part(kind, id));
                i = j + 1;
            } else if (c == '}') {
                throw err("lone '}' in a rule: " + show(s));
            } else {
                buf.append(c);
                i++;
            }
        }
        if (buf.length() > 0) parts.add(new Part('t', buf.toString()));
        return parts;
    }

    /**
     * The beginning of a header, "@path{K}[N]^parents": its path, its numbers (null: not there), its
     * parents (a path, "@" the root list, "." the root) and where the columns begin.
     */
    private record Start(List<String> path, String keys, String rows, List<String> ups, int at) {}

    /** Null if the line is not a header of version 2. */
    private static Start readStart(String s) {
        List<String> path = List.of(), ups = new ArrayList<>();
        String[] sizes = new String[2];
        int i = 1;
        try {
            if (at(s, 1) != '{' && at(s, 1) != '[') {
                Read<List<String>> p = tryPath(s, 1);
                if (p.value == null) return null;
                path = p.value;
                i = p.next;
            }
            for (int k = 0; k < 2; k++) {
                if (at(s, i) != "{[".charAt(k)) continue;
                int j = s.indexOf("}]".charAt(k), i);
                if (j < 0 || !COUNT.matcher(s.substring(i + 1, j)).matches()) return null;
                sizes[k] = s.substring(i + 1, j);
                i = j + 1;
            }
            for (char next = '^'; at(s, i) == next; next = ',') {
                i++;
                if (at(s, i) == '@' || at(s, i) == '.') {
                    ups.add(s.substring(i, ++i));
                    continue;
                }
                Read<List<String>> p = tryPath(s, i);
                if (p.value == null) return null;
                ups.add(path(p.value));
                i = p.next;
            }
        } catch (TreeIndented.TreeIndentedException e) {
            return null;
        }
        return sizes[0] == null && sizes[1] == null || !gap(s, i) ? null : new Start(path, sizes[0], sizes[1], ups, i);
    }

    /** kids: the columns of an object; null for a simple column. */
    private record Column(String name, String id, List<Column> kids) {}

    /** The rule of a field: a common value, or a template. ids: the keys of its beginnings (a, a.b, a.b.c). */
    private static final class Rule {
        final List<String> path;
        final List<String> ids = new ArrayList<>();
        final String id;
        Object value;
        int size;
        List<Part> parts;
        boolean alias;

        Rule(List<String> path) {
            this.path = path;
            for (int k = 1; k <= path.size(); k++) ids.add(TreeV2.path(path.subList(0, k)));
            id = ids.get(ids.size() - 1);
        }
    }

    /** A header. n, keys: the numbers announced (-1: none); seen, seenKeys: the numbers read. */
    private static final class Head {
        final List<String> path, ups;
        final String id, kind;
        List<Column> cols = new ArrayList<>();
        final List<Rule> common = new ArrayList<>(), models = new ArrayList<>();
        final Map<String, String[]> parts = new LinkedHashMap<>();
        final Set<String> given = new HashSet<>(); // the fields a common value or a template gives
        final long n, keys;
        long seen, seenKeys;

        Head(String body, int line) {
            Start start = readStart(body);
            if (start == null) throw err("line " + line + ": unreadable header: " + show(body));
            path = start.path;
            ups = start.ups;
            id = TreeV2.path(path);
            kind = start.keys == null ? "list" : start.rows == null ? "map" : "lists";
            long k = count(start.keys);
            n = kind.equals("map") ? k : count(start.rows);
            keys = kind.equals("map") ? -1 : k;
            readCols(body, start.at, this, cols, List.of(), 0);
            if (!kind.equals("list")) {
                if (cols.isEmpty() || !cols.get(0).name.equals("key") || cols.get(0).kids != null) {
                    throw err("line " + line + ": first column 'key' expected");
                }
                cols = cols.subList(1, cols.size());
            }
            once(cols);
            if (!parts.isEmpty()) {
                Set<String> cells = new HashSet<>();
                cellsOf(cols, cells);
                for (String p : parts.keySet()) if (!cells.contains(p)) throw err("line " + line + ": no cell for '{}': " + p);
            }
        }

        static long count(String s) {
            return s == null || s.isEmpty() ? -1 : Long.parseLong(s);
        }

        String label() {
            return id.isEmpty() ? "@" : id;
        }
    }

    private static void cellsOf(List<Column> cols, Set<String> out) {
        for (Column c : cols) {
            if (c.kids != null) cellsOf(c.kids, out);
            else out.add(c.id);
        }
    }

    private static void once(List<Column> cols) {
        Set<String> seen = new HashSet<>();
        for (Column c : cols) if (!seen.add(c.name)) throw err("column declared twice: " + show(c.name));
    }

    /** Reads columns "name" and "name{...}", and rules "name=text", from i. */
    private static int readCols(String s, int i, Head h, List<Column> cols, List<String> path, int depth) {
        while (true) {
            i = skip(s, i);
            if (i >= s.length() || s.charAt(i) == '}') {
                if (i < s.length() != depth > 0) throw err("unbalanced '{}' in a header: " + show(s));
                return i + 1;
            }
            Read<List<String>> p = readPath(s, i);
            char end = at(s, p.next);
            if (end == '=' && depth == 0) {
                i = readRule(s, p.next + 1, h, p.value);
                continue;
            }
            if (p.value.size() > 1 || !gap(s, p.next) && end != '{' && end != '}') throw err("unreadable column: " + show(s.substring(i)));
            List<String> here = join(path, p.value.get(0));
            List<Column> kids = null;
            i = p.next;
            if (end == '{') {
                kids = new ArrayList<>();
                i = readCols(s, i + 1, h, kids, here, deeper(depth));
                once(kids);
                if (kids.isEmpty()) throw err("object without columns: " + show(p.value.get(0)));
            }
            cols.add(new Column(p.value.get(0), path(here), kids));
        }
    }

    /** Reads the rule of the field p, whose text begins at i. */
    private static int readRule(String s, int i, Head h, List<String> p) {
        Rule r = new Rule(p);
        if (h.parts.containsKey(r.id) || h.given.contains(r.id)) throw err("rule written twice: " + r.id);
        int j = s.startsWith("?{", i) ? i + 1 : i;
        if (at(s, j) == '[' || isObject(s, j)) j = closing(s, j);
        while (!gap(s, j)) j = s.charAt(j) == '"' ? string(s, j).next : j + 1; // a cited name can be quoted
        String w = s.substring(i, j);
        if (w.isEmpty() || w.equals("-")) throw err("value expected: " + r.id + "=");
        if (w.charAt(0) == '[' || w.equals("?") || w.startsWith("?{") || isObject(w, 0)) {
            r.value = readCell(w);
            r.size = weight(r.value);
            h.common.add(r);
            h.given.add(r.id);
            return j;
        }
        boolean quoted = w.charAt(0) == '"';
        List<Part> parts = readModel(quoted ? readWord(w) : w);
        int refs = 0, hole = -1;
        StringBuilder plain = new StringBuilder();
        for (int k = 0; k < parts.size(); k++) {
            Part x = parts.get(k);
            if (x.kind != 't') refs++;
            if (x.kind == '{') hole = k;
            if (x.kind == 't' && !quoted && x.text.indexOf('"') >= 0) ended(w, 0);
            if (x.kind == 't') plain.append(x.text);
        }
        if (hole >= 0) {
            if (refs > 1) throw err("'{}' stands alone in a rule: " + show(w));
            h.parts.put(r.id, new String[] {hole > 0 ? parts.get(0).text : "", hole + 1 < parts.size() ? parts.get(hole + 1).text : ""});
            return j;
        }
        if (refs > MAX_REFS) throw err("more than " + MAX_REFS + " references in a rule: " + show(w));
        if (refs > 0) {
            r.parts = parts;
            r.alias = parts.size() == 1 && !quoted;
            h.models.add(r);
        } else {
            r.value = quoted ? plain.toString() : atom(plain.toString());
            r.size = 16 + plain.length();
            h.common.add(r);
        }
        h.given.add(r.id);
        return j;
    }

    /** "{name=..." is an object; "{name}", "{^name}" and "{}" are references. */
    private static boolean isObject(String s, int i) {
        if (at(s, i) != '{') return false;
        try {
            Read<List<String>> p = tryPath(s, i + 1);
            return p.value != null && (at(s, p.next) == '=' || at(s, p.next) == ':');
        } catch (TreeIndented.TreeIndentedException e) {
            return false;
        }
    }

    /** The weight of a value, to bound what the rules produce. */
    private static int weight(Object v) {
        int n = 16;
        if (v instanceof String s) n += s.length();
        else if (v instanceof List<?> l) for (Object e : l) n += weight(e);
        else if (v instanceof Map) for (Map.Entry<String, Object> e : obj(v).entrySet()) n += e.getKey().length() + weight(e.getValue());
        return n;
    }

    private static Object copy(Object v) {
        if (v instanceof List<?> l) {
            List<Object> out = new ArrayList<>(l.size());
            for (Object e : l) out.add(copy(e));
            return out;
        }
        if (v instanceof Map) {
            Map<String, Object> out = new LinkedHashMap<>();
            for (Map.Entry<String, Object> e : obj(v).entrySet()) out.put(e.getKey(), copy(e.getValue()));
            return out;
        }
        return v;
    }

    /** The object o[k], made empty if it is not there. */
    private static Map<String, Object> within(Map<String, Object> o, String k, int n) {
        if (!o.containsKey(k)) o.put(k, new LinkedHashMap<String, Object>());
        if (!(o.get(k) instanceof Map)) throw err("line " + n + ": " + show(k) + " is not an object");
        return obj(o.get(k));
    }

    private static void write(Map<String, Object> o, List<String> path, Object v, int n) {
        int last = path.size() - 1;
        for (String k : path.subList(0, last)) o = within(o, k, n);
        if (o.containsKey(path.get(last))) throw err("line " + n + ": field written twice: " + path(path));
        o.put(path.get(last), v);
    }

    /** Is the field already there? */
    private static boolean written(Map<String, Object> o, List<String> path) {
        Object v = o;
        for (String k : path) {
            if (!(v instanceof Map) || !obj(v).containsKey(k)) return false;
            v = obj(v).get(k);
        }
        return true;
    }

    private record Said(Object value, String text) {}

    /**
     * A row: its object, the values a template can cite, the closed fields ("-" or {}), those a rule
     * filled, and the child lists already begun.
     */
    private static final class Line {
        final Head head;
        Map<String, Object> o;
        final Map<String, Said> said = new HashMap<>(2);
        final Set<String> closed = new HashSet<>(2), filled = new HashSet<>(2), lists = new HashSet<>(2);

        Line(Head head) {
            this.head = head;
        }

        /** Notes a cited value: a text, or a number as it is written. */
        void say(String id, Object v, String w) {
            if (v instanceof String || v instanceof Number) said.put(id, new Said(v, v instanceof String s ? s : w));
        }
    }

    private static final class Reader {
        final boolean lenient;
        final List<String> warnings;
        long room;
        final Map<String, Object> data = new LinkedHashMap<>();
        Object whole; // the root list or object, without a name; null: none
        Head root;
        final Map<String, Long> rows = new HashMap<>(); // rows read in each table, for the line @end
        Map<String, Head> heads = new LinkedHashMap<>();
        Map<String, Map<String, Head>> kids = new HashMap<>();
        Set<String> cited = new HashSet<>();
        List<Line> stack = new ArrayList<>();
        List<Integer> widths = new ArrayList<>();

        Reader(boolean lenient, List<String> warnings, int room) {
            this.lenient = lenient;
            this.warnings = warnings;
            this.room = room;
        }

        void warn(String m) {
            if (!lenient) throw err(m);
            if (warnings != null) warnings.add(m);
        }

        /** The value of "name=text"; nothing after the = is a cut text. */
        Object given(Named w, int n) {
            if (!w.text.isEmpty()) return readCell(w.text);
            warn("line " + n + ": value expected: " + path(w.path) + "=");
            return "";
        }

        /** Counts what the rules cost: a text of one MB must not produce thousands of them. */
        void pay(int n) {
            room -= n;
            if (room < 0) throw err("the rules of this text produce too much data");
        }

        /** Does the row let a rule give this field? */
        boolean free(Line l, Rule rule) {
            pay(16 * rule.path.size());
            Map<String, Object> o = l.o;
            int last = rule.path.size() - 1;
            for (int k = 0; k <= last; k++) {
                if (l.closed.contains(rule.ids.get(k))) return false;
                if (o == null) continue; // the rest of the path is not there: only "closed" can refuse
                String name = rule.path.get(k);
                if (k == last) return !o.containsKey(name);
                if (!o.containsKey(name)) o = null;
                else if (o.get(name) instanceof Map) o = obj(o.get(name));
                else return false;
            }
            return true;
        }

        /** The common values, then the templates. */
        void rules(Line l, Line up, int n) {
            for (Rule rule : l.head.common) {
                if (!free(l, rule)) continue;
                pay(rule.size);
                write(l.o, rule.path, copy(rule.value), n);
                l.filled.add(rule.id);
            }
            models:
            for (Rule rule : l.head.models) {
                if (!free(l, rule)) continue;
                StringBuilder out = new StringBuilder();
                Object v = null;
                for (Part x : rule.parts) {
                    if (x.kind == 't') {
                        out.append(x.text);
                        continue;
                    }
                    Line at = x.kind == '^' ? up : l;
                    Said said = at == null ? null : at.said.get(x.text);
                    if (said == null) continue models; // neither a text nor a number: the rule says nothing
                    v = said.value;
                    out.append(said.text);
                }
                if (!rule.alias) v = out.toString();
                if (v instanceof String s) pay(s.length());
                write(l.o, rule.path, v, n);
                l.filled.add(rule.id);
            }
        }

        /** The cells in the order of the columns, then name=value. */
        Map<String, Object> cells(List<Column> cols, List<String> words, String path, Line l, int n) {
            Map<String, Object> o = new LinkedHashMap<>();
            int at = 0;
            for (Column c : cols) {
                if (at >= words.size() || named(words.get(at)) != null) {
                    warn("line " + n + ": value missing for " + c.id);
                    break;
                }
                String w = words.get(at++);
                String[] part = l.head.parts.get(c.id);
                Object v;
                if (c.kids != null && w.charAt(0) == '{') {
                    ended(w, closing(w, 0));
                    List<String> inner = split(w.substring(1, w.length() - 1), SP + ",");
                    v = inner.isEmpty() ? new LinkedHashMap<String, Object>() : cells(c.kids, inner, c.id, l, n);
                    if (inner.isEmpty()) l.closed.add(c.id);
                } else if (part != null && !w.equals("-")) {
                    v = part[0] + readWord(w) + part[1];
                } else {
                    v = readCell(w);
                }
                if (v == MISS) {
                    l.closed.add(c.id);
                    continue;
                }
                o.put(c.name, v);
                if (cited.contains(c.id)) l.say(c.id, v, w);
            }
            for (String w : words.subList(at, words.size())) {
                Named x = named(w);
                if (x == null) throw err("line " + n + ": 'name=value' expected: " + show(w) + " (a text with a space needs quotes)");
                Object v = given(x, n);
                String id = path.isEmpty() ? path(x.path) : path + "." + path(x.path);
                if (l.closed.contains(id) || written(o, x.path)) throw err("line " + n + ": field written twice: " + path(x.path));
                if (v == MISS) {
                    l.closed.add(id);
                    continue;
                }
                write(o, x.path, v, n);
                if (cited.contains(id)) l.say(id, v, x.text);
            }
            return o;
        }

        void header(String body, int n) {
            Head h = new Head(body, n);
            List<String> ups = new ArrayList<>();
            for (String u : h.ups) if (!u.equals(".")) ups.add(u.equals("@") ? "" : u);
            if (h.ups.isEmpty() || h.ups.contains(".")) {
                close();
                heads = new LinkedHashMap<>();
                kids = new HashMap<>();
                cited = new HashSet<>();
                root = h;
                stack = new ArrayList<>();
                widths = new ArrayList<>(List.of(0));
                Object box = h.kind.equals("list") ? new ArrayList<Object>() : new LinkedHashMap<String, Object>();
                if (whole != null || h.path.isEmpty() && !data.isEmpty()) throw err("line " + n + ": the root is already written");
                if (h.path.isEmpty()) whole = box;
                else write(data, h.path, box, n);
            } else if (root == null) {
                throw err("line " + n + ": child list without its parent list");
            }
            if (heads.putIfAbsent(h.id, h) != null) throw err("line " + n + ": list declared twice: " + h.label());
            for (String u : ups) kids.computeIfAbsent(u, k -> new LinkedHashMap<>()).putIfAbsent(h.id, h);
            for (Rule rule : h.models) {
                for (Part x : rule.parts) {
                    if (x.kind == 't') continue;
                    cited.add(x.text);
                    for (String u : x.kind == '^' ? ups : List.of(h.id)) {
                        Head t = heads.get(u);
                        if (t != null && t.given.contains(x.text) && (t.kind.equals("list") || !x.text.equals("key"))) {
                            throw err("line " + n + ": a rule cites " + x.text + ", given by another rule");
                        }
                    }
                }
            }
        }

        /** End of a section: are the numbers announced the right ones? */
        void close() {
            for (Head h : heads.values()) {
                rows.merge(path(h.path), h.seen, Long::sum);
                if (h.n >= 0 && h.n != h.seen) warn(h.label() + ": " + h.n + " rows announced, " + h.seen + " written");
                if (h.keys >= 0 && h.keys != h.seenKeys) warn(h.label() + ": " + h.keys + " keys announced, " + h.seenKeys + " written");
            }
        }

        void row(String line, String body, int n) {
            if (root == null) throw err("line " + n + ": no list declared before this row");
            int depth = skip(line, 0);
            if (lenient) {
                while (widths.size() > 1 && depth < widths.get(widths.size() - 1)) widths.remove(widths.size() - 1);
                if (depth > widths.get(widths.size() - 1)) widths.add(depth);
                depth = widths.size() - 1;
            }
            if (depth > stack.size()) throw err("line " + n + ": element without a parent (indentation)");
            deeper(depth);
            while (stack.size() > depth) stack.remove(stack.size() - 1);
            List<String> words = split(body, SP);
            Head h = root;
            Line up = null;
            int at = 0;
            if (depth > 0) {
                up = stack.get(depth - 1);
                Map<String, Head> family = kids.get(up.head.id);
                if (family == null) throw err("line " + n + ": no child list declared here");
                h = family.values().iterator().next();
                if (family.size() > 1) {
                    String w = words.get(at++);
                    Read<List<String>> p = w.endsWith(">") ? readPath(w, 0) : null;
                    h = p != null && p.next == w.length() - 1 ? family.get(path(p.value)) : null;
                    if (h == null) {
                        throw err("line " + n + ": 'name>' expected, one of " + String.join(", ", family.keySet().stream().limit(9).toList()));
                    }
                }
            }
            String key = "";
            if (!h.kind.equals("list")) {
                if (at >= words.size()) throw err("line " + n + ": key expected");
                key = readWord(words.get(at++));
            } else if (words.size() == at + 1 && words.get(at).equals(".")) {
                at++;
            }
            Line l = new Line(h);
            l.o = cells(h.cols, words.subList(at, words.size()), "", l, n);
            if (!h.kind.equals("list")) l.said.put("key", new Said(keyValue(key), key));
            rules(l, up, n);
            store(h, key, l.o, up, n);
            stack.add(l);
        }

        /** Puts an element in the list (or the object) that holds it. */
        @SuppressWarnings("unchecked")
        void store(Head h, String key, Map<String, Object> o, Line up, int n) {
            Object box = whole;
            if (up != null) {
                Map<String, Object> parent = up.o;
                int last = h.path.size() - 1;
                for (String k : h.path.subList(0, last)) parent = within(parent, k, n);
                String k = h.path.get(last);
                if (up.lists.add(h.id)) {
                    if (parent.containsKey(k) && !up.filled.contains(h.id)) throw err("line " + n + ": field written twice: " + h.id);
                    parent.put(k, h.kind.equals("list") ? new ArrayList<Object>() : new LinkedHashMap<String, Object>()); // a common value gives way to the list
                }
                box = parent.get(k);
            } else if (!h.path.isEmpty()) {
                box = data;
                for (String k : h.path) box = obj(box).get(k);
            }
            h.seen++;
            if (h.kind.equals("list")) {
                ((List<Object>) box).add(o);
                return;
            }
            Map<String, Object> m = obj(box);
            if (h.kind.equals("map")) {
                if (m.containsKey(key)) throw err("line " + n + ": key written twice: " + show(key));
                m.put(key, o);
                return;
            }
            if (!m.containsKey(key)) {
                h.seenKeys++;
                m.put(key, new ArrayList<Object>());
            }
            ((List<Object>) m.get(key)).add(o);
        }
    }

    /** A line of a text: its number, as it is, and without the spaces around it. */
    private record Numbered(int n, String text, String body) {}

    /**
     * The lines of a text, but the empty ones; the words of the line "@end" that ends it go to foot. end:
     * this line has to be there.
     */
    private static List<Numbered> lines(String text, boolean end, List<String> foot) {
        List<Numbered> lines = new ArrayList<>();
        int n = 0;
        for (String line : text.split("\n", -1)) {
            n++;
            String body = trim(line);
            if (!body.isEmpty()) lines.add(new Numbered(n, line, body));
        }
        int last = lines.size() - 1;
        if (last >= 0 && lines.get(last).text.startsWith("@end") && gap(lines.get(last).text, 4)) {
            List<String> words = split(lines.remove(last).body, SP);
            foot.addAll(words.subList(1, words.size()));
        } else if (end) {
            throw err("no @end: this text may be cut");
        }
        return lines;
    }

    /** An Amthe tree, version 2, back to a JSON document, without ever guessing. */
    public static Object decode(String text) {
        return decode(text, false, null);
    }

    /**
     * {@link #decode(String)}; lenient accepts a wrong number of rows, cells missing at the end of a
     * line and any width of indentation, and adds each of these to warnings (may be null).
     */
    public static Object decode(String text, boolean lenient, List<String> warnings) {
        return decode(text, lenient, warnings, MAX_EXPANDED);
    }

    /** The same; maxExpanded bounds, in characters, what the rules of the headers may produce. */
    public static Object decode(String text, boolean lenient, List<String> warnings, int maxExpanded) {
        return decode(text, lenient, warnings, maxExpanded, false);
    }

    /**
     * The same; end demands the last line "@end" (encode(data) + "\n@end"): a text cut anywhere is then
     * refused. This line may say the counts again, "@end orders=8 lines=21": they are checked.
     */
    public static Object decode(String text, boolean lenient, List<String> warnings, int maxExpanded, boolean end) {
        Reader r = new Reader(lenient, warnings, maxExpanded);
        List<String> foot = new ArrayList<>();
        List<Numbered> lines = lines(text, end, foot);
        for (Numbered l : lines) {
            int n = l.n;
            String line = l.text, body = l.body;
            if (line.startsWith("@=")) {
                Read<Object> v = value(body, skip(body, 2), 0);
                if (v.next != body.length() || lines.size() > 1 || !foot.isEmpty()) {
                    throw err("line " + n + ": a root value stands alone");
                }
                return v.value;
            }
            if (line.charAt(0) != '@') {
                r.row(line, body, n);
            } else if (!gap(line, 1)) {
                r.header(body, n);
            } else {
                if (r.root != null) throw err("line " + n + ": root fields come first");
                List<String> words = split(body.substring(1), SP);
                for (String w : words.isEmpty() ? List.of("") : words) {
                    Named x = named(w);
                    if (x == null || x.path.size() != 1) throw err("line " + n + ": 'name=value' expected: " + show(w));
                    Object v = r.given(x, n);
                    if (v != MISS) write(r.data, x.path, v, n);
                }
            }
        }
        r.close();
        for (String w : foot) {
            Named x = named(w);
            if (x == null) throw err("@end: 'name=rows' expected: " + show(w));
            long seen = r.rows.getOrDefault(path(x.path), 0L);
            if (!x.text.equals(String.valueOf(seen))) {
                r.warn("@end: " + path(x.path) + ": " + show(x.text) + " rows announced, " + seen + " written");
            }
        }
        return r.whole != null ? r.whole : r.data;
    }

    /**
     * Is the text an Amthe tree, version 2? Its first line in @ is enough: "@ name=", "@=", or a
     * header without ":" (a v1 header always has one, and a v1 root begins with @@).
     */
    public static boolean isTreeV2(String text) {
        int i = text.startsWith("@") ? 0 : text.indexOf("\n@") + 1;
        if (i == 0 && !text.startsWith("@")) return false;
        int end = text.indexOf('\n', i);
        String line = trim(end < 0 ? text.substring(i) : text.substring(i, end));
        return gap(line, 1) || line.charAt(1) == '=' || readStart(line) != null;
    }

    // --- guide -----------------------------------------------------------------

    private static final String DEMO = "{\"status\":\"open\",\"orders\":["
            + "{\"id\":\"o1\",\"client\":\"Anne Roy\",\"total\":12.5,\"ship\":{\"city\":\"Laval\",\"zip\":\"H7A\"},\"currency\":\"CAD\","
            + "\"url\":\"https://x.io/o/o1\",\"lines\":[{\"sku\":\"A7\",\"qty\":2},{\"sku\":\"B1\",\"qty\":1}]},"
            + "{\"id\":\"o2\",\"client\":\"Cote\",\"total\":8,\"ship\":{\"city\":\"Levis\",\"zip\":\"G6V\"},\"currency\":\"CAD\",\"note\":\"gift\",\"url\":\"https://x.io/o/o2\"},"
            + "{\"id\":\"o3\",\"client\":\"Morin\",\"total\":4,\"currency\":\"CAD\",\"url\":\"https://x.io/o/o3\",\"lines\":[{\"sku\":\"A7\",\"qty\":9}]},"
            + "{\"id\":\"o4\",\"client\":\"Gagnon\",\"total\":31,\"ship\":{\"city\":\"Gaspe\",\"zip\":\"G4X\"},\"currency\":\"CAD\",\"url\":\"https://x.io/o/o4\"}]}";

    private static final String[][] GUIDE = {
        {"", "AMTHE tree, same content as JSON:"},
        {"root", "`@ a=1`: document fields."},
        {"table", "`@name[N] a b`: N items, one per line, values in the order of columns a b."},
        {"missing", "`-`: no such field."},
        {"named", "`c=v` on a line: one more field."},
        {"object", "`o{x y}`: object o with fields x y, also in `{ }` on the lines."},
        {"map", "`@name{N} key a`: N entries, each line starts with its key."},
        {"child", "`@name[N]^parent`: child list, indented under its parent."},
        {"tag", "`name>`: line of the list name."},
        {"except", "`c=v` on an `@` line: every item has it, unless its line says `c=...`."},
        {"model", "`{id}` there: the item's id."},
        {"parent", "`{^id}` there: the parent's id."},
        {"part", "`{}` there: what the line gives; answer with the whole text."},
        {"inline", "`[a b]`: list. `{x=1}`: object."},
        {"unknown", "`?`: unknown."}};

    private static final Pattern GONE = Pattern.compile("(^|[ ={])-(\\z|[ }])");
    private static final Pattern EXTRA = Pattern.compile("(?:^| )([^ {}=]+)=");
    private static final Pattern UNK = Pattern.compile("(^|[ =\\[{])\\?(\\z|[\\] }{])");

    /**
     * The writings of a tree that need an explanation. The others (columns, name=value, lists...) are read better
     * without one: measured on small models, docs/BENCHMARK_ARBRE_V2.md.
     */
    private static Set<String> features(String text) {
        Set<String> out = new HashSet<>(List.of("")), parents = new HashSet<>(), given = new HashSet<>();
        for (Numbered l : lines(text, false, new ArrayList<>())) {
            String line = l.text;
            boolean row = !line.startsWith("@");
            if (!row && !gap(line, 1) && line.charAt(1) != '=') {
                Head h = new Head(l.body, l.n);
                if (!h.parts.isEmpty()) out.add("part");
                for (Column c : h.cols) if (c.kids != null) out.add("object");
                for (String u : h.ups) {
                    if (u.equals(".")) continue;
                    out.add("child");
                    if (parents.contains(u)) out.add("tag");
                }
                parents.addAll(h.ups);
                for (Rule r : h.models) {
                    given.add(withoutTexts(name(r.path.get(r.path.size() - 1))));
                    for (Part x : r.parts) if (x.kind != 't') out.add(x.kind == '^' ? "parent" : "model");
                }
                List<String> values = new ArrayList<>();
                for (Rule r : h.common) {
                    given.add(withoutTexts(name(r.path.get(r.path.size() - 1))));
                    if (r.value instanceof List || r.value instanceof Map) values.add(inline(r.value));
                }
                line = String.join(" ", values);
            }
            line = withoutTexts(line);
            if (row && GONE.matcher(line).find()) out.add("missing");
            if (UNK.matcher(line).find()) out.add("unknown");
            for (Matcher m = EXTRA.matcher(line); row && m.find(); ) { // this row may contradict the header
                if (given.contains(m.group(1).substring(m.group(1).lastIndexOf('.') + 1))) out.add("except");
            }
        }
        return out;
    }

    /** A line with every quoted text emptied. */
    private static String withoutTexts(String line) {
        StringBuilder b = new StringBuilder();
        for (int i = 0; i < line.length(); i++) {
            b.append(line.charAt(i));
            if (line.charAt(i) != '"') continue;
            int j = i + 1;
            while (j < line.length() && line.charAt(j) != '"') j += line.charAt(j) == '\\' ? 2 : 1;
            if (j >= line.length()) continue;
            b.append('"');
            i = j;
        }
        return b.toString();
    }

    /** All the rules of the format, and a demonstration (about 600 tokens). */
    public static String guide() {
        return guide(null);
    }

    /**
     * The instruction for a model that READS an Amthe tree, version 2: one sentence, and only the rules of the text
     * that cannot be guessed. Without a text (null): all the rules, and a demonstration.
     */
    public static String guide(String text) {
        Set<String> used = text == null ? null : features(text);
        List<String> out = new ArrayList<>();
        for (String[] g : GUIDE) if (used == null || used.contains(g[0])) out.add(g[1]);
        if (used == null) out.add("Example, " + DEMO + " is written:\n" + encode(Tree.parseJson(DEMO)));
        return String.join("\n", out);
    }
}
