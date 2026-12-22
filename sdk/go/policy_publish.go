// SPDX-License-Identifier: Apache-2.0
package amthe

// Publishing rules with a signed receipt (control spec v1, section 6.4), as
// the Python and TypeScript SDKs (2026-12-22). A rule set that must come from
// two authors (a protected payment, required evidence) is published this way
// by each author.

import (
	"crypto/sha256"
	"encoding/hex"
	"strings"
)

// PolicyNotConfirmed: the published rules have no valid receipt; they may not
// be in force.
type PolicyNotConfirmed struct {
	Reason   string
	Response *Response
}

func (e *PolicyNotConfirmed) Error() string { return "politique non confirmee : " + e.Reason }

// ReceiptMessage is the text of a policy receipt the server signs.
func ReceiptMessage(sender, policySeq, requestHash, auditHash string) []byte {
	return []byte("amthe-receipt-v1\nsender=" + sender + "\npolicy_seq=" + policySeq + "\nrequest_hash=" + requestHash + "\naudit_hash=" + auditHash)
}

// VerifyReceipt returns the receipt of r if it is valid for the message m
// under the server key, or nil.
func VerifyReceipt(r *Response, m Message, serverPublicKeyHex string) Fields {
	rc := First(r.Blocks, "RECEIPT")
	d := sha256.Sum256(SigningBytes(m))
	want := "sha256:" + hex.EncodeToString(d[:])
	if rc["signature"] == "" || rc["sender"] != m.Intent["sender"] || rc["policy_seq"] != m.Intent["policy_seq"] || rc["request_hash"] != want {
		return nil
	}
	if !VerifyHex(ReceiptMessage(rc["sender"], rc["policy_seq"], want, rc["audit_hash"]), rc["signature"], strings.TrimSpace(serverPublicKeyHex)) {
		return nil
	}
	return rc
}

// PublishPolicy publishes rules and CHECKS that they are in force: an
// increasing policy_seq, then a receipt signed by the server for THIS exact
// message. Without a valid receipt it sends again, up to attempts times (3 if
// 0), then returns *PolicyNotConfirmed. Returns the receipt.
func (a *Agent) PublishPolicy(relations []Fields, serverPublicKeyHex string, attempts int) (Fields, error) {
	if attempts <= 0 {
		attempts = 3
	}
	last := &PolicyNotConfirmed{Reason: "aucun essai"}
	for i := 0; i < attempts; i++ {
		seq, err := a.nextSeq()
		if err != nil {
			return nil, err
		}
		m := a.Message("inform", relations, Fields{"policy_seq": seq})
		text, err := Render(m)
		if err != nil {
			return nil, err
		}
		raw, err := SendRaw(text, a.Host, a.Port, a.Timeout)
		if err != nil {
			last = &PolicyNotConfirmed{Reason: "envoi impossible : " + err.Error()}
			continue
		}
		r := ToResponse(raw)
		if rc := VerifyReceipt(r, m, serverPublicKeyHex); rc != nil {
			return rc, nil
		}
		reason := "recu absent ou invalide"
		if r.Meta["status"] == "error" {
			reason = orDefault(r.Intent["purpose"], "refuse")
		}
		last = &PolicyNotConfirmed{Reason: reason, Response: r}
	}
	return nil, last
}
