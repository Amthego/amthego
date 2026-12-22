// SPDX-License-Identifier: Apache-2.0
package amthe

// Red team 2026-12-22: the online guard (LiveStatus) against a hostile or
// impersonated server. Every answer that is not a fresh, signed, matching
// "valid" must be refused, within the configured timeout, whatever the
// server sends.

import (
	"bufio"
	"crypto/ed25519"
	"encoding/hex"
	"fmt"
	"net"
	"strings"
	"testing"
	"time"
)

type hostileServer struct {
	key  ed25519.PrivateKey
	mode string
	ln   net.Listener
}

func startHostile(t *testing.T, key ed25519.PrivateKey, mode string) *hostileServer {
	t.Helper()
	ln, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	h := &hostileServer{key: key, mode: mode, ln: ln}
	t.Cleanup(func() { ln.Close() })
	go func() {
		for {
			c, err := ln.Accept()
			if err != nil {
				return
			}
			go h.serve(c)
		}
	}()
	return h
}

func requestFields(c net.Conn) Fields {
	f := Fields{}
	r := bufio.NewReader(c)
	for {
		line, err := r.ReadString('\n')
		if strings.HasPrefix(line, "INTENT_PAYLOAD [") {
			for _, p := range strings.Split(strings.TrimSuffix(strings.TrimSpace(strings.TrimPrefix(line, "INTENT_PAYLOAD [")), "]"), ", ") {
				if i := strings.Index(p, "="); i > 0 {
					f[p[:i]] = p[i+1:]
				}
			}
		}
		if err != nil || strings.HasPrefix(line, "---END---") {
			return f
		}
	}
}

func (h *hostileServer) serve(c net.Conn) {
	defer c.Close()
	if h.mode == "silent" { // accepts, reads nothing, answers nothing
		time.Sleep(10 * time.Second)
		return
	}
	req := requestFields(c)
	status, nonce, hash, consume := "valid", req["nonce"], req["audit_hash"], req["consume"] == "true"
	signer := h.key
	purpose := "token_status"
	stripConsume := false
	switch h.mode {
	case "used":
		status = "used"
	case "bad_signature":
		signer = ed25519.NewKeyFromSeed(make([]byte, 32))
	case "other_nonce":
		nonce = strings.Repeat("0", 32)
	case "other_hash":
		hash = "sha256:" + strings.Repeat("cd", 32)
	case "other_purpose":
		purpose = "token_statuz"
	case "unknown_status":
		status = "approved"
	case "strip_consume":
		stripConsume = true // as if a man in the middle removed consume=true from the request
	case "no_end":
		fmt.Fprint(c, "INTENT_PAYLOAD [purpose=token_status]\n")
		return
	case "reflect":
		fmt.Fprintf(c, "INTENT_PAYLOAD [purpose=token_status, audit_hash=%s, nonce=%s, consume=true, status=valid]\n---END---\n", hash, nonce)
		return
	case "drip":
		for i := 0; i < 600; i++ { // one byte every 100 ms, never the end marker
			if _, err := c.Write([]byte("x")); err != nil {
				return
			}
			time.Sleep(100 * time.Millisecond)
		}
		return
	case "flood":
		junk := []byte(strings.Repeat("A", 1<<16))
		for i := 0; i < 1<<15; i++ { // up to 2 GiB, never the end marker
			if _, err := c.Write(junk); err != nil {
				return
			}
		}
		return
	}
	checked := "2026-12-22T00:00:00Z"
	msg := fmt.Sprintf("amthe-token-status-v1\naudit_hash=%s\nstatus=%s\nnonce=%s\nchecked_at=%s", hash, status, nonce, checked)
	consumeField := ""
	if consume && !stripConsume {
		msg += "\nconsume=true"
		consumeField = ", consume=true"
	}
	sig := hex.EncodeToString(ed25519.Sign(signer, []byte(msg)))
	fmt.Fprintf(c, "#!AMTHE v5.0.0 MODE=A\nMETA [encoder=server]\nINTENT_PAYLOAD [purpose=%s, sender=server, receiver=amthe_guard, audit_hash=%s, nonce=%s, status=%s, checked_at=%s%s, signature=%s]\n---END---\n",
		purpose, hash, nonce, status, checked, consumeField, sig)
}

func TestOnlineGuardAgainstAHostileServer(t *testing.T) {
	seed := make([]byte, 32)
	seed[0] = 22
	key := ed25519.NewKeyFromSeed(seed)
	g, err := NewGuard(hex.EncodeToString(key.Public().(ed25519.PublicKey)))
	if err != nil {
		t.Fatal(err)
	}
	tok := &Token{Agent: "bot", Action: "pay", RequestID: "r1", AuditHash: "sha256:" + strings.Repeat("ab", 32), Signature: strings.Repeat("00", 64)}
	for _, c := range []struct{ mode, want string }{
		{"honest", "valid"},
		{"used", "already_used"},
		{"bad_signature", "status_unavailable"},
		{"other_nonce", "status_unavailable"},
		{"other_hash", "status_unavailable"},
		{"other_purpose", "status_unavailable"},
		{"unknown_status", "status_unavailable"},
		{"strip_consume", "status_unavailable"},
		{"no_end", "status_unavailable"},
		{"reflect", "status_unavailable"},
		{"drip", "status_unavailable"},
		{"flood", "status_unavailable"},
		{"silent", "status_unavailable"},
	} {
		t.Run(c.mode, func(t *testing.T) {
			h := startHostile(t, key, c.mode)
			g.Online = &Online{Host: "127.0.0.1", Port: h.ln.Addr().(*net.TCPAddr).Port, Timeout: 2 * time.Second}
			start := time.Now()
			got := g.LiveStatus(tok, true)
			if took := time.Since(start); took > 4*time.Second {
				t.Fatalf("%s : %s apres %v (delai 2 s)", c.mode, got, took)
			}
			if got != c.want {
				t.Fatalf("%s : %s, attendu %s", c.mode, got, c.want)
			}
		})
	}
}
