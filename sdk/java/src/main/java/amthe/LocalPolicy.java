// SPDX-License-Identifier: Apache-2.0
package amthe;

import java.math.BigInteger;
import java.nio.charset.StandardCharsets;
import java.time.DateTimeException;
import java.time.LocalDateTime;
import java.time.ZoneOffset;
import java.util.ArrayList;
import java.util.Base64;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeSet;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Embedded mode (2026-12-19): decide IN the process, in microseconds. Same logic as
 * src/server/embedded.rs and the Python, TypeScript and Go engines; LocalPolicyTest compares it
 * decision by decision with {@code amthe_parser --decide-bundle}.
 *
 * <p>The server stays the authority: the bundle ({@code policy_bundle}) is SIGNED by its key and
 * expires quickly. A local decision has no signed token and no audit link; it is a fast filter.
 * What depends on history or on a human gives {@code server_required}.
 */
public final class LocalPolicy {
    public static final String BUNDLE_VERSION = "amthe-policy-bundle-v1";

    /** A bundle refused by {@link #load}; the previous one stays in force. */
    public static final class BundleException extends Exception {
        public BundleException(String m) { super(m); }
    }

    /** {@code rule}: the deciding modality, or null. */
    public record Decision(boolean allowed, String reason, String rule) {}

    private static final Pattern ACTION = Pattern.compile("^[A-Za-z0-9_.-]{1,128}$");
    private static final Pattern U64 = Pattern.compile("^\\+?\\d+$");
    private static final Pattern INT = Pattern.compile("^[+-]?\\d+$");
    private static final Pattern NAME = Pattern.compile("^[A-Za-z0-9_-]{1,64}$");
    private static final Pattern CURRENCY = Pattern.compile("^[A-Z]{3}$");
    private static final Pattern RFC3339 = Pattern.compile("^(\\d{4})-(\\d{2})-(\\d{2})[Tt ](\\d{2}):(\\d{2}):(\\d{2})(\\.\\d+)?([Zz]|[+-]\\d{2}:\\d{2})$");
    private static final Pattern NAIVE = Pattern.compile("^(\\d{4})-(\\d{2})-(\\d{2})T(\\d{2}):(\\d{2}):(\\d{2})$");
    private static final Pattern DATE = Pattern.compile("^(\\d{4})-(\\d{2})-(\\d{2})$");
    private static final Pattern DIGITS = Pattern.compile("^\\d+$");
    private static final Pattern DIGITS0 = Pattern.compile("^\\d*$");
    private static final Pattern HEX64 = Pattern.compile("^[0-9a-fA-F]{64}$");
    private static final Pattern HEX128 = Pattern.compile("^[0-9a-fA-F]{128}$");
    private static final BigInteger U64_MAX = BigInteger.ONE.shiftLeft(64).subtract(BigInteger.ONE);

    public static boolean isValidAction(String a) { return a != null && ACTION.matcher(a).matches(); }

    static Double u64(String v) {
        String t = v.strip();
        if (!U64.matcher(t).matches()) return null;
        BigInteger n = new BigInteger(t.replace("+", ""));
        return n.compareTo(U64_MAX) <= 0 ? n.doubleValue() : null;
    }

    private static Double utc(int y, int mo, int d, int h, int mi, int s) {
        if (mo < 1 || mo > 12 || h > 23 || mi > 59 || s > 59 || y < 1) return null;
        try {
            return (double) LocalDateTime.of(y, mo, d, h, mi, s).toEpochSecond(ZoneOffset.UTC);
        } catch (DateTimeException e) {
            return null;
        }
    }

    private static int g(Matcher m, int i) { return Integer.parseInt(m.group(i)); }

