package amthe

import (
	"crypto/rand"
	"encoding/hex"
	"fmt"
	"strings"
)

func relFields(rels []Rel) []Fields {
	out := make([]Fields, len(rels))
	for i, r := range rels {
		out[i] = r.Fields()
	}
	return out
}

// SendTree sends a nested JSON document (see TreeToRelations) to receiver
// ("" for the server). treeID "" picks a fresh one. It returns the tree id.
func (a *Agent) SendTree(receiver string, tree any, treeID string, opts TreeOptions) (string, *Response, error) {
	if treeID == "" {
		treeID = "tree_" + newID()[:12]
	}
	rels, err := TreeToRelations(tree, treeID, opts)
	if err != nil {
		return "", nil, err
	}
	r, err := a.sendTo(receiver, relFields(rels))
	return treeID, r, err
}

func (a *Agent) sendTo(receiver string, rels []Fields) (*Response, error) {
	intent := Fields{}
	if receiver != "" {
		intent["receiver"] = receiver
	}
	return a.Send("inform", rels, intent)
}

// CommitTree: the SOURCE commits to a tree (a signed hash, with a salt). It
// returns the nonce, which the sender of the tree must pass in TreeOptions.
func (a *Agent) CommitTree(tree any, treeID string) (string, *Response, error) {
	b := make([]byte, 16)
	if _, err := rand.Read(b); err != nil {
		return "", nil, err
	}
	nonce := hex.EncodeToString(b)
	rels, err := TreeToRelations(tree, treeID, TreeOptions{Source: a.Name, Nonce: nonce})
	if err != nil {
		return "", nil, err
	}
	digest := TreeHash(rels, treeID)
	r, err := a.SendRelations([]Fields{{"type": "tree_commit", "subject": treeID, "object": digest}})
	return nonce, r, err
}

// FetchTree reads a tree back (its last version, or the one that claims
// `source`, if not ""). The result is made of Object, []any, json.Number,
// string, bool and nil.
func (a *Agent) FetchTree(treeID, source string) (any, error) {
	intent := Fields{"tree": treeID, "request_id": newID()}
	if source != "" {
		intent["source"] = source
	}
	r, err := a.Send("tree_query", nil, intent)
	if err != nil {
		return nil, err
	}
	if r.Intent["purpose"] != "tree" {
		reason := r.Intent["reason"]
		if reason == "" {
			reason = r.Intent["purpose"]
		}
		return nil, fmt.Errorf("tree refused: %s", reason)
	}
	return RelationsToTree(orderedRelations(r.Raw), treeID)
}

// orderedRelations reads the RELATION blocks of a raw answer, keeping the
// key order of each line (SplitFields, but in order).
func orderedRelations(raw string) []Rel {
	var out []Rel
	for _, line := range strings.Split(raw, "\n")[1:] {
		line = strings.TrimSpace(line)
		if line == "---END---" {
			break
		}
		if !strings.HasPrefix(line, "RELATION [") || !strings.HasSuffix(line, "]") {
			continue
		}
		content := line[len("RELATION [") : len(line)-1]
		var parts []string
		var cur strings.Builder
		quoted := false
		for _, ch := range content {
			if ch == '"' {
				quoted = !quoted
			}
			if ch == ',' && !quoted {
				parts = append(parts, cur.String())
				cur.Reset()
			} else {
				cur.WriteRune(ch)
			}
		}
		parts = append(parts, cur.String())
		r := Rel{}
		for _, p := range parts {
			if i := strings.Index(p, "="); i >= 0 {
				r.Set(strings.TrimSpace(p[:i]), strings.Trim(strings.TrimSpace(p[i+1:]), `"`))
			}
		}
		out = append(out, r)
	}
	return out
}

// PolicyView returns the effective policy as PolicyToCompact and
// PolicyToSymbols read it.
func (a *Agent) PolicyView() (PolicyView, error) {
	r, err := a.Send("policy_query", nil, Fields{"request_id": newID()})
	if err != nil {
		return PolicyView{}, err
	}
	if r.Intent["purpose"] != "policy" {
		return PolicyView{}, &ControlDenied{"policy_query", r.Intent["reason"], r}
	}
	v := PolicyView{Default: or(r.Intent["default"], "allow")}
	for _, b := range r.Blocks {
		switch b.Name {
		case "POLICY_IGNORED":
			v.Ignored = append(v.Ignored, b.Fields)
		case "POLICY_RULE":
			e := Fields{}
			for k, x := range b.Fields {
				if k != "decision" {
					e[k] = x
				}
			}
			switch b.Fields["decision"] {
			case "required":
				v.Required = append(v.Required, e)
			case "permitted":
				v.Permitted = append(v.Permitted, e)
			default:
				v.Forbidden = append(v.Forbidden, e)
			}
		}
	}
	return v, nil
}

// PolicyText is the effective policy written for a model: "compact", or
// "symboles" (the shortest, and the default when fmt is "").
func (a *Agent) PolicyText(fmt string) (string, error) {
	v, err := a.PolicyView()
	if err != nil {
		return "", err
	}
	if fmt == "compact" {
		return PolicyToCompact(v), nil
	}
	return PolicyToSymbols(v), nil
}

// SendCompact reads relations written in compact Amthe (by a model),
// without guessing anything, then signs and sends them to receiver.
func (a *Agent) SendCompact(receiver, text string) (*Response, error) {
	rels, err := Decode(text)
	if err != nil {
		return nil, err
	}
	return a.sendTo(receiver, relFields(rels))
}
