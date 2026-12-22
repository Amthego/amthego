// SPDX-License-Identifier: Apache-2.0
package amthe

// OAuth access JWTs, both ways (spec 7.12): a port of sdk/python/amthe_oauth.py
// and sdk/typescript/src/oauth.ts (2026-12-22).
//
//  1. AMTHE -> an OAuth API. Agent.AuthorizeOAuth returns the AMTHE token AND
//     an access JWT (at+jwt, EdDSA, RFC 9068) signed by the server key, with
//     authorization_details (RFC 9396). The API checks it with
//     VerifyAmtheAccessToken (or the server's JWKS, GET /.well-known/jwks.json).
//  2. An authorization server -> AMTHE. VerifyJWT and JwksCache check the
//     access JWTs of an OAuth 2.1 server (RS256, ES256, EdDSA).
//
// Closed by default: alg=none, HS*, an unknown kid, a wrong signature, another
// issuer, another audience, an expired or not yet valid token are refused with
// an *OAuthError naming the reason.

import (
	"crypto"
	"crypto/ecdh"
	"crypto/ecdsa"
	"crypto/ed25519"
	"crypto/elliptic"
	"crypto/rsa"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"math"
	"math/big"
	"net/http"
	"regexp"
	"strings"
	"sync"
	"time"
)

// OAuthError is a refused JWT; Reason names why.
type OAuthError struct{ Reason string }

func (e *OAuthError) Error() string { return "jwt refuse : " + e.Reason }

func oauthErr(reason string) error { return &OAuthError{reason} }

// JWK is a JSON Web Key (RSA, EC P-256, OKP Ed25519).
type JWK map[string]any

func (k JWK) str(name string) string {
	s, _ := k[name].(string)
	return s
}

// Claims are a JWT's claims.
type Claims map[string]any

var b64url = regexp.MustCompile(`^[A-Za-z0-9_-]*$`)

func b64d(s string) ([]byte, error) {
	if !b64url.MatchString(s) {
		return nil, oauthErr("malformed")
	}
	b, err := base64.RawURLEncoding.DecodeString(s)
	if err != nil {
		return nil, oauthErr("malformed")
	}
	return b, nil
}

// PublicKeyOfJWK returns the public key of a JWK, or unsupported_key.
func PublicKeyOfJWK(k JWK) (crypto.PublicKey, error) {
	bad := oauthErr("unsupported_key")
	switch {
	case k.str("kty") == "RSA":
		n, err1 := b64d(k.str("n"))
		e, err2 := b64d(k.str("e"))
		if err1 != nil || err2 != nil || len(n) < 256 || len(e) == 0 || len(e) > 4 {
			return nil, bad
		}
		ev := int(new(big.Int).SetBytes(e).Int64())
		if ev < 3 || ev%2 == 0 {
			return nil, bad
		}
		return &rsa.PublicKey{N: new(big.Int).SetBytes(n), E: ev}, nil
	case k.str("kty") == "EC" && k.str("crv") == "P-256":
		x, err1 := b64d(k.str("x"))
		y, err2 := b64d(k.str("y"))
		if err1 != nil || err2 != nil || len(x) != 32 || len(y) != 32 {
			return nil, bad
		}
		// The point must be on the curve: crypto/ecdh checks it.
		if _, err := ecdh.P256().NewPublicKey(append(append([]byte{4}, x...), y...)); err != nil {
			return nil, bad
		}
		return &ecdsa.PublicKey{Curve: elliptic.P256(), X: new(big.Int).SetBytes(x), Y: new(big.Int).SetBytes(y)}, nil
	case k.str("kty") == "OKP" && k.str("crv") == "Ed25519":
		x, err := b64d(k.str("x"))
		if err != nil || len(x) != ed25519.PublicKeySize {
			return nil, bad
		}
		return ed25519.PublicKey(x), nil
	}
	return nil, bad
}

func verifyJWTSig(alg string, key crypto.PublicKey, data, sig []byte) error {
	h := sha256.Sum256(data)
	ok := false
	switch k := key.(type) {
	case *rsa.PublicKey:
		if alg != "RS256" {
			return oauthErr("alg_key_mismatch")
		}
		ok = rsa.VerifyPKCS1v15(k, crypto.SHA256, h[:], sig) == nil
	case *ecdsa.PublicKey:
		if alg != "ES256" {
			return oauthErr("alg_key_mismatch")
		}
		if len(sig) != 64 {
			return oauthErr("bad_signature")
		}
		ok = ecdsa.Verify(k, h[:], new(big.Int).SetBytes(sig[:32]), new(big.Int).SetBytes(sig[32:]))
	case ed25519.PublicKey:
		if alg != "EdDSA" {
			return oauthErr("alg_key_mismatch")
		}
		ok = ed25519.Verify(k, data, sig)
	default:
		return oauthErr("alg_key_mismatch")
	}
	if !ok {
		return oauthErr("bad_signature")
	}
	return nil
}