    /** Unix seconds, YYYY-MM-DD, YYYY-MM-DDTHH:MM:SS (UTC) or RFC 3339; before 1970: null. */
    public static Double parseTime(String v) {
        String t = v.strip();
        if (!t.isEmpty() && DIGITS.matcher(t).matches()) {
            BigInteger n = new BigInteger(t);
            return n.compareTo(U64_MAX) <= 0 ? n.doubleValue() : null;
        }
        Matcher m = RFC3339.matcher(t);
        if (m.matches()) {
            Double base = utc(g(m, 1), g(m, 2), g(m, 3), g(m, 4), g(m, 5), g(m, 6));
            if (base == null) return null;
            int off = 0;
            String tz = m.group(8);
            if (!tz.equals("Z") && !tz.equals("z")) {
                int hh = Integer.parseInt(tz.substring(1, 3)), mm = Integer.parseInt(tz.substring(4, 6));
                if (hh > 23 || mm > 59) return null;
                off = (tz.charAt(0) == '+' ? 1 : -1) * (hh * 3600 + mm * 60);
            }
            double r = base - off;
            return r >= 0 ? r : null;
        }
        m = NAIVE.matcher(t);
        if (m.matches()) {
            Double r = utc(g(m, 1), g(m, 2), g(m, 3), g(m, 4), g(m, 5), g(m, 6));
            return r != null && r >= 0 ? r : null;
        }
        m = DATE.matcher(t);
        if (m.matches()) {
            Double r = utc(g(m, 1), g(m, 2), g(m, 3), 0, 0, 0);
            return r != null && r >= 0 ? r : null;
        }
        return null;
    }

    /** A rule amount: at most 15 significant digits, not negative; else null. */
    public static Double parseAmount(String v) {
        String s = v.strip();
        if (s.startsWith("-") || s.startsWith("+")) s = s.substring(1);
        int exp = 0;
        int e = -1;
        for (int k = 0; k < s.length() && e < 0; k++) if (s.charAt(k) == 'e' || s.charAt(k) == 'E') e = k;
        if (e >= 0) {
            String es = s.substring(e + 1);
            if (!INT.matcher(es).matches()) return null;
            try {
                exp = Integer.parseInt(es);
            } catch (NumberFormatException x) {
                return null;
            }
            if (Math.abs(exp) > 400) return null;
            s = s.substring(0, e);
        }
        int dot = s.indexOf('.');
        String whole = dot >= 0 ? s.substring(0, dot) : s;
        String frac = dot >= 0 ? s.substring(dot + 1) : "";
        if ((whole.isEmpty() && frac.isEmpty()) || !DIGITS0.matcher(whole + frac).matches()) return null;
        String digits = whole + frac;
        int point = whole.length() + exp;
        String i, f;
        if (point <= 0) { i = ""; f = "0".repeat(-point) + digits; }
        else if (point >= digits.length()) { i = digits + "0".repeat(point - digits.length()); f = ""; }
        else { i = digits.substring(0, point); f = digits.substring(point); }
        if ((i.replaceFirst("^0+", "") + f.replaceFirst("0+$", "")).replaceFirst("^0+", "").length() > 15) return null;
        double a;
        try {
            a = Double.parseDouble(v.strip());
        } catch (NumberFormatException x) {
            return null;
        }
        if (!Double.isFinite(a) || a < 0) return null;
        return a;
    }

    static final class Cond {
        final Map<String, Object> v = new HashMap<>();
        Expr when;
        final List<String> invalid = new ArrayList<>();

        boolean has(String k) { return v.get(k) != null; }

        Double num(String k) { return (Double) v.get(k); }

        String str(String k) { return (String) v.get(k); }
    }

