// SPDX-License-Identifier: Apache-2.0
package amthe

import (
	"bytes"
	"crypto/ed25519"
	"crypto/rand"
	"crypto/sha256"
	"crypto/tls"
	"crypto/x509"
	"encoding/base64"
	"encoding/hex"
	"errors"
	"fmt"
	"io"
	"net"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"time"
)

// Response is a parsed answer from the server.
type Response struct {
	Raw    string
	Blocks []Block
	Meta   Fields
	Intent Fields
	Audit  Fields
}

// ToResponse parses raw AMTHE text.
func ToResponse(raw string) *Response {
	b := Parse(raw)
	return &Response{Raw: raw, Blocks: b, Meta: First(b, "META"), Intent: First(b, "INTENT_PAYLOAD"), Audit: First(b, "AUDIT")}
}

// ActionDenied: the server refused (or did not give a full signed token).
// ApprovalID is set when a human approval is required (reason approval_required).
// RuleText is the rule as written ("MAY pay_invoice <=500"), with reasons
// forbidden and conditions_not_met (server 0.2.16 and later).
type ActionDenied struct {
	Action, Reason, Rule, RuleText, ApprovalID string
	Response                                   *Response
}

func (e *ActionDenied) Error() string {
	shown := e.RuleText
	if shown == "" {
		shown = e.Rule
	}
	if shown == "" {
		return fmt.Sprintf("action %s refused: %s", e.Action, e.Reason)
	}
	return fmt.Sprintf("action %s refused: %s (%s)", e.Action, e.Reason, shown)
}

// ControlDenied: a control request (policy query...) was refused.
type ControlDenied struct {
	Request, Reason string
	Response        *Response
}

func (e *ControlDenied) Error() string { return e.Request + " refuse : " + e.Reason }

func dial(host string, port int, timeout time.Duration) (net.Conn, error) {
	addr := net.JoinHostPort(host, strconv.Itoa(port))
	ca := os.Getenv("AMTHE_TLS_CA_PATH")
	if ca == "" {
		return net.DialTimeout("tcp", addr, timeout)
	}
	// TLS, as in the Python and TypeScript SDKs: AMTHE_TLS_CA_PATH,
	// AMTHE_TLS_SERVER_NAME (localhost) and, for mutual TLS,
	// AMTHE_TLS_CLIENT_CERT_PATH / AMTHE_TLS_CLIENT_KEY_PATH.
	pem, err := os.ReadFile(ca)
	if err != nil {
		return nil, err
	}
	pool := x509.NewCertPool()
	if !pool.AppendCertsFromPEM(pem) {
		return nil, fmt.Errorf("%s : aucun certificat lisible", ca)
	}
	name := os.Getenv("AMTHE_TLS_SERVER_NAME")
	if name == "" {
		name = "localhost"
	}
	cfg := &tls.Config{RootCAs: pool, ServerName: name, MinVersion: tls.VersionTLS12}
	if cert, key := os.Getenv("AMTHE_TLS_CLIENT_CERT_PATH"), os.Getenv("AMTHE_TLS_CLIENT_KEY_PATH"); cert != "" && key != "" {
		pair, err := tls.LoadX509KeyPair(cert, key)
		if err != nil {
			return nil, err
		}
		cfg.Certificates = []tls.Certificate{pair}
	}
	return tls.DialWithDialer(&net.Dialer{Timeout: timeout}, "tcp", addr, cfg)
}

// SendRaw sends AMTHE text and returns the answer up to ---END---.
func SendRaw(text, host string, port int, timeout time.Duration) (string, error) {
	return sendRawLimited(text, host, port, timeout, MaxResponseBytes)
}

// MaxResponseBytes bounds a server response read by SendRaw (2026-12-22, red
// team): before, a hostile or impersonated server could stream without the
// end marker until the timeout, and every chunk rescanned the whole buffer.
const MaxResponseBytes = 32 << 20

