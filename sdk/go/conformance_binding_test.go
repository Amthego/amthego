// SPDX-License-Identifier: Apache-2.0
package amthe

// Shared vectors (conformance/vectors.json, 2026-12-22, red team): the key
// proof, the exact arguments, the argument bodies and the amounts give the
// same verdicts in the five SDKs.

import (
	"errors"
	"path/filepath"
	"testing"
)

type bindingFile struct {
	Token struct {
		ServerPublicKey string `json:"server_public_key"`
	} `json:"token"`
	Binding struct {
		ProofMessage string `json:"proof_message"`
		Bound        struct {
			Fields    map[string]any `json:"fields"`
			Message   string         `json:"message"`
			Signature string         `json:"signature"`
		} `json:"bound"`
		Unbound struct {
			Fields    map[string]any `json:"fields"`
			Message   string         `json:"message"`
			Signature string         `json:"signature"`
		} `json:"unbound"`
		Cases []struct {
			Case         string  `json:"case"`
			Token        string  `json:"token"`
			Body         string  `json:"body"`
			Proof        *string `json:"proof"`
			Args         *string `json:"args"`
			RequireProof bool    `json:"require_proof"`
			RequireArgs  bool    `json:"require_args"`
			Expect       string  `json:"expect"`
		} `json:"cases"`
	} `json:"binding"`
	ServerKeys struct {
		Cases []struct {
			Case   string `json:"case"`
			Keys   string `json:"keys"`
			Expect string `json:"expect"`
		} `json:"cases"`
	} `json:"server_keys"`
	Args []struct {
		Body   string  `json:"body"`
		SHA256 *string `json:"sha256"`
	} `json:"args"`
	Amounts []struct {
		A     string `json:"a"`
		B     string `json:"b"`
		Equal bool   `json:"equal"`
	} `json:"amounts"`
}

func vectorToken(f map[string]any, sig string) Token {
	s := func(k string) string { v, _ := f[k].(string); return v }
	return Token{Agent: s("agent"), Action: s("action"), RequestID: s("request_id"),
		IssuedAt: int64(f["issued_at"].(float64)), ExpiresAt: int64(f["expires_at"].(float64)),
		AuditHash: s("audit_hash"), Amount: s("amount"), AgentKey: s("agent_key"), ArgsSHA256: s("args_sha256"),
		Signature: sig}
}

func TestBindingVectors(t *testing.T) {
	var v bindingFile
	loadJSON(t, filepath.Join("..", "..", "conformance", "vectors.json"), &v)
	runBinding(t, &v, v.Token.ServerPublicKey, "")
}

// Several server keys (2026-12-22): same verdicts, or bad_signature, or no guard.
func TestServerKeysVectors(t *testing.T) {
	var v bindingFile
	loadJSON(t, filepath.Join("..", "..", "conformance", "vectors.json"), &v)
	for _, k := range v.ServerKeys.Cases {
		if k.Expect == "bad_key" {
			if _, err := NewGuard(k.Keys); err == nil {
				t.Fatalf("%s : garde construit", k.Case)
			}
			continue
		}
		force := ""
		if k.Expect == "bad_signature" {
			force = "bad_signature"
		}
		runBinding(t, &v, k.Keys, force)
	}
}

func runBinding(t *testing.T, v *bindingFile, keys, force string) {
	b := v.Binding
	bound := vectorToken(b.Bound.Fields, b.Bound.Signature)
	unbound := vectorToken(b.Unbound.Fields, b.Unbound.Signature)
	if string(TokenMessage(&bound)) != b.Bound.Message || string(TokenMessage(&unbound)) != b.Unbound.Message {
		t.Fatal("message du jeton different")
	}
	if string(ProofMessage(&bound, []byte(`{"amount":80,"order_id":42}`))) != b.ProofMessage {
		t.Fatal("message de preuve different")
	}
	for _, c := range b.Cases {
		tok := bound
		if c.Token == "unbound" {
			tok = unbound
		}
		g, err := NewGuard(keys)
		if err != nil {
			t.Fatal(err)
		}
		g.Skew, g.Clock = 0, func() float64 { return 1010 }
		g.RequireProof, g.RequireArgs = c.RequireProof, c.RequireArgs
		o := CheckOptions{Agent: "bot", Amount: "80", Body: []byte(c.Body)}
		if c.Proof != nil {
			o.Proof = *c.Proof
		}
		if c.Args != nil {
			args, err := ParseArgs([]byte(*c.Args))
			if err != nil {
				t.Fatalf("%s : %v", c.Case, err)
			}
			o.Args, o.HasArgs = args, true
		}
		got := "ok"
		var u *Unauthorized
		if err := g.Check(&tok, "refund_order", o); errors.As(err, &u) {
			got = u.Reason
		} else if err != nil {
			t.Fatal(err)
		}
		want := c.Expect
		if force != "" {
			want = force
		}
		if got != want {
			t.Fatalf("%s [%s] : %s, attendu %s", c.Case, keys, got, want)
		}
	}
}

func TestArgsBodyVectors(t *testing.T) {
	var v bindingFile
	loadJSON(t, filepath.Join("..", "..", "conformance", "vectors.json"), &v)
	for _, a := range v.Args {
		var got *string
		if args, err := ParseArgs([]byte(a.Body)); err == nil {
			if h, err := ArgsSHA256(args); err == nil {
				got = &h
			}
		}
		if (got == nil) != (a.SHA256 == nil) || (got != nil && *got != *a.SHA256) {
			t.Fatalf("%.80q : %v, attendu %v", a.Body, orRefused(got), orRefused(a.SHA256))
		}
	}
}

func orRefused(s *string) string {
	if s == nil {
		return "<refuse>"
	}
	return *s
}

func TestAmountVectors(t *testing.T) {
	var v bindingFile
	loadJSON(t, filepath.Join("..", "..", "conformance", "vectors.json"), &v)
	for _, a := range v.Amounts {
		x, ok1 := Decimal(a.A)
		y, ok2 := Decimal(a.B)
		if (ok1 && ok2 && x == y) != a.Equal {
			t.Fatalf("%q / %q : attendu %v", a.A, a.B, a.Equal)
		}
	}
}
