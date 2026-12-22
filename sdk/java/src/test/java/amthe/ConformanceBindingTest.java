// SPDX-License-Identifier: Apache-2.0
package amthe;

import static org.junit.jupiter.api.Assertions.assertEquals;

import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;

/**
 * Shared vectors (conformance/vectors.json, 2026-12-22, red team): the key proof, the exact
 * arguments, the argument bodies and the amounts give the same verdicts in the five SDKs.
 */
class ConformanceBindingTest {
    @SuppressWarnings("unchecked")
    static Token token(Object o) {
        Map<String, Object> t = (Map<String, Object>) o, f = (Map<String, Object>) t.get("fields");
        Token k = new Token();
        k.agent = (String) f.get("agent");
        k.action = (String) f.get("action");
        k.requestId = (String) f.get("request_id");
        k.issuedAt = ((Double) f.get("issued_at")).longValue();
        k.expiresAt = ((Double) f.get("expires_at")).longValue();
        k.auditHash = (String) f.get("audit_hash");
        k.amount = (String) f.get("amount");
        k.agentKey = (String) f.get("agent_key");
        k.argsSha256 = (String) f.get("args_sha256");
        k.signature = (String) t.get("signature");
        assertEquals(t.get("message"), new String(k.message(), StandardCharsets.UTF_8));
        return k;
    }

    @Test
    @SuppressWarnings("unchecked")
    void bindingVectors() throws Exception {
        Map<String, Object> v = VectorsTest.vectors();
        runBinding(v, (String) ((Map<String, Object>) v.get("token")).get("server_public_key"), null);
    }

    /** Several server keys (2026-12-22): same verdicts, or bad_signature, or no guard. */
    @Test
    @SuppressWarnings("unchecked")
    void serverKeysVectors() throws Exception {
        Map<String, Object> v = VectorsTest.vectors();
        for (Object o : (List<Object>) ((Map<String, Object>) v.get("server_keys")).get("cases")) {
            Map<String, Object> k = (Map<String, Object>) o;
            String keys = (String) k.get("keys"), expect = (String) k.get("expect");
            if (expect.equals("bad_key")) {
                org.junit.jupiter.api.Assertions.assertThrows(Exception.class, () -> new Guard(keys), (String) k.get("case"));
            } else {
                runBinding(v, keys, expect.equals("same") ? null : expect);
            }
        }
    }

    @SuppressWarnings("unchecked")
    static void runBinding(Map<String, Object> v, String server, String force) throws Exception {
        Map<String, Object> b = (Map<String, Object>) v.get("binding");
        Token bound = token(b.get("bound")), unbound = token(b.get("unbound"));
        assertEquals(b.get("proof_message"),
                new String(bound.proofMessage("{\"amount\":80,\"order_id\":42}".getBytes(StandardCharsets.UTF_8)), StandardCharsets.UTF_8));
        for (Object o : (List<Object>) b.get("cases")) {
            Map<String, Object> c = (Map<String, Object>) o;
            Guard g = new Guard(server);
            g.skew = 0;
            g.clock = () -> 1010;
            g.requireProof = (Boolean) c.get("require_proof");
            g.requireArgs = (Boolean) c.get("require_args");
            Guard.Call call = new Guard.Call().agent("bot").amount("80");
            byte[] body = ((String) c.get("body")).getBytes(StandardCharsets.UTF_8);
            call.proof((String) c.get("proof"), body);
            if (c.get("args") != null) call.args(Json.parseArgs((String) c.get("args")));
            String got;
            try {
                g.check("bound".equals(c.get("token")) ? bound : unbound, "refund_order", call);
                got = "ok";
            } catch (Unauthorized e) {
                got = e.reason;
            }
            assertEquals(force != null ? force : c.get("expect"), got, c.get("case") + " [" + server + "]");
        }
    }

    @Test
    @SuppressWarnings("unchecked")
    void argsBodyVectors() throws Exception {
        for (Object o : (List<Object>) VectorsTest.vectors().get("args")) {
            Map<String, Object> a = (Map<String, Object>) o;
            String body = (String) a.get("body"), got;
            try {
                got = Json.argsSha256(Json.parseArgs(body.getBytes(StandardCharsets.UTF_8)));
            } catch (IllegalArgumentException e) {
                got = null;
            }
            assertEquals(a.get("sha256"), got, body.length() > 80 ? body.substring(0, 80) : body);
        }
    }

    @Test
    @SuppressWarnings("unchecked")
    void amountVectors() throws Exception {
        for (Object o : (List<Object>) VectorsTest.vectors().get("amounts")) {
            Map<String, Object> a = (Map<String, Object>) o;
            String x = Guard.decimal((String) a.get("a")), y = Guard.decimal((String) a.get("b"));
            assertEquals(a.get("equal"), x != null && y != null && x.equals(y), a.toString());
        }
    }
}
