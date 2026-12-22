// SPDX-License-Identifier: Apache-2.0
package amthe;

import java.math.BigDecimal;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.ArrayList;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;

/**
 * Minimal JSON: a parser (objects become LinkedHashMap, arrays ArrayList,
 * numbers Double), and the canonical JSON of action arguments (spec 7.8):
 * keys sorted by UTF-16 units, no spaces, ECMAScript numbers, UTF-8.
 * Identical to amthe_guard.canonical_args (Python) and canonicalArgs (TypeScript).
 */
public final class Json {
    private Json() {}

    /** Arguments that have no canonical JSON form. */
    public static final class ArgsException extends IllegalArgumentException {
        public ArgsException(String m) { super(m); }
    }

    // --- parser ---
    public static Object parse(String text) {
        return parse(text, false);
    }

    /**
     * Strict reading of an action's arguments (2026-12-22, red team): on top of the strict JSON
     * grammar and the depth limit of {@link #parse}, refuses a repeated key (this parser kept the
     * last value, others keep the first), an integer beyond 2^53 (9007199254740993 read as
     * 9007199254740992, with the same hash) and a lone UTF-16 surrogate, as Python's
     * strict_json_loads and TypeScript's strictJsonCheck do. Pass its result both to the guard
     * ({@code Guard.Call.args}) and to the tool. Throws {@link ArgsException}.
     */
    public static Object parseArgs(String body) {
        Object v;
        try {
            v = parse(body, true);
        } catch (ArgsException e) {
            throw e;
        } catch (RuntimeException e) {
            throw new ArgsException("JSON illisible : " + e.getMessage());
        }
        canonicalArgs(v); // lone surrogates, non-finite numbers
        return v;
    }

    /** {@link #parseArgs(String)} from the bytes of a body, refused unless they are valid UTF-8. */
    public static Object parseArgs(byte[] body) {
        try {
            String text = java.nio.charset.StandardCharsets.UTF_8.newDecoder()
                    .onMalformedInput(java.nio.charset.CodingErrorAction.REPORT)
                    .onUnmappableCharacter(java.nio.charset.CodingErrorAction.REPORT)
                    .decode(java.nio.ByteBuffer.wrap(body)).toString();
            return parseArgs(text);
        } catch (java.nio.charset.CharacterCodingException e) {
            throw new ArgsException("corps qui n'est pas de l'UTF-8 valide");
        }
    }

    /** Nesting limit of a JSON document (2026-12-22): deeper input overflowed the stack. */
    public static final int MAX_DEPTH = 1000;

    /** Nesting limit of an argument body read by {@link #parseArgs}: 100 arrays or objects,
     *  the same in the five SDKs (2026-12-22, red team). */
    public static final int MAX_ARGS_DEPTH = 100;

    private static Object parse(String text, boolean args) {
        Json.Parser p = new Json.Parser(text, args);
        p.ws();
        Object v = p.value();
        p.ws();
        if (p.i != text.length()) throw new IllegalArgumentException("JSON : texte apres la valeur");
        return v;
    }

    private static final class Parser {
        final String s;
        int i;

        final boolean args;
        int depth;

        Parser(String s, boolean args) { this.s = s; this.args = args; }

        void ws() {
            while (i < s.length()) {
                char c = s.charAt(i);
                if (c != ' ' && c != '\t' && c != '\r' && c != '\n') return;
                i++;
            }
        }

        IllegalArgumentException err() { return new IllegalArgumentException("JSON illisible a la position " + i); }

        Object value() {
            if (++depth > MAX_DEPTH) throw new IllegalArgumentException("JSON nested deeper than " + MAX_DEPTH + " levels");
            try {
                return value1();
            } finally {
                depth--;
            }
        }

