// SPDX-License-Identifier: Apache-2.0
package amthe

// The Go engine (LocalPolicy) gives EXACTLY the decisions of the server's
// Rust engine (`amthe_parser --decide-bundle`), on random bundles and
// requests, with and without `when=` conditions.

import (
	"bytes"
	"crypto/ed25519"
	"crypto/rand"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"fmt"
	mrand "math/rand"
	"os"
	"os/exec"
	"strings"
	"testing"
)

var decideBinary = binary

const lAgent = "bot"

var (
	lActions    = []string{"refund_order", "wipe_db", "liquidate", "send_email", "wire_transfer", "read_logs"}
	lModalities = []string{"MAY", "PERMIT", "MUST", "REQUIRE", "MUST_NOT", "FORBID", "SHOULD"}
	lAmounts    = []string{"0", "50", "100", "100.0", "1e2", "99.99", "abc", "-5", "1234567890123456", "+7", ".5"}
	lTimes      = []string{"1000", "2000", "1970-01-01T00:16:40Z", "1970-01-01", "1970-01-01T00:33:20+00:00", "bad", "1970-01-01T00:20:00"}
	lKeys       = []string{"amount_above", "amount_at_most", "if_fact", "unless_fact", "valid_from", "valid_until", "priority",
		"count_at_most", "total_at_most", "after_action", "within_secs", "reason_x"}
	lAttrs = []string{"owner", "total", "paid", "due", "level", "client", "region"}
	lWire  = []string{"c7", "c8", "80", "500", "true", "false", "null", "?", "2026-12-31", "2027-01-01", "eu", "-3.5"}
)

type lrng struct{ *mrand.Rand }

func pick[T any](r lrng, xs []T) T { return xs[r.Intn(len(xs))] }

func (r lrng) between(lo, hi int) int { return lo + r.Intn(hi-lo+1) }

func randRuleAttrs(r lrng) map[string]string {
	a := map[string]string{}
	for i := r.between(0, 3); i > 0; i-- {
		k := pick(r, lKeys)
		switch {
		case strings.HasPrefix(k, "amount") || strings.HasPrefix(k, "total"):
			a[k] = pick(r, lAmounts)
		case strings.HasSuffix(k, "fact"):
			a[k] = pick(r, []string{"incident_open", "consent", "bad fact"})
		case strings.HasPrefix(k, "valid"):
			a[k] = pick(r, lTimes)
		case k == "priority":
			a[k] = pick(r, []string{"0", "5", "-3", "2000", "x", "+1"})
		default:
			a[k] = pick(r, []string{"3", "0", "x", "read_secrets", "60"})
		}
	}
	return a
}

func randLocalBundle(r lrng, seq int) map[string]any {
	subjects := []string{lAgent, lAgent, "role:ops", "group:team", "alice"}
	rules := []map[string]any{}
	for i := r.between(0, 8); i > 0; i-- {
		rules = append(rules, map[string]any{"subject": pick(r, subjects), "object": pick(r, lActions),
			"modality": pick(r, lModalities), "authorized": r.Float64() < 0.8, "attrs": randRuleAttrs(r)})
	}
	t, f := []string{}, []string{}
	for _, x := range []string{"incident_open", "consent"} {
		if r.Float64() < 0.3 {
			t = append(t, x)
		} else if r.Float64() < 0.3 {
			f = append(f, x)
		}
	}
	opt := func(x string) []string {
		if r.Float64() < 0.5 {
			return []string{x}
		}
		return []string{}
	}
	return map[string]any{
		"version": BundleVersion, "agent": lAgent, "issued_at": 1000, "expires_at": 5000, "audit_seq": seq,
		"default": pick(r, []string{"allow", "deny"}), "authors": pick(r, []string{"anyone", "only"}), "rules": rules,
		"facts_true": t, "facts_false": f, "roles": opt("ops"), "groups": opt("team"),
		"stops":    pick(r, [][]string{{}, {}, {}, {"action:wipe_*"}, {"agent:bot"}, {"agent:alice"}, {"operator"}}),
		"governed": pick(r, [][]string{{}, {"refund_*"}, {"read_logs"}}), "server_only": pick(r, [][]string{{}, {"wire_*"}}),
	}
}

func randOperandText(r lrng) string {
	k := r.Float64()
	if k < 0.45 {
		return pick(r, []string{"resource", "principal"}) + "." + pick(r, append(append([]string{}, lAttrs...), "type", "id"))
	}
	if k < 0.55 {
		return pick(r, []string{"resource", "principal", "context.amount"})
	}
	return pick(r, []string{"'c7'", "'eu'", "80", "500", "-3.5", "true", "false", "null", "'2026-12-31'", "order:42", "'x'"})
}

