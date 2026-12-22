// SPDX-License-Identifier: Apache-2.0
package amthe;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.attribute.PosixFilePermissions;
import java.security.PrivateKey;
import java.security.SecureRandom;
import java.util.ArrayList;
import java.util.Base64;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import javax.net.ssl.SNIHostName;
import javax.net.ssl.SSLContext;
import javax.net.ssl.SSLParameters;
import javax.net.ssl.SSLSocket;

/** A registered AMTHE agent with its own Ed25519 key. */
public final class Agent {
    public final String name;
    public final String publicKey;
    public String host;
    public int port;
    public int timeoutMs = 30000;
    /** The last policy_seq sent, shared with the Python, TypeScript and Go SDKs: the key file without .key, plus .seq. */
    public Path seqFile;
    private final PrivateKey key;

    /** Optional parts of an action_request. */
    public static final class Options {
        public String amount, approvalId, mandate;
        /** Bind the token to this agent's key: present prove(token, body). Defaults to AMTHE_BIND_TOKENS. */
        public boolean bindKey = Guard.envFlag("AMTHE_BIND_TOKENS", false);
        public boolean bindPolicy;
        public Object args;
        public boolean hasArgs;

        public Options amount(String a) { amount = a; return this; }
        public Options args(Object a) { args = a; hasArgs = true; return this; }
        public Options bindKey(boolean b) { bindKey = b; return this; }
        public Options mandate(String m) { mandate = m; return this; }
        public Options approvalId(String id) { approvalId = id; return this; }
        public Options bindPolicy(boolean b) { bindPolicy = b; return this; }
        /** The same token as an OAuth access JWT too, for {@code audience} (spec 7.12). */
        public boolean jwt;
        public String audience, resource, requestId;
        public Options resource(String r) { resource = r; return this; }
        /** Replaces the random request id (idempotent retries). */
        public Options requestId(String id) { requestId = id; return this; }
    }

    /** ~/.amthe/agent_<name>.key, shared with the Python, TypeScript and Go SDKs. */
    public static Path defaultKeyFile(String name) {
        return Path.of(System.getProperty("user.home"), ".amthe", "agent_" + name + ".key");
    }

    /**
     * Reads the agent's key from keyFile (null: the default file): the raw 32 bytes, or an encrypted
     * PEM key read with AMTHE_KEY_PASSPHRASE (or AMTHE_KEY_PASSPHRASE_FILE), as in the other SDKs. A
     * missing file is created with mode 0600, encrypted when a passphrase is set.
     */
    public Agent(String name, Path keyFile) throws IOException {
        Path file = keyFile != null ? keyFile : defaultKeyFile(name);
        byte[] seed;
        if (Files.exists(file)) {
            seed = KeyFile.read(file);
            try {
                if (!Files.getPosixFilePermissions(file).equals(PosixFilePermissions.fromString("rw-------"))) {
                    Files.setPosixFilePermissions(file, PosixFilePermissions.fromString("rw-------"));
                }
            } catch (UnsupportedOperationException e) {
                // systeme sans droits POSIX
            }
        } else {
            seed = new byte[32];
            new SecureRandom().nextBytes(seed);
            byte[] data = KeyFile.encode(seed);
            Files.createDirectories(file.getParent());
            try {
                Files.setPosixFilePermissions(file.getParent(), PosixFilePermissions.fromString("rwx------"));
                Files.createFile(file, PosixFilePermissions.asFileAttribute(PosixFilePermissions.fromString("rw-------")));
            } catch (UnsupportedOperationException e) {
                Files.createFile(file);
            }
            Files.write(file, data);
        }
        this.name = name;
        this.seqFile = file.resolveSibling(file.getFileName().toString().replaceAll("\\.key$", "") + ".seq");
        this.key = Signing.privateKeyFromSeed(seed);
        this.publicKey = Signing.publicHexFromSeed(seed);
        String h = System.getenv("AMTHE_HOST");
        this.host = h != null && !h.isEmpty() ? h : "127.0.0.1";
        String p = System.getenv("AMTHE_PORT");
        this.port = p != null && !p.isEmpty() ? Integer.parseInt(p) : 5050;
    }

    private static String newId() {
        byte[] b = new byte[16];
        new SecureRandom().nextBytes(b);
        return HexFormat.of().formatHex(b);
    }

    /** A setting from the Java system property (e.g. -DAMTHE_TLS_CA_PATH=...) or else the environment. */
    static String setting(String name) {
        String v = System.getProperty(name);
        return v != null ? v : System.getenv(name);
    }

    /** Starts a daemon thread (the cut at a deadline). */
    private static Thread daemon(Runnable r) {
        Thread t = new Thread(r, "amthe-deadline");
        t.setDaemon(true);
        t.start();
        return t;
    }