    static Cond conditions(Map<String, String> attrs) {
        Cond c = new Cond();
        for (Map.Entry<String, String> en : attrs.entrySet()) {
            String k = en.getKey(), v = en.getValue();
            boolean ok;
            switch (k) {
                case "valid_from": case "valid_until": {
                    Double t = parseTime(v); ok = t != null; c.v.put(k, t); break;
                }
                case "amount_above": case "amount_at_most": case "total_above": case "total_at_most": {
                    Double a = parseAmount(v); ok = a != null; c.v.put(k, a); break;
                }
                case "total_window_secs": case "within_secs": case "count_window_secs": {
                    Double n = u64(v); ok = n != null && n > 0; c.v.put(k, ok ? n : null); break;
                }
                case "currency": case "currency_not_in": {
                    Set<String> l = new TreeSet<>();
                    for (String x : v.split("/", -1)) l.add(x.strip().toUpperCase(java.util.Locale.ROOT));
                    ok = !l.isEmpty() && l.stream().allMatch(x -> CURRENCY.matcher(x).matches());
                    c.v.put(k, ok ? String.join("/", l) : null);
                    break;
                }
                case "currency_arg": case "total_per": {
                    ok = NAME.matcher(v.strip()).matches(); c.v.put(k, ok ? v.strip() : null); break;
                }
                case "total_scope": {
                    ok = v.strip().equals("agent") || v.strip().equals("all"); c.v.put(k, ok ? v.strip() : null); break;
                }
                case "if_fact": case "unless_fact": case "after_action": {
                    ok = isValidAction(v); c.v.put(k, ok ? v : null); break;
                }
                case "priority": {
                    String t = v.strip();
                    Double n = null;
                    if (INT.matcher(t).matches()) {
                        BigInteger b = new BigInteger(t.replace("+", ""));
                        if (b.abs().compareTo(BigInteger.valueOf(1000)) <= 0) n = b.doubleValue();
                    }
                    ok = n != null;
                    c.v.put(k, n);
                    break;
                }
                case "count_above": case "count_at_most": {
                    Double n = u64(v); ok = n != null; c.v.put(k, n); break;
                }
                case "when": {
                    try {
                        c.when = Expr.parse(v);
                        ok = true;
                    } catch (Expr.ExprException x) {
                        ok = false;
                    }
                    break;
                }
                case "resource_type": {
                    ok = Expr.isEntityId(v.strip() + ":x"); c.v.put(k, ok ? v.strip() : null); break;
                }
                default:
                    continue;
            }
            if (!ok) c.invalid.add(k + "=" + v);
        }
        boolean noTotal = !c.has("total_above") && !c.has("total_at_most");
        if ("all".equals(c.str("total_scope")) && noTotal) c.invalid.add("total_scope without total_above or total_at_most");
        if ("all".equals(c.str("total_scope")) && c.has("total_per")) c.invalid.add("total_scope=all with total_per (already all agents)");
        if (c.has("total_per") && noTotal) c.invalid.add("total_per without total_above or total_at_most");
        if (c.has("within_secs") && !c.has("after_action")) c.invalid.add("within_secs without after_action");
        if (c.has("count_window_secs") && !c.has("count_above") && !c.has("count_at_most")) c.invalid.add("count_window_secs without count_above or count_at_most");
        if (c.has("currency_arg") && !c.has("currency") && !c.has("currency_not_in")) c.invalid.add("currency_arg without currency or currency_not_in");
        return c;
    }

    private static final List<String> HISTORY = List.of("total_above", "total_at_most", "after_action", "count_above", "count_at_most", "currency", "currency_not_in");
    private static final List<String> AMOUNT = List.of("amount_above", "amount_at_most", "total_above", "total_at_most");

    private static boolean forbids(String m) { return m.equals("MUST_NOT") || m.equals("FORBID"); }
    private static boolean requires(String m) { return m.equals("MUST") || m.equals("REQUIRE"); }
    private static boolean permits(String m) { return m.equals("MAY") || m.equals("PERMIT"); }

    private static boolean match(String p, String name) { return p.endsWith("*") ? name.startsWith(p.substring(0, p.length() - 1)) : p.equals(name); }

    private static boolean stopApplies(String scope, String agent, String action) {
        if (scope.equals("all")) return true;
        if (scope.startsWith("agent:")) return scope.substring(6).equals(agent);
        if (scope.startsWith("action:")) return match(scope.substring(7), action);
        return false;
    }

    private record Rule(String subject, String object, String modality, boolean authorized, Cond c, int index) {}

    private record State(Map<String, Object> bundle, String agent, double issuedAt, double expiresAt, double auditSeq,
                         String dflt, String authors, List<Rule> rules, Set<String> factsTrue, Set<String> factsFalse,
                         Set<String> roles, Set<String> groups, List<String> stops, List<String> governed,
                         List<String> serverOnly, boolean blocked, Expr.Entity principal) {}

    private final String serverKey;
    public final String agent;
    private volatile State state;

    public LocalPolicy(String serverKeyHex, String agent) {
        if (serverKeyHex == null || !HEX64.matcher(serverKeyHex.strip()).matches()) {
            throw new IllegalArgumentException("server public key: 64 hex characters expected");
        }
        this.serverKey = serverKeyHex.strip();
        this.agent = agent;
    }

    /** The bundle in force (decoded JSON), or null. */
    public Map<String, Object> bundle() { State s = state; return s == null ? null : s.bundle; }

    private static double num(Object o) {
        if (!(o instanceof Number n)) throw new IllegalArgumentException("number expected");
        return n.doubleValue();
    }

    @SuppressWarnings("unchecked")
    private static List<String> strings(Object o) {
        if (o == null) return List.of();
        List<String> out = new ArrayList<>();
        for (Object x : (List<Object>) o) out.add((String) x);
        return out;
    }

