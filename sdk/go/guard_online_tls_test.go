// SPDX-License-Identifier: Apache-2.0
package amthe

// Red team 2026-12-22, continued: the online guard behind TLS
// (AMTHE_TLS_CA_PATH), against the same fake server. Honest: valid. Another
// name than the certificate's, or a plain guard against the TLS server:
// refused. drip (one byte every 100 ms inside TLS) and slow_record (the signed
// answer, its encrypted bytes sent one at a time by a relay): refused within
// the timeout. A fast relay gives valid: the refusal comes from the timeout.

import (
	"crypto/ecdsa"
	"crypto/ed25519"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/tls"
	"crypto/x509"
	"crypto/x509/pkix"
	"encoding/hex"
	"encoding/pem"
	"io"
	"math/big"
	"net"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func testPKI(t *testing.T) (caPath string, cert tls.Certificate) {
	t.Helper()
	caKey, _ := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	now := time.Now()
	caTpl := &x509.Certificate{SerialNumber: big.NewInt(1), Subject: pkix.Name{CommonName: "test ca"}, NotBefore: now.Add(-time.Hour),
		NotAfter: now.Add(48 * time.Hour), IsCA: true, BasicConstraintsValid: true, KeyUsage: x509.KeyUsageCertSign}
	caDer, err := x509.CreateCertificate(rand.Reader, caTpl, caTpl, &caKey.PublicKey, caKey)
	if err != nil {
		t.Fatal(err)
	}
	ca, _ := x509.ParseCertificate(caDer)
	key, _ := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	tpl := &x509.Certificate{SerialNumber: big.NewInt(2), Subject: pkix.Name{CommonName: "localhost"}, DNSNames: []string{"localhost"},
		NotBefore: now.Add(-time.Hour), NotAfter: now.Add(48 * time.Hour), ExtKeyUsage: []x509.ExtKeyUsage{x509.ExtKeyUsageServerAuth}}
	der, err := x509.CreateCertificate(rand.Reader, tpl, ca, &key.PublicKey, caKey)
	if err != nil {
		t.Fatal(err)
	}
	caPath = filepath.Join(t.TempDir(), "ca.pem")
	if err := os.WriteFile(caPath, pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: caDer}), 0o600); err != nil {
		t.Fatal(err)
	}
	return caPath, tls.Certificate{Certificate: [][]byte{der}, PrivateKey: key}
}

// relay forwards to port; what the server sends goes back one byte every
// delay (0: as it comes).
func relay(t *testing.T, port int, delay time.Duration) int {
	t.Helper()
	ln, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { ln.Close() })
	go func() {
		for {
			c, err := ln.Accept()
			if err != nil {
				return
			}
			up, err := net.Dial("tcp", net.JoinHostPort("127.0.0.1", itoa(port)))
			if err != nil {
				c.Close()
				continue
			}
			go func() { _, _ = io.Copy(up, c) }()
			go func() {
				defer c.Close()
				defer up.Close()
				if delay == 0 {
					_, _ = io.Copy(c, up)
					return
				}
				b := make([]byte, 1)
				for {
					if _, err := up.Read(b); err != nil {
						return
					}
					if _, err := c.Write(b); err != nil {
						return
					}
					time.Sleep(delay)
				}
			}()
		}
	}()
	return ln.Addr().(*net.TCPAddr).Port
}

func itoa(n int) string { return big.NewInt(int64(n)).String() }

func TestOnlineGuardOverTLSAgainstAHostileServer(t *testing.T) {
	seed := make([]byte, 32)
	seed[0] = 24
	key := ed25519.NewKeyFromSeed(seed)
	g, err := NewGuard(hex.EncodeToString(key.Public().(ed25519.PublicKey)))
	if err != nil {
		t.Fatal(err)
	}
	caPath, cert := testPKI(t)
	tok := &Token{Agent: "bot", Action: "pay", RequestID: "r1", AuditHash: "sha256:" + strings.Repeat("ab", 32), Signature: strings.Repeat("00", 64)}
	start := func(mode string) int {
		h := startHostile(t, key, mode)
		h.ln.Close()
		ln, err := tls.Listen("tcp", "127.0.0.1:0", &tls.Config{Certificates: []tls.Certificate{cert}})
		if err != nil {
			t.Fatal(err)
		}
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
		return ln.Addr().(*net.TCPAddr).Port
	}
	for _, c := range []struct {
		name, mode, want string
		env              map[string]string
		port             func(int) int
	}{
		{"honest", "honest", "valid", nil, nil},
		{"wrong_name", "honest", "status_unavailable", map[string]string{"AMTHE_TLS_SERVER_NAME": "example.com"}, nil},
		{"plain_guard", "honest", "status_unavailable", map[string]string{"AMTHE_TLS_CA_PATH": ""}, nil},
		{"drip", "drip", "status_unavailable", nil, nil},
		{"slow_record", "honest", "status_unavailable", nil, func(p int) int { return relay(t, p, 100*time.Millisecond) }},
		{"fast_relay", "honest", "valid", nil, func(p int) int { return relay(t, p, 0) }},
	} {
		t.Run(c.name, func(t *testing.T) {
			t.Setenv("AMTHE_TLS_CA_PATH", caPath)
			t.Setenv("AMTHE_TLS_SERVER_NAME", "")
			for k, v := range c.env {
				t.Setenv(k, v)
			}
			port := start(c.mode)
			if c.port != nil {
				port = c.port(port)
			}
			g.Online = &Online{Host: "127.0.0.1", Port: port, Timeout: 2 * time.Second}
			begin := time.Now()
			got := g.LiveStatus(tok, true)
			if took := time.Since(begin); took > 4*time.Second {
				t.Fatalf("%s : %s apres %v (delai 2 s)", c.name, got, took)
			}
			if got != c.want {
				t.Fatalf("%s : %s, attendu %s", c.name, got, c.want)
			}
		})
	}
}