    private static Socket open(String host, int port, int timeoutMs) throws Exception {
        Socket plain = new Socket();
        plain.connect(new InetSocketAddress(host, port), timeoutMs);
        plain.setSoTimeout(timeoutMs);
        // TLS, as in the other SDKs: AMTHE_TLS_CA_PATH, AMTHE_TLS_SERVER_NAME (localhost) and, for
        // mutual TLS, AMTHE_TLS_CLIENT_CERT_PATH / AMTHE_TLS_CLIENT_KEY_PATH (see Tls).
        SSLContext ctx;
        try {
            ctx = Tls.context();
        } catch (Exception e) {
            plain.close();
            throw e;
        }
        if (ctx == null) return plain;
        String serverName = setting("AMTHE_TLS_SERVER_NAME");
        if (serverName == null || serverName.isEmpty()) serverName = "localhost";
        SSLSocket s = (SSLSocket) ctx.getSocketFactory().createSocket(plain, serverName, port, true);
        SSLParameters params = s.getSSLParameters();
        params.setEndpointIdentificationAlgorithm("HTTPS");
        params.setServerNames(List.of(new SNIHostName(serverName)));
        params.setProtocols(new String[] {"TLSv1.3", "TLSv1.2"});
        s.setSSLParameters(params);
        // The handshake too is bounded as a whole (2026-12-22): a fake server
        // could send its handshake one byte at a time, each read within soTimeout.
        java.util.concurrent.atomic.AtomicBoolean done = new java.util.concurrent.atomic.AtomicBoolean();
        Thread cut = daemon(() -> {
            try {
                Thread.sleep(timeoutMs);
                if (!done.get()) plain.close();
            } catch (InterruptedException | IOException finished) {
                // handshake finished in time, or socket already closed
            }
        });
        try {
            s.startHandshake();
        } catch (Exception e) {
            s.close();
            throw e;
        } finally {
            done.set(true);
            cut.interrupt();
        }
        return s;
    }

    /** Sends AMTHE text and returns the answer up to ---END---. */
    public static String sendRaw(String text, String host, int port, int timeoutMs) throws Exception {
        return sendRaw(text, host, port, timeoutMs, MAX_RESPONSE_BYTES);
    }

    /** Bound on a server response (2026-12-22, red team): before, a hostile or impersonated server
     *  could stream without the end marker forever (the timeout applied to each read, not to the
     *  exchange), and every chunk decoded the whole buffer again. */
    public static final int MAX_RESPONSE_BYTES = 32 << 20;

    /** Sends text and reads the response up to "---END---", in timeoutMs for the WHOLE exchange
     *  and at most maxBytes; IOException otherwise. */
    public static String sendRaw(String text, String host, int port, int timeoutMs, int maxBytes) throws Exception {
        long deadline = System.nanoTime() + timeoutMs * 1_000_000L;
        try (Socket s = open(host, port, timeoutMs)) {
            // At the deadline the connection is closed whatever happens: under
            // TLS one read can wait on the socket several times for a single
            // record, which a fake server would send one byte at a time.
            Thread cut = daemon(() -> {
                try {
                    long ms = (deadline - System.nanoTime()) / 1_000_000L;
                    if (ms > 0) Thread.sleep(ms);
                    s.close();
                } catch (InterruptedException | IOException done) {
                    // finished in time, or already closed
                }
            });
            try {
                return readAnswer(s, text, deadline, maxBytes);
            } finally {
                cut.interrupt();
            }
        }
    }

    private static String readAnswer(Socket s, String text, long deadline, int maxBytes) throws Exception {
        byte[] end = "---END---".getBytes(StandardCharsets.UTF_8);
        OutputStream out = s.getOutputStream();
        out.write(text.getBytes(StandardCharsets.UTF_8));
        out.flush();
        InputStream in = s.getInputStream();
        ByteArrayOutputStream buf = new ByteArrayOutputStream();
        byte[] chunk = new byte[16384];
        byte[] tail = new byte[0];
        while (true) {
            long left = (deadline - System.nanoTime()) / 1_000_000L;
            if (left <= 0) throw new java.net.SocketTimeoutException("pas de ---END--- dans le delai");
            s.setSoTimeout((int) Math.max(1, left));
            int n = in.read(chunk);
            if (n < 0) throw new IOException("connexion fermee sans ---END---");
            // Look for the marker in the new bytes only, plus the few before them.
            byte[] window = new byte[tail.length + n];
            System.arraycopy(tail, 0, window, 0, tail.length);
            System.arraycopy(chunk, 0, window, tail.length, n);
            buf.write(chunk, 0, n);
            if (contains(window, 0, end)) return buf.toString(StandardCharsets.UTF_8);
            tail = java.util.Arrays.copyOfRange(window, Math.max(0, window.length - end.length + 1), window.length);
            if (buf.size() > maxBytes) throw new IOException("reponse de plus de " + maxBytes + " octets sans ---END---");
        }
    }

    private static boolean contains(byte[] b, int from, byte[] needle) {
        outer:
        for (int i = from; i + needle.length <= b.length; i++) {
            for (int j = 0; j < needle.length; j++) if (b[i + j] != needle[j]) continue outer;
            return true;
        }
        return false;
    }

