// SPDX-License-Identifier: Apache-2.0
package amthe;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.junit.jupiter.api.Assumptions.assumeTrue;

import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.KeyPair;
import java.security.KeyPairGenerator;
import java.security.PrivateKey;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Base64;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Random;
import org.junit.jupiter.api.Test;

/**
 * The Java engine (LocalPolicy) gives EXACTLY the decisions of the server's Rust engine
 * ({@code amthe_parser --decide-bundle}), on random bundles and requests, with and without
 * {@code when=} conditions.
 */
class LocalPolicyTest {
    static final Path BINARY = Path.of("..", "..", "target", "debug", "amthe_parser").toAbsolutePath().normalize();
    static final String AGENT = "bot";
    static final List<String> ACTIONS = List.of("refund_order", "wipe_db", "liquidate", "send_email", "wire_transfer", "read_logs");
    static final List<String> MODALITIES = List.of("MAY", "PERMIT", "MUST", "REQUIRE", "MUST_NOT", "FORBID", "SHOULD");
    static final List<String> AMOUNTS = List.of("0", "50", "100", "100.0", "1e2", "99.99", "abc", "-5", "1234567890123456", "+7", ".5");
    static final List<String> TIMES = List.of("1000", "2000", "1970-01-01T00:16:40Z", "1970-01-01", "1970-01-01T00:33:20+00:00", "bad", "1970-01-01T00:20:00");
    static final List<String> KEYS = List.of("amount_above", "amount_at_most", "if_fact", "unless_fact", "valid_from", "valid_until", "priority",
            "count_at_most", "total_at_most", "after_action", "within_secs", "reason_x");
    static final List<String> ATTRS = List.of("owner", "total", "paid", "due", "level", "client", "region");
    static final List<String> WIRE = List.of("c7", "c8", "80", "500", "true", "false", "null", "?", "2026-12-31", "2027-01-01", "eu", "-3.5");

    final Random r = new Random(20261219);

    <T> T pick(List<T> xs) { return xs.get(r.nextInt(xs.size())); }

    int between(int lo, int hi) { return lo + r.nextInt(hi - lo + 1); }

    // --- minimal JSON writer for the test bundles ---
    static void json(StringBuilder b, Object v) {
        if (v == null) b.append("null");
        else if (v instanceof String s) b.append(Json.string(s));
        else if (v instanceof Boolean || v instanceof Integer) b.append(v);
        else if (v instanceof Double d) b.append(Json.number(d));
        else if (v instanceof Map<?, ?> m) {
            b.append('{');
            boolean first = true;
            for (Map.Entry<?, ?> e : m.entrySet()) {
                if (!first) b.append(',');
                first = false;
                b.append(Json.string((String) e.getKey())).append(':');
                json(b, e.getValue());
            }
            b.append('}');
        } else if (v instanceof List<?> l) {
            b.append('[');
            for (int i = 0; i < l.size(); i++) {
                if (i > 0) b.append(',');
                json(b, l.get(i));
            }
            b.append(']');
        } else throw new IllegalArgumentException(String.valueOf(v));
    }

    static String json(Object v) { StringBuilder b = new StringBuilder(); json(b, v); return b.toString(); }

    Map<String, Object> ruleAttrs() {
        Map<String, Object> a = new LinkedHashMap<>();
        for (int i = between(0, 3); i > 0; i--) {
            String k = pick(KEYS);
            if (k.startsWith("amount") || k.startsWith("total")) a.put(k, pick(AMOUNTS));
            else if (k.endsWith("fact")) a.put(k, pick(List.of("incident_open", "consent", "bad fact")));
            else if (k.startsWith("valid")) a.put(k, pick(TIMES));
            else if (k.equals("priority")) a.put(k, pick(List.of("0", "5", "-3", "2000", "x", "+1")));
            else a.put(k, pick(List.of("3", "0", "x", "read_secrets", "60")));
        }
        return a;
    }

    List<String> maybe(String x) { return r.nextDouble() < 0.5 ? List.of(x) : List.of(); }

    Map<String, Object> bundle(int seq) {
        List<String> subjects = List.of(AGENT, AGENT, "role:ops", "group:team", "alice");
        List<Object> rules = new ArrayList<>();
        for (int i = between(0, 8); i > 0; i--) {
            Map<String, Object> rule = new LinkedHashMap<>();
            rule.put("subject", pick(subjects));
            rule.put("object", pick(ACTIONS));
            rule.put("modality", pick(MODALITIES));
            rule.put("authorized", r.nextDouble() < 0.8);
            rule.put("attrs", ruleAttrs());
            rules.add(rule);
        }
        List<Object> t = new ArrayList<>(), f = new ArrayList<>();
        for (String x : List.of("incident_open", "consent")) {
            if (r.nextDouble() < 0.3) t.add(x);
            else if (r.nextDouble() < 0.3) f.add(x);
        }
        Map<String, Object> b = new LinkedHashMap<>();
        b.put("version", LocalPolicy.BUNDLE_VERSION);
        b.put("agent", AGENT);
        b.put("issued_at", 1000);
        b.put("expires_at", 5000);
        b.put("audit_seq", seq);
        b.put("default", pick(List.of("allow", "deny")));
        b.put("authors", pick(List.of("anyone", "only")));
        b.put("rules", rules);
        b.put("facts_true", t);
        b.put("facts_false", f);
        b.put("roles", maybe("ops"));
        b.put("groups", maybe("team"));
        b.put("stops", pick(List.of(List.of(), List.of(), List.of(), List.of("action:wipe_*"), List.of("agent:bot"), List.of("agent:alice"), List.of("operator"))));
        b.put("governed", pick(List.of(List.of(), List.of("refund_*"), List.of("read_logs"))));
        b.put("server_only", pick(List.of(List.of(), List.of("wire_*"))));
        return b;
    }

