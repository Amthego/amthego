package amthe

import (
	"crypto/sha256"
	"encoding/hex"
	"math/big"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"time"
)

// nextSeq returns a strictly increasing policy_seq, shared with the Python
// and TypeScript SDKs through the same file.
func (a *Agent) nextSeq() (string, error) {
	last := big.NewInt(0)
	if b, err := os.ReadFile(a.SeqFile); err == nil {
		if v, ok := new(big.Int).SetString(strings.TrimSpace(string(b)), 10); ok {
			last = v
		}
	}
	now := new(big.Int).Mul(big.NewInt(time.Now().UnixMilli()), big.NewInt(1000))
	seq := now
	if now.Cmp(last) <= 0 {
		seq = new(big.Int).Add(last, big.NewInt(1))
	}
	if err := os.MkdirAll(filepath.Dir(a.SeqFile), 0o700); err != nil {
		return "", err
	}
	if err := os.WriteFile(a.SeqFile, []byte(seq.String()), 0o600); err != nil {
		return "", err
	}
	return seq.String(), nil
}

var controlDone = map[string]string{
	"key_revoke": "key_revoked", "key_enroll": "key_enrolled", "emergency_stop": "emergency_stop_set",
	"approval_decision": "approval_recorded", "mandate_grant": "mandate_recorded", "mandate_revoke": "mandate_revoked",
	"agent_sponsor":     "agent_sponsored",
	"execution_receipt": "execution_recorded", "ledger_entry": "ledger_recorded", "evidence": "evidence_recorded",
}

// control sends a signed control request; fields with an empty value are left out.
func (a *Agent) control(purpose string, fields Fields) (Fields, error) {
	seq, err := a.nextSeq()
	if err != nil {
		return nil, err
	}
	intent := Fields{"policy_seq": seq}
	for k, v := range fields {
		if v != "" {
			intent[k] = v
		}
	}
	r, err := a.Send(purpose, nil, intent)
	if err != nil {
		return nil, err
	}
	if r.Intent["purpose"] != controlDone[purpose] {
		reason := r.Intent["reason"]
		if reason == "" {
			reason = r.Intent["purpose"]
		}
		if reason == "" {
			reason = "refuse"
		}
		return nil, &ControlDenied{purpose, reason, r}
	}
	return r.Intent, nil
}

// PendingApprovals (approver): the requests waiting for a human decision.
func (a *Agent) PendingApprovals() ([]Fields, error) {
	r, err := a.Send("approval_list", nil, Fields{"request_id": newID()})
	if err != nil {
		return nil, err
	}
	if r.Intent["purpose"] != "approvals" {
		return nil, &ControlDenied{"approval_list", or(r.Intent["reason"], or(r.Intent["purpose"], "refuse")), r}
	}
	var out []Fields
	for _, b := range r.Blocks {
		if b.Name == "APPROVAL" {
			out = append(out, b.Fields)
		}
	}
	return out, nil
}

// Approve (approver): a signed approval, for one request, once.
func (a *Agent) Approve(approvalID, reason string) (Fields, error) {
	return a.control("approval_decision", Fields{"approval_id": approvalID, "decision": "approve", "reason": reason})
}

// Reject (approver): a signed refusal.
func (a *Agent) Reject(approvalID, reason string) (Fields, error) {
	return a.control("approval_decision", Fields{"approval_id": approvalID, "decision": "reject", "reason": reason})
}

// MandateOptions: what a mandate allows beyond its holder and actions. Zero
// values are left out; ExpiresIn defaults to one hour.
type MandateOptions struct {
	ExpiresIn time.Duration
	MaxAmount string
	Uses      int
	Parent    string
	Args      any    // binds the mandate to these exact arguments
	HasArgs   bool   // Args is set (Args may be nil)
	Text      string // the human instruction, hashed
	ID        string
}

// GrantMandate grants a signed mandate (spec 7.9): a human intention
// (AMTHE_PRINCIPALS) or a narrower delegation. It returns the mandate id, to
// cite in AuthorizeOptions.Mandate.
func (a *Agent) GrantMandate(holder string, actions []string, o MandateOptions) (string, error) {
	id := o.ID
	if id == "" {
		id = "m" + newID()
	}
	exp := o.ExpiresIn
	if exp == 0 {
		exp = time.Hour
	}
	f := Fields{"mandate_id": id, "holder": holder, "actions": strings.Join(actions, "|"),
		"expires_at": strconv.FormatInt(time.Now().Add(exp).Unix(), 10), "max_amount": o.MaxAmount, "parent": o.Parent}
	if o.Uses > 0 {
		f["uses"] = strconv.Itoa(o.Uses)
	}
	if o.HasArgs || o.Args != nil {
		h, err := ArgsSHA256(o.Args)
		if err != nil {
			return "", err
		}
		f["args_sha256"] = h
	}
	if o.Text != "" {
		d := sha256.Sum256([]byte(o.Text))
		f["text_sha256"] = hex.EncodeToString(d[:])
	}
	if _, err := a.control("mandate_grant", f); err != nil {
		return "", err
	}
	return id, nil
}

// RevokeMandate revokes a mandate this agent granted.
func (a *Agent) RevokeMandate(mandateID string) (Fields, error) {
	return a.control("mandate_revoke", Fields{"mandate_id": mandateID})
}

// Sponsor vouches for agent for days days (0: the server's default).
func (a *Agent) Sponsor(agent string, days int) (Fields, error) {
	f := Fields{"agent": agent}
	if days > 0 {
		f["days"] = strconv.Itoa(days)
	}
	return a.control("agent_sponsor", f)
}

// RevokeKey revokes a key for good: by default this agent's current key. A
// policy author can revoke any agent's key (agent, or publicKey).
func (a *Agent) RevokeKey(agent, publicKey, reason string) (Fields, error) {
	return a.control("key_revoke", Fields{"agent": agent, "public_key": publicKey, "reason": reason})
}

// EnrollKey (policy author) lets agent, whose key is revoked, register again with publicKey.
func (a *Agent) EnrollKey(agent, publicKey string) (Fields, error) {
	return a.control("key_enroll", Fields{"agent": agent, "public_key": publicKey})
}

// EmergencyStop (policy author) stops (on) or restarts (off) actions; scope
// is "all", "agent:<name>" or "action:<pattern>".
func (a *Agent) EmergencyStop(scope string, on bool, reason string) (Fields, error) {
	if scope == "" {
		scope = "all"
	}
	state := "off"
	if on {
		state = "on"
	}
	return a.control("emergency_stop", Fields{"scope": scope, "state": state, "reason": reason})
}