    /** Signed message: signs exactly what is sent. */
    public Message message(String purpose, List<Map<String, String>> relations, Map<String, String> intent) {
        Message m = new Message();
        m.meta.put("encoder", "amthe-java");
        m.meta.put("produced_by", "amthe-java");
        m.meta.put("public_key", publicKey);
        m.intent.put("purpose", purpose);
        m.intent.put("sender", name);
        m.intent.put("receiver", "server");
        if (intent != null) m.intent.putAll(intent);
        if (!m.intent.containsKey("request_id") && !m.intent.containsKey("msg_id")) m.intent.put("msg_id", newId());
        if (relations != null) m.relations.addAll(relations);
        m.intent.put("signature", Signing.signMessage(m, key));
        return m;
    }

    public Response send(String purpose, List<Map<String, String>> relations, Map<String, String> intent) throws Exception {
        return new Response(sendRaw(Wire.render(message(purpose, relations, intent)), host, port, timeoutMs));
    }

    /** Self-signed agent_register; true if accepted. */
    public boolean register() throws Exception {
        Map<String, String> in = new LinkedHashMap<>();
        in.put("name", name);
        in.put("capabilities", "communication");
        return "agent_register_ack".equals(send("agent_register", null, in).intent.get("purpose"));
    }

    public Response sendRelations(List<Map<String, String>> relations) throws Exception {
        return send("inform", relations, null);
    }

    /** Asks the server, BEFORE acting, whether action is allowed. */
    public Response requestAction(String action, Options o) throws Exception {
        if (o == null) o = new Options();
        Map<String, String> in = new LinkedHashMap<>();
        in.put("action", action);
        in.put("request_id", o.requestId != null ? o.requestId : newId());
        if (o.requestId != null) in.put("msg_id", newId());
        if (o.jwt) {
            in.put("jwt", "true");
            if (o.audience != null) in.put("audience", o.audience);
        }
        if (o.resource != null) in.put("resource", o.resource);
        if (o.amount != null) in.put("amount", o.amount);
        if (o.approvalId != null) in.put("approval_id", o.approvalId);
        if (o.bindKey) in.put("bind_key", "true");
        if (o.mandate != null) in.put("mandate", o.mandate);
        if (o.bindPolicy) in.put("bind_policy", "true");
        if (o.hasArgs) {
            byte[] c = Json.canonicalArgs(o.args);
            in.put("args_sha256", Json.sha256Hex(c));
            if (c.length <= 16384) in.put("args_b64", Base64.getUrlEncoder().withoutPadding().encodeToString(c));
        }
        return send("action_request", null, in);
    }

    /** The token signed by the server; throws ActionDenied otherwise. */
    public Token authorize(String action, Options o) throws Exception {
        Response r = requestAction(action, o);
        // The void allows nothing: "allowed" without its signed token is not allowed.
        Token t = "allowed".equals(r.intent.get("decision")) && r.intent.get("authorization") != null ? Token.fromFields(r.intent) : null;
        if (t == null) {
            String reason = r.intent.getOrDefault("reason", r.intent.getOrDefault("purpose", "refuse"));
            throw new ActionDenied(action, reason, r.intent.get("rule"), r.intent.get("rule_text"), r.intent.get("approval_id"), r);
        }
        return t;
    }

    public Token authorize(String action) throws Exception {
        return authorize(action, new Options());
    }

    /** Proof of possession of a bound token over the exact request body (amthe-proof-v2). */
    public String prove(Token t, byte[] body) {
        return Signing.sign(t.proofMessage(body), key);
    }

    /**
     * The signed policy bundle of this agent (or of {@code forAgent}, if the server allows it), for
     * {@link LocalPolicy#load}: {@code {bundle, signature}}.
     */
    public String[] policyBundle(String forAgent) throws Exception {
        Map<String, String> intent = new java.util.LinkedHashMap<>();
        intent.put("request_id", newId());
        if (forAgent != null && !forAgent.isEmpty()) intent.put("agent", forAgent);
        Response r = send("policy_bundle", null, intent);
        String b = r.intent.get("bundle");
        if (!"policy_bundle".equals(r.intent.get("purpose")) || b == null || b.isEmpty()) {
            throw new IllegalStateException("policy_bundle refuse : " + r.intent.getOrDefault("reason", r.intent.get("purpose")));
        }
        return new String[] {b, r.intent.getOrDefault("bundle_sig", "")};
    }

    /**
     * Answer of {@link #replayDecision} (spec 8.2.1). {@code recorded}, {@code then} and
     * {@code today}: allowed, reason, rule, rule_text, conflict, superseded, policy_hash.
     * {@code changed}: rules, settings, both or none; {@code settingsRecorded}: "true" when the
     * settings of that moment were recorded.
     */
    public record DecisionReplay(
            String verdict,
            String why,
            String seq,
            String auditHash,
            String agent,
            String action,
            String amount,
            String at,
            String changed,
            String settingsRecorded,
            Map<String, String> recorded,
            Map<String, String> then,
            Map<String, String> today) {}