    String operand() {
        double k = r.nextDouble();
        if (k < 0.45) {
            List<String> a = new ArrayList<>(ATTRS);
            a.add("type");
            a.add("id");
            return pick(List.of("resource", "principal")) + "." + pick(a);
        }
        if (k < 0.55) return pick(List.of("resource", "principal", "context.amount"));
        return pick(List.of("'c7'", "'eu'", "80", "500", "-3.5", "true", "false", "null", "'2026-12-31'", "order:42", "'x'"));
    }

    String expr(int depth) {
        double k = r.nextDouble();
        if (depth > 2 || k < 0.45) {
            double x = r.nextDouble();
            if (x < 0.1) return pick(List.of("resource", "principal")) + " in " + pick(List.of("account:acme", "group:team", "order:42"));
            if (x < 0.2) return pick(List.of("resource", "principal")) + " has " + pick(ATTRS);
            if (x < 0.3) return operand();
            return operand() + " " + pick(List.of("==", "!=", "<", "<=", ">", ">=")) + " " + operand();
        }
        if (k < 0.6) return "not " + expr(depth + 1);
        if (k < 0.7) return "(" + expr(depth + 1) + ")";
        return expr(depth + 1) + " " + pick(List.of("and", "or")) + " " + expr(depth + 1);
    }

    Map<String, Object> attrMap() {
        Map<String, Object> m = new LinkedHashMap<>();
        for (int i = between(0, 4); i > 0; i--) m.put(pick(ATTRS), pick(WIRE));
        return m;
    }

    static KeyPair keys() throws Exception { return KeyPairGenerator.getInstance("Ed25519").generateKeyPair(); }

    static String pubHex(KeyPair k) {
        byte[] spki = k.getPublic().getEncoded();
        return HexFormat.of().formatHex(Arrays.copyOfRange(spki, spki.length - 32, spki.length));
    }

    static String[] sign(Map<String, Object> b, PrivateKey key) {
        byte[] raw = json(b).getBytes(StandardCharsets.UTF_8);
        byte[] head = (LocalPolicy.BUNDLE_VERSION + "\n").getBytes(StandardCharsets.UTF_8);
        byte[] signed = new byte[head.length + raw.length];
        System.arraycopy(head, 0, signed, 0, head.length);
        System.arraycopy(raw, 0, signed, head.length, raw.length);
        return new String[] {Base64.getUrlEncoder().withoutPadding().encodeToString(raw), Signing.sign(signed, key)};
    }

    @SuppressWarnings("unchecked")
    static List<Object> rust(String pub, String[] bs, List<Object> queries) throws Exception {
        Map<String, Object> in = new LinkedHashMap<>();
        in.put("server_key", pub);
        in.put("agent", AGENT);
        in.put("bundle", bs[0]);
        in.put("bundle_sig", bs[1]);
        in.put("load_now", 1000);
        in.put("queries", queries);
        Process p = new ProcessBuilder(BINARY.toString(), "--decide-bundle").redirectError(ProcessBuilder.Redirect.DISCARD).start();
        p.getOutputStream().write(json(in).getBytes(StandardCharsets.UTF_8));
        p.getOutputStream().close();
        String out = new String(p.getInputStream().readAllBytes(), StandardCharsets.UTF_8);
        p.waitFor();
        return (List<Object>) Json.parse(out.strip());
    }