// VerifyOptions say what a JWT must hold.
type VerifyOptions struct {
	Issuer   string
	Audience string
	// Now in unix seconds (0: now).
	Now float64
	// Leeway for clocks, in seconds (0: 60). Negative: none.
	Leeway float64
	// Algs allowed (empty: RS256, ES256, EdDSA).
	Algs           []string
	RequiredScopes []string
}

type parsedJWT struct {
	h64, c64 string
	header   map[string]any
	claims   Claims
	sig      []byte
}

func parseJWT(token string) (*parsedJWT, error) {
	parts := strings.Split(token, ".")
	if len(parts) != 3 || len(token) > 16384 {
		return nil, oauthErr("malformed")
	}
	hb, err := b64d(parts[0])
	if err != nil {
		return nil, err
	}
	cb, err := b64d(parts[1])
	if err != nil {
		return nil, err
	}
	sig, err := b64d(parts[2])
	if err != nil {
		return nil, err
	}
	p := &parsedJWT{h64: parts[0], c64: parts[1], sig: sig}
	// Duplicate keys and other ambiguities: the strict reader of the guard.
	hv, err1 := ParseArgs(hb)
	cv, err2 := ParseArgs(cb)
	h, ok1 := hv.(map[string]any)
	c, ok2 := cv.(map[string]any)
	if err1 != nil || err2 != nil || !ok1 || !ok2 {
		return nil, oauthErr("malformed")
	}
	p.header, p.claims = h, Claims(c)
	return p, nil
}

func num(v any) (float64, bool) {
	switch x := v.(type) {
	case float64:
		return x, !math.IsInf(x, 0) && !math.IsNaN(x)
	case int64:
		return float64(x), true
	case int:
		return float64(x), true
	case json.Number:
		f, err := x.Float64()
		return f, err == nil
	}
	return 0, false
}

func checkJWT(p *parsedJWT, pick func(kid string, hasKid bool) JWK, o VerifyOptions) (Claims, error) {
	algs := o.Algs
	if len(algs) == 0 {
		algs = []string{"RS256", "ES256", "EdDSA"}
	}
	alg, _ := p.header["alg"].(string)
	allowed := false
	for _, a := range algs {
		if a == alg && (a == "RS256" || a == "ES256" || a == "EdDSA") {
			allowed = true
		}
	}
	if !allowed {
		return nil, oauthErr("alg_not_allowed")
	}
	kid, isStr := p.header["kid"].(string)
	_, hasKid := p.header["kid"]
	if hasKid && !isStr {
		return nil, oauthErr("unknown_kid")
	}
	jwk := pick(kid, hasKid)
	if jwk == nil {
		return nil, oauthErr("unknown_kid")
	}
	key, err := PublicKeyOfJWK(jwk)
	if err != nil {
		return nil, err
	}
	if err := verifyJWTSig(alg, key, []byte(p.h64+"."+p.c64), p.sig); err != nil {
		return nil, err
	}
	now := o.Now
	if now == 0 {
		now = float64(time.Now().UnixMilli()) / 1000
	}
	leeway := o.Leeway
	if leeway == 0 {
		leeway = 60
	} else if leeway < 0 {
		leeway = 0
	}
	c := p.claims
	if iss, _ := c["iss"].(string); iss != o.Issuer || o.Issuer == "" {
		return nil, oauthErr("wrong_issuer")
	}
	audOK := false
	switch a := c["aud"].(type) {
	case string:
		audOK = a == o.Audience
	case []any:
		for _, x := range a {
			if s, _ := x.(string); s == o.Audience {
				audOK = true
			}
		}
	}
	if !audOK || o.Audience == "" {
		return nil, oauthErr("wrong_audience")
	}
	exp, ok := num(c["exp"])
	if !ok || now > exp+leeway {
		return nil, oauthErr("expired")
	}
	if nbf, ok := num(c["nbf"]); ok && now+leeway < nbf {
		return nil, oauthErr("not_yet_valid")
	}
	if len(o.RequiredScopes) > 0 {
		have := map[string]bool{}
		if s, ok := c["scope"].(string); ok {
			for _, x := range strings.Fields(s) {
				have[x] = true
			}
		}
		if l, ok := c["scp"].([]any); ok {
			for _, x := range l {
				have[fmt.Sprint(x)] = true
			}
		}
		for _, s := range o.RequiredScopes {
			if !have[s] {
				return nil, oauthErr("insufficient_scope")
			}
		}
	}
	return c, nil
}