// sendRawLimited sends text and reads the response up to "---END---", in
// timeout for the whole exchange and at most max bytes.
func sendRawLimited(text, host string, port int, timeout time.Duration, max int) (string, error) {
	conn, err := dial(host, port, timeout)
	if err != nil {
		return "", err
	}
	defer conn.Close()
	_ = conn.SetDeadline(time.Now().Add(timeout))
	if _, err := io.WriteString(conn, text); err != nil {
		return "", err
	}
	end := []byte("---END---")
	var buf bytes.Buffer
	chunk := make([]byte, 16384)
	for {
		n, err := conn.Read(chunk)
		from := buf.Len() - len(end)
		buf.Write(chunk[:n])
		if from < 0 {
			from = 0
		}
		if bytes.Contains(buf.Bytes()[from:], end) { // only the new bytes, not the whole buffer again
			return buf.String(), nil
		}
		if buf.Len() > max {
			return "", fmt.Errorf("reponse de plus de %d octets sans ---END---", max)
		}
		if err != nil {
			return "", fmt.Errorf("connexion fermee sans ---END--- : %w", err)
		}
	}
}

// Agent is a registered AMTHE agent with its own Ed25519 key.
type Agent struct {
	Name      string
	Host      string
	Port      int
	Timeout   time.Duration
	PublicKey string
	// SeqFile holds the last policy_seq sent (shared with the Python and
	// TypeScript SDKs): <key file without .key>.seq.
	SeqFile string
	key     ed25519.PrivateKey
}

func newID() string {
	b := make([]byte, 16)
	_, _ = rand.Read(b)
	return hex.EncodeToString(b)
}

// DefaultKeyFile is ~/.amthe/agent_<name>.key, shared with the Python and
// TypeScript SDKs: an agent keeps one identity in every language.
func DefaultKeyFile(name string) string {
	home, _ := os.UserHomeDir()
	return filepath.Join(home, ".amthe", "agent_"+name+".key")
}

// NewAgent reads the agent's key from keyFile ("" for the default file): the
// raw 32 bytes, or an encrypted PEM key read with AMTHE_KEY_PASSPHRASE (or
// AMTHE_KEY_PASSPHRASE_FILE), as in the Python and TypeScript SDKs. A missing
// file is created with mode 0600, encrypted when a passphrase is set. Host and port come from AMTHE_HOST and
// AMTHE_PORT (127.0.0.1:5050 by default).
func NewAgent(name, keyFile string) (*Agent, error) {
	if keyFile == "" {
		keyFile = DefaultKeyFile(name)
	}
	seed, err := ReadPrivateKeyFile(keyFile)
	switch {
	case err == nil:
	case errors.Is(err, os.ErrNotExist):
		seed = make([]byte, ed25519.SeedSize)
		if _, err := rand.Read(seed); err != nil {
			return nil, err
		}
		data, err := EncodePrivateKey(seed)
		if err != nil {
			return nil, err
		}
		if err := os.MkdirAll(filepath.Dir(keyFile), 0o700); err != nil {
			return nil, err
		}
		if err := os.WriteFile(keyFile, data, 0o600); err != nil {
			return nil, err
		}
	default:
		return nil, err
	}
	a := NewAgentWithKey(name, seed)
	a.SeqFile = strings.TrimSuffix(keyFile, ".key") + ".seq"
	return a, nil
}

// NewAgentWithKey uses a raw 32-byte Ed25519 private key (seed).
func NewAgentWithKey(name string, seed []byte) *Agent {
	key := ed25519.NewKeyFromSeed(seed)
	port := 5050
	if p, err := strconv.Atoi(os.Getenv("AMTHE_PORT")); err == nil {
		port = p
	}
	host := os.Getenv("AMTHE_HOST")
	if host == "" {
		host = "127.0.0.1"
	}
	return &Agent{Name: name, Host: host, Port: port, Timeout: 30 * time.Second,
		PublicKey: hex.EncodeToString(key.Public().(ed25519.PublicKey)), key: key,
		SeqFile: strings.TrimSuffix(DefaultKeyFile(name), ".key") + ".seq"}
}