    @SuppressWarnings("unchecked")
    private static Map<String, String> stringMap(Object o) {
        if (o == null) return null;
        Map<String, String> out = new LinkedHashMap<>();
        for (Map.Entry<String, Object> e : ((Map<String, Object>) o).entrySet()) out.put(e.getKey(), (String) e.getValue());
        return out;
    }

    /** Loads a signed bundle (base64url text and hex signature, as policy_bundle returns them). */
    @SuppressWarnings("unchecked")
    public synchronized Map<String, Object> load(String bundleB64, String signatureHex, double now) throws BundleException {
        byte[] raw;
        try {
            raw = Base64.getUrlDecoder().decode(bundleB64.strip());
        } catch (IllegalArgumentException e) {
            throw new BundleException("bundle: unreadable base64url");
        }
        byte[] head = (BUNDLE_VERSION + "\n").getBytes(StandardCharsets.UTF_8);
        byte[] signed = new byte[head.length + raw.length];
        System.arraycopy(head, 0, signed, 0, head.length);
        System.arraycopy(raw, 0, signed, head.length, raw.length);
        String sig = signatureHex == null ? "" : signatureHex.strip();
        if (!HEX128.matcher(sig).matches() || !Signing.verifyHex(signed, sig, serverKey)) {
            throw new BundleException("bundle signature invalid for this server key");
        }
        State n;
        try {
            Map<String, Object> b = (Map<String, Object>) Json.parse(new String(raw, StandardCharsets.UTF_8));
            if (!BUNDLE_VERSION.equals(b.get("version"))) throw new BundleException("version " + b.get("version"));
            if (!agent.equals(b.get("agent"))) throw new BundleException("bundle issued for another agent");
            double expires = num(b.get("expires_at"));
            if (now > expires) throw new BundleException("bundle expired");
            List<Rule> rules = new ArrayList<>();
            int idx = 0;
            for (Object o : (List<Object>) b.get("rules")) {
                Map<String, Object> r = (Map<String, Object>) o;
                Map<String, String> attrs = stringMap(r.get("attrs"));
                rules.add(new Rule((String) r.get("subject"), (String) r.get("object"), (String) r.get("modality"),
                        Boolean.TRUE.equals(r.get("authorized")), conditions(attrs == null ? Map.of() : attrs), idx++));
            }
            List<String> groups = strings(b.get("groups"));
            List<String> anc = new ArrayList<>(strings(b.get("principal_ancestors")));
            for (String gr : groups) anc.add("group:" + gr);
            Object blocked = b.get("blocked");
            n = new State(b, agent, num(b.get("issued_at")), expires, num(b.get("audit_seq")), (String) b.get("default"),
                    (String) b.get("authors"), rules, new HashSet<>(strings(b.get("facts_true"))),
                    new HashSet<>(strings(b.get("facts_false"))), new HashSet<>(strings(b.get("roles"))), new HashSet<>(groups),
                    strings(b.get("stops")), strings(b.get("governed")), strings(b.get("server_only")),
                    blocked instanceof String s && !s.isEmpty(),
                    new Expr.Entity("agent:" + agent, stringMap(b.get("principal_attrs")), anc));
        } catch (ClassCastException | IllegalArgumentException | NullPointerException e) {
            throw new BundleException("bundle unreadable: " + e.getMessage());
        }
        State prev = state;
        if (prev != null && (n.auditSeq < prev.auditSeq || (n.auditSeq == prev.auditSeq && n.issuedAt < prev.issuedAt))) {
            throw new BundleException("bundle older than the previous one (audit_seq " + n.auditSeq + " < " + prev.auditSeq + ")");
        }
        state = n;
        return n.bundle;
    }

    /** Asks the server for this agent's bundle and loads it. */
    public Map<String, Object> refresh(Agent client) throws Exception {
        String[] bs = client.policyBundle(null);
        return load(bs[0], bs[1], System.currentTimeMillis() / 1000.0);
    }

    private static boolean inForce(State s, Rule r, double now, Expr.Env env) {
        Cond c = r.c;
        if ((c.has("valid_from") && now < c.num("valid_from")) || (c.has("valid_until") && now > c.num("valid_until"))) return false;
        boolean fb = forbids(r.modality);
        for (Object[] fw : new Object[][] {{c.str("if_fact"), true}, {c.str("unless_fact"), false}}) {
            String f = (String) fw[0];
            if (f == null) continue;
            Boolean st = s.factsTrue.contains(f) ? Boolean.TRUE : s.factsFalse.contains(f) ? Boolean.FALSE : null;
            if (st == null) { if (!fb) return false; }
            else if (!st.equals(fw[1])) return false;
        }
        if (c.has("resource_type")) {
            if (env.resource() == null) { if (!fb) return false; }
            else if (!Expr.entityType(env.resource().id()).equals(c.str("resource_type"))) return false;
        }
        if (c.when != null) {
            Boolean v = c.when.evaluate(env);
            if (Boolean.FALSE.equals(v) || (v == null && !fb)) return false;
        }
        return true;
    }

