// SPDX-License-Identifier: Apache-2.0
package amthe;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.junit.jupiter.api.Assumptions.assumeTrue;

import java.net.ServerSocket;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.concurrent.atomic.AtomicInteger;
import org.junit.jupiter.api.Test;

/** Against the REAL AMTHE server (target/debug/amthe_parser); skipped if it is not built. */
class LiveTest {
    static final Path BINARY = Path.of("..", "..", "target", "debug", "amthe_parser").toAbsolutePath().normalize();

    static int freePort() throws Exception {
        try (ServerSocket s = new ServerSocket(0)) {
            return s.getLocalPort();
        }
    }

    static Process start(Path dir, int port, String... extra) throws Exception {
        ProcessBuilder pb = new ProcessBuilder(BINARY.toString()).directory(dir.toFile()).redirectErrorStream(true)
            .redirectOutput(dir.resolve("server.log").toFile());
        Map<String, String> env = pb.environment();
        env.keySet().removeIf(k -> k.startsWith("AMTHE_"));
        env.put("AMTHE_PORT", String.valueOf(port));
        env.put("AMTHE_REST_PORT", String.valueOf(freePort()));
        env.put("AMTHE_KB_VERIFY", "off");
        env.put("AMTHE_POLICY_AUTHORS", "owner_*");
        env.put("AMTHE_ACTION_DEFAULT", "deny");
        for (String kv : extra) env.put(kv.substring(0, kv.indexOf('=')), kv.substring(kv.indexOf('=') + 1));
        Process p = pb.start();
        for (int i = 0; i < 240; i++) {
            try (Socket s = new Socket("127.0.0.1", port)) {
                if (Files.exists(dir.resolve("amthe_adn.db.server_key.pub"))) return p;
            } catch (Exception e) {
                // not yet
            }
            Thread.sleep(250);
        }
        p.destroy();
        throw new IllegalStateException("serveur non demarre");
    }

    static Agent agent(Path dir, String name, int port) throws Exception {
        Agent a = new Agent(name, dir.resolve("keys").resolve("agent_" + name + ".key"));
        a.port = port;
        return a;
    }

    static String reason(Exception e) {
        if (e instanceof ActionDenied d) return d.reason;
        if (e instanceof Unauthorized u) return u.reason;
        return e.toString();
    }