// Message builds a signed message: it signs exactly what is sent.
func (a *Agent) Message(purpose string, relations []Fields, intent Fields) Message {
	in := Fields{"purpose": purpose, "sender": a.Name, "receiver": "server"}
	for k, v := range intent {
		in[k] = v
	}
	if _, ok := in["request_id"]; !ok {
		if _, ok := in["msg_id"]; !ok {
			in["msg_id"] = newID()
		}
	}
	m := Message{Version: "v5.0.0", Mode: "A",
		Meta:   Fields{"encoder": "amthe-go", "produced_by": "amthe-go", "public_key": a.PublicKey},
		Intent: in, Relations: relations}
	m.Intent["signature"] = SignMessage(m, a.key)
	return m
}

// Send signs and sends a message, and parses the answer.
func (a *Agent) Send(purpose string, relations []Fields, intent Fields) (*Response, error) {
	text, err := Render(a.Message(purpose, relations, intent))
	if err != nil {
		return nil, err
	}
	raw, err := SendRaw(text, a.Host, a.Port, a.Timeout)
	if err != nil {
		return nil, err
	}
	return ToResponse(raw), nil
}

// Register sends a self-signed agent_register; true if accepted.
func (a *Agent) Register() (bool, error) {
	r, err := a.Send("agent_register", nil, Fields{"name": a.Name, "capabilities": "communication"})
	if err != nil {
		return false, err
	}
	return r.Intent["purpose"] == "agent_register_ack", nil
}

// SendRelations sends relations (rules, facts, roles...) to the server.
func (a *Agent) SendRelations(relations []Fields) (*Response, error) {
	return a.Send("inform", relations, nil)
}

// AuthorizeOptions are the optional parts of an action_request.
type AuthorizeOptions struct {
	Amount     string
	ApprovalID string
	// BindKey binds the token to this agent's key: present Prove(token, body).
	BindKey bool
	// Args binds the token to these exact arguments (spec 7.8).
	Args       any
	HasArgs    bool
	Mandate    string
	BindPolicy bool
	// JWT asks for the same token as an OAuth access JWT too, for Audience
	// (spec 7.12). See AuthorizeOAuth.
	JWT      bool
	Audience string
	// Resource is copied into the JWT's authorization_details.
	Resource string
	// RequestID replaces the random request id (idempotent retries).
	RequestID string
}

// RequestAction asks the server, BEFORE acting, whether action is allowed.
func (a *Agent) RequestAction(action string, o AuthorizeOptions) (bool, *Response, error) {
	intent := Fields{"action": action, "request_id": orDefault(o.RequestID, newID())}
	if o.RequestID != "" {
		intent["msg_id"] = newID()
	}
	if o.JWT {
		intent["jwt"] = "true"
		if o.Audience != "" {
			intent["audience"] = o.Audience
		}
	}
	if o.Resource != "" {
		intent["resource"] = o.Resource
	}
	if o.Amount != "" {
		intent["amount"] = o.Amount
	}
	if o.ApprovalID != "" {
		intent["approval_id"] = o.ApprovalID
	}
	if o.BindKey {
		intent["bind_key"] = "true"
	}
	if o.Mandate != "" {
		intent["mandate"] = o.Mandate
	}
	if o.BindPolicy {
		intent["bind_policy"] = "true"
	}
	if o.HasArgs {
		c, err := CanonicalArgs(o.Args)
		if err != nil {
			return false, nil, err
		}
		d := sha256.Sum256(c)
		intent["args_sha256"] = hex.EncodeToString(d[:])
		if len(c) <= 16384 {
			intent["args_b64"] = base64.RawURLEncoding.EncodeToString(c)
		}
	}
	r, err := a.Send("action_request", nil, intent)
	if err != nil {
		return false, nil, err
	}
	// The void allows nothing: "allowed" without its signed token is not allowed.
	return r.Intent["decision"] == "allowed" && r.Intent["authorization"] != "", r, nil
}

