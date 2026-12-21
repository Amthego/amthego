// SPDX-License-Identifier: Apache-2.0
package amthe;

import java.math.BigInteger;
import java.time.LocalDateTime;
import java.time.ZoneOffset;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.function.Function;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Specialised Amthe forms: an exact port of {@code sdk/python/amthe_formes.py} (and of the
 * TypeScript and Go SDKs). Same text and same reading as Python, tested against
 * {@code sdk/typescript/test/formes_vectors.json}.
 *
 * <ul>
 *   <li>serie: time series (start, step, then only the values)
 *   <li>graphe: nodes in a table, edges "a&gt;b"
 *   <li>conversation: messages {role, content}, "#role" then the raw text
 *   <li>appels: tool calls {name, arguments} in call syntax
 *   <li>matrice: vectors and matrices of numbers
 *   <li>mixte: object structure, lists of objects as tables of JSON cells
 *   <li>changements: JSON Patch operations (RFC 6902); {@link #diff} and {@link #apply}
 *   <li>relationnel: irregular data, condensed paths, strict tables, "?"
 * </ul>
 *
 * <p>Values are those of {@link Tree}: null, Boolean, Long/BigInteger, Double, String, List, Map
 * (LinkedHashMap). A date format read back knows only %Y %m %d %H %M %S %%. Errors are
 * {@link Compact.CompactException}.
 */
public final class Formes {
    private Formes() {}

    /** The specialised forms, in the order of the Python SDK. */
    public static final List<String> FORMS = List.of("serie", "graphe", "conversation", "appels", "matrice", "mixte", "changements", "relationnel");

    private static final String SP = Compact.SP;
    private static final String S = "[^" + SP + "]";
    private static final Pattern NAME = Pattern.compile("[A-Za-z_][A-Za-z0-9_.]*\\n?");
    private static final Pattern PY_INT = Pattern.compile("[+-]?\\d+(?:_\\d+)*");
    private static final Pattern SERIE_N = Pattern.compile("(" + S + "+)\\[(\\d+)\\]");
    private static final Pattern NOEUDS = Pattern.compile("@noeuds (" + S + "+)\\[(\\d+)\\]:([^\\n]*)");
    private static final Pattern ARETES = Pattern.compile("@aretes (" + S + "+)\\[(\\d+)\\] (" + S + "+)>(" + S + "+):([^\\n]*)");
    private static final Pattern CALL = Pattern.compile("^([A-Za-z_][A-Za-z0-9_.]*)\\(");
    private static final Pattern ARG_NAME = Pattern.compile("^[A-Za-z_][A-Za-z0-9_.]*");
    private static final Pattern VECTEUR = Pattern.compile("@vecteur (\\d+)");
    private static final Pattern MATRICE = Pattern.compile("@matrice (\\d+)x(\\d+)");
    private static final Pattern MKEY = Pattern.compile("[^" + SP + "\"?=#\\-\\[\\]][^" + SP + "\"]*");
    private static final Pattern MNAME = Pattern.compile("[A-Za-z_][A-Za-z0-9_.\\-]*");
    private static final Pattern COUNT_END = Pattern.compile("\\[\\d+\\]\\z");
    private static final Pattern JSEQ = Pattern.compile("^(?:\"(?:[^\"\\\\\\n]|\\\\[^\\n])*\"|[A-Za-z_][A-Za-z0-9_.\\-]*)=");
    private static final Pattern MHEAD = Pattern.compile("(\"(?:[^\"\\\\\\n]|\\\\[^\\n])*\"|[^" + SP + "\"]*?)\\[(\\d+)\\]:([^\\n]*)");
    private static final Pattern MKEY_OF = Pattern.compile("^([^\\n]*?)(:(?: |\\z)|\\[\\d+\\]:)");
    private static final Pattern COUNT_COLON = Pattern.compile("^\\[\\d+\\]:");
    private static final Pattern RKEY = Pattern.compile("[^" + SP + "\"?=#\\-\\[\\]{>](?:(?:[^" + SP + "\">\\[\\]]| )*[^" + SP + "\">\\[\\]])?");
    private static final Pattern RHEAD = Pattern.compile("(\"(?:[^\"\\\\\\n]|\\\\[^\\n])*\"|[^" + SP + "\"\\[](?:[^\"\\[\\n]*?[^" + SP + "\"\\[])??)(?:\\[(\\d+)\\])?:((?: [^\\n]*)?)");
    private static final Pattern RROOT = Pattern.compile("\\[(\\d+)\\]:([^\\n]*)");
    private static final Pattern SPACE = Pattern.compile("[" + SP + "]");
    private static final Pattern JNUMBER = Pattern.compile("^-?(?:0|[1-9][0-9]*)(\\.[0-9]+)?([eE][-+]?[0-9]+)?");

    private static Compact.CompactException err(String m) {
        return new Compact.CompactException(m);
    }

    // ------------------------------------------------------------ values

    @SuppressWarnings("unchecked")
    private static Map<String, Object> obj(Object v) {
        return v instanceof Map<?, ?> ? (Map<String, Object>) v : null;
    }

    @SuppressWarnings("unchecked")
    private static List<Object> list(Object v) {
        return v instanceof List<?> ? (List<Object>) v : null;
    }

    private static List<Map<String, Object>> objList(Object v) {
        List<Object> l = list(v);
        if (l == null) return null;
        List<Map<String, Object>> out = new ArrayList<>();
        for (Object x : l) {
            Map<String, Object> o = obj(x);
            if (o == null) return null;
            out.add(o);
        }
        return out;
    }

    private static boolean sameKeys(Map<String, Object> a, Map<String, Object> b) {
        return new ArrayList<>(a.keySet()).equals(new ArrayList<>(b.keySet()));
    }

    private static boolean isUnknown(Object v) {
        return TreeIndented.isUnknown(v);
    }

    private static boolean whole(Object v) {
        return Tree.isWhole(v);
    }

    private static boolean isNum(Object v) {
        return v instanceof Number;
    }

    private static boolean finiteNum(Object v) {
        if (!(v instanceof Number n)) return false;
        if (whole(v)) return true;
        double d = n.doubleValue();
        return !Double.isNaN(d) && !Double.isInfinite(d);
    }

    /** json.dumps(v, ensure_ascii=False, separators=(",", ":")), NaN and Infinity as Python writes them. */
    static String J(Object v) {
        StringBuilder b = new StringBuilder();
        writeJ(b, v);
        return b.toString();
    }

    private static void writeJ(StringBuilder b, Object v) {
        if (v instanceof Double || v instanceof Float) {
            double d = ((Number) v).doubleValue();
            if (Double.isNaN(d)) {
                b.append("NaN");
                return;
            }
            if (Double.isInfinite(d)) {
                b.append(d > 0 ? "Infinity" : "-Infinity");
                return;
            }
        }
        List<Object> l = list(v);
        if (l != null) {
            b.append('[');
            for (int i = 0; i < l.size(); i++) {
                if (i > 0) b.append(',');
                writeJ(b, l.get(i));
            }
            b.append(']');
            return;
        }
        Map<String, Object> o = obj(v);
        if (o != null) {
            b.append('{');
            boolean first = true;
            for (Map.Entry<String, Object> e : o.entrySet()) {
                if (!first) b.append(',');
                first = false;
                b.append(Tree.pyJson(e.getKey())).append(':');
                writeJ(b, e.getValue());
            }
            b.append('}');
            return;
        }
        b.append(Tree.pyJson(v));
    }

    /** Python's str() of a value read back. */
    private static String pyStr(Object v) {
        if (v == null) return "None";
        if (v instanceof Boolean x) return x ? "True" : "False";
        if (v instanceof String s) return s;
        return J(v);
    }

    private static boolean truthy(Object v) {
        if (v == null) return false;
        if (v instanceof Boolean x) return x;
        if (v instanceof String s) return !s.isEmpty();
        if (v instanceof Number n) return whole(v) ? !n.toString().equals("0") : n.doubleValue() != 0;
        List<Object> l = list(v);
        if (l != null) return !l.isEmpty();
        Map<String, Object> o = obj(v);
        return o == null || !o.isEmpty();
    }

    private static BigInteger bigInt(Object v) {
        return v instanceof BigInteger b ? b : BigInteger.valueOf(((Number) v).longValue());
    }

    /** Python's == between JSON values (True == 1, key order ignored). */
    public static boolean pyEq(Object a, Object b) {
        Object na = a instanceof Boolean x ? (Object) (x ? 1L : 0L) : a;
        Object nb = b instanceof Boolean x ? (Object) (x ? 1L : 0L) : b;
        if (isNum(na) || isNum(nb)) {
            if (!(isNum(na) && isNum(nb))) return false;
            if (whole(na) && whole(nb)) return bigInt(na).equals(bigInt(nb));
            return ((Number) na).doubleValue() == ((Number) nb).doubleValue();
        }
        if (a == null || b == null) return a == b;
        if (a instanceof String || b instanceof String) return a.equals(b);
        List<Object> la = list(a), lb = list(b);
        if (la != null && lb != null) {
            if (la.size() != lb.size()) return false;
            for (int i = 0; i < la.size(); i++) if (!pyEq(la.get(i), lb.get(i))) return false;
            return true;
        }
        Map<String, Object> oa = obj(a), ob = obj(b);
        if (oa != null && ob != null) {
            if (oa.size() != ob.size()) return false;
            for (Map.Entry<String, Object> e : oa.entrySet()) {
                if (!ob.containsKey(e.getKey()) || !pyEq(e.getValue(), ob.get(e.getKey()))) return false;
            }
            return true;
        }
        return false;
    }

    private static long pyInt(Object v) {
        if (whole(v)) return ((Number) v).longValue();
        if (!(v instanceof String s)) throw err("entier attendu : " + J(v));
        String t = Compact.trim(s);
        if (!PY_INT.matcher(t).matches()) throw err("entier attendu : " + Tree.pyJson(s));
        try {
            return Long.parseLong(t.replace("_", "").replaceFirst("^\\+", ""));
        } catch (NumberFormatException e) {
            throw err("entier trop grand : " + Tree.pyJson(s));
        }
    }

    // ------------------------------------------------------------ Python JSON

    private record Decoded(Object value, int end) {}

    private static int skipWs(String s, int i) {
        while (i < s.length() && " \t\n\r".indexOf(s.charAt(i)) >= 0) i++;
        return i;
    }

    private static Compact.CompactException jsonErr(String s, int i, String what) {
        int a = Math.min(i, s.length());
        return err(what + " : " + Tree.pyJson(s.substring(a, Math.min(a + 40, s.length()))));
    }

    private static Decoded scanString(String s, int i) {
        StringBuilder out = new StringBuilder();
        while (true) {
            int j = i;
            while (j < s.length() && s.charAt(j) != '"' && s.charAt(j) != '\\' && s.charAt(j) >= 0x20) j++;
            out.append(s, i, j);
            if (j >= s.length()) throw jsonErr(s, i, "chaine JSON non terminee");
            char ch = s.charAt(j);
            if (ch == '"') return new Decoded(out.toString(), j + 1);
            if (ch != '\\') throw jsonErr(s, j, "caractere de controle dans une chaine JSON");
            if (j + 1 >= s.length()) throw jsonErr(s, j, "echappement invalide");
            char e = s.charAt(j + 1);
            int at = "\"\\/bfnrt".indexOf(e);
            if (at >= 0) {
                out.append("\"\\/\b\f\n\r\t".charAt(at));
                i = j + 2;
            } else if (e == 'u') {
                String hex = j + 6 <= s.length() ? s.substring(j + 2, j + 6) : "";
                if (!hex.matches("[0-9a-fA-F]{4}")) throw jsonErr(s, j, "echappement \\u invalide");
                out.append((char) Integer.parseInt(hex, 16));
                i = j + 6;
            } else throw jsonErr(s, j, "echappement invalide");
        }
    }

    /** json.JSONDecoder().raw_decode(s, i): one JSON value starting at i. */
    private static Decoded rawDecode(String s, int i) {
        if (i >= s.length()) throw jsonErr(s, i, "valeur JSON attendue");
        char ch = s.charAt(i);
        if (ch == '"') return scanString(s, i + 1);
        if (ch == '{') {
            Map<String, Object> o = new LinkedHashMap<>();
            i = skipWs(s, i + 1);
            if (i < s.length() && s.charAt(i) == '}') return new Decoded(o, i + 1);
            while (true) {
                if (i >= s.length() || s.charAt(i) != '"') throw jsonErr(s, i, "nom de champ JSON attendu");
                Decoded k = scanString(s, i + 1);
                i = skipWs(s, k.end);
                if (i >= s.length() || s.charAt(i) != ':') throw jsonErr(s, i, "« : » attendu");
                Decoded v = rawDecode(s, skipWs(s, i + 1));
                o.put((String) k.value, v.value);
                i = skipWs(s, v.end);
                if (i < s.length() && s.charAt(i) == '}') return new Decoded(o, i + 1);
                if (i >= s.length() || s.charAt(i) != ',') throw jsonErr(s, i, "« , » ou « } » attendu");
                i = skipWs(s, i + 1);
            }
        }
        if (ch == '[') {
            List<Object> l = new ArrayList<>();
            i = skipWs(s, i + 1);
            if (i < s.length() && s.charAt(i) == ']') return new Decoded(l, i + 1);
            while (true) {
                Decoded v = rawDecode(s, i);
                l.add(v.value);
                i = skipWs(s, v.end);
                if (i < s.length() && s.charAt(i) == ']') return new Decoded(l, i + 1);
                if (i >= s.length() || s.charAt(i) != ',') throw jsonErr(s, i, "« , » ou « ] » attendu");
                i = skipWs(s, i + 1);
            }
        }
        Object[][] words = {{"null", null}, {"true", true}, {"false", false}, {"NaN", Double.NaN}, {"Infinity", Double.POSITIVE_INFINITY},
            {"-Infinity", Double.NEGATIVE_INFINITY}};
        for (Object[] w : words) {
            if (s.startsWith((String) w[0], i)) return new Decoded(w[1], i + ((String) w[0]).length());
        }
        Matcher m = JNUMBER.matcher(s.substring(i));
        if (m.lookingAt() && m.end() > 0) {
            String num = m.group();
            Object v;
            if (m.group(1) == null && m.group(2) == null) {
                BigInteger b = new BigInteger(num);
                v = b.bitLength() < 64 ? (Object) b.longValue() : b;
            } else v = Double.parseDouble(num);
            return new Decoded(v, i + num.length());
        }
        throw jsonErr(s, i, "valeur JSON attendue");
    }

    /** json.loads(s). */
    static Object loads(String s) {
        Decoded d = rawDecode(s, skipWs(s, 0));
        if (skipWs(s, d.end) != s.length()) throw jsonErr(s, d.end, "texte en trop apres la valeur JSON");
        return d.value;
    }

    // ------------------------------------------------------------ cells

    private static String cell1(Object v) {
        List<List<String>> blocks = new ArrayList<>();
        String c = TreeIndented.cell(v, blocks);
        if (!blocks.isEmpty()) throw err("texte multiligne : forme non adaptee");
        return c;
    }

    private static String cells(Map<String, Object> o, List<String> cols) {
        List<List<String>> blocks = new ArrayList<>();
        List<String> out = new ArrayList<>();
        for (String c : cols) out.add(TreeIndented.cell(o.get(c), blocks));
        for (Map.Entry<String, Object> e : o.entrySet()) {
            if (!cols.contains(e.getKey())) out.add(TreeIndented.iname(e.getKey()) + "=" + TreeIndented.cell(e.getValue(), blocks));
        }
        if (!blocks.isEmpty()) throw err("texte multiligne : forme non adaptee");
        return out.isEmpty() ? "." : String.join(" ", out);
    }

    private static Object cellValue(String raw) {
        return TreeIndented.cellIn(raw).value();
    }

    private static Map<String, Object> uncells(String line, List<String> cols, int n) {
        List<String> toks = TreeIndented.rawTokens(Compact.trim(line));
        if (toks.size() == 1 && toks.get(0).equals(".")) toks = List.of();
        if (toks.size() < cols.size()) throw err("ligne " + n + " : " + cols.size() + " valeurs attendues");
        Map<String, Object> o = new LinkedHashMap<>();
        for (int k = 0; k < cols.size(); k++) {
            TreeIndented.Cell c = TreeIndented.cellIn(toks.get(k));
            if (c.block() >= 0) throw err("ligne " + n + " : bloc non permis ici");
            o.put(cols.get(k), c.value());
        }
        namedInto(o, toks.subList(cols.size(), toks.size()));
        return o;
    }

    private static void namedInto(Map<String, Object> o, List<String> toks) {
        for (String t : toks) {
            String[] nv = TreeIndented.named(t);
            o.put(nv[0], nv[1].isEmpty() ? "" : cellValue(nv[1]));
        }
    }

    private static List<String> colNames(List<String> toks) {
        List<String> out = new ArrayList<>();
        for (String t : toks) out.add(pyStr(cellValue(t)));
        return out;
    }

    private static List<String> rootFields(Map<String, Object> d, List<String> skip) {
        List<List<String>> blocks = new ArrayList<>();
        List<String> extra = new ArrayList<>();
        for (Map.Entry<String, Object> e : d.entrySet()) {
            if (!skip.contains(e.getKey())) extra.add(TreeIndented.iname(e.getKey()) + "=" + TreeIndented.cell(e.getValue(), blocks));
        }
        if (extra.isEmpty()) return new ArrayList<>();
        if (!blocks.isEmpty()) throw err("texte multiligne a la racine : forme non adaptee");
        return new ArrayList<>(List.of("@@ " + String.join(" ", extra)));
    }

    private record Head(Map<String, Object> root, int next) {}

    private static Head head(String[] lines) {
        if (lines.length > 0 && lines[0].startsWith("@@ ")) {
            Map<String, Object> out = new LinkedHashMap<>();
            namedInto(out, TreeIndented.rawTokens(Compact.trim(lines[0].substring(3))));
            return new Head(out, 1);
        }
        return new Head(new LinkedHashMap<>(), 0);
    }

    private static String[] lines(String text) {
        return text.split("\n", -1);
    }

    private static String at(String[] lines, int i) {
        return i < lines.length ? lines[i] : "";
    }

    // ------------------------------------------------------------ dates

    private static final List<String> TIME_KEYS = List.of("t", "time", "timestamp", "ts", "date", "datetime", "heure", "instant");
    private static final List<String> ISO_FORMATS = List.of("%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S",
            "%Y-%m-%dT%H:%M:%S+00:00", "%Y-%m-%dT%H:%MZ", "%Y-%m-%dT%H:%M", "%Y-%m-%d");
    private static final Map<Character, String> DIRECTIVES = Map.of('Y', "(\\d\\d\\d\\d)", 'm', "(1[0-2]|0[1-9]|[1-9])", 'd',
            "(3[01]|[12]\\d|0[1-9]|[1-9]| [1-9])", 'H', "(2[0-3]|[0-1]\\d|\\d| \\d)", 'M', "([0-5]\\d|\\d)", 'S', "(6[0-1]|[0-5]\\d|\\d)");
    private static final long YEAR_ONE = LocalDateTime.of(1, 1, 1, 0, 0, 0).toEpochSecond(ZoneOffset.UTC);
    private static final long YEAR_END = LocalDateTime.of(9999, 12, 31, 23, 59, 59).toEpochSecond(ZoneOffset.UTC);

    private static long utc(int y, int mo, int d, int h, int mi, int s) {
        try {
            if (s > 59) throw err("date invalide");
            return LocalDateTime.of(y, mo, d, h, mi, s).toEpochSecond(ZoneOffset.UTC);
        } catch (java.time.DateTimeException e) {
            throw err("date invalide");
        }
    }

    /** Python 3.13: %OH, %OM, %OS, %Od, %Oe, %Om have an empty pattern in the C locale. */
    private static final java.util.Set<String> EMPTY_O = java.util.Set.of("OH", "OM", "OS", "Od", "Oe", "Om");

    /**
     * datetime.strptime(s, fmt), in seconds UTC (Python 3.13). A directive is {@code
     * %[-_0#]*[0-9]*[OE]?.}: flags and width change nothing when reading; {@code ^} is refused.
     */
    private static long strptime(String s, String fmt) {
        StringBuilder re = new StringBuilder();
        List<Character> order = new ArrayList<>();
        for (int i = 0; i < fmt.length(); i++) {
            char ch = fmt.charAt(i);
            if (ch == '%') {
                int k = i + 1;
                while (k < fmt.length() && "-_0#".indexOf(fmt.charAt(k)) >= 0) k++;
                while (k < fmt.length() && fmt.charAt(k) >= '0' && fmt.charAt(k) <= '9') k++;
                String key = "";
                if (k < fmt.length() && (fmt.charAt(k) == 'O' || fmt.charAt(k) == 'E')) key = String.valueOf(fmt.charAt(k++));
                if (k < fmt.length()) key += fmt.charAt(k++);
                i = k - 1;
                if (key.equals("e")) key = "d"; // %e: the same group as %d
                if (key.equals("%")) re.append("%");
                else if (EMPTY_O.contains(key)) continue;
                else if (key.length() == 1 && DIRECTIVES.containsKey(key.charAt(0))) {
                    char d = key.charAt(0);
                    if (order.contains(d)) throw err("format de date : %" + d + " en double");
                    re.append(DIRECTIVES.get(d));
                    order.add(d);
                } else throw err("format de date non pris en charge : %" + key);
            } else if (Compact.isSpace(ch)) {
                while (i + 1 < fmt.length() && Compact.isSpace(fmt.charAt(i + 1))) i++;
                re.append("[").append(SP).append("]+");
            } else re.append(Pattern.quote(String.valueOf(ch)));
        }
        Matcher m = Pattern.compile(re.toString(), Pattern.CASE_INSENSITIVE).matcher(s);
        if (!m.matches()) throw err("date " + Tree.pyJson(s) + " hors du format " + Tree.pyJson(fmt));
        Map<Character, Integer> f = new HashMap<>(Map.of('Y', 1900, 'm', 1, 'd', 1, 'H', 0, 'M', 0, 'S', 0));
        for (int k = 0; k < order.size(); k++) f.put(order.get(k), Integer.parseInt(m.group(k + 1).trim()));
        return utc(f.get('Y'), f.get('m'), f.get('d'), f.get('H'), f.get('M'), f.get('S'));
    }

    /**
     * datetime.strftime(fmt), as glibc: {@code %[_-0^#]*[0-9]*[EO]?c}. The last of {@code _},
     * {@code -}, {@code 0} picks the padding; the width fills with zeros ({@code 0}, or no flag) or
     * spaces. %Y has no leading zeros, %e pads with spaces.
     */
    private static String strftime(long secs, String fmt) {
        if (secs < YEAR_ONE || secs > YEAR_END) throw err("date hors de l'intervalle des annees 1 a 9999");
        LocalDateTime t = LocalDateTime.ofEpochSecond(secs, 0, ZoneOffset.UTC);
        StringBuilder b = new StringBuilder();
        for (int i = 0; i < fmt.length(); i++) {
            if (fmt.charAt(i) != '%') {
                b.append(fmt.charAt(i));
                continue;
            }
            int k = i + 1;
            char pad = 0;
            while (k < fmt.length() && "_-0^#".indexOf(fmt.charAt(k)) >= 0) {
                if ("_-0".indexOf(fmt.charAt(k)) >= 0) pad = fmt.charAt(k);
                k++;
            }
            int width = 0;
            while (k < fmt.length() && fmt.charAt(k) >= '0' && fmt.charAt(k) <= '9') {
                width = width * 10 + (fmt.charAt(k++) - '0');
                if (width > 1024) throw err("format de date : largeur trop grande");
            }
            char mod = 0;
            if (k < fmt.length() && (fmt.charAt(k) == 'E' || fmt.charAt(k) == 'O')) mod = fmt.charAt(k++);
            char c = k < fmt.length() ? fmt.charAt(k) : 0;
            String directive = fmt.substring(i, Math.min(k + 1, fmt.length()));
            i = k;
            int value;
            int digits = 2;
            if (c == 'Y' && mod != 'O') {
                value = t.getYear();
                digits = 1;
            } else if (c == 'm' && mod != 'E') value = t.getMonthValue();
            else if ((c == 'd' || c == 'e') && mod != 'E') {
                value = t.getDayOfMonth();
                if (c == 'e' && pad == 0) pad = '_';
            } else if (c == 'H' && mod != 'E') value = t.getHour();
            else if (c == 'M' && mod != 'E') value = t.getMinute();
            else if (c == 'S' && mod != 'E') value = t.getSecond();
            else if (c == '%' && mod == 0) {
                b.append(fill("%", width, pad));
                continue;
            } else throw err("format de date non pris en charge : " + directive);
            String text = Integer.toString(value);
            int padding = Math.max(digits, width) - text.length();
            if (pad != '-' && padding > 0) text = String.valueOf(pad == '_' ? ' ' : '0').repeat(padding) + text;
            b.append(fill(text, width, pad));
        }
        return b.toString();
    }

    /** glibc's add(): pads to the width with zeros (flag 0) or spaces. */
    private static String fill(String text, int width, char pad) {
        int delta = width - text.length();
        return delta > 0 ? String.valueOf(pad == '0' ? '0' : ' ').repeat(delta) + text : text;
    }

    private static String isoFormat(String s) {
        for (String f : ISO_FORMATS) {
            try {
                if (strftime(strptime(s, f), f).equals(s)) return f;
            } catch (Compact.CompactException e) {
                // next format
            }
        }
        return null;
    }

    private static long stepSecs(long t0, long k, long step) {
        try {
            return Math.addExact(t0, Math.multiplyExact(k, step));
        } catch (ArithmeticException e) {
            throw err("date hors de l'intervalle des annees 1 a 9999");
        }
    }

    // ------------------------------------------------------------ serie

    static String encodeSerie(Object data) {
        String name;
        List<Object> pts0;
        Map<String, Object> root = new LinkedHashMap<>();
        if (list(data) != null) {
            name = "_";
            pts0 = list(data);
        } else if (obj(data) != null) {
            Map<String, Object> d = obj(data);
            List<String> lists = new ArrayList<>();
            for (Map.Entry<String, Object> e : d.entrySet()) {
                List<Map<String, Object>> l = objList(e.getValue());
                if (l != null && l.size() >= 3) lists.add(e.getKey());
            }
            if (lists.size() != 1 || !NAME.matcher(lists.get(0)).matches()) throw err("pas une serie");
            name = lists.get(0);
            pts0 = list(d.get(name));
            for (Map.Entry<String, Object> e : d.entrySet()) if (!e.getKey().equals(name)) root.put(e.getKey(), e.getValue());
        } else throw err("pas une serie");
        List<Map<String, Object>> pts = objList(pts0);
        if (pts0.size() < 3 || pts == null) throw err("pas une serie");
        for (Map<String, Object> p : pts) if (!sameKeys(p, pts.get(0))) throw err("serie : champs differents d'un point a l'autre");
        String tkey = null;
        for (String k : pts.get(0).keySet()) {
            if (TIME_KEYS.contains(k.toLowerCase(java.util.Locale.ROOT))) {
                tkey = k;
                break;
            }
        }
        if (tkey == null) throw err("serie : pas de champ de temps");
        List<Object> ts = new ArrayList<>();
        boolean allInt = true, allStr = true;
        for (Map<String, Object> p : pts) {
            Object t = p.get(tkey);
            ts.add(t);
            if (!whole(t)) allInt = false;
            if (!(t instanceof String)) allStr = false;
        }
        String fmt = null, de;
        long step;
        if (allInt) {
            BigInteger start = bigInt(ts.get(0)), st = bigInt(ts.get(1)).subtract(start);
            for (int i = 0; i < ts.size(); i++) {
                if (!bigInt(ts.get(i)).equals(start.add(st.multiply(BigInteger.valueOf(i))))) throw err("serie : pas irregulier");
            }
            if (st.bitLength() >= 64) throw err("serie : pas trop grand");
            step = st.longValue();
            de = J(ts.get(0));
        } else if (allStr) {
            String s0 = (String) ts.get(0);
            fmt = isoFormat(s0);
            if (fmt == null) throw err("serie : dates de formats differents");
            for (Object t : ts) if (!fmt.equals(isoFormat((String) t))) throw err("serie : dates de formats differents");
            long d0 = strptime(s0, fmt);
            step = strptime((String) ts.get(1), fmt) - d0;
            for (int i = 0; i < ts.size(); i++) {
                if (!strftime(stepSecs(d0, i, step), fmt).equals(ts.get(i))) throw err("serie : pas irregulier");
            }
            de = s0;
        } else throw err("serie : temps ni entier ni date ISO");
        List<String> cols = new ArrayList<>();
        for (String k : pts.get(0).keySet()) if (!k.equals(tkey)) cols.add(k);
        StringBuilder h = new StringBuilder("@serie " + name + "[" + pts.size() + "] " + TreeIndented.iname(tkey) + " de="
                + (fmt != null ? cell1(de) : de) + " pas=" + step);
        if (fmt != null) h.append(" format=").append(cell1(fmt));
        h.append(" :");
        for (String c : cols) h.append(" ").append(TreeIndented.iname(c));
        List<String> out = rootFields(root, List.of());
        out.add(h.toString());
        for (Map<String, Object> p : pts) {
            Map<String, Object> o = new LinkedHashMap<>();
            for (String c : cols) o.put(c, p.get(c));
            out.add(cells(o, cols));
        }
        return String.join("\n", out);
    }

    static Object decodeSerie(String text) {
        String[] lines = lines(text);
        Head hd = head(lines);
        int i = hd.next;
        String h = at(lines, i);
        if (!h.startsWith("@serie ") || !h.contains(":")) throw err("ligne " + (i + 1) + " : en-tete de serie illisible");
        List<String> toks = TreeIndented.rawTokens(h.substring("@serie ".length()));
        int colon = toks.indexOf(":");
        if (colon < 0) throw err("ligne " + (i + 1) + " : « : » attendu avant les colonnes");
        List<String> cols = colNames(toks.subList(colon + 1, toks.size()));
        Matcher mm = SERIE_N.matcher(toks.get(0));
        if (!mm.matches() || toks.size() < 4) throw err("ligne " + (i + 1) + " : en-tete de serie illisible");
        String name = mm.group(1);
        int n = Integer.parseInt(mm.group(2));
        String tkey = pyStr(cellValue(toks.get(1)));
        Map<String, String> nm = new HashMap<>();
        for (String t : toks.subList(2, Math.max(2, colon))) {
            String[] kv = TreeIndented.named(t);
            nm.put(kv[0], kv[1]);
        }
        if (!nm.containsKey("pas")) throw err("ligne " + (i + 1) + " : « pas= » attendu");
        long step = pyInt(nm.get("pas"));
        Object fmt = nm.containsKey("format") ? cellValue(nm.get("format")) : null;
        List<String> rows = Arrays.asList(lines).subList(i + 1, lines.length);
        if (rows.size() != n) throw err("serie : " + n + " points annonces, " + rows.size() + " ecrits");
        if (!nm.containsKey("de")) throw err("ligne " + (i + 1) + " : « de= » attendu");
        List<Object> times = new ArrayList<>();
        if (truthy(fmt)) {
            Object de = cellValue(nm.get("de"));
            if (!(fmt instanceof String f) || !(de instanceof String ds)) throw err("serie : format et debut : texte attendu");
            long d0 = strptime(ds, f);
            for (int k = 0; k < n; k++) times.add(strftime(stepSecs(d0, k, step), f));
        } else {
            Object start = loads(nm.get("de"));
            if (start instanceof Boolean b) start = b ? 1L : 0L;
            for (int k = 0; k < n; k++) {
                if (!isNum(start)) throw err("serie : debut : nombre attendu");
                if (whole(start)) {
                    BigInteger v = bigInt(start).add(BigInteger.valueOf(k).multiply(BigInteger.valueOf(step)));
                    times.add(v.bitLength() < 64 ? (Object) v.longValue() : v);
                } else times.add(((Number) start).doubleValue() + (double) (k * step));
            }
        }
        List<Object> pts = new ArrayList<>();
        for (int k = 0; k < rows.size(); k++) {
            Map<String, Object> p = new LinkedHashMap<>();
            p.put(tkey, times.get(k));
            p.putAll(uncells(rows.get(k), cols, i + 2 + k));
            pts.add(p);
        }
        if (name.equals("_")) return pts;
        Map<String, Object> out = new LinkedHashMap<>(hd.root);
        out.put(name, pts);
        return out;
    }

    // ------------------------------------------------------------ graphe

    private static final List<String> NODE_KEYS = List.of("nodes", "noeuds", "vertices");
    private static final List<String> EDGE_KEYS = List.of("edges", "links", "aretes");
    private static final String[][] ENDS = {{"source", "target"}, {"from", "to"}, {"src", "dst"}};

    static String encodeGraphe(Object data) {
        Map<String, Object> d = obj(data);
        if (d == null) throw err("pas un graphe");
        String nk = null, ek = null;
        for (String k : NODE_KEYS) if (nk == null && list(d.get(k)) != null) nk = k;
        for (String k : EDGE_KEYS) if (ek == null && list(d.get(k)) != null) ek = k;
        if (nk == null || ek == null) throw err("pas un graphe");
        List<Map<String, Object>> nodes = objList(d.get(nk)), edges = objList(d.get(ek));
        if (nodes == null || edges == null || edges.isEmpty()) throw err("pas un graphe");
        String[] ends = null;
        for (String[] p : ENDS) {
            boolean all = true;
            for (Map<String, Object> e : edges) if (!e.containsKey(p[0]) || !e.containsKey(p[1])) all = false;
            if (all) {
                ends = p;
                break;
            }
        }
        if (ends != null) {
            for (Map<String, Object> e : edges) {
                if (!(e.get(ends[0]) instanceof String a) || !(e.get(ends[1]) instanceof String b) || a.contains(">") || a.isEmpty() || b.isEmpty()) {
                    ends = null;
                    break;
                }
            }
        }
        if (ends == null) throw err("graphe : aretes sans source/cible textuelles");
        final String[] en = ends;
        List<String> ncols = new ArrayList<>(), ecols = new ArrayList<>();
        if (!nodes.isEmpty()) {
            for (String k : nodes.get(0).keySet()) if (nodes.stream().allMatch(x -> x.containsKey(k))) ncols.add(k);
        }
        for (String k : edges.get(0).keySet()) {
            if (!k.equals(en[0]) && !k.equals(en[1]) && edges.stream().allMatch(x -> x.containsKey(k))) ecols.add(k);
        }
        List<String> out = rootFields(d, List.of(nk, ek));
        StringBuilder h = new StringBuilder("@noeuds " + nk + "[" + nodes.size() + "]:");
        for (String c : ncols) h.append(" ").append(TreeIndented.iname(c));
        out.add(h.toString());
        for (Map<String, Object> x : nodes) out.add(cells(x, ncols));
        h = new StringBuilder("@aretes " + ek + "[" + edges.size() + "] " + en[0] + ">" + en[1] + ":");
        for (String c : ecols) h.append(" ").append(TreeIndented.iname(c));
        out.add(h.toString());
        for (Map<String, Object> e : edges) {
            String a = cell1(e.get(en[0])), b = cell1(e.get(en[1]));
            if (a.startsWith("\"") || b.startsWith("\"")) throw err("graphe : identifiant de noeud a guillemets");
            Map<String, Object> o = new LinkedHashMap<>();
            for (Map.Entry<String, Object> x : e.entrySet()) if (!x.getKey().equals(en[0]) && !x.getKey().equals(en[1])) o.put(x.getKey(), x.getValue());
            String rest = cells(o, ecols);
            out.add(a + ">" + b + (rest.equals(".") ? "" : " " + rest));
        }
        return String.join("\n", out);
    }

    static Object decodeGraphe(String text) {
        String[] lines = lines(text);
        Head hd = head(lines);
        int i = hd.next;
        Matcher m = NOEUDS.matcher(at(lines, i));
        if (!m.matches()) throw err("ligne " + (i + 1) + " : « @noeuds » attendu");
        String nk = m.group(1);
        int nn = Integer.parseInt(m.group(2));
        List<String> ncols = colNames(Compact.fields(m.group(3)));
        List<Object> nodes = new ArrayList<>();
        for (int k = 0; k < nn; k++) {
            if (i + 1 + k >= lines.length) throw err("ligne " + (i + 2 + k) + " : noeud attendu");
            nodes.add(uncells(lines[i + 1 + k], ncols, i + 2 + k));
        }
        int j = i + 1 + nn;
        m = ARETES.matcher(at(lines, j));
        if (!m.matches()) throw err("ligne " + (j + 1) + " : « @aretes » attendu");
        String ek = m.group(1), sKey = m.group(3), tKey = m.group(4);
        int ne = Integer.parseInt(m.group(2));
        List<String> ecols = colNames(Compact.fields(m.group(5)));
        if (lines.length != j + 1 + ne) throw err("graphe : " + ne + " aretes annoncees, " + (lines.length - j - 1) + " ecrites");
        List<Object> edges = new ArrayList<>();
        for (int k = j + 1; k < lines.length; k++) {
            String line = lines[k];
            int sp = line.indexOf(' ');
            String hdr = sp < 0 ? line : line.substring(0, sp), rest = sp < 0 ? "" : line.substring(sp + 1);
            int gt = hdr.indexOf('>');
            String a = gt < 0 ? hdr : hdr.substring(0, gt), b = gt < 0 ? "" : hdr.substring(gt + 1);
            if (gt < 0 || a.isEmpty() || b.isEmpty()) throw err("ligne " + (k + 1) + " : « source>cible » attendu");
            Map<String, Object> e = new LinkedHashMap<>();
            e.put(sKey, cellValue(a));
            e.put(tKey, cellValue(b));
            e.putAll(uncells(rest.isEmpty() ? "." : rest, ecols, k + 1));
            edges.add(e);
        }
        Map<String, Object> out = new LinkedHashMap<>(hd.root);
        out.put(nk, nodes);
        out.put(ek, edges);
        return out;
    }

    // ------------------------------------------------------------ conversation

    static String encodeConversation(Object data) {
        List<Object> msgs;
        String key = null;
        Map<String, Object> root = new LinkedHashMap<>();
        if (list(data) != null) msgs = list(data);
        else if (obj(data) != null && list(obj(data).get("messages")) != null) {
            key = "messages";
            msgs = list(obj(data).get("messages"));
            for (Map.Entry<String, Object> e : obj(data).entrySet()) if (!e.getKey().equals("messages")) root.put(e.getKey(), e.getValue());
        } else throw err("pas une conversation");
        if (msgs.isEmpty()) throw err("conversation : messages sans role");
        for (Object m : msgs) {
            if (obj(m) == null || !(obj(m).get("role") instanceof String r) || !NAME.matcher(r).matches()) throw err("conversation : messages sans role");
        }
        List<String> out = rootFields(root, List.of());
        out.add(key != null ? "@messages" : "@conversation");
        for (Object m : msgs) {
            Map<String, Object> msg = obj(m);
            StringBuilder h = new StringBuilder("#" + msg.get("role"));
            boolean hasContent = msg.containsKey("content");
            Object content = msg.get("content");
            List<Map.Entry<String, Object>> extra = new ArrayList<>();
            for (Map.Entry<String, Object> e : msg.entrySet()) if (!e.getKey().equals("role") && !e.getKey().equals("content")) extra.add(e);
            if (!hasContent) h.append(" !");
            else if (!(content instanceof String)) extra.add(0, new java.util.AbstractMap.SimpleEntry<>("content", content));
            List<List<String>> blocks = new ArrayList<>();
            for (Map.Entry<String, Object> e : extra) h.append(" ").append(TreeIndented.iname(e.getKey())).append("=").append(TreeIndented.cell(e.getValue(), blocks));
            if (!blocks.isEmpty()) throw err("conversation : champ multiligne hors du texte");
            out.add(h.toString());
            if (hasContent && content instanceof String c) {
                for (String ln : c.split("\n", -1)) out.add(ln.startsWith("#") || ln.startsWith("\\") ? "\\" + ln : ln);
            }
        }
        return String.join("\n", out);
    }

    static Object decodeConversation(String text) {
        String[] lines = lines(text);
        Head hd = head(lines);
        int i = hd.next;
        if (i >= lines.length || (!lines[i].equals("@conversation") && !lines[i].equals("@messages"))) {
            throw err("ligne " + (i + 1) + " : « @conversation » attendu");
        }
        boolean wrapped = lines[i].equals("@messages");
        List<Object> msgs = new ArrayList<>();
        Map<String, Object> cur = null;
        List<String> body = null;
        for (int k = i + 1; k < lines.length; k++) {
            String ln = lines[k];
            if (ln.startsWith("#")) {
                if (cur != null) {
                    if (body != null) cur.put("content", String.join("\n", body));
                    msgs.add(cur);
                }
                List<String> toks = TreeIndented.rawTokens(ln.substring(1));
                if (toks.isEmpty() || !NAME.matcher(toks.get(0)).matches()) throw err("ligne " + (k + 1) + " : « #role » attendu");
                Map<String, Object> c = new LinkedHashMap<>();
                c.put("role", toks.get(0));
                List<String> rest = toks.subList(1, toks.size());
                boolean noContent = !rest.isEmpty() && rest.get(0).equals("!");
                if (noContent) rest = rest.subList(1, rest.size());
                namedInto(c, rest);
                cur = c;
                body = noContent || c.containsKey("content") ? null : new ArrayList<>();
            } else {
                if (cur == null || body == null) throw err("ligne " + (k + 1) + " : texte hors d'un message");
                body.add(ln.startsWith("\\") ? ln.substring(1) : ln);
            }
        }
        if (cur != null) {
            if (body != null) cur.put("content", String.join("\n", body));
            msgs.add(cur);
        }
        if (!wrapped) {
            if (!hd.root.isEmpty()) throw err("conversation : champs de racine sans « @messages »");
            return msgs;
        }
        Map<String, Object> out = new LinkedHashMap<>(hd.root);
        out.put("messages", msgs);
        return out;
    }

    // ------------------------------------------------------------ appels

    private static String argKey(String k) {
        return NAME.matcher(k).matches() ? k : J(k);
    }

    static String encodeAppels(Object data) {
        List<Object> calls;
        boolean many;
        if (obj(data) != null) {
            calls = List.of(data);
            many = false;
        } else if (list(data) != null && !list(data).isEmpty()) {
            calls = list(data);
            many = true;
        } else throw err("pas un appel");
        List<String> out = new ArrayList<>(List.of(many ? "@appels" : "@appel"));
        for (Object c0 : calls) {
            Map<String, Object> c = obj(c0);
            List<String> keys = c == null ? List.of() : new ArrayList<>(c.keySet());
            if (c == null || keys.size() < 2 || !keys.get(0).equals("name") || !keys.get(1).equals("arguments") || !(c.get("name") instanceof String nm)
                    || !NAME.matcher(nm).matches() || obj(c.get("arguments")) == null) {
                throw err("appel : {name, arguments} attendu, dans cet ordre");
            }
            List<String> args = new ArrayList<>(), extra = new ArrayList<>();
            for (Map.Entry<String, Object> e : obj(c.get("arguments")).entrySet()) args.add(argKey(e.getKey()) + "=" + J(e.getValue()));
            for (String k : keys.subList(2, keys.size())) extra.add(argKey(k) + "=" + J(c.get(k)));
            out.add(nm + "(" + String.join(", ", args) + ")" + (extra.isEmpty() ? "" : " " + String.join(" ", extra)));
        }
        return String.join("\n", out);
    }

    private record KvList(Map<String, Object> values, int end) {}

    private static KvList kvList(String s, int i, char stop, int n) {
        Map<String, Object> out = new LinkedHashMap<>();
        while (true) {
            while (i < s.length() && (s.charAt(i) == ' ' || s.charAt(i) == ',')) i++;
            if (i >= s.length()) {
                if (stop != 0) throw err("ligne " + n + " : « " + stop + " » manquant");
                return new KvList(out, i);
            }
            if (stop != 0 && s.charAt(i) == stop) return new KvList(out, i + 1);
            String k;
            if (s.charAt(i) == '"') {
                Decoded d = rawDecode(s, i);
                k = pyStr(d.value);
                i = d.end;
            } else {
                Matcher m = ARG_NAME.matcher(s.substring(i));
                if (!m.lookingAt()) throw err("ligne " + n + " : nom d'argument attendu");
                k = m.group();
                i += k.length();
            }
            if (i >= s.length() || s.charAt(i) != '=') throw err("ligne " + n + " : « = » attendu apres " + Tree.pyJson(k));
            Decoded v;
            try {
                v = rawDecode(s, i + 1);
            } catch (Compact.CompactException e) {
                throw err("ligne " + n + " : valeur JSON attendue pour " + Tree.pyJson(k));
            }
            i = v.end;
            if (out.containsKey(k)) throw err("ligne " + n + " : " + Tree.pyJson(k) + " en double");
            out.put(k, v.value);
        }
    }

    static Object decodeAppels(String text) {
        String[] lines = lines(text);
        if (!lines[0].equals("@appel") && !lines[0].equals("@appels")) throw err("ligne 1 : « @appel » ou « @appels » attendu");
        List<Object> calls = new ArrayList<>();
        for (int k = 1; k < lines.length; k++) {
            String ln = lines[k];
            Matcher m = CALL.matcher(ln);
            if (!m.lookingAt()) throw err("ligne " + (k + 1) + " : « nom(...) » attendu");
            KvList args = kvList(ln, m.end(), ')', k + 1);
            KvList extra = kvList(ln, args.end, (char) 0, k + 1);
            Map<String, Object> c = new LinkedHashMap<>();
            c.put("name", m.group(1));
            c.put("arguments", args.values);
            c.putAll(extra.values);
            calls.add(c);
        }
        if (lines[0].equals("@appel")) {
            if (calls.size() != 1) throw err("« @appel » : un seul appel attendu");
            return calls.get(0);
        }
        return calls;
    }

    // ------------------------------------------------------------ matrice

    static String encodeMatrice(Object data) {
        List<Object> l = list(data);
        if (l != null && !l.isEmpty()) {
            if (l.stream().allMatch(Formes::finiteNum)) {
                List<String> parts = new ArrayList<>();
                for (Object x : l) parts.add(J(x));
                return "@vecteur " + l.size() + "\n" + String.join(" ", parts);
            }
            int width = -1;
            List<String> rows = new ArrayList<>();
            boolean good = true;
            for (Object r : l) {
                List<Object> rl = list(r);
                if (rl == null || rl.isEmpty() || (width >= 0 && rl.size() != width) || !rl.stream().allMatch(Formes::finiteNum)) {
                    good = false;
                    break;
                }
                width = rl.size();
                List<String> parts = new ArrayList<>();
                for (Object x : rl) parts.add(J(x));
                rows.add(String.join(" ", parts));
            }
            if (good) return "@matrice " + l.size() + "x" + width + "\n" + String.join("\n", rows);
        }
        throw err("pas un vecteur ni une matrice de nombres");
    }

    static Object decodeMatrice(String text) {
        String[] lines = lines(text);
        Matcher m = VECTEUR.matcher(lines[0]);
        if (m.matches()) {
            List<Object> vals = new ArrayList<>();
            for (String w : Compact.fields(String.join(" ", Arrays.asList(lines).subList(1, lines.length)))) vals.add(loads(w));
            if (vals.size() != Integer.parseInt(m.group(1)) || !vals.stream().allMatch(Formes::finiteNum)) throw err("vecteur : taille ou nombre illisible");
            return vals;
        }
        m = MATRICE.matcher(lines[0]);
        if (!m.matches()) throw err("ligne 1 : « @vecteur N » ou « @matrice RxC » attendu");
        List<Object> rows = new ArrayList<>();
        for (int k = 1; k < lines.length; k++) {
            List<Object> row = new ArrayList<>();
            for (String w : Compact.fields(lines[k])) row.add(loads(w));
            rows.add(row);
        }
        int c = Integer.parseInt(m.group(2));
        if (rows.size() != Integer.parseInt(m.group(1)) || rows.stream().anyMatch(r -> list(r).size() != c)) {
            throw err("matrice : dimensions differentes de l'en-tete");
        }
        return rows;
    }

    // ------------------------------------------------------------ mixte

    private static boolean onlyUnknownKey(Map<String, Object> o) {
        return o.size() == 1 && o.containsKey(TreeIndented.UNKNOWN);
    }

    private static String mkey(String k) {
        if (!k.isEmpty() && MKEY.matcher(k).matches() && !k.endsWith(":") && !k.contains(": ") && !COUNT_END.matcher(k).find()) return k;
        return J(k);
    }

    private static String mcol(String k) {
        return MNAME.matcher(k).matches() ? k : J(k);
    }

    private static List<Map<String, Object>> tableOk(Object v) {
        List<Map<String, Object>> l = objList(v);
        if (l == null || l.size() < 2) return null;
        for (Map<String, Object> x : l) if (x.isEmpty() || onlyUnknownKey(x)) return null;
        return l;
    }

    private static boolean anyContainer(List<Object> l) {
        for (Object x : l) if (obj(x) != null || list(x) != null) return true;
        return false;
    }

    private static void mixteTable(List<String> out, String key, List<Map<String, Object>> rows, String ind) {
        List<String> cols = new ArrayList<>();
        for (String k : rows.get(0).keySet()) if (rows.stream().allMatch(r -> r.containsKey(k))) cols.add(k);
        StringBuilder h = new StringBuilder(ind + key + "[" + rows.size() + "]:");
        for (String c : cols) h.append(" ").append(mcol(c));
        out.add(h.toString());
        for (Map<String, Object> r : rows) {
            List<String> cs = new ArrayList<>();
            for (String c : cols) cs.add(J(r.get(c)));
            for (Map.Entry<String, Object> e : r.entrySet()) if (!cols.contains(e.getKey())) cs.add(mcol(e.getKey()) + "=" + J(e.getValue()));
            out.add(ind + "  " + (cs.isEmpty() ? "." : String.join(" ", cs)));
        }
    }

    private static void mixteObj(List<String> out, Map<String, Object> d, String ind) {
        for (Map.Entry<String, Object> e : d.entrySet()) {
            String key = mkey(e.getKey());
            Object v = e.getValue();
            List<Map<String, Object>> rows = tableOk(v);
            if (rows != null) mixteTable(out, key, rows, ind);
            else if (obj(v) != null && !obj(v).isEmpty() && !onlyUnknownKey(obj(v))) {
                out.add(ind + key + ":");
                mixteObj(out, obj(v), ind + "  ");
            } else if (list(v) != null && !list(v).isEmpty() && anyContainer(list(v))) {
                out.add(ind + key + ":");
                for (Object x : list(v)) out.add(ind + "  - " + J(x));
            } else out.add(ind + key + ": " + J(v));
        }
    }

    static String encodeMixte(Object data) {
        List<String> out = new ArrayList<>();
        Map<String, Object> d = obj(data);
        if (d != null && !d.isEmpty() && !onlyUnknownKey(d)) mixteObj(out, d, "");
        else if (tableOk(data) != null) mixteTable(out, "", tableOk(data), "");
        else return "= " + J(data);
        return String.join("\n", out);
    }

    private record Seq(List<Object> values, Map<String, Object> named) {}

    private static Seq jsonSeq(String s, int i, int n) {
        List<Object> vals = new ArrayList<>();
        Map<String, Object> nm = new LinkedHashMap<>();
        while (true) {
            while (i < s.length() && s.charAt(i) == ' ') i++;
            if (i >= s.length()) return new Seq(vals, nm);
            Matcher m = JSEQ.matcher(s.substring(i));
            if (m.lookingAt()) {
                String key = m.group().substring(0, m.group().length() - 1);
                if (key.startsWith("\"")) key = pyStr(loads(key));
                Decoded v;
                try {
                    v = rawDecode(s, i + m.end());
                } catch (Compact.CompactException e) {
                    throw err("ligne " + n + " : valeur JSON attendue apres " + key + "=");
                }
                nm.put(key, v.value);
                i = v.end;
                continue;
            }
            if (!nm.isEmpty()) throw err("ligne " + n + " : valeur apres un champ nom=valeur");
            Decoded v;
            try {
                v = rawDecode(s, i);
            } catch (Compact.CompactException e) {
                throw err("ligne " + n + " : valeur JSON attendue");
            }
            vals.add(v.value);
            i = v.end;
        }
    }

    private static int indentOf(String ln) {
        int i = 0;
        while (i < ln.length() && ln.charAt(i) == ' ') i++;
        return i;
    }

    private static String from(String s, int i) {
        return i >= s.length() ? "" : s.substring(i);
    }

    private static String range(String s, int i, int j) {
        return i >= s.length() ? "" : s.substring(i, Math.min(j, s.length()));
    }

    private static boolean blankFrom(String[] lines, int pos) {
        for (int k = pos; k < lines.length; k++) if (!Compact.trim(lines[k]).isEmpty()) return false;
        return true;
    }

    private static final class MixteReader {
        final String[] lines;
        int pos;

        MixteReader(String[] lines) {
            this.lines = lines;
        }

        List<Object> table(String body, int ind) {
            Matcher m = MHEAD.matcher(body);
            if (!m.matches()) throw err("ligne " + pos + " : en-tete de table illisible");
            List<String> cols = new ArrayList<>();
            for (String t : TreeIndented.rawTokens(m.group(3))) cols.add(t.startsWith("\"") ? pyStr(loads(t)) : t);
            List<Object> rows = new ArrayList<>();
            int count = Integer.parseInt(m.group(2));
            for (int k = 0; k < count; k++) {
                if (pos >= lines.length || indentOf(lines[pos]) != ind + 2) throw err("ligne " + (pos + 1) + " : ligne de table attendue");
                String row = lines[pos].substring(ind + 2);
                pos++;
                Seq seq = !Compact.trim(row).equals(".") ? jsonSeq(row, 0, pos) : new Seq(List.of(), Map.of());
                if (seq.values.size() != cols.size()) throw err("ligne " + pos + " : " + cols.size() + " valeurs attendues");
                Map<String, Object> r = new LinkedHashMap<>();
                for (int x = 0; x < cols.size(); x++) r.put(cols.get(x), seq.values.get(x));
                r.putAll(seq.named);
                rows.add(r);
            }
            return rows;
        }

        String[] keyOf(String body, int n) {
            if (body.startsWith("\"")) {
                Decoded d = rawDecode(body, 0);
                return new String[] {pyStr(d.value), body.substring(d.end)};
            }
            Matcher m = MKEY_OF.matcher(body);
            if (!m.lookingAt() || m.group(1).isEmpty()) throw err("ligne " + n + " : « cle: valeur » attendu");
            return new String[] {m.group(1), body.substring(m.group(1).length())};
        }

        Map<String, Object> obj(int ind) {
            Map<String, Object> out = new LinkedHashMap<>();
            while (pos < lines.length) {
                String ln = lines[pos];
                if (Compact.trim(ln).isEmpty()) {
                    pos++;
                    continue;
                }
                if (indentOf(ln) < ind) break;
                if (indentOf(ln) > ind) throw err("ligne " + (pos + 1) + " : indentation inattendue");
                String body = ln.substring(ind);
                pos++;
                int n = pos;
                String[] kr = keyOf(body, n);
                String key = kr[0], rest = kr[1];
                if (out.containsKey(key)) throw err("ligne " + n + " : cle en double " + Tree.pyJson(key));
                if (COUNT_COLON.matcher(rest).lookingAt()) {
                    out.put(key, table(body.startsWith("\"") ? J(key) + rest : body, ind));
                } else if (rest.equals(":")) {
                    if (pos < lines.length && range(lines[pos], ind + 2, ind + 4).equals("- ") && indentOf(lines[pos]) == ind + 2) {
                        List<Object> items = new ArrayList<>();
                        while (pos < lines.length && indentOf(lines[pos]) == ind + 2 && from(lines[pos], ind + 2).startsWith("- ")) {
                            try {
                                items.add(loads(from(lines[pos], ind + 4)));
                            } catch (Compact.CompactException e) {
                                throw err("ligne " + (pos + 1) + " : valeur JSON attendue apres « - »");
                            }
                            pos++;
                        }
                        out.put(key, items);
                    } else out.put(key, obj(ind + 2));
                } else if (rest.startsWith(": ")) {
                    try {
                        out.put(key, loads(rest.substring(2)));
                    } catch (Compact.CompactException e) {
                        throw err("ligne " + n + " : valeur JSON attendue");
                    }
                } else throw err("ligne " + n + " : « : » attendu apres la cle");
            }
            return out;
        }
    }

    static Object decodeMixte(String text) {
        String[] lines = lines(text);
        if (text.startsWith("= ")) return loads(text.substring(2));
        MixteReader r = new MixteReader(lines);
        if (MHEAD.matcher(lines[0]).matches() && lines[0].startsWith("[")) {
            r.pos = 1;
            List<Object> rows = r.table(lines[0], 0);
            if (!blankFrom(lines, r.pos)) throw err("ligne " + (r.pos + 1) + " : texte en trop");
            return rows;
        }
        Map<String, Object> result = r.obj(0);
        if (r.pos < lines.length && !blankFrom(lines, r.pos)) throw err("ligne " + (r.pos + 1) + " : texte en trop");
        return result;
    }

    // ------------------------------------------------------------ changements

    private static final Map<String, String> OPS = Map.of("replace", "~", "add", "+", "remove", "-", "move", ">", "copy", "&", "test", "=");
    private static final Map<Character, String> SYM = Map.of('~', "replace", '+', "add", '-', "remove", '>', "move", '&', "copy", '=', "test");
    private static final Map<String, List<String>> WANT = Map.of("replace", List.of("op", "path", "value"), "add", List.of("op", "path", "value"),
            "test", List.of("op", "path", "value"), "remove", List.of("op", "path"), "move", List.of("op", "from", "path"), "copy",
            List.of("op", "from", "path"));

    private static String path(String p) {
        return !p.isEmpty() && !p.contains(" ") && !p.startsWith("\"") && !p.contains("\n") && !p.contains("\t") ? p : J(p);
    }

    static String encodeChangements(Object data) {
        List<Object> l = list(data);
        if (l == null || l.isEmpty()) throw err("pas une liste d'operations");
        List<String> out = new ArrayList<>(List.of("@changements"));
        for (Object x : l) {
            Map<String, Object> op = obj(x);
            if (op == null || !(op.get("op") instanceof String kind) || !OPS.containsKey(kind) || !(op.get("path") instanceof String p)) {
                throw err("operation JSON Patch attendue");
            }
            List<String> want = WANT.get(kind);
            if (op.size() != want.size() || !op.keySet().containsAll(want)) throw err("operation " + kind + " : champs " + want + " attendus");
            if (kind.equals("move") || kind.equals("copy")) {
                if (!(op.get("from") instanceof String f)) throw err("from : texte attendu");
                out.add(OPS.get(kind) + " " + path(f) + " " + path(p));
            } else if (kind.equals("remove")) out.add("- " + path(p));
            else out.add(OPS.get(kind) + " " + path(p) + " " + J(op.get("value")));
        }
        return String.join("\n", out);
    }

    private static String[] pathAt(String s, int i) {
        if (i < s.length() && s.charAt(i) == '"') {
            Decoded d = rawDecode(s, i);
            return new String[] {pyStr(d.value), String.valueOf(d.end)};
        }
        int j = s.indexOf(' ', i);
        if (j < 0) j = s.length();
        return new String[] {s.substring(i, j), String.valueOf(j)};
    }

    static Object decodeChangements(String text) {
        String[] lines = lines(text);
        if (!lines[0].equals("@changements")) throw err("ligne 1 : « @changements » attendu");
        List<Object> out = new ArrayList<>();
        for (int k = 1; k < lines.length; k++) {
            String ln = lines[k];
            int n = k + 1;
            if (ln.codePointCount(0, ln.length()) < 3 || !SYM.containsKey(ln.charAt(0)) || ln.charAt(1) != ' ') {
                throw err("ligne " + n + " : « ~ + - > & = » suivi d'un espace attendu");
            }
            String kind = SYM.get(ln.charAt(0));
            String rest = ln.substring(2);
            String[] p1 = pathAt(rest, 0);
            int i = Integer.parseInt(p1[1]);
            Map<String, Object> op = new LinkedHashMap<>();
            op.put("op", kind);
            if (kind.equals("remove")) {
                if (i != rest.length()) throw err("ligne " + n + " : texte en trop apres le chemin");
                op.put("path", p1[0]);
                out.add(op);
                continue;
            }
            if (i >= rest.length() || rest.charAt(i) != ' ') throw err("ligne " + n + " : deuxieme element attendu");
            if (kind.equals("move") || kind.equals("copy")) {
                String[] p2 = pathAt(rest, i + 1);
                if (Integer.parseInt(p2[1]) != rest.length()) throw err("ligne " + n + " : texte en trop");
                op.put("from", p1[0]);
                op.put("path", p2[0]);
            } else {
                Decoded v;
                try {
                    v = rawDecode(rest, i + 1);
                } catch (Compact.CompactException e) {
                    throw err("ligne " + n + " : valeur JSON attendue");
                }
                if (v.end != rest.length()) throw err("ligne " + n + " : texte en trop apres la valeur");
                op.put("path", p1[0]);
                op.put("value", v.value);
            }
            out.add(op);
        }
        return out;
    }

    private static String esc(String k) {
        return k.replace("~", "~0").replace("/", "~1");
    }

    private static String pyType(Object v) {
        if (v == null) return "none";
        if (v instanceof Boolean) return "bool";
        if (v instanceof String) return "str";
        if (v instanceof Number) return whole(v) ? "int" : "float";
        if (list(v) != null) return "list";
        if (obj(v) != null) return "dict";
        return "?";
    }

    /**
     * JSON Patch operations that turn {@code old} into {@code next} ({@code apply(old, diff)} has
     * the value of {@code next}). Objects field by field; lists element by element, then additions
     * or removals at the end; otherwise a replacement.
     */
    public static List<Object> diff(Object old, Object next) {
        return diff(old, next, "");
    }

    private static Map<String, Object> op(Object... kv) {
        Map<String, Object> m = new LinkedHashMap<>();
        for (int i = 0; i < kv.length; i += 2) m.put((String) kv[i], kv[i + 1]);
        return m;
    }

    private static List<Object> diff(Object old, Object next, String at) {
        List<Object> ops = new ArrayList<>();
        Map<String, Object> a = obj(old), b = obj(next);
        if (a != null && b != null) {
            for (Map.Entry<String, Object> e : a.entrySet()) {
                if (!b.containsKey(e.getKey())) ops.add(op("op", "remove", "path", at + "/" + esc(e.getKey())));
                else ops.addAll(diff(e.getValue(), b.get(e.getKey()), at + "/" + esc(e.getKey())));
            }
            for (Map.Entry<String, Object> e : b.entrySet()) {
                if (!a.containsKey(e.getKey())) ops.add(op("op", "add", "path", at + "/" + esc(e.getKey()), "value", e.getValue()));
            }
            return ops;
        }
        List<Object> la = list(old), lb = list(next);
        if (la != null && lb != null) {
            for (int i = 0; i < Math.min(la.size(), lb.size()); i++) ops.addAll(diff(la.get(i), lb.get(i), at + "/" + i));
            for (int i = la.size() - 1; i > lb.size() - 1; i--) ops.add(op("op", "remove", "path", at + "/" + i));
            for (int i = la.size(); i < lb.size(); i++) ops.add(op("op", "add", "path", at + "/-", "value", lb.get(i)));
            return ops;
        }
        if (pyType(old).equals(pyType(next)) && pyEq(old, next)) return ops;
        ops.add(op("op", "replace", "path", at, "value", next));
        return ops;
    }

    private static Object cloneJson(Object v) {
        List<Object> l = list(v);
        if (l != null) {
            List<Object> out = new ArrayList<>();
            for (Object x : l) out.add(cloneJson(x));
            return out;
        }
        Map<String, Object> o = obj(v);
        if (o != null) {
            Map<String, Object> out = new LinkedHashMap<>();
            for (Map.Entry<String, Object> e : o.entrySet()) out.put(e.getKey(), cloneJson(e.getValue()));
            return out;
        }
        return v;
    }

    /** An operation that cannot be applied (KeyError, IndexError, ValueError, TypeError in Python). */
    private static final class Impossible extends RuntimeException {
        Impossible(String m) {
            super(m);
        }
    }

    private static int listIndex(List<Object> d, String k, boolean insert) {
        long i;
        try {
            i = pyInt(k);
        } catch (Compact.CompactException e) {
            throw new Impossible("index invalide : " + Tree.pyJson(k));
        }
        if (i < 0) i += d.size();
        if (insert) return (int) Math.max(0, Math.min(i, d.size()));
        if (i < 0 || i >= d.size()) throw new Impossible("index hors de la liste : " + k);
        return (int) i;
    }

    private static Object step(Object d, String k) {
        List<Object> l = list(d);
        if (l != null) return l.get(listIndex(l, k, false));
        Map<String, Object> o = obj(d);
        if (o != null) {
            if (!o.containsKey(k)) throw new Impossible("champ absent : " + Tree.pyJson(k));
            return o.get(k);
        }
        throw new Impossible("ni objet ni liste sous " + Tree.pyJson(k));
    }

    private static Object field(Object op, String k) {
        Map<String, Object> o = obj(op);
        if (o == null || !o.containsKey(k)) throw new Impossible("champ " + k + " absent de l'operation");
        return o.get(k);
    }

    private static List<String> parts(Object p) {
        if ("".equals(p)) return List.of();
        if (!(p instanceof String s) || !s.startsWith("/")) throw err("chemin invalide : " + J(p));
        List<String> out = new ArrayList<>();
        for (String x : s.substring(1).split("/", -1)) out.add(x.replace("~1", "/").replace("~0", "~"));
        return out;
    }

    private static Object get(Object x, List<String> ps) {
        for (String k : ps) x = step(x, k);
        return x;
    }

    private static void remove(Object par, String last) {
        List<Object> l = list(par);
        Map<String, Object> o = obj(par);
        if (l != null) l.remove(listIndex(l, last, false));
        else if (o != null) {
            if (!o.containsKey(last)) throw new Impossible("champ absent : " + Tree.pyJson(last));
            o.remove(last);
        } else throw new Impossible("ni objet ni liste");
    }

    /**
     * Applies JSON Patch operations (add, remove, replace, move, copy, test) to a copy of {@code doc}.
     * Throws {@link Compact.CompactException} if an operation fails.
     */
    public static Object apply(Object doc, List<?> ops) {
        Object d = cloneJson(doc);
        try {
            for (Object op : ops) {
                List<String> ps = parts(field(op, "path"));
                Object kind = field(op, "op");
                Object value = null;
                boolean haveValue = false;
                if ("move".equals(kind) || "copy".equals(kind)) {
                    List<String> fp = parts(field(op, "from"));
                    value = cloneJson(get(d, fp));
                    haveValue = true;
                    if ("move".equals(kind)) {
                        Object par = get(d, fp.subList(0, Math.max(0, fp.size() - 1)));
                        if (fp.isEmpty()) throw new Impossible("chemin vide");
                        remove(par, fp.get(fp.size() - 1));
                    }
                    kind = "add";
                }
                if ("test".equals(kind)) {
                    if (!pyEq(get(d, ps), field(op, "value"))) throw err("test echoue : " + pyStr(field(op, "path")));
                    continue;
                }
                if (ps.isEmpty()) {
                    if ("remove".equals(kind)) throw err("retrait de la racine");
                    d = haveValue ? value : cloneJson(field(op, "value"));
                    continue;
                }
                Object par = get(d, ps.subList(0, ps.size() - 1));
                String last = ps.get(ps.size() - 1);
                List<Object> l = list(par);
                Map<String, Object> o = obj(par);
                if (l != null) {
                    if ("add".equals(kind)) {
                        Object v = haveValue ? value : cloneJson(field(op, "value"));
                        if (last.equals("-")) l.add(v);
                        else l.add(listIndex(l, last, true), v);
                    } else if ("remove".equals(kind)) remove(l, last);
                    else {
                        int at = listIndex(l, last, false);
                        l.set(at, haveValue ? value : cloneJson(field(op, "value")));
                    }
                } else if (o != null) {
                    if ("remove".equals(kind)) remove(o, last);
                    else if ("replace".equals(kind) && !o.containsKey(last)) throw err("replace sur un champ absent : " + pyStr(field(op, "path")));
                    else o.put(last, haveValue ? value : cloneJson(field(op, "value")));
                } else throw new Impossible("ni objet ni liste");
            }
        } catch (Impossible e) {
            throw err("operation impossible : " + e.getMessage());
        }
        return d;
    }

    // ------------------------------------------------------------ relationnel

    private static boolean rkeyBare(String k) {
        return !k.isEmpty() && RKEY.matcher(k).matches() && !k.endsWith(":") && !k.contains(": ") && !k.contains("  ") && !COUNT_END.matcher(k).find();
    }

    private static String rkey(String k) {
        return rkeyBare(k) ? k : J(k);
    }

    private static String rcol(String k) {
        return rkeyBare(k) && !SPACE.matcher(k).find() ? k : J(k);
    }

    private static boolean nonEmpty(Object x) {
        if (list(x) != null) return !list(x).isEmpty();
        if (obj(x) != null) return !obj(x).isEmpty();
        return false;
    }

    private static String rval(Object v) {
        if (isUnknown(v)) {
            Map<String, Object> d = obj(obj(v).get(TreeIndented.UNKNOWN));
            return "?" + (d.isEmpty() ? "" : J(d));
        }
        return J(v);
    }

    private static List<String> regularTable(Object v) {
        List<Map<String, Object>> l = objList(v);
        if (l == null || l.size() < 2) return null;
        for (Map<String, Object> x : l) if (x.isEmpty() || isUnknown(x) || !sameKeys(x, l.get(0))) return null;
        return new ArrayList<>(l.get(0).keySet());
    }

    private static boolean nestedItems(List<Object> l) {
        for (Object x : l) if (nonEmpty(x) && !isUnknown(x)) return true;
        return false;
    }

    private static void relTable(List<String> out, String h, List<Object> rows, List<String> cols, String ind) {
        StringBuilder line = new StringBuilder(h + "[" + rows.size() + "]:");
        for (String c : cols) line.append(" ").append(rcol(c));
        out.add(line.toString());
        for (Object x : rows) {
            List<String> vals = new ArrayList<>();
            for (String c : cols) vals.add(rval(obj(x).get(c)));
            out.add(ind + "  " + String.join(" ", vals));
        }
    }

    private static void relValue(List<String> out, String key, Object v, String ind) {
        List<String> p = new ArrayList<>(List.of(key));
        while (obj(v) != null && obj(v).size() == 1 && !isUnknown(v) && rkeyBare(p.get(p.size() - 1)) && rkeyBare(obj(v).keySet().iterator().next())) {
            String k = obj(v).keySet().iterator().next();
            p.add(k);
            v = obj(v).get(k);
        }
        String h = ind + (p.size() > 1 ? String.join(">", p) : rkey(key));
        List<String> cols = regularTable(v);
        if (cols != null) relTable(out, h, list(v), cols, ind);
        else if (list(v) != null && !list(v).isEmpty() && nestedItems(list(v))) {
            out.add(h + "[" + list(v).size() + "]:");
            relItems(out, list(v), ind + "  ");
        } else if (obj(v) != null && !obj(v).isEmpty() && !isUnknown(v)) {
            out.add(h + ":");
            for (Map.Entry<String, Object> e : obj(v).entrySet()) relValue(out, e.getKey(), e.getValue(), ind + "  ");
        } else out.add(h + ": " + rval(v));
    }

    private static void relItems(List<String> out, List<Object> seq, String ind) {
        for (Object x : seq) {
            if (obj(x) != null && !obj(x).isEmpty() && !isUnknown(x)) {
                int start = out.size();
                for (Map.Entry<String, Object> e : obj(x).entrySet()) relValue(out, e.getKey(), e.getValue(), ind + "  ");
                out.set(start, ind + "- " + out.get(start).substring(ind.length() + 2));
            } else out.add(ind + "- " + rval(x));
        }
    }

    static String encodeRelationnel(Object data) {
        List<String> out = new ArrayList<>();
        Map<String, Object> d = obj(data);
        if (d != null && !d.isEmpty() && !isUnknown(d)) {
            for (Map.Entry<String, Object> e : d.entrySet()) relValue(out, e.getKey(), e.getValue(), "");
            return String.join("\n", out);
        }
        List<String> cols = regularTable(data);
        if (cols != null) {
            relTable(out, "", list(data), cols, "");
            return String.join("\n", out);
        }
        if (list(data) != null && !list(data).isEmpty() && nestedItems(list(data))) {
            out.add("[" + list(data).size() + "]:");
            relItems(out, list(data), "  ");
            return String.join("\n", out);
        }
        return "= " + rval(data);
    }

    private static Object rparseValue(String raw, int n) {
        raw = Compact.trim(raw);
        if (raw.startsWith("?")) {
            String rest = raw.substring(1);
            Object details;
            try {
                details = rest.isEmpty() ? new LinkedHashMap<String, Object>() : loads(rest);
            } catch (Compact.CompactException e) {
                throw err("ligne " + n + " : « ?{...} » attendu");
            }
            if (obj(details) == null) throw err("ligne " + n + " : details de l'inconnu : objet JSON attendu");
            Map<String, Object> u = new LinkedHashMap<>();
            u.put(TreeIndented.UNKNOWN, details);
            return u;
        }
        try {
            return loads(raw);
        } catch (Compact.CompactException e) {
            throw err("ligne " + n + " : valeur JSON attendue");
        }
    }

    private static Object merge(Object a, Object b, String key, int n) {
        Map<String, Object> oa = obj(a), ob = obj(b);
        if (oa != null && ob != null && !isUnknown(a) && !isUnknown(b)) {
            Map<String, Object> out = new LinkedHashMap<>(oa);
            for (Map.Entry<String, Object> e : ob.entrySet()) {
                out.put(e.getKey(), out.containsKey(e.getKey()) ? merge(out.get(e.getKey()), e.getValue(), e.getKey(), n) : e.getValue());
            }
            return out;
        }
        throw err("ligne " + n + " : cle en double " + Tree.pyJson(key));
    }

    private static boolean isJsonScalar(String body) {
        try {
            loads(body);
            return true;
        } catch (Compact.CompactException e) {
            return body.startsWith("?");
        }
    }

    private static List<Object> rowValues(String row, int n) {
        List<Object> vals = new ArrayList<>();
        int i = 0;
        while (i < row.length()) {
            while (i < row.length() && row.charAt(i) == ' ') i++;
            if (i >= row.length()) break;
            if (row.charAt(i) == '?') {
                int j = i + 1;
                Object details = new LinkedHashMap<String, Object>();
                if (j < row.length() && row.charAt(j) == '{') {
                    Decoded d = rawDecode(row, j);
                    details = d.value;
                    j = d.end;
                }
                Map<String, Object> u = new LinkedHashMap<>();
                u.put(TreeIndented.UNKNOWN, details);
                vals.add(u);
                i = j;
                continue;
            }
            Decoded d;
            try {
                d = rawDecode(row, i);
            } catch (Compact.CompactException e) {
                throw err("ligne " + n + " : valeur JSON attendue");
            }
            vals.add(d.value);
            i = d.end;
        }
        return vals;
    }

    private record Entry(String key, Object value) {}

    private static final class RelReader {
        final String[] lines;
        int pos;

        RelReader(String[] lines) {
            this.lines = lines;
        }

        Entry nest(List<String> p, Object value) {
            for (int k = p.size() - 1; k >= 1; k--) {
                Map<String, Object> o = new LinkedHashMap<>();
                o.put(p.get(k), value);
                value = o;
            }
            return new Entry(p.get(0), value);
        }

        Entry entry(String body, int ind, int n) {
            Matcher m = RHEAD.matcher(body);
            if (!m.matches()) throw err("ligne " + n + " : « cle: valeur » attendu");
            String raw = m.group(1);
            List<String> p;
            if (raw.startsWith("\"")) p = List.of(pyStr(loads(raw)));
            else {
                p = Arrays.asList(raw.split(">", -1));
                if (p.stream().anyMatch(String::isEmpty)) throw err("ligne " + n + " : chemin invalide : " + Tree.pyJson(raw));
            }
            String rest = m.group(3);
            if (m.group(2) != null) {
                int count = Integer.parseInt(m.group(2));
                String colsText = Compact.trim(rest);
                if (!colsText.isEmpty()) {
                    List<String> cols = new ArrayList<>();
                    for (String t : TreeIndented.rawTokens(colsText)) cols.add(t.startsWith("\"") ? pyStr(loads(t)) : t);
                    List<Object> rows = new ArrayList<>();
                    for (int k = 0; k < count; k++) {
                        if (pos >= lines.length || indentOf(lines[pos]) != ind + 2) throw err("ligne " + (pos + 1) + " : ligne de table attendue");
                        String row = lines[pos].substring(ind + 2);
                        pos++;
                        List<Object> vals = rowValues(row, pos);
                        if (vals.size() != cols.size()) throw err("ligne " + pos + " : " + cols.size() + " valeurs attendues");
                        Map<String, Object> r = new LinkedHashMap<>();
                        for (int x = 0; x < cols.size(); x++) r.put(cols.get(x), vals.get(x));
                        rows.add(r);
                    }
                    return nest(p, rows);
                }
                List<Object> got = items(ind + 2);
                if (got.size() != count) throw err("ligne " + n + " : [" + count + "] annonce, " + got.size() + " element(s) ecrit(s)");
                return nest(p, got);
            }
            if (!Compact.trim(rest).isEmpty()) return nest(p, rparseValue(rest, n));
            return nest(p, obj(ind + 2, null));
        }

        Map<String, Object> obj(int ind, String first) {
            Map<String, Object> out = new LinkedHashMap<>();
            while (true) {
                String body;
                int n;
                if (first != null) {
                    body = first;
                    n = pos;
                    first = null;
                } else {
                    while (pos < lines.length && Compact.trim(lines[pos]).isEmpty()) pos++;
                    if (pos >= lines.length || indentOf(lines[pos]) < ind) break;
                    if (indentOf(lines[pos]) > ind) throw err("ligne " + (pos + 1) + " : indentation inattendue");
                    body = lines[pos].substring(ind);
                    if (body.startsWith("- ") || body.equals("-")) break;
                    pos++;
                    n = pos;
                }
                Entry e = entry(body, ind, n);
                out.put(e.key, out.containsKey(e.key) ? merge(out.get(e.key), e.value, e.key, n) : e.value);
            }
            if (out.isEmpty()) throw err("ligne " + (pos + 1) + " : objet vide (ecrire {})");
            return out;
        }

        List<Object> items(int ind) {
            List<Object> out = new ArrayList<>();
            while (pos < lines.length && !Compact.trim(lines[pos]).isEmpty() && indentOf(lines[pos]) == ind && lines[pos].substring(ind).startsWith("- ")) {
                String body = lines[pos].substring(ind + 2);
                pos++;
                int n = pos;
                if (RHEAD.matcher(body).matches() && !body.startsWith("{") && !body.startsWith("[") && !isJsonScalar(body)) out.add(obj(ind + 2, body));
                else out.add(rparseValue(body, n));
            }
            return out;
        }
    }

    static Object decodeRelationnel(String text) {
        String[] lines = lines(text);
        if (text.startsWith("= ")) return rparseValue(text.substring(2), 1);
        RelReader r = new RelReader(lines);
        Object result;
        if (RROOT.matcher(lines[0]).matches()) {
            r.pos = 1;
            result = r.entry("_root" + lines[0], 0, 1).value;
        } else result = r.obj(0, null);
        if (!blankFrom(lines, r.pos)) throw err("ligne " + (r.pos + 1) + " : texte en trop");
        return result;
    }

    // ------------------------------------------------------------ registry

    private static <A, R> Function<A, R> guarded(Function<A, R> fn) {
        return a -> {
            try {
                return fn.apply(a);
            } catch (TreeIndented.TreeIndentedException | Tree.TreeException | NumberFormatException e) {
                throw err(e.getMessage());
            }
        };
    }

    /** Writes a document in each specialised form (CompactException if the form does not fit). */
    public static final Map<String, Function<Object, String>> ENCODERS = Map.of("serie", guarded(Formes::encodeSerie), "graphe",
            guarded(Formes::encodeGraphe), "conversation", guarded(Formes::encodeConversation), "appels", guarded(Formes::encodeAppels), "matrice",
            guarded(Formes::encodeMatrice), "mixte", guarded(Formes::encodeMixte), "changements", guarded(Formes::encodeChangements), "relationnel",
            guarded(Formes::encodeRelationnel));

    /** Reads each specialised form back. */
    public static final Map<String, Function<String, Object>> DECODERS = Map.of("serie", guarded(Formes::decodeSerie), "graphe",
            guarded(Formes::decodeGraphe), "conversation", guarded(Formes::decodeConversation), "appels", guarded(Formes::decodeAppels), "matrice",
            guarded(Formes::decodeMatrice), "mixte", guarded(Formes::decodeMixte), "changements", guarded(Formes::decodeChangements), "relationnel",
            guarded(Formes::decodeRelationnel));

    /** Writes {@code data} in {@code form} (one of {@link #FORMS}). */
    public static String encode(String form, Object data) {
        Function<Object, String> f = ENCODERS.get(form);
        if (f == null) throw err("forme inconnue : " + form);
        return f.apply(data);
    }

    /** Reads {@code text} written in {@code form} (one of {@link #FORMS}). */
    public static Object decode(String form, String text) {
        Function<String, Object> f = DECODERS.get(form);
        if (f == null) throw err("forme inconnue : " + form);
        return f.apply(text);
    }
}
