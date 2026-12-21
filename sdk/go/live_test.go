// SPDX-License-Identifier: Apache-2.0
package amthe

import (
	"errors"
	"net"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"
	"testing"
	"time"
)

// Against the REAL AMTHE server (target/debug/amthe_parser); skipped if not built.
var binary = filepath.Join("..", "..", "target", "debug", "amthe_parser")

func freePort(t *testing.T) int {
	l, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	defer l.Close()
	return l.Addr().(*net.TCPAddr).Port
}

func startServer(t *testing.T, extra ...string) (dir string, port int) {
	t.Helper()
	bin, _ := filepath.Abs(binary)
	if _, err := os.Stat(bin); err != nil {
		t.Skip("cargo build --bin amthe_parser requis")
	}
	dir = t.TempDir()
	port = freePort(t)
	var env []string
	for _, kv := range os.Environ() {
		if !strings.HasPrefix(kv, "AMTHE_") {
			env = append(env, kv)
		}
	}
	env = append(env, "AMTHE_PORT="+strconv.Itoa(port), "AMTHE_REST_PORT="+strconv.Itoa(freePort(t)), "AMTHE_KB_VERIFY=off",
		"AMTHE_POLICY_AUTHORS=owner_*", "AMTHE_ACTION_DEFAULT=deny")
	env = append(env, extra...)
	cmd := exec.Command(bin)
	cmd.Dir, cmd.Env = dir, env
	if err := cmd.Start(); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = cmd.Process.Kill(); _, _ = cmd.Process.Wait() })
	for i := 0; i < 240; i++ {
		if c, err := net.DialTimeout("tcp", net.JoinHostPort("127.0.0.1", strconv.Itoa(port)), 500*time.Millisecond); err == nil {
			c.Close()
			if _, err := os.Stat(filepath.Join(dir, "amthe_adn.db.server_key.pub")); err == nil {
				return dir, port
			}
		}
		time.Sleep(250 * time.Millisecond)
	}
	t.Fatal("serveur non demarre")
	return
}

func newTestAgent(t *testing.T, dir, name string, port int) *Agent {
	a, err := NewAgent(name, filepath.Join(dir, "keys", "agent_"+name+".key"))
	if err != nil {
		t.Fatal(err)
	}
	a.Port = port
	return a
}

func mustRegister(t *testing.T, a *Agent) {
	if ok, err := a.Register(); err != nil || !ok {
		t.Fatalf("enregistrement de %s : %v", a.Name, err)
	}
}

func reason(err error) string {
	var d *ActionDenied
	var u *Unauthorized
	var c *ControlDenied
	switch {
	case errors.As(err, &d):
		return d.Reason
	case errors.As(err, &c):
		return c.Reason
	case errors.As(err, &u):
		return u.Reason
	case err == nil:
		return "ok"
	}
	return err.Error()
}

