// SPDX-License-Identifier: Apache-2.0
package amthe;

import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.regex.Pattern;

/**
 * Conditions {@code when=} on the resource and the agent (2026-12-19, spec 7.10).
 * Same language and same results as src/server/policy_expr.rs,
 * sdk/python/amthe_expr.py, sdk/typescript/src/expr.ts and sdk/go/expr.go:
 * parsing, then three-valued (Kleene) evaluation. {@link #evaluate} returns
 * {@code Boolean.TRUE}, {@code Boolean.FALSE} or {@code null} (unknown).
 */
public final class Expr {
    public static final int MAX_LEN = 1000;
    public static final int MAX_DEPTH = 32;

    /** An unreadable {@code when=} expression. */
    public static final class ExprException extends IllegalArgumentException {
        public ExprException(String m) { super(m); }
    }

    /** A resource or a principal: {@code <type>:<id>}, its attributes as they travel on the wire
     *  ({@code null}: never declared, every attribute unknown), and the entities it belongs to. */
    public record Entity(String id, Map<String, String> attrs, List<String> ancestors) {
        public Entity {
            ancestors = ancestors == null ? List.of() : List.copyOf(ancestors);
        }
    }

    /** What an expression may read. Any part may be null. */
    public record Env(Entity resource, Entity principal, Double amount) {}

    static final Pattern ENTITY = Pattern.compile("^[a-z][a-z0-9_]{0,63}:[A-Za-z0-9_.:-]{1,128}$");
    static final Pattern ATTR = Pattern.compile("^[A-Za-z_][A-Za-z0-9_]{0,63}$");
    static final Pattern DIGITS = Pattern.compile("^[0-9]+$");

    public static boolean isEntityId(String s) { return s != null && ENTITY.matcher(s).matches(); }

    // --- values ---
    enum K { NUM, STR, BOOL, NULL }

    record Val(K k, double n, String s, boolean b) {
        static Val num(double n) { return new Val(K.NUM, n, null, false); }
        static Val str(String s) { return new Val(K.STR, 0, s, false); }
        static Val bool(boolean b) { return new Val(K.BOOL, 0, null, b); }
        static final Val NULL = new Val(K.NULL, 0, null, false);
    }

    static Double parseNum(String t) {
        String body = t.startsWith("-") ? t.substring(1) : t;
        int dot = body.indexOf('.');
        String i = dot < 0 ? body : body.substring(0, dot);
        String f = dot < 0 ? "" : body.substring(dot + 1);
        if (i.isEmpty() || !DIGITS.matcher(i).matches() || (!f.isEmpty() && !DIGITS.matcher(f).matches()) || (dot >= 0 && f.isEmpty())) return null;
        if ((i + f).replaceFirst("^0+", "").length() > 15) return null;
        double n = Double.parseDouble(t);
        return Double.isFinite(n) ? n : null;
    }

    /** An attribute value as written on the wire; null: unknown. */
    static Val fromWire(String s) {
        String t = s.strip();
        if (t.isEmpty() || t.equals("?") || t.equals("unknown")) return null;
        if (t.equals("null")) return Val.NULL;
        if (t.equals("true") || t.equals("false")) return Val.bool(t.equals("true"));
        Double n = parseNum(t);
        return n != null ? Val.num(n) : Val.str(t);
    }

    // --- lexer ---
    enum T { OPEN, CLOSE, OP, STR, WORD }

    record Tok(T k, String s) {}

