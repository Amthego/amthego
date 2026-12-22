// SPDX-License-Identifier: Apache-2.0

// The Amthego tool guard inside a REAL LangChainGo agent (2026-12-22): a
// one-shot agent, driven by LangChainGo's fake model, calls a guarded tool.
// Allowed: the tool runs once, with the arguments the token binds. Over the
// cap: the tool does not run and the agent sees the refusal as the tool's
// observation. Needs target/debug/amthe_parser (skipped otherwise).
package langchaingo_test

import (
	"context"
	"net"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"
	"testing"
	"time"

	amthe "github.com/oliviergoyette30-commits/amthego/sdk/go"
	"github.com/tmc/langchaingo/agents"
	"github.com/tmc/langchaingo/chains"
	"github.com/tmc/langchaingo/llms/fake"
	"github.com/tmc/langchaingo/schema"
	"github.com/tmc/langchaingo/tools"
)

type refundTool struct{ ran *[]string }

func (refundTool) Name() string { return "refund_order" }
func (refundTool) Description() string {
	return "Refund an order. Input: JSON with order_id and amount."
}
func (t refundTool) Call(_ context.Context, in string) (string, error) {
	*t.ran = append(*t.ran, in)
	return "refunded", nil
}

func freePort(t *testing.T) int {
	l, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	defer l.Close()
	return l.Addr().(*net.TCPAddr).Port
}

func startServer(t *testing.T) (string, int) {
	bin, _ := filepath.Abs(filepath.Join("..", "..", "..", "..", "target", "debug", "amthe_parser"))
	if _, err := os.Stat(bin); err != nil {
		t.Skip("cargo build --bin amthe_parser requis")
	}
	dir, port := t.TempDir(), freePort(t)
	var env []string
	for _, kv := range os.Environ() {
		if !strings.HasPrefix(kv, "AMTHE_") {
			env = append(env, kv)
		}
	}
	env = append(env, "AMTHE_PORT="+strconv.Itoa(port), "AMTHE_REST_PORT="+strconv.Itoa(freePort(t)), "AMTHE_KB_VERIFY=off",
		"AMTHE_POLICY_AUTHORS=owner_*", "AMTHE_ACTION_DEFAULT=deny")
	cmd := exec.Command(bin)
	cmd.Dir, cmd.Env = dir, env
	if err := cmd.Start(); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = cmd.Process.Kill(); _, _ = cmd.Process.Wait() })
	for i := 0; i < 240; i++ {
		if _, err := os.Stat(filepath.Join(dir, "amthe_adn.db.server_key.pub")); err == nil {
			if c, err := net.Dial("tcp", net.JoinHostPort("127.0.0.1", strconv.Itoa(port))); err == nil {
				c.Close()
				return dir, port
			}
		}
		time.Sleep(250 * time.Millisecond)
	}
	t.Fatal("serveur non demarre")
	return "", 0
}

func agent(t *testing.T, dir, name string, port int) *amthe.Agent {
	a, err := amthe.NewAgent(name, filepath.Join(dir, "keys", "agent_"+name+".key"))
	if err != nil {
		t.Fatal(err)
	}
	a.Port = port
	if ok, err := a.Register(); err != nil || !ok {
		t.Fatalf("enregistrement : %v", err)
	}
	return a
}

func TestGuardedToolInARealLangChainGoAgent(t *testing.T) {
	dir, port := startServer(t)
	owner, bot := agent(t, dir, "owner_lc", port), agent(t, dir, "bot_lc", port)
	if _, err := owner.SendRelations([]amthe.Fields{{"type": "PERFORM", "subject": "bot_lc", "object": "refund_order",
		"modality": "MAY", "amount_at_most": "100"}}); err != nil {
		t.Fatal(err)
	}
	pub, _ := os.ReadFile(filepath.Join(dir, "amthe_adn.db.server_key.pub"))
	guard, err := amthe.NewGuard(string(pub))
	if err != nil {
		t.Fatal(err)
	}
	var ran []string
	var tool tools.Tool = amthe.GuardTool(refundTool{&ran}, &amthe.ToolGate{Agent: bot, Guard: guard}, amthe.ToolGuardOptions{AmountArg: "amount"})

	run := func(input string) []schema.AgentStep {
		llm := fake.NewFakeLLM([]string{
			"Thought: I refund it.\nAction: refund_order\nAction Input: " + input,
			"Thought: done.\nFinal Answer: finished",
		})
		ex := agents.NewExecutor(agents.NewOneShotAgent(llm, []tools.Tool{tool}), agents.WithReturnIntermediateSteps())
		out, err := chains.Call(context.Background(), ex, map[string]any{"input": "refund order 42"})
		if err != nil {
			t.Fatal(err)
		}
		steps, _ := out["intermediateSteps"].([]schema.AgentStep)
		if len(steps) != 1 {
			t.Fatalf("etapes : %#v", out)
		}
		return steps
	}
	steps := run(`{"order_id":42,"amount":80}`)
	if steps[0].Observation != "refunded" || len(ran) != 1 || ran[0] != `{"amount":80,"order_id":42}` {
		t.Fatalf("permis : %q %v", steps[0].Observation, ran)
	}
	steps = run(`{"order_id":42,"amount":500}`)
	if !strings.HasPrefix(steps[0].Observation, `Refused by Amthego: action "refund_order", reason conditions_not_met`) || len(ran) != 1 {
		t.Fatalf("refus : %q %v", steps[0].Observation, ran)
	}
}