func TestLiveAuthorizeThenGuard(t *testing.T) {
	dir, port := startServer(t)
	pub, _ := os.ReadFile(filepath.Join(dir, "amthe_adn.db.server_key.pub"))
	owner, bot := newTestAgent(t, dir, "owner_ops", port), newTestAgent(t, dir, "bot_go", port)
	mustRegister(t, owner)
	mustRegister(t, bot)
	r, err := owner.SendRelations([]Fields{
		{"type": "PERFORM", "subject": "bot_go", "object": "refund_order", "modality": "MAY", "amount_at_most": "100"},
		{"type": "PERFORM", "subject": "bot_go", "object": "read_logs", "modality": "MAY"},
		{"type": "PERFORM", "subject": "bot_go", "object": "wipe_db", "modality": "MUST_NOT", "reason": "production"},
	})
	if err != nil || r.Meta["status"] == "error" {
		t.Fatalf("politique refusee : %v %s", err, r.Raw)
	}
	g, err := NewGuard(string(pub))
	if err != nil {
		t.Fatal(err)
	}

	// Allowed: the guard runs it once, then refuses the same token.
	tok, err := bot.Authorize("read_logs", AuthorizeOptions{})
	if err != nil {
		t.Fatal(err)
	}
	ran := 0
	run := func() error { ran++; return nil }
	// Closed by default (2026-12-08): a plain token is refused. The checks
	// below use plain tokens, so the guard turns these two off EXPLICITLY.
	if os.Getenv("AMTHE_REQUIRE_PROOF") == "" {
		if got := reason(g.Check(tok, "read_logs", CheckOptions{Agent: "bot_go"})); got != "unbound_token" {
			t.Fatal(got)
		}
	}
	g.RequireProof, g.RequireArgs = false, false
	if err := g.Run(tok, "read_logs", run, CheckOptions{Agent: "bot_go"}); err != nil {
		t.Fatal(err)
	}
	if got := reason(g.Run(tok, "read_logs", run, CheckOptions{})); got != "already_used" {
		t.Fatal(got)
	}
	// Forbidden, unknown (deny by default), and over the amount cap.
	if got := reason(func() error { _, e := bot.Authorize("wipe_db", AuthorizeOptions{}); return e }()); got != "forbidden" {
		t.Fatal(got)
	}
	if got := reason(func() error { _, e := bot.Authorize("drop_table", AuthorizeOptions{}); return e }()); got != "default_deny_no_explicit_permission" {
		t.Fatal(got)
	}
	if _, err := bot.Authorize("refund_order", AuthorizeOptions{Amount: "500"}); err == nil {
		t.Fatal("500 permis")
	} else if d, ok := err.(*ActionDenied); !ok || d.Reason != "conditions_not_met" || d.RuleText != "MAY refund_order <=100" {
		t.Fatalf("rule text: %v", err)
	}
	if _, err := bot.Authorize("wipe_db", AuthorizeOptions{}); err == nil || err.(*ActionDenied).RuleText != "MUST_NOT wipe_db" ||
		err.Error() != "action wipe_db refused: forbidden (MUST_NOT wipe_db)" {
		t.Fatalf("rule text: %v", err)
	}
	// Amount and exact arguments bound in the token.
	args := map[string]any{"order_id": 42, "amount": 80}
	t80, err := bot.Authorize("refund_order", AuthorizeOptions{Amount: "80", Args: args, HasArgs: true})
	if err != nil {
		t.Fatal(err)
	}
	if got := reason(g.Check(t80, "refund_order", CheckOptions{Amount: "8000", Args: args, HasArgs: true})); got != "wrong_amount" {
		t.Fatal(got)
	}
	other := map[string]any{"order_id": 43, "amount": 80}
	if got := reason(g.Check(t80, "refund_order", CheckOptions{Amount: "80", Args: other, HasArgs: true})); got != "wrong_args" {
		t.Fatal(got)
	}
	forged := *t80
	forged.Amount = "8000"
	if got := reason(g.Check(&forged, "refund_order", CheckOptions{Amount: "8000", Args: args, HasArgs: true})); got != "bad_signature" {
		t.Fatal(got)
	}
	if err := g.Run(t80, "refund_order", run, CheckOptions{Amount: "80.0", Args: args, HasArgs: true}); err != nil {
		t.Fatal(err)
	}
	// Token bound to the agent's key: a proof over the exact body is required.
	tb, err := bot.Authorize("read_logs", AuthorizeOptions{BindKey: true})
	if err != nil || tb.AgentKey != bot.PublicKey {
		t.Fatalf("jeton lie : %v", err)
	}
	body := []byte(`{"q":"today"}`)
	if got := reason(g.Check(tb, "read_logs", CheckOptions{Body: body})); got != "proof_required" {
		t.Fatal(got)
	}
	if got := reason(g.Check(tb, "read_logs", CheckOptions{Body: []byte("x"), Proof: bot.Prove(tb, body)})); got != "bad_proof" {
		t.Fatal(got)
	}
	// Live check, consumed on the server: a second guard gets already_used.
	g.Online = &Online{Host: "127.0.0.1", Port: port}
	if err := g.Run(tb, "read_logs", run, CheckOptions{Body: body, Proof: bot.Prove(tb, body)}); err != nil {
		t.Fatal(err)
	}
	g2, _ := NewGuard(string(pub))
	g2.RequireArgs = false
	g2.Online = &Online{Host: "127.0.0.1", Port: port}
	if got := reason(g2.Run(tb, "read_logs", run, CheckOptions{Body: body, Proof: bot.Prove(tb, body)})); got != "already_used" {
		t.Fatal(got)
	}
	if ran != 3 {
		t.Fatalf("%d executions", ran)
	}
	// Another key cannot speak for the agent.
	thief := newTestAgent(t, dir, "thief", port)
	thief.Name = "bot_go"
	ok, r2, err := thief.RequestAction("read_logs", AuthorizeOptions{})
	if err != nil || ok || r2.Intent["purpose"] != "signature_rejected" {
		t.Fatalf("voleur : %v %v", ok, r2.Intent)
	}
	// Effective policy.
	_, rules, err := bot.Policy()
	if err != nil {
		t.Fatal(err)
	}
	found := false
	for _, rule := range rules {
		if rule["action"] == "wipe_db" && rule["decision"] == "forbidden" {
			found = true
		}
	}
	if !found {
		t.Fatalf("politique : %v", rules)
	}
}