// Authorize returns the token signed by the server, or an *ActionDenied error.
// BindKey defaults to AMTHE_BIND_TOKENS.
func (a *Agent) Authorize(action string, o AuthorizeOptions) (*Token, error) {
	if !o.BindKey && envFlag("AMTHE_BIND_TOKENS", false) {
		o.BindKey = true
	}
	allowed, r, err := a.RequestAction(action, o)
	if err != nil {
		return nil, err
	}
	var t *Token
	if allowed {
		t = TokenFromFields(r.Intent)
	}
	if t == nil {
		reason := r.Intent["reason"]
		if reason == "" {
			reason = r.Intent["purpose"]
		}
		return nil, &ActionDenied{Action: action, Reason: reason, Rule: r.Intent["rule"], RuleText: r.Intent["rule_text"], ApprovalID: r.Intent["approval_id"], Response: r}
	}
	return t, nil
}

// Prove signs a bound token and the exact request body (amthe-proof-v2).
func (a *Agent) Prove(t *Token, body []byte) string {
	return hex.EncodeToString(ed25519.Sign(a.key, ProofMessage(t, body)))
}

// Policy returns the effective policy (section 8): summary and rules.
func (a *Agent) Policy() (Fields, []Fields, error) {
	r, err := a.Send("policy_query", nil, Fields{"request_id": newID()})
	if err != nil {
		return nil, nil, err
	}
	if r.Intent["purpose"] != "policy" {
		return nil, nil, &ControlDenied{"policy_query", r.Intent["reason"], r}
	}
	var rules []Fields
	for _, b := range r.Blocks {
		if b.Name == "POLICY_RULE" {
			rules = append(rules, b.Fields)
		}
	}
	return r.Intent, rules, nil
}

// DecisionReplay is the answer of ReplayDecision (spec 8.2.1).
type DecisionReplay struct {
	Verdict, Why, Seq, AuditHash, Agent, Action, Amount, At string
	// Changed: rules, settings, both or none. SettingsRecorded: "true" when
	// the settings of that moment were recorded.
	Changed, SettingsRecorded string
	// Recorded, Then and Today: allowed, reason, rule, rule_text, conflict,
	// superseded, policy_hash (Recorded: allowed, reason, rule).
	Recorded, Then, Today Fields
}

// ReplayDecision decides an old action request again (audit link `seq`, or
// `auditHash` when seq is negative), once with the policy as it was before
// that link and once with today's: same request, same moment, same totals.
// Nothing is stored. An author replays any decision; an agent, its own.
// Verdict: agent_misbehaved, policy_changed, ambiguous, consistent,
// outside_policy or not_reproduced.
func (a *Agent) ReplayDecision(seq int64, auditHash string) (*DecisionReplay, error) {
	intent := Fields{"request_id": newID()}
	switch {
	case seq >= 0 && auditHash == "":
		intent["seq"] = strconv.FormatInt(seq, 10)
	case seq < 0 && auditHash != "":
		intent["audit_hash"] = auditHash
	default:
		return nil, fmt.Errorf("give seq (>= 0) OR auditHash")
	}
	r, err := a.Send("decision_replay", nil, intent)
	if err != nil {
		return nil, err
	}
	if r.Intent["purpose"] != "decision_replayed" {
		reason := r.Intent["reason"]
		if reason == "" {
			reason = r.Intent["purpose"]
		}
		return nil, &ControlDenied{"decision_replay", reason, r}
	}
	when := func(w string) Fields {
		out := Fields{}
		for _, b := range r.Blocks {
			if b.Name == "REPLAY" && b.Fields["when"] == w {
				for k, v := range b.Fields {
					if k != "when" {
						out[k] = v
					}
				}
				break
			}
		}
		return out
	}
	i := r.Intent
	return &DecisionReplay{
		Verdict: i["verdict"], Why: i["why"], Seq: i["seq"], AuditHash: i["audit_hash"],
		Agent: i["agent"], Action: i["action"], Amount: i["amount"], At: i["at"],
		Changed: orDefault(i["changed"], "none"), SettingsRecorded: orDefault(i["settings_recorded"], "false"),
		Recorded: when("recorded"), Then: when("then"), Today: when("today"),
	}, nil
}

func orDefault(v, d string) string {
	if v == "" {
		return d
	}
	return v
}