    /** One decision of a batch replay ({@link #replayDecisions}); recorded, then, today: allowed or denied. */
    public record ReplayedDecision(
            String seq, String auditHash, String agent, String action, String amount, String at,
            String verdict, String why, String changed, String recorded, String then, String today,
            String todayReason, String todayRuleText) {}

    /** Answer of {@link #replayDecisions}; {@code nextSeq} is null when the range is done. */
    public record DecisionsReplayed(int scanned, int shown, Long nextSeq, List<ReplayedDecision> decisions) {}

    /**
     * Replays every action request from audit link {@code fromSeq} (spec 8.2.1, batch form): each is
     * decided again with the policy before it and with today's. {@code toSeq}, {@code agent},
     * {@code verdict} may be null; {@code limit} null means 100 (the server caps it). Continue with
     * {@code nextSeq} while it is not null. An agent sees only its own decisions.
     */
    public DecisionsReplayed replayDecisions(long fromSeq, Long toSeq, String agent, String verdict, Integer limit) throws Exception {
        int lim = limit == null ? 100 : limit;
        if (fromSeq < 0 || lim < 0 || (toSeq != null && toSeq < 0)) {
            throw new IllegalArgumentException("fromSeq, toSeq and limit must be >= 0");
        }
        Map<String, String> intent = new java.util.LinkedHashMap<>();
        intent.put("request_id", newId());
        intent.put("from_seq", Long.toString(fromSeq));
        intent.put("limit", Integer.toString(lim));
        if (toSeq != null) intent.put("to_seq", Long.toString(toSeq));
        if (agent != null && !agent.isEmpty()) intent.put("agent", agent);
        if (verdict != null && !verdict.isEmpty()) intent.put("verdict", verdict);
        Response r = send("decision_replay", null, intent);
        if (!"decisions_replayed".equals(r.intent.get("purpose"))) {
            throw new ControlDenied("decision_replay", r.intent.getOrDefault("reason", r.intent.getOrDefault("purpose", "refuse")), r);
        }
        List<ReplayedDecision> out = new ArrayList<>();
        for (Wire.Block b : r.blocks) {
            if (!b.name().equals("DECISION")) continue;
            Map<String, String> f = b.fields();
            out.add(new ReplayedDecision(
                    f.getOrDefault("seq", ""), f.getOrDefault("audit_hash", ""), f.getOrDefault("agent", ""),
                    f.getOrDefault("action", ""), f.getOrDefault("amount", "none"), f.getOrDefault("at", ""),
                    f.getOrDefault("verdict", ""), f.getOrDefault("why", ""), f.getOrDefault("changed", ""),
                    f.getOrDefault("recorded", ""), f.getOrDefault("then", ""), f.getOrDefault("today", ""),
                    f.getOrDefault("today_reason", ""), f.get("today_rule_text")));
        }
        String next = r.intent.get("next_seq");
        return new DecisionsReplayed(
                Integer.parseInt(r.intent.getOrDefault("scanned", "0")),
                Integer.parseInt(r.intent.getOrDefault("shown", "0")),
                next == null || next.equals("none") ? null : Long.parseLong(next),
                List.copyOf(out));
    }

    /**
     * Decides an old action request again (audit link {@code seq}, or {@code auditHash} when seq
     * is null), once with the policy as it was before that link and once with today's: same
     * request, same moment, same totals. Nothing is stored. An author replays any decision; an
     * agent, its own. Verdict: agent_misbehaved, policy_changed, ambiguous, consistent,
     * outside_policy or not_reproduced.
     */
    public DecisionReplay replayDecision(Long seq, String auditHash) throws Exception {
        Map<String, String> intent = new java.util.LinkedHashMap<>();
        intent.put("request_id", newId());
        if (seq != null && seq >= 0 && auditHash == null) intent.put("seq", Long.toString(seq));
        else if (seq == null && auditHash != null && !auditHash.isEmpty()) intent.put("audit_hash", auditHash);
        else throw new IllegalArgumentException("give seq (>= 0) OR auditHash");
        Response r = send("decision_replay", null, intent);
        if (!"decision_replayed".equals(r.intent.get("purpose"))) {
            throw new ControlDenied("decision_replay", r.intent.getOrDefault("reason", r.intent.getOrDefault("purpose", "refuse")), r);
        }
        java.util.function.Function<String, Map<String, String>> when = w -> {
            Map<String, String> out = new java.util.LinkedHashMap<>();
            for (Wire.Block b : r.blocks) {
                if (b.name().equals("REPLAY") && w.equals(b.fields().get("when"))) {
                    out.putAll(b.fields());
                    out.remove("when");
                    break;
                }
            }
            return out;
        };
        Map<String, String> i = r.intent;
        return new DecisionReplay(
                i.getOrDefault("verdict", ""), i.getOrDefault("why", ""), i.getOrDefault("seq", ""),
                i.getOrDefault("audit_hash", ""), i.getOrDefault("agent", ""), i.getOrDefault("action", ""),
                i.getOrDefault("amount", "none"), i.getOrDefault("at", ""),
                i.getOrDefault("changed", "none"), i.getOrDefault("settings_recorded", "false"),
                when.apply("recorded"), when.apply("then"), when.apply("today"));
    }