func TestLiveTLS(t *testing.T) {
	dir, port := startServer(t, "AMTHE_TLS_AUTO=1")
	ca := filepath.Join(dir, "amthe_adn.db.tls_ca.crt")
	bot := newTestAgent(t, dir, "bot_tls", port)
	// Plain TCP gets nothing from a TLS server.
	t.Setenv("AMTHE_TLS_CA_PATH", "")
	if ok, _ := bot.Register(); ok {
		t.Fatal("TCP en clair accepte")
	}
	t.Setenv("AMTHE_TLS_CA_PATH", ca)
	mustRegister(t, bot)
	// A CA file with no certificate is refused (nothing is sent).
	t.Setenv("AMTHE_TLS_CA_PATH", filepath.Join("..", "..", "conformance", "vectors.json"))
	if _, err := bot.Register(); err == nil {
		t.Fatal("autorite inconnue acceptee")
	}
}

// Audit 2 (2026-12-18): the registry of used tokens lived in memory only; a
// second process, or a restart, accepted the same token again.
func TestLiveReplayDirAcrossGuards(t *testing.T) {
	dir, port := startServer(t)
	pub, _ := os.ReadFile(filepath.Join(dir, "amthe_adn.db.server_key.pub"))
	owner, bot := newTestAgent(t, dir, "owner_rd", port), newTestAgent(t, dir, "bot_rd", port)
	mustRegister(t, owner)
	mustRegister(t, bot)
	if r, err := owner.SendRelations([]Fields{{"type": "PERFORM", "subject": "bot_rd", "object": "read_logs", "modality": "MAY"}}); err != nil || r.Meta["status"] == "error" {
		t.Fatalf("politique refusee : %v", err)
	}
	replay := filepath.Join(t.TempDir(), "used")
	mk := func() *Guard {
		g, err := NewGuard(string(pub))
		if err != nil {
			t.Fatal(err)
		}
		g.RequireProof, g.RequireArgs, g.ReplayDir = false, false, replay
		return g
	}
	tok, err := bot.Authorize("read_logs", AuthorizeOptions{})
	if err != nil {
		t.Fatal(err)
	}
	ran := 0
	run := func() error { ran++; return nil }
	if err := mk().Run(tok, "read_logs", run, CheckOptions{}); err != nil {
		t.Fatal(err)
	}
	other := mk() // another process, or the same one after a restart
	if got := reason(other.Run(tok, "read_logs", run, CheckOptions{})); got != "already_used" {
		t.Fatal(got)
	}
	other.Forget(tok.Agent, tok.RequestID)
	if err := mk().Run(tok, "read_logs", run, CheckOptions{}); err != nil {
		t.Fatal("Forget must free the step for every guard:", err)
	}
	if ran != 2 {
		t.Fatalf("%d executions", ran)
	}
	// A replay directory that cannot be written: closed.
	bad := mk()
	bad.ReplayDir = filepath.Join(dir, "amthe_adn.db.server_key.pub", "x")
	t2, _ := bot.Authorize("read_logs", AuthorizeOptions{})
	if got := reason(bad.Run(t2, "read_logs", run, CheckOptions{})); got != "replay_store_unavailable" {
		t.Fatal(got)
	}
	// AMTHE_GUARD_ONLINE: consumed on the server too.
	t.Setenv("AMTHE_GUARD_ONLINE", "127.0.0.1:"+strconv.Itoa(port))
	g := mk()
	if g.Online == nil || g.Online.Port != port {
		t.Fatal("AMTHE_GUARD_ONLINE ignored")
	}
	t.Setenv("AMTHE_GUARD_ONLINE", "127.0.0.1:nope")
	if g2, _ := NewGuard(string(pub)); g2.Online == nil {
		t.Fatal("a bad AMTHE_GUARD_ONLINE must not fall back to offline")
	}
}

