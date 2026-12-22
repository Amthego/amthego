// Garde Go du test entre langues : guard REQUETE_JSON -> verdict.
// REQUETE : {"store": repertoire, "now", "server_key", "token", "op": "run"|"forget"}.
package main

import (
	"encoding/json"
	"errors"
	"fmt"
	"os"

	amthe "github.com/oliviergoyette30-commits/amthego/sdk/go"
)

func main() {
	var r struct {
		Store     string  `json:"store"`
		Now       float64 `json:"now"`
		ServerKey string  `json:"server_key"`
		Op        string  `json:"op"`
		Token     struct {
			Agent     string `json:"agent"`
			Action    string `json:"action"`
			RequestID string `json:"request_id"`
			IssuedAt  int64  `json:"issued_at"`
			ExpiresAt int64  `json:"expires_at"`
			AuditHash string `json:"audit_hash"`
			Amount    string `json:"amount"`
			Signature string `json:"signature"`
		} `json:"token"`
	}
	if err := json.Unmarshal([]byte(os.Args[1]), &r); err != nil {
		panic(err)
	}
	g, err := amthe.NewGuard(r.ServerKey)
	if err != nil {
		panic(err)
	}
	g.ReplayDir, g.Skew, g.Clock = r.Store, 5, func() float64 { return r.Now }
	g.RequireProof, g.RequireArgs = false, false
	k := r.Token
	if r.Op == "forget" {
		g.Forget(k.Agent, k.RequestID)
		fmt.Println("forgotten")
		return
	}
	t := amthe.Token{Agent: k.Agent, Action: k.Action, RequestID: k.RequestID, IssuedAt: k.IssuedAt,
		ExpiresAt: k.ExpiresAt, AuditHash: k.AuditHash, Amount: k.Amount, Signature: k.Signature}
	err = g.Run(&t, k.Action, func() error { return nil }, amthe.CheckOptions{Agent: k.Agent, Amount: k.Amount})
	var u *amthe.Unauthorized
	switch {
	case err == nil:
		fmt.Println("ok")
	case errors.As(err, &u):
		fmt.Println(u.Reason)
	default:
		panic(err)
	}
}
