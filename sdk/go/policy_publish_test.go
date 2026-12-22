// SPDX-License-Identifier: Apache-2.0
package amthe

// Red team (2026-12-22) of VerifyReceipt: a receipt must be for THIS exact
// message, from THIS sender, at THIS policy_seq, signed by THIS server key.
// Every forgery below must be refused.

import (
	"crypto/ed25519"
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"testing"
)

// wireReceipt is a server answer carrying one RECEIPT block, in the wire format.
func wireReceipt(sender, seq, rh, ah, sig string) *Response {
	return ToResponse("AMTHE v5.0.0\nMETA [status=ok]\nRECEIPT [sender=" + sender + ", policy_seq=" + seq + ", request_hash=" + rh +
		", audit_hash=" + ah + ", signature=" + sig + "]\n---END---\n")
}

func TestVerifyReceiptRefusesEveryForgery(t *testing.T) {
	srvPub, srvKey, _ := ed25519.GenerateKey(rand.Reader)
	_, otherKey, _ := ed25519.GenerateKey(rand.Reader)
	a, err := NewAgent("owner_rt", t.TempDir()+"/k")
	if err != nil {
		t.Fatal(err)
	}
	rule := []Fields{{"type": "PERFORM", "subject": "bot", "object": "pay", "modality": "MAY"}}
	m := a.Message("inform", rule, Fields{"policy_seq": "100"})
	d := sha256.Sum256(SigningBytes(m))
	hash := "sha256:" + hex.EncodeToString(d[:])
	receipt := func(key ed25519.PrivateKey, sender, seq, rh string) *Response {
		sig := hex.EncodeToString(ed25519.Sign(key, ReceiptMessage(sender, seq, rh, "sha256:aa")))
		return wireReceipt(sender, seq, rh, "sha256:aa", sig)
	}
	pub := hex.EncodeToString(srvPub)
	if VerifyReceipt(receipt(srvKey, "owner_rt", "100", hash), m, pub) == nil {
		t.Fatal("recu honnete refuse")
	}
	other := a.Message("inform", []Fields{{"type": "PERFORM", "subject": "bot", "object": "pay", "modality": "MUST_NOT"}}, Fields{"policy_seq": "100"})
	od := sha256.Sum256(SigningBytes(other))
	cases := map[string]*Response{
		"autre cle":           receipt(otherKey, "owner_rt", "100", hash),
		"autre expediteur":    receipt(srvKey, "mallory", "100", hash),
		"autre policy_seq":    receipt(srvKey, "owner_rt", "99", hash),
		"recu d'un autre msg": receipt(srvKey, "owner_rt", "100", "sha256:"+hex.EncodeToString(od[:])),
		"sans recu":           ToResponse("AMTHE v5.0.0\nMETA [status=ok]\n---END---\n"),
	}
	for name, r := range cases {
		if VerifyReceipt(r, m, pub) != nil {
			t.Errorf("%s : accepte", name)
		}
	}
	// Signature tronquee ou alteree.
	r := receipt(srvKey, "owner_rt", "100", hash)
	rc := First(r.Blocks, "RECEIPT")
	for _, sig := range []string{rc["signature"][:64], "00" + rc["signature"][2:], ""} {
		bad := wireReceipt("owner_rt", "100", hash, "sha256:aa", sig)
		if VerifyReceipt(bad, m, pub) != nil {
			t.Errorf("signature %q acceptee", sig)
		}
	}
	// Le audit_hash est signe : le changer casse la signature.
	bad := wireReceipt("owner_rt", "100", hash, "sha256:bb", rc["signature"])
	if VerifyReceipt(bad, m, pub) != nil {
		t.Error("audit_hash change accepte")
	}
}
