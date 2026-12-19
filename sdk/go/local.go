// SPDX-License-Identifier: Apache-2.0
package amthe

// Embedded mode (2026-12-19): decide IN the process, in microseconds. Same
// logic as src/server/embedded.rs, sdk/python/amthe_local.py and
// sdk/typescript/src/local.ts; local_test.go compares it decision by
// decision with `amthe_parser --decide-bundle`.
//
// The server stays the authority: the bundle (`policy_bundle`) is SIGNED by
// its key and expires quickly. A local decision has no signed token and no
// audit link; it is a fast filter. What depends on history or on a human
// gives `server_required`.

import (
	"encoding/base64"
	"encoding/json"
	"fmt"
	"math"
	"regexp"
	"sort"
	"strconv"
	"strings"
	"sync"
	"time"
)

// BundleVersion is the first line of the signed bundle text.
const BundleVersion = "amthe-policy-bundle-v1"

// BundleError: a bundle refused by Load; the previous one stays in force.
type BundleError struct{ Msg string }

func (e *BundleError) Error() string { return e.Msg }

// LocalDecision is what Decide returns. Rule is the deciding modality, or "".
type LocalDecision struct {
	Allowed bool
	Reason  string
	Rule    string
}

// BundleRule is one rule of a bundle.
type BundleRule struct {
	Subject    string            `json:"subject"`
	Object     string            `json:"object"`
	Modality   string            `json:"modality"`
	Authorized bool              `json:"authorized"`
	Reason     string            `json:"reason,omitempty"`
	Attrs      map[string]string `json:"attrs,omitempty"`
}

// Bundle is the decoded `policy_bundle`.
type Bundle struct {
	Version            string            `json:"version"`
	Agent              string            `json:"agent"`
	IssuedAt           float64           `json:"issued_at"`
	ExpiresAt          float64           `json:"expires_at"`
	AuditSeq           float64           `json:"audit_seq"`
	Default            string            `json:"default"`
	Authors            string            `json:"authors"`
	Rules              []BundleRule      `json:"rules"`
	FactsTrue          []string          `json:"facts_true"`
	FactsFalse         []string          `json:"facts_false"`
	Roles              []string          `json:"roles"`
	Groups             []string          `json:"groups"`
	Stops              []string          `json:"stops"`
	Governed           []string          `json:"governed"`
	ServerOnly         []string          `json:"server_only"`
	Blocked            string            `json:"blocked,omitempty"`
	PrincipalAttrs     map[string]string `json:"principal_attrs,omitempty"`
	PrincipalAncestors []string          `json:"principal_ancestors,omitempty"`
}

var (
	actionRe   = regexp.MustCompile(`^[A-Za-z0-9_.-]{1,128}$`)
	u64Re      = regexp.MustCompile(`^\+?\d+$`)
	intRe      = regexp.MustCompile(`^[+-]?\d+$`)
	nameRe     = regexp.MustCompile(`^[A-Za-z0-9_-]{1,64}$`)
	currencyRe = regexp.MustCompile(`^[A-Z]{3}$`)
	rfc3339Re  = regexp.MustCompile(`^(\d{4})-(\d{2})-(\d{2})[Tt ](\d{2}):(\d{2}):(\d{2})(\.\d+)?([Zz]|[+-]\d{2}:\d{2})$`)
	naiveRe    = regexp.MustCompile(`^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})$`)
	dateRe     = regexp.MustCompile(`^(\d{4})-(\d{2})-(\d{2})$`)
	expRe      = regexp.MustCompile(`^[+-]?\d+$`)
	digits0Re  = regexp.MustCompile(`^\d*$`)
)

// IsValidAction: 1 to 128 characters among letters, digits, `_ . -`.
func IsValidAction(a string) bool { return actionRe.MatchString(a) }

func parseU64(v string) (float64, bool) {
	t := strings.TrimSpace(v)
	if !u64Re.MatchString(t) {
		return 0, false
	}
	n, err := strconv.ParseUint(strings.TrimPrefix(t, "+"), 10, 64)
	if err != nil {
		return 0, false
	}
	return float64(n), true
}