        Object value1() {
            if (i >= s.length()) throw err();
            char open = s.charAt(i);
            // depth counts this value: a container at depth 101 is the 101st level
            if (args && (open == '{' || open == '[') && depth > MAX_ARGS_DEPTH) {
                throw new ArgsException("arguments imbriques sur plus de " + MAX_ARGS_DEPTH + " niveaux");
            }
            char c = s.charAt(i);
            switch (c) {
                case '{': {
                    i++;
                    Map<String, Object> m = new LinkedHashMap<>();
                    ws();
                    if (peek('}')) { i++; return m; }
                    while (true) {
                        ws();
                        String k = string();
                        if (args && m.containsKey(k)) throw new ArgsException("cle repetee : " + k);
                        ws();
                        expect(':');
                        ws();
                        m.put(k, value());
                        ws();
                        if (peek(',')) { i++; continue; }
                        expect('}');
                        return m;
                    }
                }
                case '[': {
                    i++;
                    List<Object> l = new ArrayList<>();
                    ws();
                    if (peek(']')) { i++; return l; }
                    while (true) {
                        ws();
                        l.add(value());
                        ws();
                        if (peek(',')) { i++; continue; }
                        expect(']');
                        return l;
                    }
                }
                case '"': return string();
                case 't': word("true"); return Boolean.TRUE;
                case 'f': word("false"); return Boolean.FALSE;
                case 'n': word("null"); return null;
                default: return number();
            }
        }

        boolean peek(char c) { return i < s.length() && s.charAt(i) == c; }

        void expect(char c) { if (!peek(c)) throw err(); i++; }

        void word(String w) { if (!s.startsWith(w, i)) throw err(); i += w.length(); }

        /** RFC 8259 number (2026-12-22): no leading zero, no "+", no ".5" or "5.". */
        Double number() {
            int start = i;
            if (peek('-')) i++;
            if (peek('0')) i++;
            else if (i < s.length() && s.charAt(i) >= '1' && s.charAt(i) <= '9') digits();
            else throw err();
            boolean integer = true;
            if (peek('.')) {
                i++;
                integer = false;
                if (digits() == 0) throw err();
            }
            if (peek('e') || peek('E')) {
                i++;
                integer = false;
                if (peek('+') || peek('-')) i++;
                if (digits() == 0) throw err();
            }
            String lit = s.substring(start, i);
            if (args && integer && new java.math.BigInteger(lit).abs().compareTo(java.math.BigInteger.ONE.shiftLeft(53)) > 0) {
                throw new ArgsException("entier au-dela de 2^53 : " + lit);
            }
            return Double.parseDouble(lit);
        }

        int digits() {
            int n = 0;
            while (i < s.length() && s.charAt(i) >= '0' && s.charAt(i) <= '9') { i++; n++; }
            return n;
        }

        String string() {
            expect('"');
            StringBuilder b = new StringBuilder();
            while (true) {
                if (i >= s.length()) throw err();
                char c = s.charAt(i++);
                if (c == '"') return b.toString();
                if (c < 0x20) throw err(); // a raw control character is not JSON (2026-12-22)
                if (c != '\\') { b.append(c); continue; }
                if (i >= s.length()) throw err();
                char e = s.charAt(i++);
                switch (e) {
                    case 'n' -> b.append('\n');
                    case 't' -> b.append('\t');
                    case 'r' -> b.append('\r');
                    case 'b' -> b.append('\b');
                    case 'f' -> b.append('\f');
                    case '"', '\\', '/' -> b.append(e);
                    case 'u' -> {
                        if (i + 4 > s.length()) throw err();
                        int u = 0;
                        for (int k = 0; k < 4; k++) {
                            int d = Character.digit(s.charAt(i + k), 16);
                            if (d < 0 || s.charAt(i + k) > 'f') throw err();
                            u = u * 16 + d;
                        }
                        b.append((char) u);
                        i += 4;
                    }
                    default -> throw err(); // "\x41" is not JSON
                }
            }
        }
    }

