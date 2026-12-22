// SPDX-License-Identifier: Apache-2.0
package amthe;

import java.math.BigInteger;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.security.AlgorithmParameters;
import java.security.GeneralSecurityException;
import java.security.KeyFactory;
import java.security.MessageDigest;
import java.security.PublicKey;
import java.security.Signature;
import java.security.interfaces.ECPublicKey;
import java.security.spec.ECGenParameterSpec;
import java.security.spec.ECParameterSpec;
import java.security.spec.ECPoint;
import java.security.spec.ECPublicKeySpec;
import java.security.spec.RSAPublicKeySpec;
import java.time.Duration;
import java.util.ArrayList;
import java.util.Base64;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.function.Supplier;
import java.util.regex.Pattern;

/**
 * OAuth access JWTs, both ways (spec 7.12): a port of sdk/python/amthe_oauth.py and
 * sdk/typescript/src/oauth.ts (2026-12-22).
 *
 * <ol>
 *   <li>AMTHE to an OAuth API: {@link Agent#authorizeOAuth} returns the AMTHE token AND an access
 *       JWT (at+jwt, EdDSA, RFC 9068) signed by the server key, with authorization_details (RFC
 *       9396). The API checks it with {@link #verifyAmtheAccessToken}.
 *   <li>An authorization server to AMTHE: {@link #verifyJwt} and {@link JwksCache} check the access
 *       JWTs of an OAuth 2.1 server (RS256, ES256, EdDSA).
 * </ol>
 *
 * <p>Closed by default: alg=none, HS*, an unknown kid, a wrong signature, another issuer, another
 * audience, an expired or not yet valid token are refused with an {@link OAuthException}.
 */
public final class OAuth {
    private OAuth() {}

    /** A refused JWT; {@code reason} names why. */
    public static final class OAuthException extends Exception {
        public final String reason;

        public OAuthException(String reason) {
            super("jwt refuse : " + reason);
            this.reason = reason;
        }
    }

    public static final List<String> ALGS = List.of("RS256", "ES256", "EdDSA");

    /** What a JWT must hold. */
    public static final class VerifyOptions {
        public String issuer, audience;
        /** Unix seconds (null: now). */
        public Double now;
        /** Leeway for clocks, in seconds. */
        public double leeway = 60;
        public List<String> algs = ALGS;
        public List<String> requiredScopes = List.of();

        public VerifyOptions(String issuer, String audience) {
            this.issuer = issuer;
            this.audience = audience;
        }

        public VerifyOptions now(double n) { now = n; return this; }
        public VerifyOptions leeway(double l) { leeway = l; return this; }
        public VerifyOptions algs(String... a) { algs = List.of(a); return this; }
        public VerifyOptions requiredScopes(String... s) { requiredScopes = List.of(s); return this; }
    }

    private static final Pattern B64 = Pattern.compile("[A-Za-z0-9_-]*");

    private static byte[] b64d(String s) throws OAuthException {
        if (s == null || !B64.matcher(s).matches()) throw new OAuthException("malformed");
        try {
            return Base64.getUrlDecoder().decode(s);
        } catch (IllegalArgumentException e) {
            throw new OAuthException("malformed");
        }
    }

    private static String str(Map<String, ?> m, String k) {
        return m.get(k) instanceof String s ? s : null;
    }

