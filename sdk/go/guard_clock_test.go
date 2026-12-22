// SPDX-License-Identifier: Apache-2.0
package amthe

// Manipulated clock (2026-12-22, threat T6): a token never runs twice, and a
// clock back after an accepted token is refused (clock_went_back), in memory
// and in ReplayDir (the clock file shared with the TypeScript and Java guards).

import (
	"crypto/ed25519"
	"encoding/hex"
	"os"
	"path/filepath"
	"testing"
)

func TestManipulatedClock(t *testing.T) {
	seed := make([]byte, 32)
	seed[0] = 22
	priv := ed25519.NewKeyFromSeed(seed)
	pub := hex.EncodeToString(priv.Public().(ed25519.PublicKey))
	tok := func(rid string, issued int64) *Token {
		tk := &Token{Agent: "bot", Action: "pay", RequestID: rid, IssuedAt: issued, ExpiresAt: issued + 60,
			AuditHash: "sha256:" + hex.EncodeToString(make([]byte, 32))}
		tk.Signature = hex.EncodeToString(ed25519.Sign(priv, TokenMessage(tk)))
		return tk
	}
	now := 0.0
	mk := func(dir string) *Guard {
		g, err := NewGuard(pub)
		if err != nil {
			t.Fatal(err)
		}
		g.RequireProof, g.RequireArgs, g.Skew, g.ReplayDir = false, false, 5, dir
		g.Clock = func() float64 { return now }
		return g
	}
	run := func(g *Guard, tk *Token) string {
		return reasonOf(g.Run(tk, "pay", func() error { return nil }, CheckOptions{}))
	}
	expect := func(got, want, what string) {
		t.Helper()
		if got != want {
			t.Fatalf("%s : %s, attendu %s", what, got, want)
		}
	}

	now = 1066
	expect(run(mk(""), tok("r", 1000)), "expired", "horloge en avance")
	now = 994
	expect(run(mk(""), tok("r", 1000)), "not_yet_valid", "horloge en retard")

	g := mk("")
	now = 1050
	expect(run(g, tok("A", 1000)), "ok", "A")
	now = 1046
	expect(run(g, tok("A", 1000)), "already_used", "A, horloge reculee")

	dir := t.TempDir()
	d := mk(dir)
	now = 1010
	expect(run(d, tok("A", 1000)), "ok", "A sur disque")
	far := 1010.0 + 2*86400
	now = far
	expect(run(d, tok("F", int64(far)-10)), "ok", "F, deux jours plus tard")
	if b, _ := os.ReadFile(filepath.Join(dir, "clock")); string(b) != "173810" {
		t.Fatalf("fichier clock : %q", b)
	}
	now = 1020
	expect(run(d, tok("C", 1000)), "clock_went_back", "meme garde")
	expect(run(mk(dir), tok("C", 1000)), "clock_went_back", "autre processus")
	expect(run(mk(""), tok("C", 1000)), "ok", "sans memoire (limite connue)")

	bad := t.TempDir()
	_ = os.WriteFile(filepath.Join(bad, "clock"), []byte("x"), 0o600)
	expect(run(mk(bad), tok("Z", 1000)), "replay_store_unavailable", "clock illisible")
}

// A clock that jumps DURING a run, between the token check and its record
// (2026-12-22): whatever the verdict, the token never runs twice, in this
// guard or in another on the same ReplayDir.
func TestClockJumpingDuringARunNeverRunsATokenTwice(t *testing.T) {
	seed := make([]byte, 32)
	seed[0] = 23
	priv := ed25519.NewKeyFromSeed(seed)
	pub := hex.EncodeToString(priv.Public().(ed25519.PublicKey))
	tk := &Token{Agent: "bot", Action: "pay", RequestID: "move", IssuedAt: 1000, ExpiresAt: 1060,
		AuditHash: "sha256:" + hex.EncodeToString(make([]byte, 32))}
	tk.Signature = hex.EncodeToString(ed25519.Sign(priv, TokenMessage(tk)))
	for _, jumps := range [][]float64{{1010, 1010 - 2*86400}, {1010, 1010 + 2*86400}, {1010, 900, 1010}} {
		for _, durable := range []bool{false, true} {
			dir := ""
			if durable {
				dir = t.TempDir()
			}
			seq := append([]float64(nil), jumps...)
			g, _ := NewGuard(pub)
			g.RequireProof, g.RequireArgs, g.Skew, g.ReplayDir = false, false, 5, dir
			g.Clock = func() float64 {
				if len(seq) > 1 {
					v := seq[0]
					seq = seq[1:]
					return v
				}
				return seq[0]
			}
			runs := 0
			for i := 0; i < 3; i++ {
				_ = g.Run(tk, "pay", func() error { runs++; return nil }, CheckOptions{})
			}
			if durable {
				o, _ := NewGuard(pub)
				o.RequireProof, o.RequireArgs, o.Skew, o.ReplayDir = false, false, 5, dir
				o.Clock = func() float64 { return 1010 }
				for i := 0; i < 3; i++ {
					_ = o.Run(tk, "pay", func() error { runs++; return nil }, CheckOptions{})
				}
			}
			if runs > 1 {
				t.Fatalf("%v durable=%v : %d executions", jumps, durable, runs)
			}
		}
	}
}