    // --- canonical form ---
    static String number(double d) {
        if (Double.isNaN(d) || Double.isInfinite(d)) throw new ArgsException("nombre non fini");
        // Beyond 2^53 every double is an integer: refused however it is written, as in the other SDKs.
        if (Math.abs(d) > MAX_SAFE) throw new ArgsException("number beyond 2^53");
        if (d == 0) return "0";
        String sign = d < 0 ? "-" : "";
        // Double.toString gives the shortest digits that read back the same (JDK 19+).
        BigDecimal bd = new BigDecimal(Double.toString(Math.abs(d))).stripTrailingZeros();
        // Java writes at least two digits ("4.9E-324"); ECMAScript takes one when it reads back the same ("5e-324").
        if (bd.precision() == 2) {
            BigDecimal one = bd.round(new java.math.MathContext(1, java.math.RoundingMode.HALF_EVEN));
            if (Double.parseDouble(one.toString()) == Math.abs(d)) bd = one.stripTrailingZeros();
        }
        String digits = bd.unscaledValue().toString();
        int k = digits.length(), n = k - bd.scale();
        if (k <= n && n <= 21) return sign + digits + "0".repeat(n - k);
        if (0 < n && n <= 21) return sign + digits.substring(0, n) + "." + digits.substring(n);
        if (-6 < n && n <= 0) return sign + "0." + "0".repeat(-n) + digits;
        int e = n - 1;
        String mant = k == 1 ? digits : digits.charAt(0) + "." + digits.substring(1);
        return sign + mant + "e" + (e >= 0 ? "+" : "-") + Math.abs(e);
    }

    static String string(String s) {
        StringBuilder b = new StringBuilder("\"");
        for (int i = 0; i < s.length(); i++) {
            char c = s.charAt(i);
            if (Character.isHighSurrogate(c)) {
                if (i + 1 >= s.length() || !Character.isLowSurrogate(s.charAt(i + 1))) throw new ArgsException("demi-caractere UTF-16 isole");
                b.append(c).append(s.charAt(++i));
                continue;
            }
            if (Character.isLowSurrogate(c)) throw new ArgsException("demi-caractere UTF-16 isole");
            switch (c) {
                case '"' -> b.append("\\\"");
                case '\\' -> b.append("\\\\");
                case '\b' -> b.append("\\b");
                case '\f' -> b.append("\\f");
                case '\n' -> b.append("\\n");
                case '\r' -> b.append("\\r");
                case '\t' -> b.append("\\t");
                default -> {
                    if (c < 0x20) b.append(String.format("\\u%04x", (int) c));
                    else b.append(c);
                }
            }
        }
        return b.append('"').toString();
    }

    private static final long MAX_SAFE = 1L << 53;

    private static void canon(StringBuilder b, Object v) {
        if (v == null) b.append("null");
        else if (v instanceof Boolean x) b.append(x);
        else if (v instanceof String x) b.append(string(x));
        else if (v instanceof Double || v instanceof Float) b.append(number(((Number) v).doubleValue()));
        else if (v instanceof Integer || v instanceof Long || v instanceof Short || v instanceof Byte) {
            long x = ((Number) v).longValue();
            if (Math.abs(x) > MAX_SAFE) throw new ArgsException("entier au-dela de 2^53");
            b.append(x);
        } else if (v instanceof List<?> l) {
            b.append('[');
            for (int i = 0; i < l.size(); i++) {
                if (i > 0) b.append(',');
                canon(b, l.get(i));
            }
            b.append(']');
        } else if (v instanceof Map<?, ?> m) {
            TreeMap<String, Object> sorted = new TreeMap<>(); // String.compareTo: UTF-16 units
            for (Map.Entry<?, ?> e : m.entrySet()) {
                if (!(e.getKey() instanceof String k)) throw new ArgsException("cle d'objet non textuelle");
                sorted.put(k, e.getValue());
            }
            b.append('{');
            boolean first = true;
            for (Map.Entry<String, Object> e : sorted.entrySet()) {
                if (!first) b.append(',');
                b.append(string(e.getKey())).append(':');
                canon(b, e.getValue());
                first = false;
            }
            b.append('}');
        } else throw new ArgsException("type non JSON : " + v.getClass().getName());
    }

    public static byte[] canonicalArgs(Object args) {
        StringBuilder b = new StringBuilder();
        canon(b, args);
        return b.toString().getBytes(StandardCharsets.UTF_8);
    }

    public static String argsSha256(Object args) {
        return sha256Hex(canonicalArgs(args));
    }

    static String sha256Hex(byte[] data) {
        try {
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(data));
        } catch (NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }
}