    @Test
    void authorizeThenGuard() throws Exception {
        assumeTrue(Files.exists(BINARY), "cargo build --bin amthe_parser requis");
        Path dir = Files.createTempDirectory("amthe_java_");
        int port = freePort();
        Process server = start(dir, port);
        try {
            String pub = Files.readString(dir.resolve("amthe_adn.db.server_key.pub")).strip();
            Agent owner = agent(dir, "owner_ops", port), bot = agent(dir, "bot_java", port);
            assertTrue(owner.register());
            assertTrue(bot.register());
            Response r = owner.sendRelations(List.of(
                Map.of("type", "PERFORM", "subject", "bot_java", "object", "refund_order", "modality", "MAY", "amount_at_most", "100"),
                Map.of("type", "PERFORM", "subject", "bot_java", "object", "read_logs", "modality", "MAY"),
                Map.of("type", "PERFORM", "subject", "bot_java", "object", "wipe_db", "modality", "MUST_NOT", "reason", "production")));
            assertFalse("error".equals(r.meta.get("status")), r.raw);
            Guard g = new Guard(pub);
            AtomicInteger ran = new AtomicInteger();

            Token tok = bot.authorize("read_logs");
            // Closed by default (2026-12-08): a plain token is refused. The checks
            // below use plain tokens, so the guard turns these off EXPLICITLY.
            if (System.getenv("AMTHE_REQUIRE_PROOF") == null)
                assertEquals("unbound_token", reason(assertThrows(Unauthorized.class,
                    () -> g.check(tok, "read_logs", new Guard.Call().agent("bot_java")))));
            g.requireProof = false;
            g.requireArgs = false;
            g.run(tok, "read_logs", ran::incrementAndGet, new Guard.Call().agent("bot_java"));
            assertEquals("already_used", reason(assertThrows(Unauthorized.class, () -> g.run(tok, "read_logs", ran::incrementAndGet, null))));

            assertEquals("forbidden", reason(assertThrows(ActionDenied.class, () -> bot.authorize("wipe_db"))));
            assertEquals("default_deny_no_explicit_permission", reason(assertThrows(ActionDenied.class, () -> bot.authorize("drop_table"))));
            ActionDenied over = assertThrows(ActionDenied.class, () -> bot.authorize("refund_order", new Agent.Options().amount("500")));
            assertEquals("conditions_not_met", over.reason);
            assertEquals("MAY refund_order <=100", over.ruleText);
            ActionDenied wipe = assertThrows(ActionDenied.class, () -> bot.authorize("wipe_db"));
            assertEquals("MUST_NOT wipe_db", wipe.ruleText);
            assertEquals("action wipe_db refused: forbidden (MUST_NOT wipe_db)", wipe.getMessage());

            Map<String, Object> args = Map.of("order_id", 42, "amount", 80);
            Token t80 = bot.authorize("refund_order", new Agent.Options().amount("80").args(args));
            assertEquals("wrong_amount", reason(assertThrows(Unauthorized.class,
                () -> g.check(t80, "refund_order", new Guard.Call().amount("8000").args(args)))));
            assertEquals("wrong_args", reason(assertThrows(Unauthorized.class,
                () -> g.check(t80, "refund_order", new Guard.Call().amount("80").args(Map.of("order_id", 43, "amount", 80))))));
            Token forged = t80.copy();
            forged.amount = "8000";
            assertEquals("bad_signature", reason(assertThrows(Unauthorized.class,
                () -> g.check(forged, "refund_order", new Guard.Call().amount("8000").args(args)))));
            g.run(t80, "refund_order", ran::incrementAndGet, new Guard.Call().amount("80.0").args(args));

            Token tb = bot.authorize("read_logs", new Agent.Options().bindKey(true));
            assertEquals(bot.publicKey, tb.agentKey);
            byte[] body = "{\"q\":\"today\"}".getBytes(StandardCharsets.UTF_8);
            assertEquals("proof_required", reason(assertThrows(Unauthorized.class, () -> g.check(tb, "read_logs", new Guard.Call().body(body)))));
            assertEquals("bad_proof", reason(assertThrows(Unauthorized.class,
                () -> g.check(tb, "read_logs", new Guard.Call().proof(bot.prove(tb, body), "x".getBytes(StandardCharsets.UTF_8))))));
            g.online("127.0.0.1", port);
            g.run(tb, "read_logs", ran::incrementAndGet, new Guard.Call().proof(bot.prove(tb, body), body));
            Guard g2 = new Guard(pub).online("127.0.0.1", port);
            g2.requireArgs = false;
            assertEquals("already_used", reason(assertThrows(Unauthorized.class,
                () -> g2.run(tb, "read_logs", ran::incrementAndGet, new Guard.Call().proof(bot.prove(tb, body), body)))));
            assertEquals(3, ran.get());

            // Another key cannot speak for the agent.
            Agent thief = new Agent("bot_java", dir.resolve("thief.key"));
            thief.port = port;
            Response tr = thief.requestAction("read_logs", null);
            assertEquals("signature_rejected", tr.intent.get("purpose"));

            assertTrue(bot.policy().stream().anyMatch(rule -> "wipe_db".equals(rule.get("action")) && "forbidden".equals(rule.get("decision"))));

            // The same key file is read again: same identity.
            assertEquals(bot.publicKey, agent(dir, "bot_java", port).publicKey);
        } finally {
            server.destroy();
            server.waitFor();
        }
    }

    @Test
    void tls() throws Exception {
        assumeTrue(Files.exists(BINARY), "cargo build --bin amthe_parser requis");
        Path dir = Files.createTempDirectory("amthe_java_tls_");
        int port = freePort();
        Process server = start(dir, port, "AMTHE_TLS_AUTO=1");
        try {
            Agent bot = agent(dir, "bot_tls", port);
            bot.timeoutMs = 3000;
            System.setProperty("AMTHE_TLS_CA_PATH", "");
            assertThrows(Exception.class, bot::register);   // plain TCP gets nothing
            System.setProperty("AMTHE_TLS_CA_PATH", dir.resolve("amthe_adn.db.tls_ca.crt").toString());
            assertTrue(bot.register());
            System.setProperty("AMTHE_TLS_SERVER_NAME", "other.example");
            assertThrows(Exception.class, bot::register);   // wrong name: refused
        } finally {
            System.clearProperty("AMTHE_TLS_CA_PATH");
            System.clearProperty("AMTHE_TLS_SERVER_NAME");
            server.destroy();
            server.waitFor();
        }
    }