    /** Effective policy (section 8): the POLICY_RULE blocks. */
    public List<Map<String, String>> policy() throws Exception {
        Response r = send("policy_query", null, Map.of("request_id", newId()));
        if (!"policy".equals(r.intent.get("purpose"))) {
            throw new IllegalStateException("policy_query refuse : " + r.intent.getOrDefault("reason", r.intent.get("purpose")));
        }
        List<Map<String, String>> rules = new ArrayList<>();
        for (Wire.Block b : r.blocks) if (b.name().equals("POLICY_RULE")) rules.add(b.fields());
        return rules;
    }

    // ---- trees and compact Amthe (2026-12-21) ----

    private Response sendTo(String receiver, List<Map<String, String>> rels) throws Exception {
        Map<String, String> in = new LinkedHashMap<>();
        if (receiver != null && !receiver.isEmpty()) in.put("receiver", receiver);
        return send("inform", rels, in);
    }

    /** Sends a nested JSON document (see {@link Tree#toRelations}); returns {treeId, response}. treeId null picks a fresh one. */
    public Object[] sendTree(String receiver, Object tree, String treeId, String source, String nonce) throws Exception {
        String id = treeId != null ? treeId : "tree_" + newId().substring(0, 12);
        return new Object[] {id, sendTo(receiver, Tree.toRelations(tree, id, source, nonce))};
    }

    /** The SOURCE commits to a tree (a signed hash, with a salt); returns the nonce the sender must pass. */
    public String commitTree(Object tree, String treeId) throws Exception {
        byte[] b = new byte[16];
        new java.security.SecureRandom().nextBytes(b);
        String nonce = java.util.HexFormat.of().formatHex(b);
        String digest = Tree.hash(Tree.toRelations(tree, treeId, name, nonce), treeId);
        Map<String, String> rel = new LinkedHashMap<>();
        rel.put("type", "tree_commit");
        rel.put("subject", treeId);
        rel.put("object", digest);
        Response r = sendRelations(List.of(rel));
        if ("error".equals(r.meta.get("status"))) throw new IllegalStateException("tree_commit refuse : " + r.raw);
        return nonce;
    }

    /** Reads a tree back (its last version, or the one that claims {@code source}, if not null). */
    public Object fetchTree(String treeId, String source) throws Exception {
        Map<String, String> in = new LinkedHashMap<>();
        in.put("tree", treeId);
        in.put("request_id", newId());
        if (source != null && !source.isEmpty()) in.put("source", source);
        Response r = send("tree_query", null, in);
        if (!"tree".equals(r.intent.get("purpose"))) {
            throw new IllegalStateException("arbre refuse : " + r.intent.getOrDefault("reason", r.intent.get("purpose")));
        }
        List<Map<String, String>> rels = new ArrayList<>();
        for (Wire.Block b : r.blocks) if (b.name().equals("RELATION")) rels.add(b.fields());
        return Tree.fromRelations(rels, treeId);
    }

    /** The effective policy as {@link Compact#policyToCompact} and {@link Compact#policyToSymbols} read it. */
    public Compact.PolicyView policyView() throws Exception {
        Response r = send("policy_query", null, Map.of("request_id", newId()));
        if (!"policy".equals(r.intent.get("purpose"))) {
            throw new IllegalStateException("policy_query refuse : " + r.intent.getOrDefault("reason", r.intent.get("purpose")));
        }
        Compact.PolicyView v = new Compact.PolicyView();
        v.defaultDecision = r.intent.getOrDefault("default", "allow");
        for (Wire.Block b : r.blocks) {
            if (b.name().equals("POLICY_IGNORED")) v.ignored.add(b.fields());
            if (!b.name().equals("POLICY_RULE")) continue;
            Map<String, String> e = new LinkedHashMap<>(b.fields());
            String d = e.remove("decision");
            ("required".equals(d) ? v.required : "permitted".equals(d) ? v.permitted : v.forbidden).add(e);
        }
        return v;
    }

    /** The effective policy written for a model: "compact", or "symboles" (the shortest, and the default). */
    public String policyText(String fmt) throws Exception {
        Compact.PolicyView v = policyView();
        return "compact".equals(fmt) ? Compact.policyToCompact(v) : Compact.policyToSymbols(v);
    }

    /** Relations written in compact Amthe (by a model), read back without guessing, signed and sent. */
    public Response sendCompact(String receiver, String text) throws Exception {
        return sendTo(receiver, Compact.decode(text));
    }

    // ---- approvals, mandates, revocation, emergency stop (2026-12-21) ----