    @SuppressWarnings("unchecked")
    void compare(int bundles, boolean withWhen) throws Exception {
        assumeTrue(Files.exists(BINARY), "cargo build --bin amthe_parser requis");
        KeyPair k = keys();
        String pub = pubHex(k);
        int compared = 0;
        for (int n = 0; n < bundles; n++) {
            Map<String, Object> b = bundle(n);
            if (withWhen) {
                for (Object o : (List<Object>) b.get("rules")) {
                    Map<String, Object> attrs = (Map<String, Object>) ((Map<String, Object>) o).get("attrs");
                    if (r.nextDouble() < 0.7) attrs.put("when", r.nextDouble() < 0.95 ? expr(0) : pick(List.of("resource.x = 1", "(", "foo == 1")));
                    if (r.nextDouble() < 0.3) attrs.put("resource_type", pick(List.of("order", "ticket", "Bad")));
                }
                if (r.nextDouble() < 0.8) b.put("principal_attrs", attrMap());
                if (r.nextDouble() < 0.3) b.put("principal_ancestors", List.of("account:acme"));
            }
            String[] bs = sign(b, k.getPrivate());
            List<Object> qs = new ArrayList<>();
            for (int i = 0; i < 20; i++) {
                Map<String, Object> q = new LinkedHashMap<>();
                if (withWhen) {
                    q.put("action", pick(ACTIONS));
                    q.put("amount", pick(Arrays.asList(null, 0.0, 80.0, 500.5)));
                    q.put("now", pick(List.of(1000, 2500)));
                    if (r.nextDouble() >= 0.15) {
                        Map<String, Object> e = new LinkedHashMap<>();
                        e.put("id", pick(List.of("order", "ticket")) + ":" + pick(List.of("42", "7")));
                        e.put("attrs", r.nextDouble() < 0.2 ? null : attrMap());
                        List<Object> anc = new ArrayList<>();
                        for (String a : List.of("account:acme", "account:other", "group:team")) if (r.nextDouble() < 0.4) anc.add(a);
                        e.put("ancestors", anc);
                        q.put("resource", e);
                    } else q.put("resource", null);
                } else {
                    List<String> acts = new ArrayList<>(ACTIONS);
                    acts.add("bad action");
                    q.put("action", pick(acts));
                    q.put("amount", pick(Arrays.asList(null, 0.0, 50.0, 99.99, 100.0, 100.5, 5000.0)));
                    q.put("now", pick(List.of(1000, 1500, 2500, 4000)));
                }
                qs.add(q);
            }
            List<Object> want = rust(pub, bs, qs);
            LocalPolicy lp = new LocalPolicy(pub, AGENT);
            lp.load(bs[0], bs[1], 1000);
            for (int i = 0; i < qs.size(); i++) {
                Map<String, Object> q = (Map<String, Object>) qs.get(i);
                Map<String, Object> e = (Map<String, Object>) q.get("resource");
                Expr.Entity res = null;
                if (e != null) {
                    Map<String, String> attrs = null;
                    if (e.get("attrs") != null) {
                        attrs = new LinkedHashMap<>();
                        for (Map.Entry<String, Object> x : ((Map<String, Object>) e.get("attrs")).entrySet()) attrs.put(x.getKey(), (String) x.getValue());
                    }
                    List<String> anc = new ArrayList<>();
                    for (Object a : (List<Object>) e.get("ancestors")) anc.add((String) a);
                    res = new Expr.Entity((String) e.get("id"), attrs, anc);
                }
                LocalPolicy.Decision d = lp.decide((String) q.get("action"), (Double) q.get("amount"), ((Integer) q.get("now")).doubleValue(), res);
                Map<String, Object> w = (Map<String, Object>) want.get(i);
                assertEquals(List.of(w.get("allowed"), w.get("reason"), String.valueOf(w.get("rule"))),
                        List.of(d.allowed(), d.reason(), String.valueOf(d.rule())), json(b) + "\n" + json(q));
                compared++;
            }
        }
        assertEquals(bundles * 20, compared);
    }

    @Test
    void sameDecisionsAsRust() throws Exception { compare(250, false); }

    @Test
    void whenConditionsSameDecisionsAsRust() throws Exception { compare(200, true); }

    @Test
    void refusedBundles() throws Exception {
        KeyPair k = keys(), other = keys();
        String pub = pubHex(k);
        Map<String, Object> b = bundle(5);
        b.put("rules", List.of(Map.of("subject", AGENT, "object", "refund_order", "modality", "MAY", "authorized", true,
                "attrs", Map.of("amount_at_most", "100"))));
        b.put("stops", List.of());
        b.put("server_only", List.of());
        b.put("governed", List.of());
        b.put("authors", "anyone");
        LocalPolicy lp = new LocalPolicy(pub, AGENT);
        assertEquals("no_bundle", lp.decide("refund_order", 50.0, 1000, null).reason());
        String[] bs = sign(b, k.getPrivate());
        lp.load(bs[0], bs[1], 1000);
        assertTrue(lp.decide("refund_order", 50.0, 1000, null).allowed());
        assertEquals("conditions_not_met", lp.decide("refund_order", 150.0, 1000, null).reason());
        assertEquals("bundle_expired", lp.decide("refund_order", 50.0, 6000, null).reason());
        String[] forged = sign(b, other.getPrivate());
        assertThrows(LocalPolicy.BundleException.class, () -> lp.load(forged[0], forged[1], 1000));
        assertThrows(LocalPolicy.BundleException.class, () -> lp.load(bs[0], "00".repeat(64), 1000));
        b.put("audit_seq", 4);
        String[] older = sign(b, k.getPrivate());
        assertThrows(LocalPolicy.BundleException.class, () -> lp.load(older[0], older[1], 1000));
        assertThrows(LocalPolicy.BundleException.class, () -> new LocalPolicy(pub, "alice").load(bs[0], bs[1], 1000));
        assertThrows(LocalPolicy.BundleException.class, () -> lp.load(bs[0], bs[1], 6000));
    }
}