func TestLiveLocalPolicyMatchesServer(t *testing.T) {
	dir, port := startServer(t)
	pub, _ := os.ReadFile(filepath.Join(dir, "amthe_adn.db.server_key.pub"))
	owner, bot := newTestAgent(t, dir, "owner_ops", port), newTestAgent(t, dir, "bot_local", port)
	mustRegister(t, owner)
	mustRegister(t, bot)
	r, err := owner.SendRelations([]Fields{
		{"type": "PERFORM", "subject": "bot_local", "object": "refund_order", "modality": "MAY", "amount_at_most": "100"},
		{"type": "PERFORM", "subject": "bot_local", "object": "wipe_db", "modality": "MUST_NOT"},
		{"type": "PERFORM", "subject": "bot_local", "object": "read_logs", "modality": "MAY"},
		{"type": "PERFORM", "subject": "bot_local", "object": "pay_vendor", "modality": "MAY", "total_at_most": "1000", "total_window_secs": "86400"},
	})
	if err != nil || r.Meta["status"] == "error" {
		t.Fatalf("politique refusee : %v %s", err, r.Raw)
	}
	lp, err := NewLocalPolicy(strings.TrimSpace(string(pub)), "bot_local")
	if err != nil {
		t.Fatal(err)
	}
	if _, err := lp.Refresh(bot.PolicyBundle); err != nil {
		t.Fatal(err)
	}
	for _, c := range []struct {
		action string
		amount string
	}{{"refund_order", "80"}, {"refund_order", "500"}, {"wipe_db", ""}, {"read_logs", ""}, {"delete_all", ""}} {
		var amt *float64
		if c.amount != "" {
			v, _ := strconv.ParseFloat(c.amount, 64)
			amt = &v
		}
		d := lp.Decide(c.action, amt, float64(time.Now().Unix()), nil)
		_, err := bot.Authorize(c.action, AuthorizeOptions{Amount: c.amount})
		if d.Allowed != (err == nil) {
			t.Fatalf("%s %s : local %+v, serveur %v", c.action, c.amount, d, err)
		}
	}
	if d := lp.Decide("pay_vendor", nil, float64(time.Now().Unix()), nil); d.Reason != "server_required" {
		t.Fatalf("cumul : %+v", d)
	}
	b64, _, err := bot.PolicyBundle("")
	if err != nil {
		t.Fatal(err)
	}
	if _, err := lp.Load(b64, strings.Repeat("00", 64), float64(time.Now().Unix())); err == nil {
		t.Fatal("fausse signature acceptee")
	}
}

