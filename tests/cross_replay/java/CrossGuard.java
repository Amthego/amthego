// Garde Java du test entre langues : java CrossGuard REQUETE_JSON -> verdict.
// REQUETE : {"store": repertoire, "now", "server_key", "token", "op": "run"|"forget"}.
import java.util.Map;

public class CrossGuard {
    @SuppressWarnings("unchecked")
    public static void main(String[] a) throws Exception {
        Map<String, Object> r = (Map<String, Object>) amthe.Json.parse(a[0]);
        Map<String, Object> k = (Map<String, Object>) r.get("token");
        amthe.Guard g = new amthe.Guard((String) r.get("server_key"));
        double now = (Double) r.get("now");
        g.replayDir = (String) r.get("store");
        g.skew = 5;
        g.clock = () -> now;
        g.requireProof = false;
        g.requireArgs = false;
        if ("forget".equals(r.get("op"))) {
            g.forget((String) k.get("agent"), (String) k.get("request_id"));
            System.out.println("forgotten");
            return;
        }
        amthe.Token t = new amthe.Token();
        t.agent = (String) k.get("agent");
        t.action = (String) k.get("action");
        t.requestId = (String) k.get("request_id");
        t.issuedAt = ((Double) k.get("issued_at")).longValue();
        t.expiresAt = ((Double) k.get("expires_at")).longValue();
        t.auditHash = (String) k.get("audit_hash");
        t.amount = (String) k.get("amount");
        t.signature = (String) k.get("signature");
        try {
            g.run(t, t.action, () -> null, new amthe.Guard.Call().agent(t.agent).amount(t.amount));
            System.out.println("ok");
        } catch (amthe.Unauthorized e) {
            System.out.println(e.reason);
        }
    }
}