    /** The public key of a JWK (RSA, EC P-256, OKP Ed25519). */
    public static PublicKey publicKey(Map<String, ?> jwk) throws OAuthException {
        String kty = str(jwk, "kty"), crv = str(jwk, "crv");
        try {
            if ("RSA".equals(kty)) {
                byte[] n = b64d(str(jwk, "n")), e = b64d(str(jwk, "e"));
                if (n.length < 256 || e.length == 0 || e.length > 4) throw new OAuthException("unsupported_key");
                return KeyFactory.getInstance("RSA").generatePublic(new RSAPublicKeySpec(new BigInteger(1, n), new BigInteger(1, e)));
            }
            if ("EC".equals(kty) && "P-256".equals(crv)) {
                byte[] x = b64d(str(jwk, "x")), y = b64d(str(jwk, "y"));
                if (x.length != 32 || y.length != 32) throw new OAuthException("unsupported_key");
                AlgorithmParameters p = AlgorithmParameters.getInstance("EC");
                p.init(new ECGenParameterSpec("secp256r1"));
                ECParameterSpec spec = p.getParameterSpec(ECParameterSpec.class);
                BigInteger px = new BigInteger(1, x), py = new BigInteger(1, y);
                // The point must be on the curve (invalid curve attacks): y^2 = x^3 + ax + b mod p.
                java.security.spec.ECFieldFp field = (java.security.spec.ECFieldFp) spec.getCurve().getField();
                BigInteger pr = field.getP();
                if (px.compareTo(pr) >= 0 || py.compareTo(pr) >= 0
                        || !py.pow(2).mod(pr).equals(px.pow(3).add(spec.getCurve().getA().multiply(px)).add(spec.getCurve().getB()).mod(pr))) {
                    throw new OAuthException("unsupported_key");
                }
                return KeyFactory.getInstance("EC").generatePublic(new ECPublicKeySpec(new ECPoint(px, py), spec));
            }
            if ("OKP".equals(kty) && "Ed25519".equals(crv)) {
                byte[] x = b64d(str(jwk, "x"));
                if (x.length != 32) throw new OAuthException("unsupported_key");
                return Signing.publicKeyFromHex(java.util.HexFormat.of().formatHex(x));
            }
        } catch (GeneralSecurityException | IllegalArgumentException e) {
            throw new OAuthException("unsupported_key");
        }
        throw new OAuthException("unsupported_key");
    }

    private static void verifySig(String alg, PublicKey key, byte[] data, byte[] sig) throws OAuthException {
        String jca;
        if ("RS256".equals(alg) && "RSA".equals(key.getAlgorithm())) jca = "SHA256withRSA";
        else if ("ES256".equals(alg) && key instanceof ECPublicKey) {
            if (sig.length != 64) throw new OAuthException("bad_signature");
            jca = "SHA256withECDSAinP1363Format";
        } else if ("EdDSA".equals(alg) && ("Ed25519".equals(key.getAlgorithm()) || "EdDSA".equals(key.getAlgorithm()))) jca = "Ed25519";
        else throw new OAuthException("alg_key_mismatch");
        boolean ok;
        try {
            Signature s = Signature.getInstance(jca);
            s.initVerify(key);
            s.update(data);
            ok = s.verify(sig);
        } catch (GeneralSecurityException | IllegalArgumentException e) {
            ok = false;
        }
        if (!ok) throw new OAuthException("bad_signature");
    }

    private record Parsed(String h64, String c64, Map<String, Object> header, Map<String, Object> claims, byte[] sig) {}

    @SuppressWarnings("unchecked")
    private static Parsed parse(String token) throws OAuthException {
        if (token == null || token.length() > 16384) throw new OAuthException("malformed");
        String[] p = token.split("\\.", -1);
        if (p.length != 3) throw new OAuthException("malformed");
        byte[] h = b64d(p[0]), c = b64d(p[1]), sig = b64d(p[2]);
        Object hv, cv;
        try {
            // Duplicate keys and other ambiguities: the strict reader of the guard.
            hv = Json.parseArgs(h);
            cv = Json.parseArgs(c);
        } catch (RuntimeException e) {
            throw new OAuthException("malformed");
        }
        if (!(hv instanceof Map) || !(cv instanceof Map)) throw new OAuthException("malformed");
        return new Parsed(p[0], p[1], (Map<String, Object>) hv, (Map<String, Object>) cv, sig);
    }

    private interface Picker {
        Map<String, ?> pick(String kid, boolean hasKid) throws OAuthException;
    }