func TestLiveTreeAndCompact(t *testing.T) {
	dir, port := startServer(t)
	owner, src, relay := newTestAgent(t, dir, "owner_ops", port), newTestAgent(t, dir, "shared_src", port), newTestAgent(t, dir, "bot_relay", port)
	for _, a := range []*Agent{owner, src, relay} {
		mustRegister(t, a)
	}
	// Tree: the source commits, a relay sends it, a changed copy is refused,
	// and the tree reads back the same.
	doc, err := ParseJSON([]byte(`{"client":"c_7","orders":[{"id":"o1","total":80.5,"lines":[{"item":"gpu","qty":2},{"item":"lic","qty":1}]}]}`))
	if err != nil {
		t.Fatal(err)
	}
	tid := "tree_go_" + newID()[:8]
	salt, _, err := src.CommitTree(doc, tid)
	if err != nil {
		t.Fatal(err)
	}
	_, ok, err := relay.SendTree("server", doc, tid, TreeOptions{Source: src.Name, Nonce: salt})
	if err != nil || ok.Intent["purpose"] == "tree_rejected" {
		t.Fatalf("tree refused: %v %s", err, ok.Raw)
	}
	changed, _ := ParseJSON([]byte(`{"client":"c_7","orders":[{"id":"o1","total":8,"lines":[{"item":"gpu","qty":2},{"item":"lic","qty":1}]}]}`))
	_, bad, err := relay.SendTree("server", changed, tid, TreeOptions{Source: src.Name, Nonce: salt})
	if err != nil || bad.Intent["purpose"] != "tree_rejected" {
		t.Fatalf("a changed tree was not refused: %v %s", err, bad.Raw)
	}
	back, err := relay.FetchTree(tid, src.Name)
	if err != nil || pyJSON(back) != pyJSON(doc) {
		t.Fatalf("read back %v: %s, want %s", err, pyJSON(back), pyJSON(doc))
	}

	// Compact: rules written in compact Amthe, applied, and the policy read
	// back in symbols.
	r, err := owner.SendCompact("server", "bot_relay !wipe_db \"production\"\nbot_relay ?refund_order <=100")
	if err != nil || r.Meta["status"] == "error" {
		t.Fatalf("compact refused: %v", err)
	}
	text, err := relay.PolicyText("symboles")
	if err != nil {
		t.Fatal(err)
	}
	for _, want := range []string{`!wipe_db "production"`, `?refund_order <=100`} {
		if !strings.Contains(text, want) {
			t.Fatalf("%q missing from:\n%s", want, text)
		}
	}
	if _, err := relay.Authorize("wipe_db", AuthorizeOptions{}); err == nil {
		t.Fatal("wipe_db was allowed")
	}
	if _, err := relay.Authorize("refund_order", AuthorizeOptions{Amount: "50"}); err != nil {
		t.Fatalf("refund_order 50: %v", err)
	}
	if _, err := relay.Authorize("refund_order", AuthorizeOptions{Amount: "500"}); err == nil {
		t.Fatal("refund_order 500 was allowed")
	}
}

