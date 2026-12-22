// SPDX-License-Identifier: Apache-2.0
package amthe

import (
	"context"
	"crypto"
	"crypto/ecdsa"
	"crypto/ed25519"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/rsa"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"math/big"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func TestLedgerAmountIsExact(t *testing.T) {
	for in, want := range map[string]string{"100.50": "100.5", "1e3": "1000", "-0.0": "0", "0.0000000001": "0.0000000001",
		"100.0000000001": "100.0000000001", "+7": "7", "-2.50e-1": "-0.25", ".5": "0.5", "5.": "5"} {
		if got, err := LedgerAmount(in); err != nil || got != want {
			t.Errorf("%s : %q %v", in, got, err)
		}
	}
	for _, in := range []string{"", "abc", "1e1001", "NaN", "1,5", "."} {
		if _, err := LedgerAmount(in); err == nil {
			t.Errorf("%q accepte", in)
		}
	}
}

func b64j(v any) string {
	b, _ := json.Marshal(v)
	return base64.RawURLEncoding.EncodeToString(b)
}

func signJWT(t *testing.T, header, claims map[string]any, sign func([]byte) []byte) string {
	t.Helper()
	data := b64j(header) + "." + b64j(claims)
	return data + "." + base64.RawURLEncoding.EncodeToString(sign([]byte(data)))
}