    /** A strictly increasing policy_seq, shared with the other SDKs through the same file. */
    private synchronized String nextSeq() throws IOException {
        java.math.BigInteger last = java.math.BigInteger.ZERO;
        if (Files.exists(seqFile)) {
            String t = Files.readString(seqFile).strip();
            if (t.matches("\\d+")) last = new java.math.BigInteger(t);
        }
        java.math.BigInteger now = java.math.BigInteger.valueOf(System.currentTimeMillis()).multiply(java.math.BigInteger.valueOf(1000));
        java.math.BigInteger seq = now.compareTo(last) > 0 ? now : last.add(java.math.BigInteger.ONE);
        if (seqFile.getParent() != null) Files.createDirectories(seqFile.getParent());
        Files.writeString(seqFile, seq.toString());
        return seq.toString();
    }

    private static final Map<String, String> CONTROL_DONE = Map.of("key_revoke", "key_revoked", "key_enroll", "key_enrolled",
            "emergency_stop", "emergency_stop_set", "approval_decision", "approval_recorded", "mandate_grant", "mandate_recorded",
            "mandate_revoke", "mandate_revoked", "agent_sponsor", "agent_sponsored", "execution_receipt", "execution_recorded",
            "ledger_entry", "ledger_recorded", "evidence", "evidence_recorded");

    /** A signed control request; null values are left out. */
    private Map<String, String> control(String purpose, String... kv) throws Exception {
        Map<String, String> in = new LinkedHashMap<>();
        in.put("policy_seq", nextSeq());
        for (int i = 0; i + 1 < kv.length; i += 2) if (kv[i + 1] != null) in.put(kv[i], kv[i + 1]);
        Response r = send(purpose, null, in);
        if (!CONTROL_DONE.get(purpose).equals(r.intent.get("purpose"))) {
            throw new ControlDenied(purpose, r.intent.getOrDefault("reason", r.intent.getOrDefault("purpose", "refuse")), r);
        }
        return r.intent;
    }

    /**
     * Execution receipt (spec 7.11), by the system that EXECUTED the action (a gate, a proxy, named
     * in AMTHE_EXECUTORS), never the agent itself. {@code status}: ok, failed or unknown; of
     * {@code result} (may be null) only the sha256 is sent. With {@code serverKey} (may be null),
     * the server's signature on the receipt is checked. Throws ControlDenied when refused.
     */
    public Map<String, String> reportExecution(String auditHash, String status, Object result, String detail, String serverKey)
            throws Exception {
        Map<String, String> out = control("execution_receipt", "audit_hash", auditHash, "status", status, "detail", detail,
            "result_sha256", result == null ? null : Receipts.resultSha256(result));
        if (serverKey != null) Receipts.verifyExecutionReceipt(out, serverKey);
        return out;
    }

    /**
     * Ledger entry (docs/GRAND_LIVRE_SPEC.md), by a source named in AMTHE_LEDGER_SOURCES (the
     * bank's webhook relay), never the agent or the executor. {@code auditHash}: the token the
     * payment carried (null: verdict ghost). {@code status}: settled, failed or reversed. {@code payee}
     * is compared with the token's argument {@code payeeArg} ("payee" if null). Every optional part
     * may be null. Returns the signed verdict ({@code verdict}).
     */
    public Map<String, String> reportLedger(String ledgerRef, String action, String status, String auditHash, String amount,
            String currency, String payeeArg, String payee, String serverKey) throws Exception {
        String pa = null, pb = null;
        if (payee != null) {
            pa = payeeArg != null ? payeeArg : "payee";
            pb = Base64.getUrlEncoder().withoutPadding().encodeToString(payee.getBytes(java.nio.charset.StandardCharsets.UTF_8));
        }
        Map<String, String> out = control("ledger_entry", "ledger_ref", ledgerRef, "action", action, "status", status,
            "audit_hash", auditHash, "amount", amount == null ? null : Receipts.ledgerAmount(amount), "currency", currency,
            "payee_arg", pa, "payee_b64", pb);
        if (serverKey != null) Receipts.verifyLedgerEntry(out, serverKey);
        return out;
    }

    /**
     * Evidence of {@code kind} and {@code evidenceId}, from a source named in AMTHE_EVIDENCE_SOURCES.
     * The server then requires it before any action listed in AMTHE_EVIDENCE_REQUIRED.
     */
    public Map<String, String> submitEvidence(String kind, String evidenceId, Map<String, ?> fields, String status, String reason)
            throws Exception {
        byte[] c = Json.canonicalArgs(fields == null ? Map.of() : fields);
        return control("evidence", "kind", kind, "evidence_id", evidenceId, "status", status == null ? "valid" : status,
            "reason", reason, "fields_b64", Base64.getUrlEncoder().withoutPadding().encodeToString(c));
    }

    /** Cancels evidence: no payment passes with it any more. */
    public Map<String, String> voidEvidence(String kind, String evidenceId, String reason) throws Exception {
        return submitEvidence(kind, evidenceId, null, "void", reason == null ? "void" : reason);
    }