    @Test
    void localPolicyMatchesServer() throws Exception {
        assumeTrue(Files.exists(BINARY), "cargo build --bin amthe_parser requis");
        Path dir = Files.createTempDirectory("amthe_java_local_");
        int port = freePort();
        Process server = start(dir, port);
        try {
            String pub = Files.readString(dir.resolve("amthe_adn.db.server_key.pub")).strip();
            Agent owner = agent(dir, "owner_ops", port), bot = agent(dir, "bot_local", port);
            assertTrue(owner.register());
            assertTrue(bot.register());
            Response r = owner.sendRelations(List.of(
                Map.of("type", "PERFORM", "subject", "bot_local", "object", "refund_order", "modality", "MAY", "amount_at_most", "100"),
                Map.of("type", "PERFORM", "subject", "bot_local", "object", "wipe_db", "modality", "MUST_NOT"),
                Map.of("type", "PERFORM", "subject", "bot_local", "object", "read_logs", "modality", "MAY"),
                Map.of("type", "PERFORM", "subject", "bot_local", "object", "pay_vendor", "modality", "MAY",
                       "total_at_most", "1000", "total_window_secs", "86400")));
            assertFalse("error".equals(r.meta.get("status")), r.raw);
            LocalPolicy lp = new LocalPolicy(pub, "bot_local");
            lp.refresh(bot);
            String[][] cases = {{"refund_order", "80"}, {"refund_order", "500"}, {"wipe_db", null}, {"read_logs", null}, {"delete_all", null}};
            for (String[] c : cases) {
                LocalPolicy.Decision d = lp.decide(c[0], c[1] == null ? null : Double.valueOf(c[1]));
                boolean server_ = true;
                try {
                    bot.authorize(c[0], new Agent.Options().amount(c[1]));
                } catch (ActionDenied e) {
                    server_ = false;
                }
                assertEquals(server_, d.allowed(), c[0] + " " + c[1] + " " + d);
            }
            assertEquals("server_required", lp.decide("pay_vendor", null).reason());
            String[] bs = bot.policyBundle(null);
            assertThrows(LocalPolicy.BundleException.class, () -> lp.load(bs[0], "00".repeat(64), System.currentTimeMillis() / 1000.0));
        } finally {
            server.destroy();
        }
    }

    @Test
    void replayDecision() throws Exception {
        assumeTrue(Files.exists(BINARY), "cargo build --bin amthe_parser requis");
        Path dir = Files.createTempDirectory("amthe_java_replay_");
        int port = freePort();
        Process server = start(dir, port);
        try {
            Agent owner = agent(dir, "owner_ops", port), bot = agent(dir, "bot_replay", port), other = agent(dir, "bot_other", port);
            for (Agent a : List.of(owner, bot, other)) assertTrue(a.register());
            owner.sendRelations(List.of(Map.of("type", "PERFORM", "subject", "bot_replay", "object", "refund_case",
                    "modality", "MAY", "amount_at_most", "500")));
            Response r = bot.requestAction("refund_case", new Agent.Options().amount("100"));
            assertEquals("allowed", r.intent.get("decision"), r.raw);
            long seq = Long.parseLong(r.audit.get("seq"));
            Agent.DecisionReplay rp = owner.replayDecision(seq, null);
            assertEquals("consistent", rp.verdict(), rp.toString());
            assertEquals("permitted", rp.then().get("reason"));
            assertEquals(rp.then().get("policy_hash"), rp.today().get("policy_hash"));
            owner.sendRelations(List.of(Map.of("type", "PERFORM", "subject", "bot_replay", "object", "refund_case",
                    "modality", "MUST_NOT", "amount_above", "50", "priority", "5")));
            rp = owner.replayDecision(null, rp.auditHash());
            assertEquals(List.of("policy_changed", "now_denied", "true", "false"),
                    List.of(rp.verdict(), rp.why(), rp.recorded().get("allowed"), rp.today().get("allowed")));
            assertEquals(Long.toString(seq), bot.replayDecision(seq, null).seq());
            ControlDenied e = assertThrows(ControlDenied.class, () -> other.replayDecision(seq, null));
            assertEquals("not_authorized", e.reason);
            assertThrows(IllegalArgumentException.class, () -> owner.replayDecision(null, null));
        } finally {
            server.destroy();
        }
    }