    private static Map<String, Object> check(Parsed p, Picker pick, VerifyOptions o) throws OAuthException {
        String alg = str(p.header, "alg");
        if (alg == null || !o.algs.contains(alg) || !ALGS.contains(alg)) throw new OAuthException("alg_not_allowed");
        boolean hasKid = p.header.containsKey("kid");
        String kid = str(p.header, "kid");
        if (hasKid && kid == null) throw new OAuthException("unknown_kid");
        Map<String, ?> jwk = pick.pick(kid, hasKid);
        if (jwk == null) throw new OAuthException("unknown_kid");
        verifySig(alg, publicKey(jwk), (p.h64 + "." + p.c64).getBytes(StandardCharsets.US_ASCII), p.sig);
        double now = o.now != null ? o.now : System.currentTimeMillis() / 1000.0;
        Map<String, Object> c = p.claims;
        if (o.issuer == null || !o.issuer.equals(c.get("iss"))) throw new OAuthException("wrong_issuer");
        Object aud = c.get("aud");
        boolean audOk = o.audience != null && (o.audience.equals(aud) || (aud instanceof List<?> l && l.contains(o.audience)));
        if (!audOk) throw new OAuthException("wrong_audience");
        if (!(c.get("exp") instanceof Number exp) || now > exp.doubleValue() + o.leeway) throw new OAuthException("expired");
        if (c.get("nbf") instanceof Number nbf && now + o.leeway < nbf.doubleValue()) throw new OAuthException("not_yet_valid");
        if (!o.requiredScopes.isEmpty()) {
            Set<String> have = new HashSet<>();
            if (c.get("scope") instanceof String s) for (String x : s.trim().split("\\s+")) if (!x.isEmpty()) have.add(x);
            if (c.get("scp") instanceof List<?> l) for (Object x : l) have.add(String.valueOf(x));
            if (!have.containsAll(o.requiredScopes)) throw new OAuthException("insufficient_scope");
        }
        return c;
    }

    /** Checks a JWT against a list of JWKs and returns its claims; throws OAuthException otherwise. */
    public static Map<String, Object> verifyJwt(String token, List<? extends Map<String, ?>> keys, VerifyOptions o) throws OAuthException {
        return check(parse(token), (kid, hasKid) -> {
            List<Map<String, ?>> found = new ArrayList<>();
            for (Map<String, ?> k : keys) if (!hasKid || kid.equals(str(k, "kid"))) found.add(k);
            return found.size() == 1 || (!found.isEmpty() && hasKid) ? found.get(0) : null;
        }, o);
    }

    /** Checks a JWT with an authorization server's JWKS. */
    public static Map<String, Object> verifyJwt(String token, JwksCache jwks, VerifyOptions o) throws OAuthException {
        Parsed p = parse(token);
        boolean hasKid = p.header.containsKey("kid");
        String kid = str(p.header, "kid");
        Map<String, ?> k = jwks.get(kid, hasKid);
        return check(p, (a, b) -> k, o);
    }

    private static final Pattern LOCAL = Pattern.compile("^http://(127\\.0\\.0\\.1|localhost|\\[::1\\])([:/].*)?$");

    /**
     * An authorization server's JWKS, fetched again at most every {@code ttl}, and at most once a
     * minute for an unknown kid (rotation). HTTPS is required, except on the local machine.
     */
    public static final class JwksCache {
        public final String url;
        public Duration ttl = Duration.ofMinutes(5);
        /** Returns the JWKS document; by default an HTTP GET (no redirect, 5 s, at most 1 MiB). */
        public Supplier<String> fetch;
        private List<Map<String, ?>> keys = List.of();
        private long at = Long.MIN_VALUE / 2, missAt = Long.MIN_VALUE / 2;

        public JwksCache(String url) throws OAuthException {
            if (!url.startsWith("https://") && !LOCAL.matcher(url).matches()) throw new OAuthException("jwks_url_must_be_https");
            this.url = url;
            HttpClient client = HttpClient.newBuilder().followRedirects(HttpClient.Redirect.NEVER)
                .connectTimeout(Duration.ofSeconds(5)).build();
            this.fetch = () -> {
                try {
                    HttpResponse<byte[]> r = client.send(HttpRequest.newBuilder(URI.create(url)).timeout(Duration.ofSeconds(5)).build(),
                        HttpResponse.BodyHandlers.ofByteArray());
                    if (r.statusCode() != 200 || r.body().length > 1 << 20) throw new IllegalStateException("JWKS : HTTP " + r.statusCode());
                    return new String(r.body(), StandardCharsets.UTF_8);
                } catch (java.io.IOException e) {
                    throw new IllegalStateException(e);
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                    throw new IllegalStateException(e);
                }
            };
        }

