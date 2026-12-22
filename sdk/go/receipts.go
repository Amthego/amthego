// SPDX-License-Identifier: Apache-2.0
package amthe

// Execution receipts (spec 7.11), the ledger (docs/GRAND_LIVRE_SPEC.md),
// required evidence and the signed execution status: a port of the Python and
// TypeScript SDKs (2026-12-22).

import (
	"crypto/rand"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"fmt"
	"regexp"
	"strconv"
	"strings"
)

// ResultSHA256 is the hash of an execution result: bytes as they are, text in
// UTF-8, any other value in canonical JSON.
func ResultSHA256(result any) (string, error) {
	var data []byte
	switch v := result.(type) {
	case []byte:
		data = v
	case string:
		data = []byte(v)
	default:
		c, err := CanonicalArgs(result)
		if err != nil {
			return "", err
		}
		data = c
	}
	d := sha256.Sum256(data)
	return hex.EncodeToString(d[:]), nil
}

// ExecutionReceiptMessage is the text of an execution receipt the server signs.
func ExecutionReceiptMessage(f Fields) string {
	m := "amthe-execution-receipt-v1\naudit_hash=" + f["audit_hash"] + "\nagent=" + f["agent"] + "\naction=" + f["action"]
	if f["request_id"] != "" {
		m += "\nrequest_id=" + f["request_id"]
	}
	m += "\nexecutor=" + f["executor"] + "\nstatus=" + f["status"]
	if f["result_sha256"] != "" {
		m += "\nresult_sha256=" + strings.ToLower(f["result_sha256"])
	}
	if f["detail"] != "" {
		m += "\ndetail=" + f["detail"]
	}
	return m + "\nrecorded_at=" + f["recorded_at"]
}

// LedgerMessage is the text of a ledger entry the server signs.
func LedgerMessage(f Fields) string {
	m := "amthe-ledger-entry-v1\nledger_ref=" + f["ledger_ref"] + "\nsource=" + f["source"]
	for _, k := range []string{"audit_hash", "agent"} {
		if f[k] != "" {
			m += "\n" + k + "=" + f[k]
		}
	}
	m += "\naction=" + f["action"] + "\nstatus=" + f["status"]
	for _, k := range []string{"amount", "currency"} {
		if f[k] != "" {
			m += "\n" + k + "=" + f[k]
		}
	}
	if f["payee_arg"] != "" && f["payee_sha256"] != "" {
		m += "\npayee_arg=" + f["payee_arg"] + "\npayee_sha256=" + f["payee_sha256"] + "\npayee_checked=" + f["payee_checked"]
	}
	return m + "\nverdict=" + f["verdict"] + "\nrecorded_at=" + f["recorded_at"]
}

func checkServerSigned(what, msg, hashField, hashName, sig, serverKey string) error {
	d := sha256.Sum256([]byte(msg))
	if "sha256:"+hex.EncodeToString(d[:]) != hashField {
		return &ControlDenied{Request: what, Reason: hashName}
	}
	if !VerifyHex([]byte(msg), sig, strings.TrimSpace(serverKey)) {
		return &ControlDenied{Request: what, Reason: "bad_server_signature"}
	}
	return nil
}

// VerifyExecutionReceipt checks a receipt's hash and the server's signature.
func VerifyExecutionReceipt(f Fields, serverKey string) error {
	return checkServerSigned("execution_receipt", ExecutionReceiptMessage(f), f["receipt_hash"], "bad_receipt_hash", f["server_signature"], serverKey)
}

// VerifyLedgerEntry checks a ledger verdict's hash and the server's signature.
func VerifyLedgerEntry(f Fields, serverKey string) error {
	return checkServerSigned("ledger_entry", LedgerMessage(f), f["entry_hash"], "bad_entry_hash", f["server_signature"], serverKey)
}

var ledgerRe = regexp.MustCompile(`^([+-]?)(\d*)(?:\.(\d*))?(?:[eE]([+-]?\d+))?$`)

// LedgerAmount is the amount sent to the ledger, never rounded: the exact
// decimal form, without useless zeros ("100.50" -> "100.5", "1e3" -> "1000").
func LedgerAmount(x string) (string, error) {
	s := strings.TrimSpace(x)
	m := ledgerRe.FindStringSubmatch(s)
	if m == nil || (m[2] == "" && m[3] == "") {
		return "", fmt.Errorf("montant invalide : %q", x)
	}
	exp := 0
	if m[4] != "" {
		e, err := strconv.Atoi(m[4])
		if err != nil || e > 1000 || e < -1000 {
			return "", fmt.Errorf("montant invalide : %q", x)
		}
		exp = e
	}
	digits := m[2] + m[3]
	point := len(m[2]) + exp
	if point < 0 {
		digits = strings.Repeat("0", -point) + digits
		point = 0
	}
	if point > len(digits) {
		digits += strings.Repeat("0", point-len(digits))
	}
	in := strings.TrimLeft(digits[:point], "0")
	if in == "" {
		in = "0"
	}
	frac := strings.TrimRight(digits[point:], "0")
	out := in
	if frac != "" {
		out = in + "." + frac
	}
	if out == "0" || m[1] != "-" {
		return out, nil
	}
	return "-" + out, nil
}

// ExecutionOptions are the optional parts of an execution receipt.
type ExecutionOptions struct {
	// Result: only its sha256 is sent (see ResultSHA256).
	Result    any
	HasResult bool
	Detail    string
	// ServerKey: when set, the server's signature on the receipt is checked.
	ServerKey string
}