    /**
     * Execution status signed by the server: pending (token issued, no receipt), ok, failed or
     * unknown. By token audit hash, or (auditHash null) by request id for one's own requests. With
     * {@code serverKey}, the signature and the nonce are checked.
     */
    public Map<String, String> executionStatus(String auditHash, String requestId, String serverKey) throws Exception {
        byte[] nb = new byte[16];
        new java.security.SecureRandom().nextBytes(nb);
        String nonce = java.util.HexFormat.of().formatHex(nb);
        Map<String, String> in = new LinkedHashMap<>();
        in.put("nonce", nonce);
        if (auditHash != null) in.put("audit_hash", auditHash);
        else if (requestId != null) in.put("request_id", requestId);
        else throw new IllegalArgumentException("auditHash ou requestId");
        Response r = send("execution_status", null, in);
        Map<String, String> f = r.intent;
        if (!"execution_status".equals(f.get("purpose"))) {
            throw new ControlDenied("execution_status", f.getOrDefault("reason", f.getOrDefault("purpose", "?")), r);
        }
        if (serverKey != null) {
            if (!nonce.equals(f.get("nonce"))) throw new ControlDenied("execution_status", "bad_nonce", r);
            StringBuilder m = new StringBuilder("amthe-execution-status-v1\naudit_hash=").append(f.get("audit_hash"))
                .append("\nagent=").append(f.get("agent")).append("\naction=").append(f.get("action")).append("\nstatus=").append(f.get("status"));
            if (f.containsKey("executor")) {
                m.append("\nexecutor=").append(f.get("executor")).append("\nrecorded_at=").append(f.get("recorded_at"))
                    .append("\nreceipt_hash=").append(f.get("receipt_hash"));
            }
            if (f.containsKey("ledger")) m.append("\nledger=").append(f.get("ledger"));
            m.append("\nnonce=").append(nonce).append("\nchecked_at=").append(f.get("checked_at"));
            if (!Signing.verifyHex(m.toString().getBytes(java.nio.charset.StandardCharsets.UTF_8), f.get("signature"), serverKey.strip())) {
                throw new ControlDenied("execution_status", "bad_server_signature", r);
            }
        }
        return f;
    }

    /** A token and its OAuth access JWT. */
    public record OAuthGrant(Token token, String accessToken) {}

    /**
     * The AMTHE token AND an OAuth access JWT (spec 7.12) for an API that can only check a JWT. The
     * JWT is signed by the server key (EdDSA), for {@code audience}, with authorization_details
     * (RFC 9396). Check it with {@link OAuth#verifyAmtheAccessToken}. Throws ActionDenied if refused.
     */
    public OAuthGrant authorizeOAuth(String action, String audience, Options o) throws Exception {
        if (o == null) o = new Options();
        o.jwt = true;
        o.audience = audience;
        Response r = requestAction(action, o);
        Token t = "allowed".equals(r.intent.get("decision")) && r.intent.get("authorization") != null ? Token.fromFields(r.intent) : null;
        String jwt = r.intent.get("access_token");
        if (t == null || jwt == null) {
            throw new ActionDenied(action, r.intent.getOrDefault("reason", r.intent.getOrDefault("purpose", "refuse")),
                r.intent.get("rule"), r.intent.get("rule_text"), r.intent.get("approval_id"), r);
        }
        return new OAuthGrant(t, jwt);
    }

    /** The text of a policy receipt the server signs (control spec v1, section 6.4). */
    public static byte[] receiptMessage(String sender, String policySeq, String requestHash, String auditHash) {
        return ("amthe-receipt-v1\nsender=" + sender + "\npolicy_seq=" + policySeq + "\nrequest_hash=" + requestHash
            + "\naudit_hash=" + auditHash).getBytes(StandardCharsets.UTF_8);
    }

    /** The receipt of {@code r} if it is valid for the message {@code m} under the server key, or null. */
    public static Map<String, String> verifyReceipt(Response r, Message m, String serverPublicKeyHex) {
        Map<String, String> rc = Wire.first(r.blocks, "RECEIPT");
        String want = "sha256:" + Json.sha256Hex(Signing.signingBytes(m));
        if (rc.get("signature") == null || !java.util.Objects.equals(rc.get("sender"), m.intent.get("sender"))
                || !java.util.Objects.equals(rc.get("policy_seq"), m.intent.get("policy_seq")) || !want.equals(rc.get("request_hash"))) {
            return null;
        }
        String ah = rc.get("audit_hash") == null ? "" : rc.get("audit_hash");
        return Signing.verifyHex(receiptMessage(rc.get("sender"), rc.get("policy_seq"), want, ah), rc.get("signature"),
            serverPublicKeyHex.strip()) ? rc : null;
    }