func utc(y, mo, d, h, mi, s int) (float64, bool) {
	if mo < 1 || mo > 12 || h > 23 || mi > 59 || s > 59 || y < 1 {
		return 0, false
	}
	t := time.Date(y, time.Month(mo), d, h, mi, s, 0, time.UTC)
	if t.Year() != y || int(t.Month()) != mo || t.Day() != d {
		return 0, false
	}
	return float64(t.Unix()), true
}

func atoi(s string) int { n, _ := strconv.Atoi(s); return n }

// ParseTime reads unix seconds, YYYY-MM-DD, YYYY-MM-DDTHH:MM:SS (UTC), or
// RFC 3339 with a zone. Before 1970: unreadable, as on the server.
func ParseTime(v string) (float64, bool) {
	t := strings.TrimSpace(v)
	if t != "" && digitsRe.MatchString(t) {
		n, err := strconv.ParseUint(t, 10, 64)
		return float64(n), err == nil
	}
	if m := rfc3339Re.FindStringSubmatch(t); m != nil {
		base, ok := utc(atoi(m[1]), atoi(m[2]), atoi(m[3]), atoi(m[4]), atoi(m[5]), atoi(m[6]))
		if !ok {
			return 0, false
		}
		off := 0
		if tz := m[8]; tz != "Z" && tz != "z" {
			hh, mm := atoi(tz[1:3]), atoi(tz[4:6])
			if hh > 23 || mm > 59 {
				return 0, false
			}
			off = hh*3600 + mm*60
			if tz[0] == '-' {
				off = -off
			}
		}
		r := base - float64(off)
		return r, r >= 0
	}
	if m := naiveRe.FindStringSubmatch(t); m != nil {
		r, ok := utc(atoi(m[1]), atoi(m[2]), atoi(m[3]), atoi(m[4]), atoi(m[5]), atoi(m[6]))
		return r, ok && r >= 0
	}
	if m := dateRe.FindStringSubmatch(t); m != nil {
		r, ok := utc(atoi(m[1]), atoi(m[2]), atoi(m[3]), 0, 0, 0)
		return r, ok && r >= 0
	}
	return 0, false
}

// ParseAmount reads a rule amount: at most 15 significant digits, not
// negative.
func ParseAmount(v string) (float64, bool) {
	s := strings.TrimSpace(v)
	if strings.HasPrefix(s, "-") || strings.HasPrefix(s, "+") {
		s = s[1:]
	}
	exp := 0
	if e := strings.IndexAny(s, "eE"); e >= 0 {
		es := s[e+1:]
		if !expRe.MatchString(es) {
			return 0, false
		}
		n, err := strconv.Atoi(es)
		if err != nil || n > 400 || n < -400 {
			return 0, false
		}
		exp, s = n, s[:e]
	}
	whole, frac := s, ""
	if dot := strings.IndexByte(s, '.'); dot >= 0 {
		whole, frac = s[:dot], s[dot+1:]
	}
	if (whole == "" && frac == "") || !digits0Re.MatchString(whole+frac) {
		return 0, false
	}
	digits := whole + frac
	point := len(whole) + exp
	var i, f string
	switch {
	case point <= 0:
		i, f = "", strings.Repeat("0", -point)+digits
	case point >= len(digits):
		i, f = digits+strings.Repeat("0", point-len(digits)), ""
	default:
		i, f = digits[:point], digits[point:]
	}
	if len(strings.TrimLeft(strings.TrimLeft(i, "0")+strings.TrimRight(f, "0"), "0")) > 15 {
		return 0, false
	}
	a, err := strconv.ParseFloat(strings.TrimSpace(v), 64)
	if err != nil || math.IsInf(a, 0) || math.IsNaN(a) || a < 0 {
		return 0, false
	}
	return a, true
}