    @Test
    void replayDecisionsBatch() throws Exception {
        assumeTrue(Files.exists(BINARY), "cargo build --bin amthe_parser requis");
        Path dir = Files.createTempDirectory("amthe_java_batch_");
        int port = freePort();
        Process server = start(dir, port);
        try {
            Agent owner = agent(dir, "owner_ops", port), bot = agent(dir, "bot_batch", port), other = agent(dir, "bot_other", port);
            for (Agent a : List.of(owner, bot, other)) assertTrue(a.register());
            owner.sendRelations(List.of(Map.of("type", "PERFORM", "subject", "bot_batch", "object", "close_ticket", "modality", "MAY")));
            long first = Long.parseLong(bot.requestAction("close_ticket", new Agent.Options()).audit.get("seq"));
            bot.requestAction("reopen_all", new Agent.Options());
            bot.requestAction("close_ticket", new Agent.Options());
            Agent.DecisionsReplayed page = owner.replayDecisions(first, null, "bot_batch", null, null);
            assertEquals(List.of(3, 3), List.of(page.scanned(), page.shown()));
            assertNull(page.nextSeq());
            assertEquals(List.of("consistent", "ambiguous", "consistent"),
                    page.decisions().stream().map(Agent.ReplayedDecision::verdict).toList());
            assertEquals(Long.toString(first), page.decisions().get(0).seq());
            owner.sendRelations(List.of(Map.of("type", "PERFORM", "subject", "bot_batch", "object", "close_ticket",
                    "modality", "MUST_NOT", "priority", "5")));
            page = owner.replayDecisions(first, null, "bot_batch", "policy_changed", null);
            assertEquals(List.of(3, 2), List.of(page.scanned(), page.shown()));
            for (Agent.ReplayedDecision d : page.decisions()) {
                assertEquals(List.of("rules", "allowed", "denied", "forbidden"), List.of(d.changed(), d.then(), d.today(), d.todayReason()));
            }
            page = owner.replayDecisions(first, null, "bot_batch", null, 2);
            assertEquals(2, page.scanned());
            assertNotNull(page.nextSeq());
            assertEquals(1, owner.replayDecisions(page.nextSeq(), null, "bot_batch", null, null).scanned());
            assertEquals(0, other.replayDecisions(first, null, "bot_batch", null, null).scanned());
            Agent.DecisionReplay one = owner.replayDecision(first, null);
            assertEquals(List.of("policy_changed", "rules", "true"), List.of(one.verdict(), one.changed(), one.settingsRecorded()));
            assertThrows(IllegalArgumentException.class, () -> owner.replayDecisions(-1, null, null, null, null));
        } finally {
            server.destroyForcibly().waitFor();
        }
    }

    @Test
    void treeAndCompactAgainstTheServer() throws Exception {
        assumeTrue(Files.exists(BINARY), "cargo build --bin amthe_parser requis");
        Path dir = Files.createTempDirectory("amthe_java_tree_");
        int port = freePort();
        Process server = start(dir, port);
        try {
            Agent owner = agent(dir, "owner_ops", port), src = agent(dir, "shared_src", port), relay = agent(dir, "bot_relay", port);
            assertTrue(owner.register());
            assertTrue(src.register());
            assertTrue(relay.register());
            // Tree: the source commits, a relay sends it, a changed copy is refused, it reads back the same.
            Object doc = Tree.parseJson("{\"client\":\"c_7\",\"orders\":[{\"id\":\"o1\",\"total\":80.5,\"lines\":[{\"item\":\"gpu\",\"qty\":2},{\"item\":\"lic\",\"qty\":1}]}]}");
            String tid = "tree_java_1";
            String salt = src.commitTree(doc, tid);
            Response ok = (Response) relay.sendTree("server", doc, tid, src.name, salt)[1];
            assertFalse("tree_rejected".equals(ok.intent.get("purpose")), ok.raw);
            Object changed = Tree.parseJson("{\"client\":\"c_7\",\"orders\":[{\"id\":\"o1\",\"total\":8,\"lines\":[{\"item\":\"gpu\",\"qty\":2},{\"item\":\"lic\",\"qty\":1}]}]}");
            Response bad = (Response) relay.sendTree("server", changed, tid, src.name, salt)[1];
            assertEquals("tree_rejected", bad.intent.get("purpose"), bad.raw);
            assertEquals(Tree.pyJson(doc), Tree.pyJson(relay.fetchTree(tid, src.name)));
            // Compact: rules written in compact Amthe, applied, policy read back in symbols.
            Response r = owner.sendCompact("server", "bot_relay !wipe_db \"production\"\nbot_relay ?refund_order <=100");
            assertFalse("error".equals(r.meta.get("status")), r.raw);
            String text = relay.policyText("symboles");
            assertTrue(text.contains("!wipe_db \"production\""), text);
            assertTrue(text.contains("?refund_order <=100"), text);
            assertThrows(ActionDenied.class, () -> relay.authorize("wipe_db"));
            relay.authorize("refund_order", new Agent.Options().amount("50"));
            assertThrows(ActionDenied.class, () -> relay.authorize("refund_order", new Agent.Options().amount("500")));
        } finally {
            server.destroyForcibly().waitFor();
        }
    }