func randExprText(r lrng, depth int) string {
	k := r.Float64()
	if depth > 2 || k < 0.45 {
		x := r.Float64()
		switch {
		case x < 0.1:
			return pick(r, []string{"resource", "principal"}) + " in " + pick(r, []string{"account:acme", "group:team", "order:42"})
		case x < 0.2:
			return pick(r, []string{"resource", "principal"}) + " has " + pick(r, lAttrs)
		case x < 0.3:
			return randOperandText(r)
		}
		return randOperandText(r) + " " + pick(r, []string{"==", "!=", "<", "<=", ">", ">="}) + " " + randOperandText(r)
	}
	if k < 0.6 {
		return "not " + randExprText(r, depth+1)
	}
	if k < 0.7 {
		return "(" + randExprText(r, depth+1) + ")"
	}
	return randExprText(r, depth+1) + " " + pick(r, []string{"and", "or"}) + " " + randExprText(r, depth+1)
}

func randAttrMap(r lrng) map[string]string {
	m := map[string]string{}
	for i := r.between(0, 4); i > 0; i-- {
		m[pick(r, lAttrs)] = pick(r, lWire)
	}
	return m
}

type lquery struct {
	Action   string   `json:"action"`
	Amount   *float64 `json:"amount"`
	Now      float64  `json:"now"`
	Resource *Entity  `json:"resource,omitempty"`
}

func signLocalBundle(t *testing.T, b any, key ed25519.PrivateKey) (string, string) {
	raw, err := json.Marshal(b)
	if err != nil {
		t.Fatal(err)
	}
	sig := ed25519.Sign(key, append([]byte(BundleVersion+"\n"), raw...))
	return base64.RawURLEncoding.EncodeToString(raw), hex.EncodeToString(sig)
}

func rustDecide(t *testing.T, pub, b64, sig string, qs []lquery) []LocalDecision {
	in, _ := json.Marshal(map[string]any{"server_key": pub, "agent": lAgent, "bundle": b64, "bundle_sig": sig, "load_now": 1000, "queries": qs})
	cmd := exec.Command(decideBinary, "--decide-bundle")
	cmd.Stdin = bytes.NewReader(in)
	out, err := cmd.Output()
	if err != nil {
		t.Fatalf("--decide-bundle: %v", err)
	}
	var rs []struct {
		Allowed bool    `json:"allowed"`
		Reason  string  `json:"reason"`
		Rule    *string `json:"rule"`
	}
	if err := json.Unmarshal(out, &rs); err != nil {
		t.Fatalf("%v: %s", err, out)
	}
	ds := make([]LocalDecision, len(rs))
	for i, x := range rs {
		ds[i] = LocalDecision{x.Allowed, x.Reason, ""}
		if x.Rule != nil {
			ds[i].Rule = *x.Rule
		}
	}
	return ds
}

func fp(x float64) *float64 { return &x }