type cond struct {
	validFrom, validUntil                    *float64
	amountAbove, amountAtMost                *float64
	totalAbove, totalAtMost                  *float64
	totalWindow, withinSecs, countWindow     *float64
	countAbove, countAtMost                  *float64
	priority                                 *float64
	totalPer, totalScope, ifFact, unlessFact *string
	afterAction, resourceType                *string
	currency, currencyNotIn, currencyArg     *string
	when                                     *Expr
	invalid                                  []string
}

func some[T any](v T, ok bool) *T {
	if !ok {
		return nil
	}
	return &v
}

func conditions(attrs map[string]string) *cond {
	c := &cond{}
	for k, v := range attrs {
		ok := true
		switch k {
		case "valid_from":
			c.validFrom = some(ParseTime(v))
			ok = c.validFrom != nil
		case "valid_until":
			c.validUntil = some(ParseTime(v))
			ok = c.validUntil != nil
		case "amount_above", "amount_at_most", "total_above", "total_at_most":
			p := some(ParseAmount(v))
			ok = p != nil
			*map[string]**float64{"amount_above": &c.amountAbove, "amount_at_most": &c.amountAtMost,
				"total_above": &c.totalAbove, "total_at_most": &c.totalAtMost}[k] = p
		case "total_window_secs", "within_secs", "count_window_secs":
			n, good := parseU64(v)
			ok = good && n > 0
			*map[string]**float64{"total_window_secs": &c.totalWindow, "within_secs": &c.withinSecs,
				"count_window_secs": &c.countWindow}[k] = some(n, ok)
		case "currency", "currency_not_in":
			set := map[string]bool{}
			for _, x := range strings.Split(v, "/") {
				set[strings.ToUpper(strings.TrimSpace(x))] = true
			}
			l := make([]string, 0, len(set))
			for x := range set {
				ok = ok && currencyRe.MatchString(x)
				l = append(l, x)
			}
			sort.Strings(l)
			p := some(strings.Join(l, "/"), ok && len(l) > 0)
			if k == "currency" {
				c.currency = p
			} else {
				c.currencyNotIn = p
			}
		case "currency_arg", "total_per":
			t := strings.TrimSpace(v)
			ok = nameRe.MatchString(t)
			if k == "currency_arg" {
				c.currencyArg = some(t, ok)
			} else {
				c.totalPer = some(t, ok)
			}
		case "total_scope":
			t := strings.TrimSpace(v)
			ok = t == "agent" || t == "all"
			c.totalScope = some(t, ok)
		case "if_fact", "unless_fact", "after_action":
			ok = IsValidAction(v)
			*map[string]**string{"if_fact": &c.ifFact, "unless_fact": &c.unlessFact, "after_action": &c.afterAction}[k] = some(v, ok)
		case "priority":
			t := strings.TrimSpace(v)
			n, err := strconv.ParseInt(strings.TrimPrefix(t, "+"), 10, 64)
			ok = intRe.MatchString(t) && err == nil && n >= -1000 && n <= 1000
			c.priority = some(float64(n), ok)
		case "count_above", "count_at_most":
			p := some(parseU64(v))
			ok = p != nil
			if k == "count_above" {
				c.countAbove = p
			} else {
				c.countAtMost = p
			}
		case "when":
			e, err := ParseExpr(v)
			ok = err == nil
			c.when = e
		case "resource_type":
			t := strings.TrimSpace(v)
			ok = IsEntityID(t + ":x")
			c.resourceType = some(t, ok)
		default:
			continue
		}
		if !ok {
			c.invalid = append(c.invalid, k+"="+v)
		}
	}
	noTotal := c.totalAbove == nil && c.totalAtMost == nil
	if c.totalScope != nil && *c.totalScope == "all" && noTotal {
		c.invalid = append(c.invalid, "total_scope without total_above or total_at_most")
	}
	if c.totalScope != nil && *c.totalScope == "all" && c.totalPer != nil {
		c.invalid = append(c.invalid, "total_scope=all with total_per (already all agents)")
	}
	if c.totalPer != nil && noTotal {
		c.invalid = append(c.invalid, "total_per without total_above or total_at_most")
	}
	if c.withinSecs != nil && c.afterAction == nil {
		c.invalid = append(c.invalid, "within_secs without after_action")
	}
	if c.countWindow != nil && c.countAbove == nil && c.countAtMost == nil {
		c.invalid = append(c.invalid, "count_window_secs without count_above or count_at_most")
	}
	if c.currencyArg != nil && c.currency == nil && c.currencyNotIn == nil {
		c.invalid = append(c.invalid, "currency_arg without currency or currency_not_in")
	}
	return c
}