        @SuppressWarnings("unchecked")
        private void refresh() {
            Object doc = Json.parse(fetch.get());
            List<Map<String, ?>> out = new ArrayList<>();
            if (doc instanceof Map<?, ?> m && m.get("keys") instanceof List<?> l) {
                for (Object k : l) if (k instanceof Map) out.add((Map<String, ?>) k);
            }
            keys = out;
            at = System.nanoTime();
        }

        private Map<String, ?> find(String kid, boolean hasKid) {
            if (!hasKid) return keys.size() == 1 ? keys.get(0) : null;
            for (Map<String, ?> k : keys) if (kid.equals(str(k, "kid"))) return k;
            return null;
        }

        /** The key for {@code kid}, or null if the server does not have it. */
        public synchronized Map<String, ?> get(String kid, boolean hasKid) throws OAuthException {
            if (System.nanoTime() - at > ttl.toNanos()) {
                try {
                    refresh();
                } catch (RuntimeException e) {
                    if (keys.isEmpty()) throw new OAuthException("jwks_unavailable");
                }
            }
            Map<String, ?> k = find(kid, hasKid);
            if (k == null && System.nanoTime() - missAt > 60_000_000_000L) {
                missAt = System.nanoTime();
                try {
                    refresh();
                } catch (RuntimeException e) {
                    // keep the known keys
                }
                k = find(kid, hasKid);
            }
            return k;
        }
    }

    /** The JWK of an AMTHE server's public key, with its kid (RFC 7638), as /.well-known/jwks.json gives it. */
    public static Map<String, String> serverJwk(String serverPublicHex) {
        byte[] raw = java.util.HexFormat.of().parseHex(serverPublicHex.strip());
        String x = Base64.getUrlEncoder().withoutPadding().encodeToString(raw);
        String kid;
        try {
            kid = Base64.getUrlEncoder().withoutPadding().encodeToString(MessageDigest.getInstance("SHA-256")
                .digest(("{\"crv\":\"Ed25519\",\"kty\":\"OKP\",\"x\":\"" + x + "\"}").getBytes(StandardCharsets.US_ASCII)));
        } catch (GeneralSecurityException e) {
            throw new IllegalStateException(e);
        }
        Map<String, String> k = new LinkedHashMap<>();
        k.put("kty", "OKP");
        k.put("crv", "Ed25519");
        k.put("x", x);
        k.put("kid", kid);
        k.put("alg", "EdDSA");
        k.put("use", "sig");
        return k;
    }

    /**
     * Checks an access JWT issued by an AMTHE server: the EdDSA signature of its key, issuer
     * ({@code "amthe"} if null), audience, expiry; and, when not null, that authorization_details
     * covers {@code action} and this exact {@code amount}. It checks NEITHER single use, NOR the
     * proof of possession, NOR the arguments: for those, the AMTHE {@link Guard}.
     */
    public static Map<String, Object> verifyAmtheAccessToken(String token, String serverPublicHex, String audience, String issuer,
            String action, String amount) throws OAuthException {
        Map<String, Object> claims = verifyJwt(token, List.of(serverJwk(serverPublicHex)),
            new VerifyOptions(issuer != null ? issuer : "amthe", audience).leeway(5).algs("EdDSA"));
        List<Map<?, ?>> details = new ArrayList<>();
        if (claims.get("authorization_details") instanceof List<?> l) {
            for (Object d : l) if (d instanceof Map<?, ?> m && "amthe_action".equals(m.get("type"))) details.add(m);
        }
        if (action != null && details.stream().noneMatch(d -> d.get("actions") instanceof List<?> a && a.contains(action))) {
            throw new OAuthException("wrong_action");
        }
        if (amount != null) {
            String want;
            try {
                want = Receipts.ledgerAmount(amount);
            } catch (IllegalArgumentException e) {
                throw new OAuthException("wrong_amount");
            }
            boolean found = false;
            for (Map<?, ?> d : details) {
                Object v = d.get("amount");
                String s = v instanceof String x ? x : v instanceof Number ? new String(Json.canonicalArgs(v), StandardCharsets.UTF_8) : null;
                try {
                    if (s != null && Receipts.ledgerAmount(s).equals(want)) found = true;
                } catch (IllegalArgumentException e) {
                    // not an amount
                }
            }
            if (!found) throw new OAuthException("wrong_amount");
        }
        return claims;
    }
}