func TestLiveApprovalsRevocationMandatesStop(t *testing.T) {
	dir, port := startServer(t, "AMTHE_APPROVERS=human_*", "AMTHE_APPROVAL_ACTIONS=wipe_*")
	owner, bot, other := newTestAgent(t, dir, "owner_ops", port), newTestAgent(t, dir, "bot_ctl", port), newTestAgent(t, dir, "bot_other", port)
	human, helper := newTestAgent(t, dir, "human_ann", port), newTestAgent(t, dir, "bot_helper", port)
	for _, a := range []*Agent{owner, bot, other, human, helper} {
		mustRegister(t, a)
	}
	var rules []Fields
	for _, who := range []string{"bot_ctl", "bot_other"} {
		for _, act := range []string{"refund_order", "read_logs", "wipe_cache", "export_report"} {
			rules = append(rules, Fields{"type": "PERFORM", "subject": who, "object": act, "modality": "MAY"})
		}
	}
	rules = append(rules, Fields{"type": "PERFORM", "subject": "bot_helper", "object": "export_report", "modality": "MAY"})
	if r, err := owner.SendRelations(rules); err != nil || r.Meta["status"] == "error" {
		t.Fatalf("rules refused: %v", err)
	}

	// Human approval: required, listed, approved, then the token is given.
	_, err := bot.Authorize("wipe_cache", AuthorizeOptions{})
	var d *ActionDenied
	if !errors.As(err, &d) || d.Reason != "approval_required" || d.ApprovalID == "" {
		t.Fatalf("approval not required: %v", err)
	}
	pending, err := human.PendingApprovals()
	found := false
	for _, p := range pending {
		found = found || p["approval_id"] == d.ApprovalID
	}
	if err != nil || !found {
		t.Fatalf("approval not listed: %v %v", err, pending)
	}
	if _, err := bot.Approve(d.ApprovalID, "self"); reason(err) != "not_authorized" {
		t.Fatalf("a non-approver approved: %v", err)
	}
	if _, err := human.Approve(d.ApprovalID, "ok"); err != nil {
		t.Fatal(err)
	}
	if _, err := bot.Authorize("wipe_cache", AuthorizeOptions{ApprovalID: d.ApprovalID}); err != nil {
		t.Fatalf("approved action refused: %v", err)
	}

	// Mandate: a narrower delegation, its amount, its scope, then revoked.
	mid, err := bot.GrantMandate("bot_helper", []string{"export_report"}, MandateOptions{MaxAmount: "10", Uses: 2})
	if err != nil {
		t.Fatal(err)
	}
	tok, err := helper.Authorize("export_report", AuthorizeOptions{Amount: "5", Mandate: mid})
	if err != nil || tok.Mandate != mid || tok.OnBehalfOf != "bot_ctl" {
		t.Fatalf("mandate token: %v %+v", err, tok)
	}
	if _, err := helper.Authorize("export_report", AuthorizeOptions{Amount: "50", Mandate: mid}); reason(err) != "mandate_amount" {
		t.Fatalf("over the mandate amount: %v", err)
	}
	if _, err := bot.RevokeMandate(mid); err != nil {
		t.Fatal(err)
	}
	if _, err := helper.Authorize("export_report", AuthorizeOptions{Amount: "5", Mandate: mid}); reason(err) != "mandate_revoked" {
		t.Fatalf("revoked mandate used: %v", err)
	}

	// Emergency stop on one action pattern, only by a policy author.
	if _, err := owner.EmergencyStop("action:refund_*", true, "fraude"); err != nil {
		t.Fatal(err)
	}
	if _, err := bot.Authorize("refund_order", AuthorizeOptions{Amount: "5"}); reason(err) != "emergency_stop" {
		t.Fatalf("refund during the stop: %v", err)
	}
	if _, err := bot.Authorize("read_logs", AuthorizeOptions{}); err != nil {
		t.Fatalf("read_logs during a refund stop: %v", err)
	}
	if _, err := bot.EmergencyStop("action:refund_*", false, ""); reason(err) != "not_authorized" {
		t.Fatalf("a bot lifted the stop: %v", err)
	}
	if _, err := owner.EmergencyStop("action:refund_*", false, ""); err != nil {
		t.Fatal(err)
	}
	if _, err := bot.Authorize("refund_order", AuthorizeOptions{Amount: "5"}); err != nil {
		t.Fatalf("refund after the stop: %v", err)
	}

	// Revocation of a stolen key: only by a policy author, and only that key.
	if _, err := bot.RevokeKey("bot_other", "", ""); reason(err) != "not_authorized" {
		t.Fatalf("a bot revoked another's key: %v", err)
	}
	r, err := owner.RevokeKey("bot_ctl", "", "volee")
	if err != nil || r["public_key"] != bot.PublicKey {
		t.Fatalf("revoke: %v %v", err, r)
	}
	if _, err := bot.Authorize("read_logs", AuthorizeOptions{}); reason(err) != "key_revoked" {
		t.Fatalf("revoked key used: %v", err)
	}
	if _, err := other.Authorize("read_logs", AuthorizeOptions{}); err != nil {
		t.Fatalf("another agent hit by the revocation: %v", err)
	}
}

func TestLiveReplayDecision(t *testing.T) {
	dir, port := startServer(t)
	owner, bot, other := newTestAgent(t, dir, "owner_ops", port), newTestAgent(t, dir, "bot_replay", port), newTestAgent(t, dir, "bot_other", port)
	for _, a := range []*Agent{owner, bot, other} {
		mustRegister(t, a)
	}
	if _, err := owner.SendRelations([]Fields{{"type": "PERFORM", "subject": "bot_replay", "object": "refund_case", "modality": "MAY", "amount_at_most": "500"}}); err != nil {
		t.Fatal(err)
	}
	ok, r, err := bot.RequestAction("refund_case", AuthorizeOptions{Amount: "100"})
	if err != nil || !ok {
		t.Fatalf("demande : %v %v", ok, err)
	}
	seq, _ := strconv.ParseInt(r.Audit["seq"], 10, 64)
	rp, err := owner.ReplayDecision(seq, "")
	if err != nil || rp.Verdict != "consistent" || rp.Then["reason"] != "permitted" || rp.Then["policy_hash"] != rp.Today["policy_hash"] {
		t.Fatalf("avant : %+v %v", rp, err)
	}
	if _, err := owner.SendRelations([]Fields{{"type": "PERFORM", "subject": "bot_replay", "object": "refund_case", "modality": "MUST_NOT", "amount_above": "50", "priority": "5"}}); err != nil {
		t.Fatal(err)
	}
	rp, err = owner.ReplayDecision(-1, rp.AuditHash)
	if err != nil || rp.Verdict != "policy_changed" || rp.Why != "now_denied" || rp.Recorded["allowed"] != "true" || rp.Today["allowed"] != "false" {
		t.Fatalf("apres : %+v %v", rp, err)
	}
	if mine, err := bot.ReplayDecision(seq, ""); err != nil || mine.Seq != r.Audit["seq"] {
		t.Fatalf("l'agent rejoue la sienne : %+v %v", mine, err)
	}
	var cd *ControlDenied
	if _, err := other.ReplayDecision(seq, ""); !errors.As(err, &cd) || cd.Reason != "not_authorized" {
		t.Fatalf("autre agent : %v", err)
	}
	if _, err := owner.ReplayDecision(-1, ""); err == nil {
		t.Fatal("ni seq ni hash accepte")
	}
}