// The local decision does not receive the call's arguments or history.
func (c *cond) needsHistory() bool {
	return c.totalAbove != nil || c.totalAtMost != nil || c.afterAction != nil || c.countAbove != nil ||
		c.countAtMost != nil || c.currency != nil || c.currencyNotIn != nil
}

func (c *cond) hasAmount() bool {
	return c.amountAbove != nil || c.amountAtMost != nil || c.totalAbove != nil || c.totalAtMost != nil
}

func matchPattern(p, name string) bool {
	if strings.HasSuffix(p, "*") {
		return strings.HasPrefix(name, p[:len(p)-1])
	}
	return p == name
}

func stopApplies(scope, agent, action string) bool {
	switch {
	case scope == "all":
		return true
	case strings.HasPrefix(scope, "agent:"):
		return scope[6:] == agent
	case strings.HasPrefix(scope, "action:"):
		return matchPattern(scope[7:], action)
	}
	return false
}

func isForbidding(m string) bool { return m == "MUST_NOT" || m == "FORBID" }
func isRequiring(m string) bool  { return m == "MUST" || m == "REQUIRE" }
func isPermitting(m string) bool { return m == "MAY" || m == "PERMIT" }

type localRule struct {
	BundleRule
	c *cond
}

// LocalPolicy decides from the last signed bundle it loaded. Safe for
// concurrent use.
type LocalPolicy struct {
	serverKey string
	Agent     string

	mu         sync.RWMutex
	bundle     *Bundle
	rules      []localRule
	factsTrue  map[string]bool
	factsFalse map[string]bool
	roles      map[string]bool
	groups     map[string]bool
	principal  *Entity
}

var hex64Re = regexp.MustCompile(`^[0-9a-fA-F]{64}$`)
var hex128Re = regexp.MustCompile(`^[0-9a-fA-F]{128}$`)

// NewLocalPolicy for one agent, trusting bundles signed by this server key.
func NewLocalPolicy(serverKeyHex, agent string) (*LocalPolicy, error) {
	if !hex64Re.MatchString(strings.TrimSpace(serverKeyHex)) {
		return nil, fmt.Errorf("server public key: 64 hex characters expected")
	}
	return &LocalPolicy{serverKey: strings.TrimSpace(serverKeyHex), Agent: agent}, nil
}

// Bundle is the bundle in force, or nil.
func (lp *LocalPolicy) Bundle() *Bundle {
	lp.mu.RLock()
	defer lp.mu.RUnlock()
	return lp.bundle
}

func toSet(xs []string) map[string]bool {
	m := make(map[string]bool, len(xs))
	for _, x := range xs {
		m[x] = true
	}
	return m
}

