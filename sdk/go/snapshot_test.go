// SPDX-License-Identifier: Apache-2.0
package amthe

import (
	"crypto/ed25519"
	"encoding/hex"
	"errors"
	"fmt"
	"testing"
)

func reasonOf(err error) string {
	var u *Unauthorized
	if err == nil {
		return "ok"
	}
	if errors.As(err, &u) {
		return u.Reason
	}
	return err.Error()
}

// Same hashes as amthe_guard.snapshot_sha256 (Python) and snapshotSha256 (TypeScript).
func TestSnapshotVectors(t *testing.T) {
	vectors := []struct {
		v    any
		want string
	}{
		{[]byte("80"), "b5bc8073cf42f4531a71955788e874610c3e12774834632a3ad5f2efd8e25190"},
		{"80", "5f16cd599f06818242aa20be46f94fb2d0b91f4cdbb6653016f936a15af57c51"},
		{80, "b5f4d70ab9bb5d5ad13a770e3cf8b24ac5307e0d5a84001cf4cff253897036f7"},
		{map[string]any{"total": 80, "iban": "FR76"}, "fd705cd3d3f3299c4de613bec057d16c5af6de9f8caafd2195f2e8116f528811"},
		{[]any{1, "é", nil, true, 1.5}, "77d8dd49bd56c0edea380794c770ca545d06db23abf49f52737198597d004a1f"},
	}
	for _, c := range vectors {
		got, err := SnapshotSHA256(c.v)
		if err != nil || got != c.want {
			t.Errorf("%#v: %s %v", c.v, got, err)
		}
	}
}

func TestSnapshotRefusals(t *testing.T) {
	book := map[string]any{"F-12": map[string]any{"total": 80, "iban": "FR76"}}
	load := func(ref any) (any, error) {
		if x, ok := book[fmt.Sprint(ref)]; ok {
			return x, nil
		}
		return nil, errors.New("absent")
	}
	res := map[string]Resolver{"invoice_id": load}
	args, err := WithSnapshots(map[string]any{"invoice_id": "F-12"}, res)
	if err != nil || reasonOf(VerifySnapshots(args, res)) != "ok" {
		t.Fatal(err)
	}
	cases := []struct {
		mutate func(map[string]any)
		want   string
	}{
		{func(a map[string]any) { delete(a, SnapshotKey) }, "snapshot_missing:invoice_id"},
		{func(a map[string]any) { a[SnapshotKey] = map[string]any{} }, "snapshot_missing:invoice_id"},
		{func(a map[string]any) {
			a[SnapshotKey] = map[string]any{"invoice_id": a[SnapshotKey].(map[string]any)["invoice_id"], "other": "x"}
		}, "snapshot_unexpected:other"},
		{func(a map[string]any) { a[SnapshotKey] = []any{"x"} }, "snapshot_malformed"},
		{func(a map[string]any) { a[SnapshotKey] = map[string]any{"invoice_id": 7} }, "snapshot_malformed"},
		{func(a map[string]any) { a[SnapshotKey] = map[string]any{"invoice_id": "00"} }, "snapshot_changed:invoice_id"},
		{func(a map[string]any) { a["invoice_id"] = "F-99" }, "snapshot_unavailable:invoice_id"},
		{func(a map[string]any) { delete(a, "invoice_id") }, "snapshot_arg_missing:invoice_id"},
	}
	for _, c := range cases {
		a := map[string]any{}
		for k, v := range args {
			a[k] = v
		}
		c.mutate(a)
		if got := reasonOf(VerifySnapshots(a, res)); got != c.want {
			t.Errorf("want %s, got %s", c.want, got)
		}
	}
	if _, err := WithSnapshots(map[string]any{"invoice_id": "F-12", SnapshotKey: 1}, res); err == nil {
		t.Error("$resolved is reserved")
	}
}