    private static boolean applies(State s, Rule r, double now, Double amount, Expr.Env env) {
        Cond c = r.c;
        boolean fb = forbids(r.modality);
        if (!c.invalid.isEmpty()) { if (!fb) return false; }
        else if (!inForce(s, r, now, env)) return false;
        if (AMOUNT.stream().noneMatch(c::has)) return true;
        if (amount == null) return fb;
        return !(c.has("amount_above") && amount <= c.num("amount_above")) && !(c.has("amount_at_most") && amount > c.num("amount_at_most"));
    }

    public Decision decide(String action, Double amount) { return decide(action, amount, System.currentTimeMillis() / 1000.0, null); }

    /**
     * Decides locally. {@code amount} may be null; {@code now} in unix seconds; {@code resource} is the
     * request's resource as the application knows it (without it, a {@code when} condition on the
     * resource is unknown: caution).
     */
    public Decision decide(String action, Double amount, double now, Expr.Entity resource) {
        State b = state;
        if (b == null) return new Decision(false, "no_bundle", null);
        if (now > b.expiresAt) return new Decision(false, "bundle_expired", null);
        if (!isValidAction(action)) return new Decision(false, "missing_or_invalid_action", null);
        for (String st : b.stops) if (stopApplies(st, b.agent, action)) return new Decision(false, "emergency_stop", st);
        if (b.stops.contains("operator")) return new Decision(false, "emergency_stop", "operator");
        if (b.blocked || b.serverOnly.stream().anyMatch(p -> match(p, action))) return new Decision(false, "server_required", null);
        for (Rule r : b.rules) {
            if (r.object.equals(action) && HISTORY.stream().anyMatch(r.c::has)) return new Decision(false, "server_required", null);
        }
        if (resource != null && !Expr.isEntityId(resource.id())) return new Decision(false, "invalid_resource", null);
        Expr.Env env = new Expr.Env(resource, b.principal, amount);
        boolean only = "only".equals(b.authors);
        List<Rule> applicable = new ArrayList<>();
        int skipped = 0;
        for (Rule r : b.rules) {
            String m = r.modality;
            boolean targets = r.subject.equals(b.agent)
                    || (r.subject.startsWith("role:") && b.roles.contains(r.subject.substring(5)))
                    || (r.subject.startsWith("group:") && b.groups.contains(r.subject.substring(6)));
            if (!r.object.equals(action) || !targets || !(forbids(m) || requires(m) || permits(m))) continue;
            if (only && !r.authorized) continue;
            if (applies(b, r, now, amount, env)) applicable.add(r);
            else skipped++;
        }
        Decision d;
        String m = null;
        if (!only) {
            for (Rule r : applicable) if (forbids(r.modality)) { m = r.modality; break; }
            if (m == null) for (Rule r : applicable) if (requires(r.modality)) { m = r.modality; break; }
            if (m == null) for (Rule r : applicable) if (!forbids(r.modality)) { m = r.modality; break; }
        } else if (!applicable.isEmpty()) {
            List<Rule> ranked = new ArrayList<>(applicable);
            ranked.sort((x, y) -> Double.compare(prio(x), prio(y)));   // stable: ties keep their order
            m = ranked.get(ranked.size() - 1).modality;
        }
        if (m != null) {
            d = forbids(m) ? new Decision(false, "forbidden", m) : new Decision(true, permits(m) ? "permitted" : "required", m);
        } else if ("allow".equals(b.dflt)) {
            d = new Decision(true, "no_prohibition", null);
        } else {
            d = new Decision(false, skipped > 0 ? "conditions_not_met" : "default_deny_no_explicit_permission", null);
        }
        if (d.allowed && d.rule == null && skipped == 0 && b.governed.stream().anyMatch(p -> match(p, action))) {
            return new Decision(false, "governed_no_policy", null);
        }
        return d;
    }

    private static double prio(Rule r) { Double p = r.c.num("priority"); return p == null ? 0 : p; }
}
