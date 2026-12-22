// SPDX-License-Identifier: Apache-2.0
package amthe;

import java.nio.charset.StandardCharsets;
import java.security.SecureRandom;
import java.util.HashMap;
import java.util.HexFormat;
import java.util.Map;
import java.util.concurrent.Callable;
import java.util.function.DoubleSupplier;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** Checks tokens in the system that executes, with the server public key obtained OUT OF BAND. */
public final class Guard {
    /** The call about to run. A null field is absent. */
    public static final class Call {
        public String agent, amount, proof;
        public byte[] body = new byte[0];
        /** The exact arguments about to run (Map, List, String, numbers, Boolean); required when the token binds them. */
        public Object args;
        public boolean hasArgs;
        /** Argument name -> resolver (2026-12-13): checked against {@code $resolved} after the token is consumed. */
        public Map<String, Snapshot.Resolver> resolvers;

        public Call agent(String a) { agent = a; return this; }
        public Call amount(String a) { amount = a; return this; }
        public Call proof(String p, byte[] b) { proof = p; body = b; return this; }
        public Call body(byte[] b) { body = b; return this; }
        /** The body of the call and the arguments read from it strictly ({@link Json#parseArgs(byte[])},
         *  2026-12-22): run the tool with {@code args}, the very object the guard hashed. */
        public Call argsFromBody(byte[] b) { body = b; args = Json.parseArgs(b); hasArgs = true; return this; }
        public Call args(Object a) { args = a; hasArgs = true; return this; }
        public Call resolvers(Map<String, Snapshot.Resolver> r) { resolvers = r; return this; }
    }

    private final java.util.List<String> keys;
    public double skew = 5;
    /** Refuse (expired) a token issued more than this many seconds ago, whatever its expiry (2026-12-19).
     *  Shortens the window in which an offline guard still accepts a token after a revocation or a stop.
     *  0: no limit (default). AMTHE_TOKEN_MAX_AGE_SECS sets it. */
    public double maxAge = maxAgeFromEnv();
    public DoubleSupplier clock = () -> System.currentTimeMillis() / 1000.0;
    // Closed by default (2026-12-08), like the Rust guard: a token not bound to
    // the agent's key (unbound_token) or without fixed arguments (unbound_args)
    // is refused. Set these to false, or AMTHE_REQUIRE_PROOF=0 /
    // AMTHE_REQUIRE_ARGS=0, to turn them off.
    public boolean requireProof = envFlag("AMTHE_REQUIRE_PROOF", true);
    public boolean requireArgs = envFlag("AMTHE_REQUIRE_ARGS", true);
    /** Server asked before running (purpose=token_status), or null. */
    public String onlineHost;
    public int onlinePort;
    /** Online guard timeout, for the whole exchange with the server (milliseconds). */
    public int onlineTimeoutMs = 5000;
    /** Seconds a run step (agent, request_id) stays refused after its token
     * expires (2026-12-15): a lost response and a retry after expiry must not
     * run the action twice. 86400 by default (AMTHE_STEP_MEMORY_SECS). */
    public double stepMemory = stepMemoryFromEnv();
    private final Map<String, Long> used = new HashMap<>();
    /** Latest time a token was accepted (2026-12-22): a clock back further than {@code skew} is
     *  refused ({@code clock_went_back}). Otherwise, after a jump forward, pruning forgot tokens
     *  that became valid again on return. Guarded by {@code used}. */
    private double latest;
    /** A directory where every run step is also recorded as a file created exclusively
     * (2026-12-22, like the Go guard): single use then holds across processes on this
     * machine and after a restart. AMTHE_REPLAY_DIR sets it; null or "" turns it off.
     * For several machines, use {@link #online}. */
    public String replayDir = envOrNull("AMTHE_REPLAY_DIR");
    private long runs;

    static String envOrNull(String name) {
        String v = System.getenv(name);
        return v == null || v.isBlank() ? null : v.strip();
    }

