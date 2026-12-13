// SPDX-License-Identifier: Apache-2.0
package amthe;

import java.nio.charset.StandardCharsets;
import java.util.LinkedHashMap;
import java.util.Map;

/**
 * Frozen references (2026-12-13), as in amthe_guard.py, guard.ts and snapshot.go.
 *
 * <p>An argument is often a REFERENCE (an invoice id, a path). The token binds the
 * reference, not what it points to. Whoever prepares the call adds the hash of the
 * resolved object under {@code $resolved}; the guard resolves again just before
 * running and refuses if the object changed. Closed by default.
 */
public final class Snapshot {
    public static final String KEY = "$resolved";
    public static final String VERSION = "amthe-snapshot-v1";

    /** Returns the object a reference points to. */
    @FunctionalInterface
    public interface Resolver {
        Object resolve(Object ref) throws Exception;
    }

    private Snapshot() {}

    /** Bytes as they are, text in UTF-8, anything else in canonical JSON; the kind is part of the hash. */
    public static String sha256(Object v) {
        String kind;
        byte[] data;
        if (v instanceof byte[] b) { kind = "bytes"; data = b; }
        else if (v instanceof String s) { kind = "text"; data = s.getBytes(StandardCharsets.UTF_8); }
        else { kind = "json"; data = Json.canonicalArgs(v); }
        byte[] head = (VERSION + "\n" + kind + "\n").getBytes(StandardCharsets.UTF_8);
        byte[] all = new byte[head.length + data.length];
        System.arraycopy(head, 0, all, 0, head.length);
        System.arraycopy(data, 0, all, head.length, data.length);
        return Json.sha256Hex(all);
    }

    private static String resolveOne(Map<String, Object> args, String name, Resolver r) throws Unauthorized {
        if (!args.containsKey(name)) throw new Unauthorized("snapshot_arg_missing:" + name);
        try {
            return sha256(r.resolve(args.get(name)));
        } catch (Exception e) {
            throw new Unauthorized("snapshot_unavailable:" + name);
        }
    }

    /** A copy of args with the hash of each referenced object, to bind in the token. */
    public static Map<String, Object> with(Map<String, Object> args, Map<String, Resolver> resolvers) throws Unauthorized {
        if (resolvers == null || resolvers.isEmpty()) throw new IllegalArgumentException("no resolver");
        if (args.containsKey(KEY)) throw new IllegalArgumentException(KEY + " is reserved for hashes");
        Map<String, Object> snaps = new LinkedHashMap<>();
        for (Map.Entry<String, Resolver> e : resolvers.entrySet()) snaps.put(e.getKey(), resolveOne(args, e.getKey(), e.getValue()));
        Map<String, Object> out = new LinkedHashMap<>(args);
        out.put(KEY, snaps);
        return out;
    }

    /** The arguments the function receives. */
    public static Map<String, Object> without(Map<String, Object> args) {
        Map<String, Object> out = new LinkedHashMap<>(args);
        out.remove(KEY);
        return out;
    }

    /** Resolves each reference again and compares with the hash bound in the token. */
    public static void verify(Map<String, Object> args, Map<String, Resolver> resolvers) throws Unauthorized {
        if (resolvers == null || resolvers.isEmpty()) throw new IllegalArgumentException("no resolver");
        String first = resolvers.keySet().iterator().next();
        if (!args.containsKey(KEY)) throw new Unauthorized("snapshot_missing:" + first);
        if (!(args.get(KEY) instanceof Map<?, ?> raw)) throw new Unauthorized("snapshot_malformed");
        Map<String, String> snaps = new LinkedHashMap<>();
        for (Map.Entry<?, ?> e : raw.entrySet()) {
            if (!(e.getKey() instanceof String k) || !(e.getValue() instanceof String v)) throw new Unauthorized("snapshot_malformed");
            snaps.put(k, v);
        }
        for (String name : snaps.keySet()) if (!resolvers.containsKey(name)) throw new Unauthorized("snapshot_unexpected:" + name);
        for (Map.Entry<String, Resolver> e : resolvers.entrySet()) {
            String want = snaps.get(e.getKey());
            if (want == null) throw new Unauthorized("snapshot_missing:" + e.getKey());
            if (!resolveOne(args, e.getKey(), e.getValue()).equals(want)) throw new Unauthorized("snapshot_changed:" + e.getKey());
        }
    }
}