// Load a signed bundle (base64url text and hex signature, as policy_bundle
// returns them). On error nothing changes.
func (lp *LocalPolicy) Load(bundleB64, signatureHex string, now float64) (*Bundle, error) {
	raw, err := base64.RawURLEncoding.DecodeString(strings.TrimRight(strings.TrimSpace(bundleB64), "="))
	if err != nil {
		return nil, &BundleError{"bundle: unreadable base64url"}
	}
	signed := append([]byte(BundleVersion+"\n"), raw...)
	sig := strings.TrimSpace(signatureHex)
	if !hex128Re.MatchString(sig) || !VerifyHex(signed, sig, lp.serverKey) {
		return nil, &BundleError{"bundle signature invalid for this server key"}
	}
	var b Bundle
	if err := json.Unmarshal(raw, &b); err != nil {
		return nil, &BundleError{fmt.Sprintf("bundle unreadable: %v", err)}
	}
	if b.Version != BundleVersion {
		return nil, &BundleError{"version " + b.Version}
	}
	if b.Agent != lp.Agent {
		return nil, &BundleError{"bundle issued for another agent"}
	}
	if now > b.ExpiresAt {
		return nil, &BundleError{"bundle expired"}
	}
	lp.mu.Lock()
	defer lp.mu.Unlock()
	if prev := lp.bundle; prev != nil && (b.AuditSeq < prev.AuditSeq || (b.AuditSeq == prev.AuditSeq && b.IssuedAt < prev.IssuedAt)) {
		return nil, &BundleError{fmt.Sprintf("bundle older than the previous one (audit_seq %v < %v)", b.AuditSeq, prev.AuditSeq)}
	}
	rules := make([]localRule, len(b.Rules))
	for i, r := range b.Rules {
		rules[i] = localRule{r, conditions(r.Attrs)}
	}
	anc := append([]string{}, b.PrincipalAncestors...)
	for _, g := range b.Groups {
		anc = append(anc, "group:"+g)
	}
	lp.rules, lp.bundle = rules, &b
	lp.factsTrue, lp.factsFalse = toSet(b.FactsTrue), toSet(b.FactsFalse)
	lp.roles, lp.groups = toSet(b.Roles), toSet(b.Groups)
	lp.principal = &Entity{ID: "agent:" + b.Agent, Attrs: b.PrincipalAttrs, Ancestors: anc}
	return &b, nil
}

// Refresh asks the server for a bundle (`policy_bundle`) and loads it.
func (lp *LocalPolicy) Refresh(fetch func(agent string) (bundleB64, signatureHex string, err error)) (*Bundle, error) {
	b64, sig, err := fetch(lp.Agent)
	if err != nil {
		return nil, err
	}
	return lp.Load(b64, sig, float64(time.Now().Unix()))
}

func (lp *LocalPolicy) inForce(r *localRule, now float64, env *Env) bool {
	c := r.c
	if (c.validFrom != nil && now < *c.validFrom) || (c.validUntil != nil && now > *c.validUntil) {
		return false
	}
	forbids := isForbidding(r.Modality)
	for _, fw := range []struct {
		fact   *string
		wanted bool
	}{{c.ifFact, true}, {c.unlessFact, false}} {
		if fw.fact == nil {
			continue
		}
		f := *fw.fact
		switch {
		case lp.factsTrue[f]:
			if !fw.wanted {
				return false
			}
		case lp.factsFalse[f]:
			if fw.wanted {
				return false
			}
		default:
			if !forbids {
				return false
			}
		}
	}
	if c.resourceType != nil {
		if env.Resource == nil {
			if !forbids {
				return false
			}
		} else if EntityType(env.Resource.ID) != *c.resourceType {
			return false
		}
	}
	if c.when != nil {
		v := c.when.Evaluate(env)
		if v == False || (v == Unknown && !forbids) {
			return false
		}
	}
	return true
}

func (lp *LocalPolicy) applies(r *localRule, now float64, amount *float64, env *Env) bool {
	c := r.c
	forbids := isForbidding(r.Modality)
	if len(c.invalid) > 0 {
		if !forbids {
			return false
		}
	} else if !lp.inForce(r, now, env) {
		return false
	}
	if !c.hasAmount() {
		return true
	}
	if amount == nil {
		return forbids
	}
	return !(c.amountAbove != nil && *amount <= *c.amountAbove) && !(c.amountAtMost != nil && *amount > *c.amountAtMost)
}

func contains(xs []string, x string) bool {
	for _, y := range xs {
		if y == x {
			return true
		}
	}
	return false
}

