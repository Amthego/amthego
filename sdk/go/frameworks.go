// SPDX-License-Identifier: Apache-2.0
package amthe

// AMTHE around agent framework tools (2026-12-22): a LangChainGo tool
// (github.com/tmc/langchaingo/tools.Tool), and any tool called with JSON
// arguments (OpenAI or Anthropic function calls, Eino, Genkit...). A port of
// sdk/python/amthe_frameworks.py and sdk/typescript/src/frameworks.ts.
//
//	gate := &amthe.ToolGate{Agent: bot, Guard: guard}
//	tools := []tools.Tool{amthe.GuardTool(refundOrder, gate, amthe.ToolGuardOptions{AmountArg: "amount"})}
//
// Each call runs only with a VERIFIED AMTHE authorization: a token signed by
// the server for this action, this agent, this amount and these exact
// arguments, bound to the agent's key, checked then consumed before the call.
// Otherwise the tool does not run, and the model gets the refusal as the
// tool's result, to go on another way.
//
//   - The action is the tool's name (Action for another).
//   - Closed by default: server unreachable or token invalid, the tool does not
//     run (amthe_indisponible, jeton_invalide).
//   - OnDeny "message" (default): the refusal is the tool's result; "raise":
//     the *ActionDenied is returned as the error.
//   - The tool gets the canonical JSON of the arguments the token binds.
//
// This file imports no framework: Go interfaces match by shape.

import (
	"context"
	"errors"
	"fmt"
	"strconv"
)

// Tool has the shape of a LangChainGo tool.
type Tool interface {
	Name() string
	Description() string
	Call(ctx context.Context, input string) (string, error)
}

// ToolGuardOptions say how a tool is guarded.
type ToolGuardOptions struct {
	// Action is the AMTHE action (by default the tool's name).
	Action string
	// AmountArg is the argument that carries the amount (counted by caps).
	AmountArg string
	// OnDeny is "message" (default) or "raise".
	OnDeny string
}

// ToolGate asks the server, then checks and consumes the token, before a tool runs.
type ToolGate struct {
	Agent *Agent
	// Guard checks the token (with its replay store or online check, if set).
	Guard *Guard
}

// RefusalText is what the model gets as the result of a refused tool.
func RefusalText(e *ActionDenied) string {
	s := fmt.Sprintf("Refused by Amthego: action %s, reason %s", strconv.Quote(e.Action), e.Reason)
	if e.RuleText != "" {
		s += ", rule " + strconv.Quote(e.RuleText)
	} else if e.Rule != "" {
		s += ", rule " + e.Rule
	}
	return s + ". The tool was not run."
}

// Check authorizes action with these JSON arguments, then checks and consumes
// the token. It returns the canonical JSON of the arguments the token binds,
// or an *ActionDenied.
func (g *ToolGate) Check(action string, input []byte, amountArg string) ([]byte, error) {
	if g == nil || g.Agent == nil || g.Guard == nil {
		return nil, errors.New("ToolGate: Agent et Guard requis")
	}
	if len(input) == 0 {
		input = []byte("{}")
	}
	v, err := ParseArgs(input)
	args, ok := v.(map[string]any)
	if err != nil || !ok {
		return nil, &ActionDenied{Action: action, Reason: "arguments_illisibles"}
	}
	body, err := CanonicalArgs(args)
	if err != nil {
		return nil, &ActionDenied{Action: action, Reason: "arguments_illisibles"}
	}
	amount := ""
	if amountArg != "" {
		switch x := args[amountArg].(type) {
		case string:
			amount = x
		case fmt.Stringer: // json.Number
			amount = x.String()
		default:
			return nil, &ActionDenied{Action: action, Reason: "missing_amount"}
		}
	}
	t, err := g.Agent.Authorize(action, AuthorizeOptions{Amount: amount, Args: args, HasArgs: true, BindKey: true})
	if err != nil {
		var d *ActionDenied
		if errors.As(err, &d) {
			return nil, d
		}
		return nil, &ActionDenied{Action: action, Reason: "amthe_indisponible:" + fmt.Sprintf("%T", err)}
	}
	err = g.Guard.Run(t, action, func() error { return nil }, CheckOptions{Agent: g.Agent.Name, Amount: amount,
		Args: args, HasArgs: true, Body: body, Proof: g.Agent.Prove(t, body)})
	if err != nil {
		var u *Unauthorized
		if errors.As(err, &u) {
			return nil, &ActionDenied{Action: action, Reason: "jeton_invalide:" + u.Reason}
		}
		return nil, &ActionDenied{Action: action, Reason: "amthe_indisponible:" + fmt.Sprintf("%T", err)}
	}
	return body, nil
}

func onDenyOf(o ToolGuardOptions) string {
	if o.OnDeny == "" {
		return "message"
	}
	if o.OnDeny != "message" && o.OnDeny != "raise" {
		panic(`OnDeny is "message" or "raise"`)
	}
	return o.OnDeny
}

// GuardFunc wraps a tool function that takes JSON arguments: it runs only
// after a verified AMTHE authorization for action, and gets the canonical
// JSON of the bound arguments.
func GuardFunc(action string, fn func(ctx context.Context, input string) (string, error), gate *ToolGate, o ToolGuardOptions) func(ctx context.Context, input string) (string, error) {
	onDeny := onDenyOf(o)
	if action == "" {
		panic("GuardFunc: action requise")
	}
	return func(ctx context.Context, input string) (string, error) {
		bound, err := gate.Check(action, []byte(input), o.AmountArg)
		if err != nil {
			var d *ActionDenied
			if !errors.As(err, &d) {
				d = &ActionDenied{Action: action, Reason: "amthe_indisponible"}
			}
			if onDeny == "raise" {
				return "", d
			}
			return RefusalText(d), nil
		}
		return fn(ctx, string(bound))
	}
}

type guardedTool struct {
	Tool
	call func(ctx context.Context, input string) (string, error)
}

func (t *guardedTool) Call(ctx context.Context, input string) (string, error) {
	return t.call(ctx, input)
}

// GuardTool returns the same tool (same name and description: the model sees
// the same tool) that runs only after a verified AMTHE authorization.
func GuardTool(t Tool, gate *ToolGate, o ToolGuardOptions) Tool {
	action := o.Action
	if action == "" {
		action = t.Name()
	}
	return &guardedTool{Tool: t, call: GuardFunc(action, t.Call, gate, o)}
}