    static String denied(ThrowingRunnable r) {
        try {
            r.run();
            return "ok";
        } catch (ActionDenied e) {
            return e.reason;
        } catch (ControlDenied e) {
            return e.reason;
        } catch (Exception e) {
            return e.toString();
        }
    }

    interface ThrowingRunnable {
        void run() throws Exception;
    }

    @Test
    void approvalsMandatesStopAndRevocation() throws Exception {
        assumeTrue(Files.exists(BINARY), "cargo build --bin amthe_parser requis");
        Path dir = Files.createTempDirectory("amthe_java_ctl_");
        int port = freePort();
        Process server = start(dir, port, "AMTHE_APPROVERS=human_*", "AMTHE_APPROVAL_ACTIONS=wipe_*");
        try {
            Agent owner = agent(dir, "owner_ops", port), bot = agent(dir, "bot_ctl", port), other = agent(dir, "bot_other", port);
            Agent human = agent(dir, "human_ann", port), helper = agent(dir, "bot_helper", port);
            for (Agent a : List.of(owner, bot, other, human, helper)) assertTrue(a.register());
            List<Map<String, String>> rules = new ArrayList<>();
            for (String who : List.of("bot_ctl", "bot_other")) {
                for (String act : List.of("refund_order", "read_logs", "wipe_cache", "export_report")) {
                    rules.add(Map.of("type", "PERFORM", "subject", who, "object", act, "modality", "MAY"));
                }
            }
            rules.add(Map.of("type", "PERFORM", "subject", "bot_helper", "object", "export_report", "modality", "MAY"));
            assertFalse("error".equals(owner.sendRelations(rules).meta.get("status")));

            // Human approval: required, listed, approved by an approver only, then the token is given.
            ActionDenied d = assertThrows(ActionDenied.class, () -> bot.authorize("wipe_cache"));
            assertEquals("approval_required", d.reason);
            String id = d.approvalId;
            assertTrue(human.pendingApprovals().stream().anyMatch(a -> id.equals(a.get("approval_id"))));
            assertEquals("not_authorized", denied(() -> bot.approve(id, "self")));
            human.approve(id, "ok");
            bot.authorize("wipe_cache", new Agent.Options().approvalId(id));

            // Mandate: a narrower delegation, its amount, then revoked.
            String mid = bot.grantMandate("bot_helper", List.of("export_report"), new Agent.MandateOptions().maxAmount("10").uses(2));
            Token tok = helper.authorize("export_report", new Agent.Options().amount("5").mandate(mid));
            assertEquals(mid, tok.mandate);
            assertEquals("bot_ctl", tok.onBehalfOf);
            assertEquals("mandate_amount", denied(() -> helper.authorize("export_report", new Agent.Options().amount("50").mandate(mid))));
            bot.revokeMandate(mid);
            assertEquals("mandate_revoked", denied(() -> helper.authorize("export_report", new Agent.Options().amount("5").mandate(mid))));

            // Emergency stop on one action pattern, lifted only by a policy author.
            owner.emergencyStop("action:refund_*", true, "fraude");
            assertEquals("emergency_stop", denied(() -> bot.authorize("refund_order", new Agent.Options().amount("5"))));
            bot.authorize("read_logs");
            assertEquals("not_authorized", denied(() -> bot.emergencyStop("action:refund_*", false, null)));
            owner.emergencyStop("action:refund_*", false, null);
            bot.authorize("refund_order", new Agent.Options().amount("5"));

            // A stolen key revoked by a policy author, without touching another agent.
            assertEquals("not_authorized", denied(() -> bot.revokeKey("bot_other", null, null)));
            assertEquals(bot.publicKey, owner.revokeKey("bot_ctl", null, "volee").get("public_key"));
            assertEquals("key_revoked", denied(() -> bot.authorize("read_logs")));
            other.authorize("read_logs");
        } finally {
            server.destroyForcibly().waitFor();
        }
    }
}