func TestVerifyJWTThreeAlgorithmsClosedByDefault(t *testing.T) {
	now := float64(time.Now().Unix())
	claims := map[string]any{"iss": "https://as.example", "aud": []string{"api"}, "exp": now + 60, "scope": "read pay"}
	opts := VerifyOptions{Issuer: "https://as.example", Audience: "api"}

	rk, _ := rsa.GenerateKey(rand.Reader, 2048)
	rjwk := JWK{"kty": "RSA", "kid": "r1", "n": base64.RawURLEncoding.EncodeToString(rk.N.Bytes()),
		"e": base64.RawURLEncoding.EncodeToString(big.NewInt(int64(rk.E)).Bytes())}
	rs := signJWT(t, map[string]any{"alg": "RS256", "kid": "r1"}, claims, func(d []byte) []byte {
		h := sha256.Sum256(d)
		s, _ := rsa.SignPKCS1v15(rand.Reader, rk, crypto.SHA256, h[:])
		return s
	})
	ek, _ := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	pad := func(b []byte) []byte { return append(make([]byte, 32-len(b)), b...) }
	ejwk := JWK{"kty": "EC", "crv": "P-256", "kid": "e1", "x": base64.RawURLEncoding.EncodeToString(pad(ek.X.Bytes())),
		"y": base64.RawURLEncoding.EncodeToString(pad(ek.Y.Bytes()))}
	es := signJWT(t, map[string]any{"alg": "ES256", "kid": "e1"}, claims, func(d []byte) []byte {
		h := sha256.Sum256(d)
		r, s, _ := ecdsa.Sign(rand.Reader, ek, h[:])
		return append(pad(r.Bytes()), pad(s.Bytes())...)
	})
	pub, priv, _ := ed25519.GenerateKey(rand.Reader)
	ojwk := JWK{"kty": "OKP", "crv": "Ed25519", "kid": "o1", "x": base64.RawURLEncoding.EncodeToString(pub)}
	ed := signJWT(t, map[string]any{"alg": "EdDSA", "kid": "o1"}, claims, func(d []byte) []byte { return ed25519.Sign(priv, d) })
	keys := []JWK{rjwk, ejwk, ojwk}
	for _, tok := range []string{rs, es, ed} {
		if _, err := VerifyJWT(tok, keys, opts); err != nil {
			t.Fatal(err)
		}
	}
	why := func(tok string, keys []JWK, o VerifyOptions) string {
		_, err := VerifyJWT(tok, keys, o)
		var e *OAuthError
		if errors.As(err, &e) {
			return e.Reason
		}
		return "ok"
	}
	parts := strings.Split(ed, ".")
	none := b64j(map[string]any{"alg": "none"}) + "." + parts[1] + "."
	hs := b64j(map[string]any{"alg": "HS256", "kid": "o1"}) + "." + parts[1] + "." + parts[2]
	forged := parts[0] + "." + b64j(map[string]any{"iss": "https://as.example", "aud": "api", "exp": now + 60, "sub": "mallory"}) + "." + parts[2]
	// A key of one type for an alg of another: RS256 header with the EC kid.
	confused := b64j(map[string]any{"alg": "RS256", "kid": "e1"}) + "." + parts[1] + "." + parts[2]
	expired := signJWT(t, map[string]any{"alg": "EdDSA", "kid": "o1"}, map[string]any{"iss": "https://as.example", "aud": "api", "exp": now - 120},
		func(d []byte) []byte { return ed25519.Sign(priv, d) })
	future := signJWT(t, map[string]any{"alg": "EdDSA", "kid": "o1"}, map[string]any{"iss": "https://as.example", "aud": "api", "exp": now + 999, "nbf": now + 600},
		func(d []byte) []byte { return ed25519.Sign(priv, d) })
	dup := b64j(map[string]any{"alg": "EdDSA", "kid": "o1"}) + "." +
		base64.RawURLEncoding.EncodeToString([]byte(`{"iss":"https://as.example","aud":"api","exp":9999999999,"sub":"a","sub":"b"}`)) + "." + parts[2]
	for _, c := range []struct {
		tok, want string
		keys      []JWK
		o         VerifyOptions
	}{
		{none, "alg_not_allowed", keys, opts},
		{hs, "alg_not_allowed", keys, opts},
		{forged, "bad_signature", keys, opts},
		{confused, "alg_key_mismatch", keys, opts},
		{ed, "unknown_kid", []JWK{rjwk}, opts},
		{ed, "wrong_issuer", keys, VerifyOptions{Issuer: "other", Audience: "api"}},
		{ed, "wrong_audience", keys, VerifyOptions{Issuer: "https://as.example", Audience: "other"}},
		{expired, "expired", keys, opts},
		{future, "not_yet_valid", keys, opts},
		{ed, "insufficient_scope", keys, VerifyOptions{Issuer: "https://as.example", Audience: "api", RequiredScopes: []string{"admin"}}},
		{ed, "alg_not_allowed", keys, VerifyOptions{Issuer: "https://as.example", Audience: "api", Algs: []string{"RS256"}}},
		{"a.b", "malformed", keys, opts},
		{dup, "malformed", keys, opts},
	} {
		if got := why(c.tok, c.keys, c.o); got != c.want {
			t.Errorf("%s : %s", c.want, got)
		}
	}
	if _, err := VerifyJWT(ed, keys, VerifyOptions{Issuer: "https://as.example", Audience: "api", RequiredScopes: []string{"pay"}}); err != nil {
		t.Fatal(err)
	}
	if _, err := NewJwksCache("http://as.example/jwks"); err == nil {
		t.Fatal("JWKS en clair acceptee")
	}
	// The JWKS cache: a kid that appears after a rotation is fetched again.
	c, _ := NewJwksCache("https://as.example/jwks")
	served := []JWK{rjwk}
	c.Fetch = func() ([]byte, error) { return json.Marshal(map[string]any{"keys": served}) }
	if _, err := VerifyJWTWithJWKS(rs, c, opts); err != nil {
		t.Fatal(err)
	}
	served = []JWK{rjwk, ojwk}
	if _, err := VerifyJWTWithJWKS(ed, c, opts); err != nil {
		t.Fatal(err)
	}
}