func pickFrom(keys []JWK) func(string, bool) JWK {
	return func(kid string, hasKid bool) JWK {
		var found []JWK
		for _, k := range keys {
			if !hasKid || k.str("kid") == kid {
				found = append(found, k)
			}
		}
		if len(found) == 1 || (len(found) > 0 && hasKid) {
			return found[0]
		}
		return nil
	}
}

// VerifyJWT checks a JWT against a list of JWKs and returns its claims, or an
// *OAuthError.
func VerifyJWT(token string, keys []JWK, o VerifyOptions) (Claims, error) {
	p, err := parseJWT(token)
	if err != nil {
		return nil, err
	}
	return checkJWT(p, pickFrom(keys), o)
}

// VerifyJWTWithJWKS checks a JWT with an authorization server's JWKS.
func VerifyJWTWithJWKS(token string, jwks *JwksCache, o VerifyOptions) (Claims, error) {
	p, err := parseJWT(token)
	if err != nil {
		return nil, err
	}
	kid, _ := p.header["kid"].(string)
	_, hasKid := p.header["kid"]
	k, err := jwks.Get(kid, hasKid)
	if err != nil {
		return nil, err
	}
	return checkJWT(p, func(string, bool) JWK { return k }, o)
}

var localURL = regexp.MustCompile(`^http://(127\.0\.0\.1|localhost|\[::1\])([:/]|$)`)

// JwksCache is an authorization server's JWKS, fetched again at most every
// TTL, and at most once a minute for an unknown kid (rotation). HTTPS is
// required, except on the local machine.
type JwksCache struct {
	URL string
	TTL time.Duration
	// Fetch returns the JWKS document; by default an HTTP GET (no redirect,
	// 5 s, at most 1 MiB).
	Fetch func() ([]byte, error)

	mu     sync.Mutex
	keys   []JWK
	at     time.Time
	missAt time.Time
}

// NewJwksCache returns the cache of the JWKS at url (TTL 5 minutes).
func NewJwksCache(url string) (*JwksCache, error) {
	if !strings.HasPrefix(url, "https://") && !localURL.MatchString(url) {
		return nil, oauthErr("jwks_url_must_be_https")
	}
	c := &JwksCache{URL: url, TTL: 5 * time.Minute}
	client := &http.Client{Timeout: 5 * time.Second, CheckRedirect: func(*http.Request, []*http.Request) error {
		return errors.New("redirection refusee")
	}}
	c.Fetch = func() ([]byte, error) {
		r, err := client.Get(url)
		if err != nil {
			return nil, err
		}
		defer r.Body.Close()
		if r.StatusCode != 200 {
			return nil, fmt.Errorf("HTTP %d", r.StatusCode)
		}
		b, err := io.ReadAll(io.LimitReader(r.Body, 1<<20+1))
		if err != nil || len(b) > 1<<20 {
			return nil, errors.New("JWKS trop grande ou illisible")
		}
		return b, nil
	}
	return c, nil
}

func (c *JwksCache) refresh() error {
	b, err := c.Fetch()
	if err != nil {
		return err
	}
	var doc struct {
		Keys []json.RawMessage `json:"keys"`
	}
	if err := json.Unmarshal(b, &doc); err != nil {
		return err
	}
	c.keys = nil
	for _, raw := range doc.Keys {
		var k JWK
		if json.Unmarshal(raw, &k) == nil && k != nil {
			c.keys = append(c.keys, k)
		}
	}
	c.at = time.Now()
	return nil
}

func (c *JwksCache) find(kid string, hasKid bool) JWK {
	if !hasKid {
		if len(c.keys) == 1 {
			return c.keys[0]
		}
		return nil
	}
	for _, k := range c.keys {
		if k.str("kid") == kid {
			return k
		}
	}
	return nil
}