    static boolean alnum(char c) { return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9'); }

    static List<Tok> lex(String s) {
        List<Tok> out = new ArrayList<>();
        int i = 0;
        while (i < s.length()) {
            char c = s.charAt(i);
            if (c == ' ' || c == '\t') i++;
            else if (c == '(' || c == ')') { out.add(new Tok(c == '(' ? T.OPEN : T.CLOSE, null)); i++; }
            else if ("=!<>".indexOf(c) >= 0) {
                boolean two = i + 1 < s.length() && s.charAt(i + 1) == '=';
                String op;
                if (c == '=' && two) op = "==";
                else if (c == '!' && two) op = "!=";
                else if (c == '<') op = two ? "<=" : "<";
                else if (c == '>') op = two ? ">=" : ">";
                else throw new ExprException("operateur inconnu a la position " + i + " (== != < <= > >=)");
                out.add(new Tok(T.OP, op));
                i += two ? 2 : 1;
            } else if (c == '\'') {
                int end = s.indexOf('\'', i + 1);
                if (end < 0) throw new ExprException("texte non ferme a la position " + i);
                out.add(new Tok(T.STR, s.substring(i + 1, end)));
                i = end + 1;
            } else if (alnum(c) || c == '_' || c == '-') {
                int j = i;
                while (j < s.length() && (alnum(s.charAt(j)) || "_.:-".indexOf(s.charAt(j)) >= 0)) j++;
                out.add(new Tok(T.WORD, s.substring(i, j)));
                i = j;
            } else throw new ExprException("caractere inattendu '" + c + "' a la position " + i);
        }
        return out;
    }

    // --- tree ---
    enum OK { LIT, REF, AMOUNT }

    /** attr null: the entity itself. */
    record Operand(OK k, Val v, String scope, String attr) {}

    enum E { CMP, TEST, IN, HAS, AND, OR, NOT }

    private final E k;
    private final Operand a, b;
    private final String op, scope, name;
    private final Expr x, y;

    private Expr(E k, Operand a, Operand b, String op, String scope, String name, Expr x, Expr y) {
        this.k = k; this.a = a; this.b = b; this.op = op; this.scope = scope; this.name = name; this.x = x; this.y = y;
    }

    private static final class P {
        final List<Tok> t;
        int i, depth;

        P(List<Tok> t) { this.t = t; }

        Tok peek() { return i < t.size() ? t.get(i) : null; }

        boolean word(String w) { Tok p = peek(); return p != null && p.k == T.WORD && p.s.equals(w); }

        Tok next() { Tok p = peek(); i++; return p; }

        void enter() { if (++depth > MAX_DEPTH) throw new ExprException("expression trop profonde (au plus " + MAX_DEPTH + ")"); }

        Expr or() {
            enter();
            Expr e = and();
            while (word("or")) { i++; e = new Expr(E.OR, null, null, null, null, null, e, and()); }
            depth--;
            return e;
        }

        Expr and() {
            Expr e = unary();
            while (word("and")) { i++; e = new Expr(E.AND, null, null, null, null, null, e, unary()); }
            return e;
        }

        Expr unary() {
            if (word("not")) {
                i++;
                enter();
                Expr e = new Expr(E.NOT, null, null, null, null, null, unary(), null);
                depth--;
                return e;
            }
            return primary();
        }

        Expr primary() {
            Tok p = peek();
            if (p != null && p.k == T.OPEN) {
                i++;
                Expr e = or();
                Tok c = next();
                if (c == null || c.k != T.CLOSE) throw new ExprException("parenthese non fermee");
                return e;
            }
            Operand left = operand();
            if (left.k == OK.REF && left.attr == null) {
                if (word("in")) {
                    i++;
                    Tok n = next();
                    if (n != null && n.k == T.WORD && isEntityId(n.s)) return new Expr(E.IN, null, null, null, left.scope, n.s, null, null);
                    throw new ExprException(left.scope + " in : une entite <type>:<id> est attendue");
                }
                if (word("has")) {
                    i++;
                    Tok n = next();
                    if (n != null && n.k == T.WORD && ATTR.matcher(n.s).matches()) return new Expr(E.HAS, null, null, null, left.scope, n.s, null, null);
                    throw new ExprException(left.scope + " has : un nom d'attribut est attendu");
                }
            }
            Tok o = peek();
            if (o != null && o.k == T.OP) { i++; return new Expr(E.CMP, left, operand(), o.s, null, null, null, null); }
            return new Expr(E.TEST, left, null, null, null, null, null, null);
        }

        Operand operand() {
            Tok n = next();
            if (n == null) throw new ExprException("expression incomplete");
            if (n.k == T.STR) return new Operand(OK.LIT, Val.str(n.s), null, null);
            if (n.k != T.WORD) throw new ExprException("valeur attendue, trouve " + n.k);
            String w = n.s;
            switch (w) {
                case "true": return new Operand(OK.LIT, Val.bool(true), null, null);
                case "false": return new Operand(OK.LIT, Val.bool(false), null, null);
                case "null": return new Operand(OK.LIT, Val.NULL, null, null);
                case "resource": case "principal": return new Operand(OK.REF, null, w, null);
                case "context.amount": return new Operand(OK.AMOUNT, null, null, null);
                case "and": case "or": case "not": case "in": case "has":
                    throw new ExprException("mot reserve " + w + " a la place d'une valeur");
                default:
            }
            Double num = parseNum(w);
            if (num != null) return new Operand(OK.LIT, Val.num(num), null, null);
            for (String sc : new String[] {"resource", "principal"}) {
                if (w.startsWith(sc + ".")) {
                    String at = w.substring(sc.length() + 1);
                    if (ATTR.matcher(at).matches()) return new Operand(OK.REF, null, sc, at);
                    throw new ExprException("attribut illisible : " + w);
                }
            }
            if (isEntityId(w)) return new Operand(OK.LIT, Val.str(w), null, null);
            throw new ExprException("valeur inconnue : " + w + " (texte entre apostrophes : 'texte')");
        }
    }

    /** Reads a {@code when=} expression, or throws {@link ExprException}. */
    public static Expr parse(String s) {
        if (s.getBytes(StandardCharsets.UTF_8).length > MAX_LEN) throw new ExprException("expression trop longue (au plus " + MAX_LEN + " caracteres)");
        List<Tok> toks = lex(s);
        if (toks.isEmpty()) throw new ExprException("expression vide");
        P p = new P(toks);
        Expr e = p.or();
        if (p.i != toks.size()) throw new ExprException("texte en trop apres l'expression (element " + (p.i + 1) + ")");
        return e;
    }

    /** The part of {@code <type>:<id>} before the first colon. */
    public static String entityType(String id) {
        int c = id.indexOf(':');
        return c >= 0 ? id.substring(0, c) : "";
    }

    private static Entity entity(Env env, String scope) { return scope.equals("resource") ? env.resource() : env.principal(); }

    private static Val value(Operand o, Env env) {
        if (o.k == OK.LIT) return o.v;
        if (o.k == OK.AMOUNT) return env.amount() == null ? null : Val.num(env.amount());
        Entity e = entity(env, o.scope);
        if (e == null) return null;
        if (o.attr == null) return Val.str(e.id());
        if (o.attr.equals("type")) return Val.str(entityType(e.id()));
        if (o.attr.equals("id")) { int c = e.id().indexOf(':'); return Val.str(c >= 0 ? e.id().substring(c + 1) : ""); }
        if (e.attrs() == null || !e.attrs().containsKey(o.attr)) return null;
        return fromWire(String.valueOf(e.attrs().get(o.attr)));
    }

    private static Double asDate(String s) { return s.contains("-") ? LocalPolicy.parseTime(s) : null; }

    private static Boolean compare(Val a, String op, Val b) {
        boolean ordering = op.equals("<") || op.equals("<=") || op.equals(">") || op.equals(">=");
        int o;
        if (a.k == K.NULL && b.k == K.NULL) o = 0;
        else if (a.k == K.NULL || b.k == K.NULL) return ordering ? null : op.equals("!=");
        else if (a.k == K.NUM && b.k == K.NUM) o = (int) Math.signum(a.n - b.n);
        else if (a.k == b.k && a.k == K.BOOL && !ordering) o = a.b == b.b ? 0 : 1;
        else if (a.k == b.k && a.k == K.STR && !ordering) o = a.s.equals(b.s) ? 0 : 1;
        else if (a.k == K.STR && b.k == K.STR) {
            Double x = asDate(a.s), y = asDate(b.s);
            if (x == null || y == null) return null;
            o = (int) Math.signum(x - y);
        } else return null;
        switch (op) {
            case "==": return o == 0;
            case "!=": return o != 0;
            case "<": return o < 0;
            case "<=": return o <= 0;
            case ">": return o > 0;
            default: return o >= 0;
        }
    }

    /** True, false, or null (unknown). */
    public Boolean evaluate(Env env) {
        switch (k) {
            case AND: {
                Boolean p = x.evaluate(env), q = y.evaluate(env);
                if (Boolean.FALSE.equals(p) || Boolean.FALSE.equals(q)) return false;
                return Boolean.TRUE.equals(p) && Boolean.TRUE.equals(q) ? Boolean.TRUE : null;
            }
            case OR: {
                Boolean p = x.evaluate(env), q = y.evaluate(env);
                if (Boolean.TRUE.equals(p) || Boolean.TRUE.equals(q)) return true;
                return Boolean.FALSE.equals(p) && Boolean.FALSE.equals(q) ? Boolean.FALSE : null;
            }
            case NOT: {
                Boolean p = x.evaluate(env);
                return p == null ? null : !p;
            }
            case CMP: {
                Val p = value(a, env), q = value(b, env);
                return p == null || q == null ? null : compare(p, op, q);
            }
            case TEST: {
                Val v = value(a, env);
                return v != null && v.k == K.BOOL ? Boolean.valueOf(v.b) : null;
            }
            case IN: {
                Entity e = entity(env, scope);
                if (e == null) return null;
                return e.id().equals(name) || e.ancestors().contains(name);
            }
            default: { // HAS
                Entity e = entity(env, scope);
                if (e == null || e.attrs() == null) return null;
                if (!e.attrs().containsKey(name)) return false;
                return fromWire(String.valueOf(e.attrs().get(name))) == null ? null : Boolean.TRUE;
            }
        }
    }
}