// ReplayedDecision is one decision of a batch replay (ReplayDecisions).
type ReplayedDecision struct {
	Seq, AuditHash, Agent, Action, Amount, At, Verdict, Why, Changed string
	// Recorded, Then, Today: allowed or denied.
	Recorded, Then, Today, TodayReason, TodayRuleText string
}

// DecisionsReplayed is the answer of ReplayDecisions. NextSeq is -1 when
// the range is done.
type DecisionsReplayed struct {
	Scanned, Shown int
	NextSeq        int64
	Decisions      []ReplayedDecision
}

// ReplayOptions narrows a batch replay. ToSeq 0: up to the end. Limit 0:
// 100 (the server caps it).
type ReplayOptions struct {
	ToSeq          int64
	Agent, Verdict string
	Limit          int
}

// ReplayDecisions replays every action request from audit link fromSeq
// (spec 8.2.1, batch form): each is decided again with the policy before it
// and with today's. Continue with NextSeq while it is >= 0.
func (a *Agent) ReplayDecisions(fromSeq int64, opts ReplayOptions) (*DecisionsReplayed, error) {
	if fromSeq < 0 || opts.Limit < 0 || opts.ToSeq < 0 {
		return nil, fmt.Errorf("fromSeq, ToSeq and Limit must be >= 0")
	}
	limit := opts.Limit
	if limit == 0 {
		limit = 100
	}
	intent := Fields{"request_id": newID(), "from_seq": strconv.FormatInt(fromSeq, 10), "limit": strconv.Itoa(limit)}
	if opts.ToSeq > 0 {
		intent["to_seq"] = strconv.FormatInt(opts.ToSeq, 10)
	}
	if opts.Agent != "" {
		intent["agent"] = opts.Agent
	}
	if opts.Verdict != "" {
		intent["verdict"] = opts.Verdict
	}
	r, err := a.Send("decision_replay", nil, intent)
	if err != nil {
		return nil, err
	}
	if r.Intent["purpose"] != "decisions_replayed" {
		reason := orDefault(r.Intent["reason"], r.Intent["purpose"])
		return nil, &ControlDenied{"decision_replay", reason, r}
	}
	out := &DecisionsReplayed{NextSeq: -1}
	out.Scanned, _ = strconv.Atoi(r.Intent["scanned"])
	out.Shown, _ = strconv.Atoi(r.Intent["shown"])
	if n := r.Intent["next_seq"]; n != "" && n != "none" {
		if out.NextSeq, err = strconv.ParseInt(n, 10, 64); err != nil {
			return nil, fmt.Errorf("next_seq: %w", err)
		}
	}
	for _, b := range r.Blocks {
		if b.Name != "DECISION" {
			continue
		}
		f := b.Fields
		out.Decisions = append(out.Decisions, ReplayedDecision{
			Seq: f["seq"], AuditHash: f["audit_hash"], Agent: f["agent"], Action: f["action"],
			Amount: orDefault(f["amount"], "none"), At: f["at"], Verdict: f["verdict"], Why: f["why"],
			Changed: f["changed"], Recorded: f["recorded"], Then: f["then"], Today: f["today"],
			TodayReason: f["today_reason"], TodayRuleText: f["today_rule_text"],
		})
	}
	return out, nil
}

// PolicyBundle asks the server for the signed policy bundle of this agent
// (or of `agent`, if the server allows it), for LocalPolicy.Load:
//
//	lp, _ := amthe.NewLocalPolicy(serverKeyHex, "bot")
//	lp.Refresh(a.PolicyBundle)
func (a *Agent) PolicyBundle(agent string) (bundleB64, signatureHex string, err error) {
	intent := Fields{"request_id": newID()}
	if agent != "" {
		intent["agent"] = agent
	}
	r, err := a.Send("policy_bundle", nil, intent)
	if err != nil {
		return "", "", err
	}
	if r.Intent["purpose"] != "policy_bundle" || r.Intent["bundle"] == "" {
		reason := r.Intent["reason"]
		if reason == "" {
			reason = r.Intent["purpose"]
		}
		return "", "", &ControlDenied{"policy_bundle", reason, r}
	}
	return r.Intent["bundle"], r.Intent["bundle_sig"], nil
}