func TestRunRefusesAnInvoiceChangedAfterAuthorization(t *testing.T) {
	pub, priv, _ := ed25519.GenerateKey(nil)
	g, err := NewGuard(hex.EncodeToString(pub))
	if err != nil {
		t.Fatal(err)
	}
	g.RequireProof, g.Clock = false, func() float64 { return 1010 }
	token := func(args any, id string) *Token {
		h, _ := ArgsSHA256(args)
		tk := &Token{Agent: "bot", Action: "pay_invoice", RequestID: id, IssuedAt: 1000, ExpiresAt: 1060,
			AuditHash: "sha256:" + fmt.Sprintf("%064d", 0), ArgsSHA256: h}
		tk.Signature = hex.EncodeToString(ed25519.Sign(priv, TokenMessage(tk)))
		return tk
	}
	book := map[string]any{"F-12": map[string]any{"total": 80, "iban": "FR76"}}
	res := map[string]Resolver{"invoice_id": func(ref any) (any, error) { return book[fmt.Sprint(ref)], nil }}
	paid := 0
	pay := func() error { paid++; return nil }
	run := func(args map[string]any, id string, r map[string]Resolver) string {
		return reasonOf(g.Run(token(args, id), "pay_invoice", pay,
			CheckOptions{Args: args, HasArgs: true, Resolvers: r}))
	}

	args, _ := WithSnapshots(map[string]any{"invoice_id": "F-12"}, res)
	if got := run(args, "r1", res); got != "ok" || paid != 1 {
		t.Fatalf("%s %d", got, paid)
	}
	later, _ := WithSnapshots(map[string]any{"invoice_id": "F-12"}, res)
	book["F-12"] = map[string]any{"total": 80, "iban": "GB33"}
	if got := run(later, "r2", res); got != "snapshot_changed:invoice_id" {
		t.Fatal(got)
	}
	if got := run(later, "r2", res); got != "already_used" {
		t.Fatal("token burned:", got)
	}
	fresh, _ := WithSnapshots(map[string]any{"invoice_id": "F-12"}, res)
	if got := run(fresh, "r3", nil); got != "snapshot_not_checked" {
		t.Fatal(got)
	}
	if got := run(map[string]any{"invoice_id": "F-12"}, "r4", res); got != "snapshot_missing:invoice_id" {
		t.Fatal(got)
	}
	if paid != 1 {
		t.Fatal("paid", paid)
	}
}

func TestAStepStaysUsedAfterItsTokenExpires(t *testing.T) {
	// Lost response, retry after expiry: a second token for the same step
	// (other dates) does not run the action again (2026-12-15).
	pub, priv, _ := ed25519.GenerateKey(nil)
	g, err := NewGuard(hex.EncodeToString(pub))
	if err != nil {
		t.Fatal(err)
	}
	now := 1010.0
	g.RequireProof, g.RequireArgs, g.StepMemory, g.Clock = false, false, 3600, func() float64 { return now }
	token := func(issued, expires int64) *Token {
		tk := &Token{Agent: "bot", Action: "pay", RequestID: "INV-7", IssuedAt: issued, ExpiresAt: expires,
			AuditHash: "sha256:" + fmt.Sprintf("%064d", issued)}
		tk.Signature = hex.EncodeToString(ed25519.Sign(priv, TokenMessage(tk)))
		return tk
	}
	runs := 0
	pay := func() error { runs++; return nil }
	if err := g.Run(token(1000, 1060), "pay", pay, CheckOptions{}); err != nil {
		t.Fatal(err)
	}
	now = 1200
	if got := reasonOf(g.Run(token(1190, 1250), "pay", pay, CheckOptions{})); got != "already_used" {
		t.Fatal(got)
	}
	g.Forget("bot", "INV-7")
	if err := g.Run(token(1190, 1250), "pay", pay, CheckOptions{}); err != nil || runs != 2 {
		t.Fatal(err, runs)
	}
}

// The args hash of order 42 moved into AuditHash keeps the signed text; a
// guard that allows unbound args must still refuse it (fuzzing, 2026-12-19).
func TestALineBreakCannotMoveASignedField(t *testing.T) {
	pub, priv, _ := ed25519.GenerateKey(nil)
	g, _ := NewGuard(hex.EncodeToString(pub))
	g.RequireProof, g.RequireArgs, g.Clock = false, false, func() float64 { return 1010 }
	h, _ := ArgsSHA256(map[string]any{"order_id": 42})
	tk := &Token{Agent: "bot", Action: "refund_order", RequestID: "r1", IssuedAt: 1000, ExpiresAt: 1060,
		AuditHash: "sha256:ab", Amount: "80", ArgsSHA256: h}
	tk.Signature = hex.EncodeToString(ed25519.Sign(priv, TokenMessage(tk)))
	moved := *tk
	moved.AuditHash, moved.Amount, moved.ArgsSHA256 = "sha256:ab\namount=80\nargs_sha256="+h, "", ""
	if string(TokenMessage(&moved)) != string(TokenMessage(tk)) {
		t.Fatal("the signed text should be the same")
	}
	err := g.Check(&moved, "refund_order", CheckOptions{Agent: "bot", Args: map[string]any{"order_id": 43}, HasArgs: true})
	if reasonOf(err) != "bad_signature" {
		t.Fatalf("got %v", err)
	}
}