func TestLiveReplayDecisions(t *testing.T) {
	dir, port := startServer(t)
	owner, bot, other := newTestAgent(t, dir, "owner_ops", port), newTestAgent(t, dir, "bot_batch", port), newTestAgent(t, dir, "bot_other", port)
	for _, a := range []*Agent{owner, bot, other} {
		mustRegister(t, a)
	}
	if _, err := owner.SendRelations([]Fields{{"type": "PERFORM", "subject": "bot_batch", "object": "close_ticket", "modality": "MAY"}}); err != nil {
		t.Fatal(err)
	}
	seqOf := func(action string) int64 {
		_, r, err := bot.RequestAction(action, AuthorizeOptions{})
		if err != nil {
			t.Fatal(err)
		}
		n, _ := strconv.ParseInt(r.Audit["seq"], 10, 64)
		return n
	}
	first := seqOf("close_ticket")
	seqOf("reopen_all")
	seqOf("close_ticket")
	page, err := owner.ReplayDecisions(first, ReplayOptions{Agent: "bot_batch"})
	if err != nil || page.Scanned != 3 || page.Shown != 3 || page.NextSeq != -1 {
		t.Fatalf("lot : %+v %v", page, err)
	}
	var verdicts []string
	for _, d := range page.Decisions {
		verdicts = append(verdicts, d.Verdict)
	}
	if strings.Join(verdicts, ",") != "consistent,ambiguous,consistent" || page.Decisions[0].Seq != strconv.FormatInt(first, 10) {
		t.Fatalf("verdicts : %v", verdicts)
	}
	if _, err := owner.SendRelations([]Fields{{"type": "PERFORM", "subject": "bot_batch", "object": "close_ticket", "modality": "MUST_NOT", "priority": "5"}}); err != nil {
		t.Fatal(err)
	}
	page, err = owner.ReplayDecisions(first, ReplayOptions{Agent: "bot_batch", Verdict: "policy_changed"})
	if err != nil || page.Scanned != 3 || page.Shown != 2 {
		t.Fatalf("filtre : %+v %v", page, err)
	}
	for _, d := range page.Decisions {
		if d.Changed != "rules" || d.Then != "allowed" || d.Today != "denied" || d.TodayReason != "forbidden" {
			t.Fatalf("decision : %+v", d)
		}
	}
	page, err = owner.ReplayDecisions(first, ReplayOptions{Agent: "bot_batch", Limit: 2})
	if err != nil || page.Scanned != 2 || page.NextSeq < 0 {
		t.Fatalf("limite : %+v %v", page, err)
	}
	if rest, err := owner.ReplayDecisions(page.NextSeq, ReplayOptions{Agent: "bot_batch"}); err != nil || rest.Scanned != 1 {
		t.Fatalf("suite : %+v %v", rest, err)
	}
	if mine, err := other.ReplayDecisions(first, ReplayOptions{Agent: "bot_batch"}); err != nil || mine.Scanned != 0 {
		t.Fatalf("un agent ne voit que les siennes : %+v %v", mine, err)
	}
	one, err := owner.ReplayDecision(first, "")
	if err != nil || one.Verdict != "policy_changed" || one.Changed != "rules" || one.SettingsRecorded != "true" {
		t.Fatalf("une : %+v %v", one, err)
	}
	if _, err := owner.ReplayDecisions(-1, ReplayOptions{}); err == nil {
		t.Fatal("fromSeq negatif accepte")
	}
}