// Decide an action locally. amount may be nil; now is unix seconds;
// resource is the request's resource as the application knows it (without
// it, a `when` condition on the resource is unknown: caution).
func (lp *LocalPolicy) Decide(action string, amount *float64, now float64, resource *Entity) LocalDecision {
	deny := func(reason, rule string) LocalDecision { return LocalDecision{false, reason, rule} }
	lp.mu.RLock()
	defer lp.mu.RUnlock()
	b := lp.bundle
	if b == nil {
		return deny("no_bundle", "")
	}
	if now > b.ExpiresAt {
		return deny("bundle_expired", "")
	}
	if !IsValidAction(action) {
		return deny("missing_or_invalid_action", "")
	}
	for _, s := range b.Stops {
		if stopApplies(s, b.Agent, action) {
			return deny("emergency_stop", s)
		}
	}
	if contains(b.Stops, "operator") {
		return deny("emergency_stop", "operator")
	}
	if b.Blocked != "" {
		return deny("server_required", "")
	}
	for _, p := range b.ServerOnly {
		if matchPattern(p, action) {
			return deny("server_required", "")
		}
	}
	for i := range lp.rules {
		if lp.rules[i].Object == action && lp.rules[i].c.needsHistory() {
			return deny("server_required", "")
		}
	}
	if resource != nil && !IsEntityID(resource.ID) {
		return deny("invalid_resource", "")
	}
	env := &Env{Resource: resource, Principal: lp.principal, Amount: amount}
	only := b.Authors == "only"
	targets := func(r *localRule) bool {
		return r.Subject == b.Agent ||
			(strings.HasPrefix(r.Subject, "role:") && lp.roles[r.Subject[5:]]) ||
			(strings.HasPrefix(r.Subject, "group:") && lp.groups[r.Subject[6:]])
	}
	var applicable []*localRule
	skipped := 0
	for i := range lp.rules {
		r := &lp.rules[i]
		m := r.Modality
		if r.Object != action || !targets(r) || !(isForbidding(m) || isRequiring(m) || isPermitting(m)) {
			continue
		}
		if only && !r.Authorized {
			continue
		}
		if lp.applies(r, now, amount, env) {
			applicable = append(applicable, r)
		} else {
			skipped++
		}
	}
	fromRule := func(m string) LocalDecision {
		if isForbidding(m) {
			return LocalDecision{false, "forbidden", m}
		}
		if isPermitting(m) {
			return LocalDecision{true, "permitted", m}
		}
		return LocalDecision{true, "required", m}
	}
	fallback := func() LocalDecision {
		if b.Default == "allow" {
			return LocalDecision{true, "no_prohibition", ""}
		}
		if skipped > 0 {
			return deny("conditions_not_met", "")
		}
		return deny("default_deny_no_explicit_permission", "")
	}
	var d LocalDecision
	if !only {
		m := ""
		for _, r := range applicable {
			if isForbidding(r.Modality) {
				m = r.Modality
				break
			}
		}
		if m == "" {
			for _, r := range applicable {
				if isRequiring(r.Modality) {
					m = r.Modality
					break
				}
			}
		}
		if m == "" {
			for _, r := range applicable {
				if !isForbidding(r.Modality) {
					m = r.Modality
					break
				}
			}
		}
		if m != "" {
			d = fromRule(m)
		} else {
			d = fallback()
		}
	} else if len(applicable) > 0 {
		prio := func(r *localRule) float64 {
			if r.c.priority == nil {
				return 0
			}
			return *r.c.priority
		}
		ranked := append([]*localRule{}, applicable...)
		sort.SliceStable(ranked, func(i, j int) bool { return prio(ranked[i]) < prio(ranked[j]) })
		d = fromRule(ranked[len(ranked)-1].Modality)
	} else {
		d = fallback()
	}
	if d.Allowed && d.Rule == "" && skipped == 0 {
		for _, p := range b.Governed {
			if matchPattern(p, action) {
				return deny("governed_no_policy", "")
			}
		}
	}
	return d
}