    /** AMTHE_GUARD_ONLINE=host:port, like the Python, Rust and Go guards; {host, port}
     *  or null. A value that cannot be read fails closed: a guard told to check
     *  online never runs offline. */
    static Object[] onlineFromEnv(String v) {
        if (v == null || v.isBlank()) return null;
        v = v.strip();
        int i = v.lastIndexOf(':');
        String host = i > 0 ? v.substring(0, i) : "127.0.0.1";
        String port = i >= 0 ? v.substring(i + 1) : v;
        int p = port.matches("[0-9]{1,5}") ? Integer.parseInt(port) : -1;
        if (p <= 0 || p > 65535) return new Object[] {"invalid-AMTHE_GUARD_ONLINE.invalid", 1};
        return new Object[] {host, p};
    }

    private boolean verifyAny(byte[] msg, String signature) {
        for (String k : keys) if (Signing.verifyHex(msg, signature, k)) return true;
        return false;
    }

    private static java.nio.file.Path replayFile(String dir, String key) {
        try {
            byte[] d = java.security.MessageDigest.getInstance("SHA-256").digest(key.getBytes(StandardCharsets.UTF_8));
            return java.nio.file.Path.of(dir, HexFormat.of().formatHex(d));
        } catch (java.security.NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }

    private static Long readExpiry(java.nio.file.Path p) {
        try {
            return Long.parseLong(java.nio.file.Files.readString(p, StandardCharsets.UTF_8).strip());
        } catch (Exception e) {
            return null;
        }
    }

    /** Records a run step in replayDir; null when it is new, else the refusal. */
    private String claimStep(String key, long keep, double now) {
        java.nio.file.Path dir = java.nio.file.Path.of(replayDir), path = replayFile(replayDir, key);
        try {
            java.nio.file.Files.createDirectories(dir);
        } catch (Exception e) {
            return "replay_store_unavailable";
        }
        for (int attempt = 0; attempt < 2; attempt++) {
            try {
                java.nio.file.Files.createFile(path);
            } catch (java.nio.file.FileAlreadyExistsException e) {
                // Already there: refused, unless its memory has run out.
                Long exp = readExpiry(path);
                if (exp == null || exp + skew >= now) return "already_used";
                try {
                    java.nio.file.Files.deleteIfExists(path);
                } catch (Exception ignored) {
                    // raced: the next attempt decides
                }
                continue;
            } catch (Exception e) {
                return "replay_store_unavailable";
            }
            try {
                try {
                    java.nio.file.Files.setPosixFilePermissions(path, java.nio.file.attribute.PosixFilePermissions.fromString("rw-------"));
                } catch (UnsupportedOperationException ignored) {
                    // not a POSIX file system
                }
                java.nio.file.Files.writeString(path, Long.toString(keep), StandardCharsets.UTF_8);
            } catch (Exception e) {
                return "replay_store_unavailable";
            }
            return null;
        }
        return "already_used";
    }

    /** replayDir/clock, the latest accepted time shared with the TypeScript and Go guards: 0 if
     *  absent, null if unreadable (refused). */
    private Long readClock() {
        java.nio.file.Path p = java.nio.file.Path.of(replayDir, "clock");
        try {
            String text = java.nio.file.Files.readString(p, StandardCharsets.UTF_8).trim();
            return text.matches("[0-9]{1,16}") ? Long.valueOf(text) : null;
        } catch (java.nio.file.NoSuchFileException e) {
            return 0L;
        } catch (Exception e) {
            return null;
        }
    }

    /** Replaces replayDir/clock whole (write then rename): a reader never sees half a number. */
    private void writeClock(long now) {
        java.nio.file.Path tmp = null;
        try {
            tmp = java.nio.file.Files.createTempFile(java.nio.file.Path.of(replayDir), ".clock.", "");
            java.nio.file.Files.writeString(tmp, Long.toString(now), StandardCharsets.UTF_8);
            java.nio.file.Files.move(tmp, java.nio.file.Path.of(replayDir, "clock"),
                    java.nio.file.StandardCopyOption.REPLACE_EXISTING, java.nio.file.StandardCopyOption.ATOMIC_MOVE);
        } catch (Exception e) {
            try {
                if (tmp != null) java.nio.file.Files.deleteIfExists(tmp);
            } catch (Exception ignored) {
                // left behind: ignored by readers
            }
        }
    }

    /** Drops step files whose memory has run out. */
    private void pruneReplayDir(double now) {
        try (java.util.stream.Stream<java.nio.file.Path> s = java.nio.file.Files.list(java.nio.file.Path.of(replayDir))) {
            s.filter(p -> p.getFileName().toString().matches("[0-9a-f]{64}")).forEach(p -> {
                Long exp = readExpiry(p);
                if (exp != null && exp + skew < now) {
                    try {
                        java.nio.file.Files.deleteIfExists(p);
                    } catch (Exception ignored) {
                        // kept
                    }
                }
            });
        } catch (Exception ignored) {
            // nothing to prune
        }
    }

    static double maxAgeFromEnv() {
        String v = System.getenv("AMTHE_TOKEN_MAX_AGE_SECS");
        if (v == null || v.isBlank()) return 0;
        try {
            double d = Double.parseDouble(v.trim());
            if (d >= 0) return d;
        } catch (NumberFormatException e) {
            // falls through
        }
        throw new IllegalArgumentException("AMTHE_TOKEN_MAX_AGE_SECS: a number of seconds >= 0");
    }

    static double stepMemoryFromEnv() {
        try {
            String v = System.getenv("AMTHE_STEP_MEMORY_SECS");
            double d = v == null ? 86400 : Double.parseDouble(v.trim());
            return d >= 0 ? d : 86400;
        } catch (NumberFormatException e) {
            return 86400;
        }
    }

    /** Drops a run step (2026-12-15). Use it only when you KNOW the action did not happen. */
    public void forget(String agent, String requestId) {
        synchronized (used) {
            used.remove(agent + "\n" + requestId);
            if (replayDir != null && !replayDir.isBlank()) {
                try {
                    java.nio.file.Files.deleteIfExists(replayFile(replayDir, agent + "\n" + requestId));
                } catch (Exception ignored) {
                    // absent
                }
            }
        }
    }

    /** 1/true/yes/on -> true, 0/false/no/off -> false, otherwise dflt. */
    static boolean envFlag(String name, boolean dflt) {
        String v = System.getenv(name);
        if (v == null) return dflt;
        v = v.trim().toLowerCase();
        if (v.equals("1") || v.equals("true") || v.equals("yes") || v.equals("on")) return true;
        if (v.equals("0") || v.equals("false") || v.equals("no") || v.equals("off")) return false;
        return dflt;
    }

    public Guard(String serverPublicKeyHex) {
        // Several keys (2026-12-22), separated by commas or spaces: a rotation of the server key,
        // or several servers. A signature is valid under any one.
        java.util.List<String> ks = new java.util.ArrayList<>();
        for (String k : serverPublicKeyHex.strip().split("[\\s,]+")) if (!k.isEmpty()) ks.add(k);
        if (ks.isEmpty()) ks.add("");
        for (String k : ks) Signing.publicKeyFromHex(k);
        this.keys = java.util.List.copyOf(ks);
        Object[] o = onlineFromEnv(System.getenv("AMTHE_GUARD_ONLINE"));
        if (o != null) online((String) o[0], (Integer) o[1]);
    }

    public Guard online(String host, int port) {
        onlineHost = host;
        onlinePort = port;
        return this;
    }

    private static final Pattern DEC = Pattern.compile("^(\\d*)(?:\\.(\\d*))?(?:[eE]([+-]?\\d+))?$");

    /** Exact decimal: "80" = "80.0" = "8e1". Null if unreadable. */
    public static String decimal(String x) {
        if (x == null) return null;
        // ASCII spaces only (2026-12-22, red team): strip() kept a no-break space
        // that the other SDKs removed.
        int a = 0, z = x.length();
        while (a < z && " \t\n\r".indexOf(x.charAt(a)) >= 0) a++;
        while (z > a && " \t\n\r".indexOf(x.charAt(z - 1)) >= 0) z--;
        String s = x.substring(a, z);
        boolean neg = false;
        if (s.startsWith("-")) { neg = true; s = s.substring(1); } else if (s.startsWith("+")) s = s.substring(1);
        Matcher m = DEC.matcher(s);
        if (!m.matches()) return null;
        String ip = m.group(1), fp = m.group(2) == null ? "" : m.group(2);
        if (ip.isEmpty() && fp.isEmpty()) return null;
        int exp = 0;
        if (m.group(3) != null) {
            try {
                exp = Integer.parseInt(m.group(3));
            } catch (NumberFormatException e) {
                return null;
            }
            if (Math.abs(exp) > 400) return null;
        }
        String digits = ip + fp;
        int point = ip.length() + exp;
        String i, f;
        if (point <= 0) { i = ""; f = "0".repeat(-point) + digits; }
        else if (point >= digits.length()) { i = digits + "0".repeat(point - digits.length()); f = ""; }
        else { i = digits.substring(0, point); f = digits.substring(point); }
        i = i.replaceFirst("^0+", "");
        // A loop, not "0+$": that regex is quadratic on a long run of zeros (2026-12-19).
        int n = f.length();
        while (n > 0 && f.charAt(n - 1) == '0') n--;
        f = f.substring(0, n);
        if (i.isEmpty() && f.isEmpty()) neg = false;
        return (neg ? "-" : "") + (i.isEmpty() ? "0" : i) + "." + f;
    }

    /** Throws Unauthorized if the token does not allow this call now; does not consume it. */
    public void check(Token t, String action, Call c) throws Unauthorized {
        if (c == null) c = new Call();
        if (t == null) throw new Unauthorized("no_token");
        if (!t.isSingleLine() || !verifyAny(t.message(), t.signature)) throw new Unauthorized("bad_signature");
        if (!t.action.equals(action)) throw new Unauthorized("wrong_action");
        if (c.agent != null && !t.agent.equals(c.agent)) throw new Unauthorized("wrong_agent");
        if (t.amount != null || c.amount != null) {
            String a = decimal(c.amount), b = decimal(t.amount);
            if (a == null || b == null || !a.equals(b)) throw new Unauthorized("wrong_amount");
        }
        if (t.agentKey != null) {
            if (c.proof == null) throw new Unauthorized("proof_required");
            if (!Signing.verifyHex(t.proofMessage(c.body), c.proof, t.agentKey)) throw new Unauthorized("bad_proof");
        } else if (requireProof) throw new Unauthorized("unbound_token");
        if (t.argsSha256 != null) {
            String h = null;
            if (c.hasArgs) {
                try { h = Json.argsSha256(c.args); } catch (IllegalArgumentException e) { h = null; }
            }
            if (!t.argsSha256.equals(h)) throw new Unauthorized("wrong_args");
        } else if (requireArgs) throw new Unauthorized("unbound_args");
        double now = clock.getAsDouble();
        if (t.issuedAt > now + skew) throw new Unauthorized("not_yet_valid");
        if (now > t.expiresAt + skew || (maxAge > 0 && now > t.issuedAt + maxAge + skew)) throw new Unauthorized("expired");
    }

    /** Runs fn ONLY with a valid token never used before; the token is consumed first. */
    public <T> T run(Token t, String action, Callable<T> fn, Call c) throws Exception {
        check(t, action, c);
        String k = t.agent + "\n" + t.requestId;
        synchronized (used) {
            double now = clock.getAsDouble();
            if (used.size() > 10000) used.values().removeIf(exp -> exp + skew < now);
            if (used.containsKey(k)) throw new Unauthorized("already_used");
            if (now < latest - skew) throw new Unauthorized("clock_went_back");
            long keep = Math.max(t.expiresAt, (long) (now + stepMemory));
            if (replayDir != null && !replayDir.isBlank()) {
                Long stored = readClock();
                if (stored == null) throw new Unauthorized("replay_store_unavailable");
                if (now < stored - skew) throw new Unauthorized("clock_went_back");
                if (++runs % 1024 == 0) pruneReplayDir(now);
                String r = claimStep(k, keep, now);
                if (r != null) throw new Unauthorized(r);
                if ((long) now > stored) writeClock((long) now);
            }
            used.put(k, keep);
            latest = Math.max(latest, now);
        }
        if (onlineHost != null) {
            String st = liveStatus(t, true);
            if (!st.equals("valid")) throw new Unauthorized(st);
        }
        if (c != null && c.resolvers != null && !c.resolvers.isEmpty()) {
            if (!c.hasArgs || !(c.args instanceof Map<?, ?>))
                throw new Unauthorized("snapshot_missing:" + c.resolvers.keySet().iterator().next());
            @SuppressWarnings("unchecked") Map<String, Object> m = (Map<String, Object>) c.args;
            Snapshot.verify(m, c.resolvers);
        } else if (c != null && c.hasArgs && c.args instanceof Map<?, ?> m && m.containsKey(Snapshot.KEY)) {
            // A hash nobody checks would give false assurance.
            throw new Unauthorized("snapshot_not_checked");
        }
        return fn.call();
    }

    /** Live state of the token (spec 7.6), signed by the server with a fresh nonce; "status_unavailable" otherwise. */
    /** sha256 hex of the token's hex signature (2026-12-18, audit 2), sent with consume=true. */
    public static String consumeProof(String signatureHex) {
        try {
            byte[] d = java.security.MessageDigest.getInstance("SHA-256")
                .digest((signatureHex == null ? "" : signatureHex.trim().toLowerCase()).getBytes(StandardCharsets.UTF_8));
            return HexFormat.of().formatHex(d);
        } catch (java.security.NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }

    public String liveStatus(Token t, boolean consume) {
        if (onlineHost == null) return "valid";
        byte[] nb = new byte[16];
        new SecureRandom().nextBytes(nb);
        String nonce = HexFormat.of().formatHex(nb);
        String text = "#!AMTHE v5.0.0 MODE=A\nMETA [encoder=amthe_guard, produced_by=amthe_guard]\n"
            + "INTENT_PAYLOAD [purpose=token_status, sender=amthe_guard, receiver=server, audit_hash=" + t.auditHash
            + ", nonce=" + nonce + (consume ? ", consume=true, token_proof=" + consumeProof(t.signature) : "") + "]\n---END---\n";
        String raw;
        try {
            // A token status answer is a few hundred bytes: 64 KiB is plenty.
            raw = Agent.sendRaw(text, onlineHost, onlinePort, onlineTimeoutMs, 64 << 10);
        } catch (Exception e) {
            return "status_unavailable";
        }
        Map<String, String> f = null;
        for (String line : raw.split("\n")) {
            if (line.startsWith("INTENT_PAYLOAD [")) {
                f = new HashMap<>();
                String body = line.substring("INTENT_PAYLOAD [".length()).replaceFirst("\\]$", "");
                for (String part : body.split(", ")) {
                    int i = part.indexOf('=');
                    if (i > 0) f.put(part.substring(0, i).strip(), part.substring(i + 1).strip());
                }
                break;
            }
        }
        if (f == null || !"token_status".equals(f.get("purpose")) || !nonce.equals(f.get("nonce")) || !t.auditHash.equals(f.get("audit_hash"))) {
            return "status_unavailable";
        }
        if (consume && !"true".equals(f.get("consume"))) return "status_unavailable";
        String msg = "amthe-token-status-v1\naudit_hash=" + t.auditHash + "\nstatus=" + f.get("status") + "\nnonce=" + nonce
            + "\nchecked_at=" + f.get("checked_at") + (consume ? "\nconsume=true" : "");
        if (!verifyAny(msg.getBytes(StandardCharsets.UTF_8), f.get("signature"))) return "status_unavailable";
        String st = f.get("status");
        if ("used".equals(st)) return "already_used";
        return switch (st == null ? "" : st) {
            case "valid", "expired", "revoked", "stopped", "unknown", "policy_changed" -> st;
            default -> "status_unavailable";
        };
    }
}