// ReportExecution sends an execution receipt (spec 7.11). Only a system named
// in AMTHE_EXECUTORS (a gate, a proxy) may send one, never the agent itself.
// status is ok, failed or unknown. Returns *ControlDenied when refused.
func (a *Agent) ReportExecution(auditHash, status string, o ExecutionOptions) (Fields, error) {
	f := Fields{"audit_hash": auditHash, "status": status, "detail": o.Detail}
	if o.HasResult {
		h, err := ResultSHA256(o.Result)
		if err != nil {
			return nil, err
		}
		f["result_sha256"] = h
	}
	out, err := a.control("execution_receipt", f)
	if err != nil {
		return nil, err
	}
	if o.ServerKey != "" {
		if err := VerifyExecutionReceipt(out, o.ServerKey); err != nil {
			return nil, err
		}
	}
	return out, nil
}

// LedgerOptions are the optional parts of a ledger entry.
type LedgerOptions struct {
	// AuditHash of the token the payment carried; empty gives the verdict ghost.
	AuditHash string
	Amount    string
	Currency  string
	// Payee is compared with the token's argument PayeeArg ("payee" by default).
	Payee     string
	PayeeArg  string
	ServerKey string
}

// ReportLedger sends a ledger entry, from a source named in
// AMTHE_LEDGER_SOURCES (the bank's webhook relay), never the agent or the
// executor. status is settled, failed or reversed. Returns the signed verdict.
func (a *Agent) ReportLedger(ledgerRef, action, status string, o LedgerOptions) (Fields, error) {
	f := Fields{"ledger_ref": ledgerRef, "action": action, "status": status, "audit_hash": o.AuditHash, "currency": o.Currency}
	if o.Amount != "" {
		amt, err := LedgerAmount(o.Amount)
		if err != nil {
			return nil, err
		}
		f["amount"] = amt
	}
	if o.Payee != "" {
		f["payee_arg"] = orDefault(o.PayeeArg, "payee")
		f["payee_b64"] = base64.RawURLEncoding.EncodeToString([]byte(o.Payee))
	}
	out, err := a.control("ledger_entry", f)
	if err != nil {
		return nil, err
	}
	if o.ServerKey != "" {
		if err := VerifyLedgerEntry(out, o.ServerKey); err != nil {
			return nil, err
		}
	}
	return out, nil
}

// SubmitEvidence declares evidence of kind and id, from a source named in
// AMTHE_EVIDENCE_SOURCES. The server then requires it before any action listed
// in AMTHE_EVIDENCE_REQUIRED. status is valid or void.
func (a *Agent) SubmitEvidence(kind, evidenceID string, fields map[string]any, status, reason string) (Fields, error) {
	if fields == nil {
		fields = map[string]any{}
	}
	c, err := CanonicalArgs(fields)
	if err != nil {
		return nil, err
	}
	return a.control("evidence", Fields{"kind": kind, "evidence_id": evidenceID, "status": orDefault(status, "valid"),
		"reason": reason, "fields_b64": base64.RawURLEncoding.EncodeToString(c)})
}

// VoidEvidence cancels evidence: no payment passes with it any more.
func (a *Agent) VoidEvidence(kind, evidenceID, reason string) (Fields, error) {
	return a.SubmitEvidence(kind, evidenceID, nil, "void", orDefault(reason, "void"))
}

// ExecutionStatus is the execution status signed by the server: pending (token
// issued, no receipt), ok, failed or unknown. By token audit hash, or by
// request id for one's own requests. With serverKey, the signature and the
// nonce are checked.
func (a *Agent) ExecutionStatus(auditHash, requestID, serverKey string) (Fields, error) {
	nb := make([]byte, 16)
	if _, err := rand.Read(nb); err != nil {
		return nil, err
	}
	nonce := hex.EncodeToString(nb)
	intent := Fields{"nonce": nonce}
	switch {
	case auditHash != "":
		intent["audit_hash"] = auditHash
	case requestID != "":
		intent["request_id"] = requestID
	default:
		return nil, fmt.Errorf("auditHash ou requestID")
	}
	r, err := a.Send("execution_status", nil, intent)
	if err != nil {
		return nil, err
	}
	f := r.Intent
	if f["purpose"] != "execution_status" {
		return nil, &ControlDenied{"execution_status", orDefault(f["reason"], orDefault(f["purpose"], "?")), r}
	}
	if serverKey != "" {
		if f["nonce"] != nonce {
			return nil, &ControlDenied{"execution_status", "bad_nonce", r}
		}
		msg := "amthe-execution-status-v1\naudit_hash=" + f["audit_hash"] + "\nagent=" + f["agent"] + "\naction=" + f["action"] + "\nstatus=" + f["status"]
		if _, ok := f["executor"]; ok {
			msg += "\nexecutor=" + f["executor"] + "\nrecorded_at=" + f["recorded_at"] + "\nreceipt_hash=" + f["receipt_hash"]
		}
		if _, ok := f["ledger"]; ok {
			msg += "\nledger=" + f["ledger"]
		}
		msg += "\nnonce=" + nonce + "\nchecked_at=" + f["checked_at"]
		if !VerifyHex([]byte(msg), f["signature"], strings.TrimSpace(serverKey)) {
			return nil, &ControlDenied{"execution_status", "bad_server_signature", r}
		}
	}
	return f, nil
}