func TestLiveReceiptsLedgerOAuthAndToolGuard(t *testing.T) {
	dir, port := startServer(t, "AMTHE_SERVER_NAME=acme", "AMTHE_EXECUTORS=gate_*", "AMTHE_LEDGER_SOURCES=ledger_*",
		"AMTHE_LEDGER_ACTIONS=ship_*")
	pubb, _ := os.ReadFile(filepath.Join(dir, "amthe_adn.db.server_key.pub"))
	key := strings.TrimSpace(string(pubb))
	owner, bot, gate, bank := newTestAgent(t, dir, "owner_rc", port), newTestAgent(t, dir, "bot_rc", port),
		newTestAgent(t, dir, "gate_rc", port), newTestAgent(t, dir, "ledger_rc", port)
	// A ledger mismatch stops bot_rc (on purpose): OAuth and tools use bot_oa.
	oa := newTestAgent(t, dir, "bot_oa", port)
	for _, a := range []*Agent{owner, bot, gate, bank, oa} {
		mustRegister(t, a)
	}
	if r, err := owner.SendRelations([]Fields{
		{"type": "PERFORM", "subject": "bot_rc", "object": "pay_invoice", "modality": "MAY"},
		{"type": "PERFORM", "subject": "bot_oa", "object": "refund_order", "modality": "MAY", "amount_at_most": "100"},
	}); err != nil || r.Meta["status"] == "error" {
		t.Fatalf("politique : %v", err)
	}

	// Execution receipt and signed status.
	iban := "FR7630006000011234567890189"
	tok, err := bot.Authorize("pay_invoice", AuthorizeOptions{Amount: "499", Args: map[string]any{"iban": iban, "currency": "EUR"}, HasArgs: true})
	if err != nil {
		t.Fatal(err)
	}
	if st, err := bot.ExecutionStatus(tok.AuditHash, "", key); err != nil || st["status"] != "pending" {
		t.Fatalf("statut : %v %v", st, err)
	}
	if _, err := bot.ReportExecution(tok.AuditHash, "ok", ExecutionOptions{}); reason(err) == "ok" {
		t.Fatal("l'agent donne son propre recu")
	}
	rc, err := gate.ReportExecution(tok.AuditHash, "ok", ExecutionOptions{Result: map[string]any{"paid": true}, HasResult: true, ServerKey: key})
	if err != nil || rc["status"] != "ok" || len(rc["result_sha256"]) != 64 {
		t.Fatalf("recu : %v %v", rc, err)
	}
	// Same result hash as the other SDKs: canonical JSON.
	if h, _ := ResultSHA256(map[string]any{"paid": true}); h != rc["result_sha256"] {
		t.Fatal("empreinte du resultat")
	}
	changed := Fields{}
	for k, v := range rc {
		changed[k] = v
	}
	changed["status"] = "failed"
	if got := reason(VerifyExecutionReceipt(changed, key)); got != "bad_receipt_hash" {
		t.Fatal(got)
	}
	if _, err := gate.ReportExecution(tok.AuditHash, "ok", ExecutionOptions{}); reason(err) == "ok" {
		t.Fatal("deux recus")
	}

	// Ledger: the bank writes the IBAN another way, the same once normalized.
	ref := func() string { return "pi_" + newID()[:16] }
	out, err := bank.ReportLedger(ref(), "pay_invoice", "settled", LedgerOptions{AuditHash: tok.AuditHash, Amount: "499", Currency: "eur",
		PayeeArg: "iban", Payee: "fr7630006000011234567890189", ServerKey: key})
	if err != nil || out["verdict"] != "verified" || out["payee_checked"] != "true" || out["agent"] != "bot_rc" {
		t.Fatalf("grand livre : %v %v", out, err)
	}
	changed = Fields{}
	for k, v := range out {
		changed[k] = v
	}
	changed["verdict"] = "ghost"
	if got := reason(VerifyLedgerEntry(changed, key)); got != "bad_entry_hash" {
		t.Fatal(got)
	}
	if st, err := bot.ExecutionStatus(tok.AuditHash, "", key); err != nil || st["status"] != "ok" || st["ledger"] != "verified" {
		t.Fatalf("statut : %v %v", st, err)
	}
	t2, _ := bot.Authorize("pay_invoice", AuthorizeOptions{Amount: "100.0000000001"})
	if _, err := bot.ReportLedger(ref(), "pay_invoice", "settled", LedgerOptions{AuditHash: t2.AuditHash, Amount: "100.0000000001"}); reason(err) == "ok" {
		t.Fatal("l'agent confirme son propre paiement")
	}
	if v, err := bank.ReportLedger(ref(), "pay_invoice", "settled", LedgerOptions{AuditHash: t2.AuditHash, Amount: "100.0000000002"}); err != nil || v["verdict"] != "mismatch_amount" {
		t.Fatalf("montant exact : %v %v", v, err)
	}
	if v, err := bank.ReportLedger(ref(), "pay_invoice", "settled", LedgerOptions{}); err != nil || v["verdict"] != "ghost" {
		t.Fatalf("fantome : %v %v", v, err)
	}

	// OAuth access JWT signed by the server key.
	aud := "https://billing.example/api"
	ot, jwt, err := oa.AuthorizeOAuth("refund_order", aud, AuthorizeOptions{Amount: "80", BindKey: true,
		Args: map[string]any{"order_id": 42}, HasArgs: true, Resource: "order:17"})
	if err != nil {
		t.Fatal(err)
	}
	if _, _, err := oa.AuthorizeOAuth("wipe_db", aud, AuthorizeOptions{}); reason(err) == "ok" {
		t.Fatal("wipe_db en JWT")
	}
	sj, _ := ServerJWK(key)
	claims, err := VerifyJWT(jwt, []JWK{sj}, VerifyOptions{Issuer: "acme", Audience: aud, Algs: []string{"EdDSA"}})
	if err != nil || claims["sub"] != "bot_oa" || claims["jti"] != ot.AuditHash {
		t.Fatalf("claims : %v %v", claims, err)
	}
	d := claims["authorization_details"].([]any)[0].(map[string]any)
	if d["type"] != "amthe_action" || d["amount"] != "80" || d["args_sha256"] != ot.ArgsSHA256 || d["resource"] != "order:17" {
		t.Fatalf("details : %v", d)
	}
	if _, err := VerifyAmtheAccessToken(jwt, key, AccessTokenOptions{Audience: aud, Issuer: "acme", Action: "refund_order", Amount: "80.0"}); err != nil {
		t.Fatal(err)
	}
	for _, c := range []struct {
		o    AccessTokenOptions
		want string
	}{
		{AccessTokenOptions{Audience: aud, Issuer: "acme", Action: "wipe_db"}, "wrong_action"},
		{AccessTokenOptions{Audience: aud, Issuer: "acme", Amount: "81"}, "wrong_amount"},
		{AccessTokenOptions{Audience: "https://other.example", Issuer: "acme"}, "wrong_audience"},
		{AccessTokenOptions{Audience: aud, Issuer: "other"}, "wrong_issuer"},
	} {
		_, err := VerifyAmtheAccessToken(jwt, key, c.o)
		var e *OAuthError
		if !errors.As(err, &e) || e.Reason != c.want {
			t.Errorf("%s : %v", c.want, err)
		}
	}

	// Tool guard: a LangChainGo-shaped tool runs only with a verified token.
	g, err := NewGuard(key)
	if err != nil {
		t.Fatal(err)
	}
	ran := []string{}
	refund := &fakeTool{name: "refund_order", fn: func(in string) string { ran = append(ran, in); return "refunded" }}
	tg := &ToolGate{Agent: oa, Guard: g}
	guarded := GuardTool(refund, tg, ToolGuardOptions{AmountArg: "amount"})
	if guarded.Name() != "refund_order" || guarded.Description() != refund.Description() {
		t.Fatal("outil change")
	}
	ctx := context.Background()
	if out, err := guarded.Call(ctx, `{"order_id":42,"amount":80}`); err != nil || out != "refunded" {
		t.Fatalf("permis : %q %v", out, err)
	}
	if len(ran) != 1 || ran[0] != `{"amount":80,"order_id":42}` {
		t.Fatalf("arguments : %v", ran)
	}
	refusal, err := guarded.Call(ctx, `{"order_id":42,"amount":500}`)
	if err != nil || !strings.HasPrefix(refusal, `Refused by Amthego: action "refund_order", reason conditions_not_met, rule "MAY refund_order <=100"`) ||
		!strings.HasSuffix(refusal, "The tool was not run.") {
		t.Fatalf("refus : %q %v", refusal, err)
	}
	for in, want := range map[string]string{`{"order_id":42}`: "missing_amount", `[1]`: "arguments_illisibles",
		`{"amount":1,"amount":2}`: "arguments_illisibles"} {
		if out, _ := guarded.Call(ctx, in); !strings.Contains(out, "reason "+want) {
			t.Errorf("%s : %s", in, out)
		}
	}
	raise := GuardTool(refund, tg, ToolGuardOptions{AmountArg: "amount", OnDeny: "raise"})
	if _, err := raise.Call(ctx, `{"order_id":1,"amount":500}`); reason(err) != "conditions_not_met" {
		t.Fatal(reason(err))
	}
	other := GuardTool(refund, tg, ToolGuardOptions{Action: "wipe_db"})
	if out, _ := other.Call(ctx, `{}`); !strings.Contains(out, "reason default_deny_no_explicit_permission") {
		t.Fatal(out)
	}
	// A guard that trusts another server key: the token does not pass, the tool does not run.
	wrongPub, _, _ := ed25519.GenerateKey(rand.Reader)
	wg, _ := NewGuard(hex.EncodeToString(wrongPub))
	if out, _ := GuardTool(refund, &ToolGate{Agent: oa, Guard: wg}, ToolGuardOptions{AmountArg: "amount"}).Call(ctx, `{"amount":1}`); !strings.Contains(out, "reason jeton_invalide:bad_signature") {
		t.Fatal(out)
	}
	// Server gone: closed.
	down := &ToolGate{Agent: NewAgentWithKey("bot_oa", make([]byte, 32)), Guard: g}
	down.Agent.Port = freePort(t)
	if out, _ := GuardTool(refund, down, ToolGuardOptions{AmountArg: "amount"}).Call(ctx, `{"amount":1}`); !strings.Contains(out, "amthe_indisponible") {
		t.Fatal(out)
	}
	if len(ran) != 1 {
		t.Fatalf("%d executions", len(ran))
	}
}