    /**
     * Publishes rules and CHECKS that they are in force (section 6.4): an increasing policy_seq,
     * then a receipt signed by the server for THIS exact message. Without a valid receipt, sends
     * again up to {@code attempts} times, then throws PolicyNotConfirmed. Returns the receipt. A
     * rule set that must come from two authors is published this way by each author.
     */
    public Map<String, String> publishPolicy(List<Map<String, String>> relations, String serverPublicKeyHex, int attempts)
            throws Exception {
        String reason = "aucun essai";
        Response lastResponse = null;
        for (int i = 0; i < Math.max(1, attempts); i++) {
            Map<String, String> in = new LinkedHashMap<>();
            in.put("policy_seq", nextSeq());
            Message m = message("inform", relations, in);
            Response r;
            try {
                r = new Response(sendRaw(Wire.render(m), host, port, timeoutMs));
            } catch (IOException e) {
                reason = "envoi impossible : " + e.getMessage();
                continue;
            }
            Map<String, String> rc = verifyReceipt(r, m, serverPublicKeyHex);
            if (rc != null) return rc;
            reason = "error".equals(r.meta.get("status")) ? r.intent.getOrDefault("purpose", "refuse") : "recu absent ou invalide";
            lastResponse = r;
        }
        throw new PolicyNotConfirmed(reason, lastResponse);
    }

    /** Approver: the requests waiting for a human decision. */
    public List<Map<String, String>> pendingApprovals() throws Exception {
        Response r = send("approval_list", null, Map.of("request_id", newId()));
        if (!"approvals".equals(r.intent.get("purpose"))) {
            throw new ControlDenied("approval_list", r.intent.getOrDefault("reason", r.intent.getOrDefault("purpose", "refuse")), r);
        }
        List<Map<String, String>> out = new ArrayList<>();
        for (Wire.Block b : r.blocks) if (b.name().equals("APPROVAL")) out.add(b.fields());
        return out;
    }

    /** Approver: a signed approval, for one request, once. */
    public Map<String, String> approve(String approvalId, String reason) throws Exception {
        return control("approval_decision", "approval_id", approvalId, "decision", "approve", "reason", reason);
    }

    /** Approver: a signed refusal. */
    public Map<String, String> reject(String approvalId, String reason) throws Exception {
        return control("approval_decision", "approval_id", approvalId, "decision", "reject", "reason", reason);
    }

    /** What a mandate allows beyond its holder and actions. Unset parts are left out; it expires in one hour by default. */
    public static final class MandateOptions {
        public long expiresInSecs = 3600;
        public String maxAmount, parent, text, id;
        public Integer uses;
        public Object args;
        public boolean hasArgs;

        public MandateOptions expiresIn(long secs) { expiresInSecs = secs; return this; }
        public MandateOptions maxAmount(String a) { maxAmount = a; return this; }
        public MandateOptions uses(int n) { uses = n; return this; }
        public MandateOptions parent(String p) { parent = p; return this; }
        public MandateOptions args(Object a) { args = a; hasArgs = true; return this; }
        public MandateOptions text(String t) { text = t; return this; }
        public MandateOptions id(String i) { id = i; return this; }
    }

    /**
     * A signed mandate (spec 7.9): a human intention (AMTHE_PRINCIPALS) or a narrower delegation. Returns
     * its id, to cite with {@code new Options().mandate(id)}.
     */
    public String grantMandate(String holder, List<String> actions, MandateOptions o) throws Exception {
        if (o == null) o = new MandateOptions();
        String id = o.id != null ? o.id : "m" + newId();
        String argsSha = o.hasArgs ? Json.sha256Hex(Json.canonicalArgs(o.args)) : null;
        String textSha = o.text != null ? Json.sha256Hex(o.text.getBytes(StandardCharsets.UTF_8)) : null;
        control("mandate_grant", "mandate_id", id, "holder", holder, "actions", String.join("|", actions),
                "expires_at", String.valueOf(System.currentTimeMillis() / 1000 + o.expiresInSecs), "max_amount", o.maxAmount,
                "uses", o.uses == null ? null : String.valueOf(o.uses), "parent", o.parent, "args_sha256", argsSha, "text_sha256", textSha);
        return id;
    }

    public Map<String, String> revokeMandate(String mandateId) throws Exception {
        return control("mandate_revoke", "mandate_id", mandateId);
    }

    /** Vouches for {@code agent} for {@code days} days (null: the server's default). */
    public Map<String, String> sponsor(String agent, Integer days) throws Exception {
        return control("agent_sponsor", "agent", agent, "days", days == null ? null : String.valueOf(days));
    }

    /** Revokes a key for good: by default this agent's own. A policy author can revoke any agent's key. */
    public Map<String, String> revokeKey(String agent, String publicKey, String reason) throws Exception {
        return control("key_revoke", "agent", agent, "public_key", publicKey, "reason", reason);
    }

    /** Policy author: lets {@code agent}, whose key is revoked, register again with {@code publicKey}. */
    public Map<String, String> enrollKey(String agent, String publicKey) throws Exception {
        return control("key_enroll", "agent", agent, "public_key", publicKey);
    }

    /** Policy author: stops (on) or restarts (off) actions; scope "all", "agent:<name>" or "action:<pattern>". */
    public Map<String, String> emergencyStop(String scope, boolean on, String reason) throws Exception {
        return control("emergency_stop", "scope", scope == null ? "all" : scope, "state", on ? "on" : "off", "reason", reason);
    }
}