func compareWithRust(t *testing.T, seed int64, bundles, perBundle int, withWhen bool) {
	if _, err := os.Stat(decideBinary); err != nil {
		t.Skip("cargo build --bin amthe_parser first")
	}
	pubKey, key, _ := ed25519.GenerateKey(rand.Reader)
	pub := hex.EncodeToString(pubKey)
	r := lrng{mrand.New(mrand.NewSource(seed))}
	compared := 0
	for n := 0; n < bundles; n++ {
		b := randLocalBundle(r, n)
		if withWhen {
			for _, rule := range b["rules"].([]map[string]any) {
				attrs := rule["attrs"].(map[string]string)
				if r.Float64() < 0.7 {
					if r.Float64() < 0.95 {
						attrs["when"] = randExprText(r, 0)
					} else {
						attrs["when"] = pick(r, []string{"resource.x = 1", "(", "foo == 1"})
					}
				}
				if r.Float64() < 0.3 {
					attrs["resource_type"] = pick(r, []string{"order", "ticket", "Bad"})
				}
			}
			if r.Float64() < 0.8 {
				b["principal_attrs"] = randAttrMap(r)
			}
			if r.Float64() < 0.3 {
				b["principal_ancestors"] = []string{"account:acme"}
			}
		}
		b64, sig := signLocalBundle(t, b, key)
		qs := make([]lquery, perBundle)
		for i := range qs {
			if withWhen {
				qs[i] = lquery{Action: pick(r, lActions), Amount: pick(r, []*float64{nil, fp(0), fp(80), fp(500.5)}), Now: pick(r, []float64{1000, 2500})}
				if r.Float64() >= 0.15 {
					e := &Entity{ID: pick(r, []string{"order", "ticket"}) + ":" + pick(r, []string{"42", "7"}), Ancestors: []string{}}
					if r.Float64() >= 0.2 {
						e.Attrs = randAttrMap(r)
					}
					for _, a := range []string{"account:acme", "account:other", "group:team"} {
						if r.Float64() < 0.4 {
							e.Ancestors = append(e.Ancestors, a)
						}
					}
					qs[i].Resource = e
				}
			} else {
				qs[i] = lquery{Action: pick(r, append(append([]string{}, lActions...), "bad action")),
					Amount: pick(r, []*float64{nil, fp(0), fp(50), fp(99.99), fp(100), fp(100.5), fp(5000)}),
					Now:    pick(r, []float64{1000, 1500, 2500, 4000})}
			}
		}
		rust := rustDecide(t, pub, b64, sig, qs)
		local, _ := NewLocalPolicy(pub, lAgent)
		if _, err := local.Load(b64, sig, 1000); err != nil {
			t.Fatal(err)
		}
		for i, q := range qs {
			d := local.Decide(q.Action, q.Amount, q.Now, q.Resource)
			if d != rust[i] {
				bj, _ := json.Marshal(b)
				qj, _ := json.Marshal(q)
				t.Fatalf("Go %+v, Rust %+v\nbundle %s\nquery %s", d, rust[i], bj, qj)
			}
			compared++
		}
	}
	if compared != bundles*perBundle {
		t.Fatal(fmt.Sprint("compared ", compared))
	}
}

func TestLocalEngineMatchesRust(t *testing.T) { compareWithRust(t, 20261219, 250, 20, false) }

func TestLocalEngineWhenMatchesRust(t *testing.T) { compareWithRust(t, 20261220, 200, 20, true) }

func TestLocalBundleRefusals(t *testing.T) {
	pubKey, key, _ := ed25519.GenerateKey(rand.Reader)
	_, other, _ := ed25519.GenerateKey(rand.Reader)
	pub := hex.EncodeToString(pubKey)
	base := map[string]any{"version": BundleVersion, "agent": lAgent, "issued_at": 1000, "expires_at": 5000, "audit_seq": 5,
		"default": "deny", "authors": "anyone", "facts_true": []string{}, "facts_false": []string{}, "roles": []string{},
		"groups": []string{}, "stops": []string{}, "governed": []string{}, "server_only": []string{},
		"rules": []map[string]any{{"subject": lAgent, "object": "refund_order", "modality": "MAY", "authorized": true,
			"attrs": map[string]string{"amount_at_most": "100"}}}}
	lp, err := NewLocalPolicy(pub, lAgent)
	if err != nil {
		t.Fatal(err)
	}
	if d := lp.Decide("refund_order", fp(50), 1000, nil); d.Reason != "no_bundle" {
		t.Fatal(d)
	}
	b64, sig := signLocalBundle(t, base, key)
	if _, err := lp.Load(b64, sig, 1000); err != nil {
		t.Fatal(err)
	}
	if d := lp.Decide("refund_order", fp(50), 1000, nil); !d.Allowed || d.Rule != "MAY" {
		t.Fatal(d)
	}
	if d := lp.Decide("refund_order", fp(150), 1000, nil); d.Allowed || d.Reason != "conditions_not_met" {
		t.Fatal(d)
	}
	if d := lp.Decide("refund_order", fp(50), 6000, nil); d.Reason != "bundle_expired" {
		t.Fatal(d)
	}
	forged, fsig := signLocalBundle(t, base, other)
	for _, c := range []struct{ b64, sig string }{{forged, fsig}, {b64, strings.Repeat("0", 128)}} {
		if _, err := lp.Load(c.b64, c.sig, 1000); err == nil {
			t.Fatal("foreign signature accepted")
		}
	}
	older := map[string]any{}
	for k, v := range base {
		older[k] = v
	}
	older["audit_seq"] = 4
	ob, osig := signLocalBundle(t, older, key)
	if _, err := lp.Load(ob, osig, 1000); err == nil {
		t.Fatal("older bundle accepted")
	}
	elsewhere, _ := NewLocalPolicy(pub, "alice")
	if _, err := elsewhere.Load(b64, sig, 1000); err == nil {
		t.Fatal("bundle for another agent accepted")
	}
	if _, err := lp.Load(b64, sig, 6000); err == nil {
		t.Fatal("expired bundle accepted")
	}
}