type fakeTool struct {
	name string
	fn   func(string) string
}

func (f *fakeTool) Name() string        { return f.name }
func (f *fakeTool) Description() string { return "Refund an order." }
func (f *fakeTool) Call(_ context.Context, in string) (string, error) {
	return f.fn(in), nil
}

// Required evidence (2026-12-22), as sdk/typescript/test/receipts_live.test.ts:
// declared by its source only, compared with the arguments, voided.
func TestLiveRequiredEvidence(t *testing.T) {
	dir, port := startServer(t, "AMTHE_EVIDENCE_SOURCES=invoice:reader_*", "AMTHE_EVIDENCE_REQUIRED=deliver_*:invoice(invoice_id;to_iban,amount)")
	pubb, _ := os.ReadFile(filepath.Join(dir, "amthe_adn.db.server_key.pub"))
	key := strings.TrimSpace(string(pubb))
	owner, co, bot, reader := newTestAgent(t, dir, "owner_ev", port), newTestAgent(t, dir, "owner_ev2", port),
		newTestAgent(t, dir, "bot_ev", port), newTestAgent(t, dir, "reader_ev", port)
	for _, a := range []*Agent{owner, co, bot, reader} {
		mustRegister(t, a)
	}
	// An action that requires evidence is a protected payment: its rule comes
	// from TWO authors, published identically.
	rule := []Fields{{"type": "PERFORM", "subject": "bot_ev", "object": "deliver_order", "modality": "MAY", "amount_at_most": "1000"}}
	for _, a := range []*Agent{owner, co} {
		if _, err := a.PublishPolicy(rule, key, 0); err != nil {
			t.Fatal(err)
		}
	}
	// A wrong server key: no valid receipt.
	if _, err := owner.PublishPolicy(rule, strings.Repeat("00", 32), 1); err == nil {
		t.Fatal("recu accepte sous une autre cle")
	} else if _, ok := err.(*PolicyNotConfirmed); !ok {
		t.Fatal(err)
	}
	inv := "F-" + newID()[:8]
	iban := "FR7630006000011234567890189"
	try := func(amount int) (string, string) {
		args := map[string]any{"invoice_id": inv, "to_iban": iban, "amount": amount}
		_, err := bot.Authorize("deliver_order", AuthorizeOptions{Amount: itoa(amount), Args: args, HasArgs: true})
		var d *ActionDenied
		if errors.As(err, &d) {
			return d.Reason, d.Rule
		}
		if err != nil {
			t.Fatal(err)
		}
		return "allowed", ""
	}
	if got, _ := try(500); got != "evidence_missing" {
		t.Fatal(got)
	}
	if _, err := bot.SubmitEvidence("invoice", inv, map[string]any{"to_iban": iban, "amount": 500}, "", ""); reason(err) != "not_authorized" {
		t.Fatal(reason(err))
	}
	if _, err := reader.SubmitEvidence("invoice", inv, map[string]any{"to_iban": iban, "amount": 500}, "", ""); err != nil {
		t.Fatal(err)
	}
	if got, rule := try(900); got != "evidence_mismatch" || rule != "evidence:invoice.amount" {
		t.Fatal(got, rule)
	}
	if got, _ := try(500); got != "allowed" {
		t.Fatal(got)
	}
	if _, err := reader.VoidEvidence("invoice", inv, "facture annulee"); err != nil {
		t.Fatal(err)
	}
	if got, _ := try(500); got == "allowed" {
		t.Fatal("preuve annulee acceptee")
	}
}