// Get returns the key for kid, or nil if the server does not have it.
func (c *JwksCache) Get(kid string, hasKid bool) (JWK, error) {
	c.mu.Lock()
	defer c.mu.Unlock()
	if time.Since(c.at) > c.TTL {
		if err := c.refresh(); err != nil && len(c.keys) == 0 {
			return nil, oauthErr("jwks_unavailable")
		}
	}
	k := c.find(kid, hasKid)
	if k == nil && time.Since(c.missAt) > time.Minute {
		c.missAt = time.Now()
		_ = c.refresh() // keep the known keys on failure
		k = c.find(kid, hasKid)
	}
	return k, nil
}

// ServerJWK is the JWK of an AMTHE server's public key, with its kid
// (RFC 7638), as /.well-known/jwks.json gives it.
func ServerJWK(serverPublicHex string) (JWK, error) {
	raw, err := hex.DecodeString(strings.TrimSpace(serverPublicHex))
	if err != nil || len(raw) != ed25519.PublicKeySize {
		return nil, oauthErr("unsupported_key")
	}
	x := base64.RawURLEncoding.EncodeToString(raw)
	d := sha256.Sum256([]byte(`{"crv":"Ed25519","kty":"OKP","x":"` + x + `"}`))
	return JWK{"kty": "OKP", "crv": "Ed25519", "x": x, "kid": base64.RawURLEncoding.EncodeToString(d[:]), "alg": "EdDSA", "use": "sig"}, nil
}

// AccessTokenOptions say what an AMTHE access JWT must hold.
type AccessTokenOptions struct {
	Audience string
	// Issuer: AMTHE_SERVER_NAME of the server ("amthe" by default).
	Issuer string
	// Action and Amount, when set, must be in authorization_details.
	Action string
	Amount string
	Now    float64
}

// VerifyAmtheAccessToken checks an access JWT issued by an AMTHE server: the
// EdDSA signature of its key, issuer, audience, expiry; and, when given, that
// authorization_details covers the action and this exact amount. It checks
// NEITHER single use, NOR the proof of possession, NOR the arguments: for
// those, the AMTHE guard.
func VerifyAmtheAccessToken(token, serverPublicHex string, o AccessTokenOptions) (Claims, error) {
	jwk, err := ServerJWK(serverPublicHex)
	if err != nil {
		return nil, err
	}
	claims, err := VerifyJWT(token, []JWK{jwk}, VerifyOptions{Issuer: orDefault(o.Issuer, "amthe"), Audience: o.Audience,
		Now: o.Now, Leeway: 5, Algs: []string{"EdDSA"}})
	if err != nil {
		return nil, err
	}
	var details []map[string]any
	if l, ok := claims["authorization_details"].([]any); ok {
		for _, d := range l {
			if m, ok := d.(map[string]any); ok && m["type"] == "amthe_action" {
				details = append(details, m)
			}
		}
	}
	if o.Action != "" {
		found := false
		for _, d := range details {
			if l, ok := d["actions"].([]any); ok {
				for _, a := range l {
					if a == o.Action {
						found = true
					}
				}
			}
		}
		if !found {
			return nil, oauthErr("wrong_action")
		}
	}
	if o.Amount != "" {
		want, err := LedgerAmount(o.Amount)
		if err != nil {
			return nil, oauthErr("wrong_amount")
		}
		found := false
		for _, d := range details {
			var s string
			switch v := d["amount"].(type) {
			case string:
				s = v
			case json.Number:
				s = v.String()
			case float64, int64:
				s = fmt.Sprint(v)
			default:
				continue
			}
			if got, err := LedgerAmount(s); err == nil && got == want {
				found = true
			}
		}
		if !found {
			return nil, oauthErr("wrong_amount")
		}
	}
	return claims, nil
}

// AuthorizeOAuth returns the AMTHE token AND an OAuth access JWT for audience
// (spec 7.12), for an API that can only check a JWT. The JWT is signed by the
// server key (EdDSA), with authorization_details (RFC 9396). Returns
// *ActionDenied when refused.
func (a *Agent) AuthorizeOAuth(action, audience string, o AuthorizeOptions) (*Token, string, error) {
	o.JWT, o.Audience = true, audience
	allowed, r, err := a.RequestAction(action, o)
	if err != nil {
		return nil, "", err
	}
	var t *Token
	if allowed {
		t = TokenFromFields(r.Intent)
	}
	jwt := r.Intent["access_token"]
	if t == nil || jwt == "" {
		return nil, "", &ActionDenied{Action: action, Reason: orDefault(r.Intent["reason"], orDefault(r.Intent["purpose"], "refuse")),
			Rule: r.Intent["rule"], RuleText: r.Intent["rule_text"], Response: r}
	}
	return t, jwt, nil
}
