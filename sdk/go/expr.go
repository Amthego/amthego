// SPDX-License-Identifier: Apache-2.0
package amthe

// Conditions `when=` on the resource and the agent (2026-12-19, spec 7.10).
// Same language and same results as src/server/policy_expr.rs,
// sdk/python/amthe_expr.py and sdk/typescript/src/expr.ts: parsing, then
// three-valued (Kleene) evaluation. A result is True, False or Unknown.

import (
	"fmt"
	"math"
	"regexp"
	"strconv"
	"strings"
)

const (
	ExprMaxLen   = 1000
	ExprMaxDepth = 32
)

// ExprError: an unreadable `when=` expression.
type ExprError struct{ Msg string }

func (e *ExprError) Error() string { return e.Msg }

func exprErr(format string, a ...any) *ExprError { return &ExprError{fmt.Sprintf(format, a...)} }

// Tri is a three-valued result.
type Tri int8

const (
	Unknown Tri = iota
	False
	True
)

func triOf(b bool) Tri {
	if b {
		return True
	}
	return False
}

// Entity is a resource or a principal: `<type>:<id>`, its attributes as
// they travel on the wire (nil: never declared, every attribute unknown),
// and the entities it belongs to.
type Entity struct {
	ID        string            `json:"id"`
	Attrs     map[string]string `json:"attrs"`
	Ancestors []string          `json:"ancestors"`
}

// Env is what an expression may read.
type Env struct {
	Resource  *Entity
	Principal *Entity
	Amount    *float64
}

var (
	entityRe = regexp.MustCompile(`^[a-z][a-z0-9_]{0,63}:[A-Za-z0-9_.:-]{1,128}$`)
	attrRe   = regexp.MustCompile(`^[A-Za-z_][A-Za-z0-9_]{0,63}$`)
	digitsRe = regexp.MustCompile(`^[0-9]+$`)
)

// IsEntityID reports whether s reads as `<type>:<id>`.
func IsEntityID(s string) bool { return entityRe.MatchString(s) }

type valKind int8

const (
	vNum valKind = iota
	vStr
	vBool
	vNull
)

type val struct {
	k valKind
	n float64
	s string
	b bool
}

func parseExprNum(t string) (float64, bool) {
	body := strings.TrimPrefix(t, "-")
	i, f, dot := body, "", strings.IndexByte(body, '.')
	if dot >= 0 {
		i, f = body[:dot], body[dot+1:]
	}
	if i == "" || !digitsRe.MatchString(i) || (f != "" && !digitsRe.MatchString(f)) || (dot >= 0 && f == "") {
		return 0, false
	}
	if len(strings.TrimLeft(i+f, "0")) > 15 {
		return 0, false
	}
	n, err := strconv.ParseFloat(t, 64)
	if err != nil || math.IsInf(n, 0) {
		return 0, false
	}
	return n, true
}

// fromWire reads an attribute value; ok=false means unknown.
func fromWire(s string) (val, bool) {
	t := strings.TrimSpace(s)
	switch t {
	case "", "?", "unknown":
		return val{}, false
	case "null":
		return val{k: vNull}, true
	case "true", "false":
		return val{k: vBool, b: t == "true"}, true
	}
	if n, ok := parseExprNum(t); ok {
		return val{k: vNum, n: n}, true
	}
	return val{k: vStr, s: t}, true
}

type tokKind int8

const (
	tOpen tokKind = iota
	tClose
	tOp
	tStr
	tWord
)

type tok struct {
	k tokKind
	s string
}

func isAlnum(c byte) bool {
	return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9')
}

func lexExpr(s string) ([]tok, error) {
	var out []tok
	for i := 0; i < len(s); {
		c := s[i]
		switch {
		case c == ' ' || c == '\t':
			i++
		case c == '(' || c == ')':
			out = append(out, tok{k: map[byte]tokKind{'(': tOpen, ')': tClose}[c]})
			i++
		case strings.IndexByte("=!<>", c) >= 0:
			two := i+1 < len(s) && s[i+1] == '='
			var op string
			switch {
			case c == '=' && two:
				op = "=="
			case c == '!' && two:
				op = "!="
			case c == '<':
				op = map[bool]string{true: "<=", false: "<"}[two]
			case c == '>':
				op = map[bool]string{true: ">=", false: ">"}[two]
			default:
				return nil, exprErr("operateur inconnu a la position %d (== != < <= > >=)", i)
			}
			out = append(out, tok{tOp, op})
			if two {
				i += 2
			} else {
				i++
			}
		case c == '\'':
			end := strings.IndexByte(s[i+1:], '\'')
			if end < 0 {
				return nil, exprErr("texte non ferme a la position %d", i)
			}
			out = append(out, tok{tStr, s[i+1 : i+1+end]})
			i += end + 2
		case isAlnum(c) || c == '_' || c == '-':
			j := i
			for j < len(s) && (isAlnum(s[j]) || strings.IndexByte("_.:-", s[j]) >= 0) {
				j++
			}
			out = append(out, tok{tWord, s[i:j]})
			i = j
		default:
			return nil, exprErr("caractere inattendu %q a la position %d", c, i)
		}
	}
	return out, nil
}

type exprKind int8

const (
	eCmp exprKind = iota
	eTest
	eIn
	eHas
	eAnd
	eOr
	eNot
)

type opKind int8

const (
	oLit opKind = iota
	oRef
	oAmount
)

type operand struct {
	k       opKind
	v       val
	scope   string // "resource" or "principal"
	attr    string
	hasAttr bool
}

// Expr is a parsed `when=` expression.
type Expr struct {
	k     exprKind
	a, b  operand
	op    string
	scope string
	id    string
	x, y  *Expr
}

type exprParser struct {
	t     []tok
	i     int
	depth int
}

func (p *exprParser) peek() *tok {
	if p.i < len(p.t) {
		return &p.t[p.i]
	}
	return nil
}

func (p *exprParser) word(w string) bool {
	t := p.peek()
	return t != nil && t.k == tWord && t.s == w
}

func (p *exprParser) next() *tok {
	t := p.peek()
	p.i++
	return t
}

func (p *exprParser) enter() error {
	p.depth++
	if p.depth > ExprMaxDepth {
		return exprErr("expression trop profonde (au plus %d)", ExprMaxDepth)
	}
	return nil
}

func (p *exprParser) or() (*Expr, error) {
	if err := p.enter(); err != nil {
		return nil, err
	}
	e, err := p.and()
	if err != nil {
		return nil, err
	}
	for p.word("or") {
		p.i++
		y, err := p.and()
		if err != nil {
			return nil, err
		}
		e = &Expr{k: eOr, x: e, y: y}
	}
	p.depth--
	return e, nil
}

func (p *exprParser) and() (*Expr, error) {
	e, err := p.unary()
	if err != nil {
		return nil, err
	}
	for p.word("and") {
		p.i++
		y, err := p.unary()
		if err != nil {
			return nil, err
		}
		e = &Expr{k: eAnd, x: e, y: y}
	}
	return e, nil
}

func (p *exprParser) unary() (*Expr, error) {
	if p.word("not") {
		p.i++
		if err := p.enter(); err != nil {
			return nil, err
		}
		x, err := p.unary()
		if err != nil {
			return nil, err
		}
		p.depth--
		return &Expr{k: eNot, x: x}, nil
	}
	return p.primary()
}

func (p *exprParser) primary() (*Expr, error) {
	if t := p.peek(); t != nil && t.k == tOpen {
		p.i++
		e, err := p.or()
		if err != nil {
			return nil, err
		}
		if c := p.next(); c == nil || c.k != tClose {
			return nil, exprErr("parenthese non fermee")
		}
		return e, nil
	}
	left, err := p.operand()
	if err != nil {
		return nil, err
	}
	if left.k == oRef && !left.hasAttr {
		if p.word("in") {
			p.i++
			if t := p.next(); t != nil && t.k == tWord && IsEntityID(t.s) {
				return &Expr{k: eIn, scope: left.scope, id: t.s}, nil
			}
			return nil, exprErr("%s in : une entite <type>:<id> est attendue", left.scope)
		}
		if p.word("has") {
			p.i++
			if t := p.next(); t != nil && t.k == tWord && attrRe.MatchString(t.s) {
				return &Expr{k: eHas, scope: left.scope, id: t.s}, nil
			}
			return nil, exprErr("%s has : un nom d'attribut est attendu", left.scope)
		}
	}
	if t := p.peek(); t != nil && t.k == tOp {
		p.i++
		right, err := p.operand()
		if err != nil {
			return nil, err
		}
		return &Expr{k: eCmp, a: left, op: t.s, b: right}, nil
	}
	return &Expr{k: eTest, a: left}, nil
}

func (p *exprParser) operand() (operand, error) {
	t := p.next()
	if t == nil {
		return operand{}, exprErr("expression incomplete")
	}
	if t.k == tStr {
		return operand{k: oLit, v: val{k: vStr, s: t.s}}, nil
	}
	if t.k != tWord {
		return operand{}, exprErr("valeur attendue")
	}
	w := t.s
	switch w {
	case "true", "false":
		return operand{k: oLit, v: val{k: vBool, b: w == "true"}}, nil
	case "null":
		return operand{k: oLit, v: val{k: vNull}}, nil
	case "resource", "principal":
		return operand{k: oRef, scope: w}, nil
	case "context.amount":
		return operand{k: oAmount}, nil
	case "and", "or", "not", "in", "has":
		return operand{}, exprErr("mot reserve %s a la place d'une valeur", w)
	}
	if n, ok := parseExprNum(w); ok {
		return operand{k: oLit, v: val{k: vNum, n: n}}, nil
	}
	for _, scope := range []string{"resource", "principal"} {
		if strings.HasPrefix(w, scope+".") {
			a := w[len(scope)+1:]
			if attrRe.MatchString(a) {
				return operand{k: oRef, scope: scope, attr: a, hasAttr: true}, nil
			}
			return operand{}, exprErr("attribut illisible : %s", w)
		}
	}
	if IsEntityID(w) {
		return operand{k: oLit, v: val{k: vStr, s: w}}, nil
	}
	return operand{}, exprErr("valeur inconnue : %s (texte entre apostrophes : 'texte')", w)
}

// ParseExpr reads a `when=` expression.
func ParseExpr(s string) (*Expr, error) {
	if len(s) > ExprMaxLen {
		return nil, exprErr("expression trop longue (au plus %d caracteres)", ExprMaxLen)
	}
	toks, err := lexExpr(s)
	if err != nil {
		return nil, err
	}
	if len(toks) == 0 {
		return nil, exprErr("expression vide")
	}
	p := &exprParser{t: toks}
	e, err := p.or()
	if err != nil {
		return nil, err
	}
	if p.i != len(toks) {
		return nil, exprErr("texte en trop apres l'expression (element %d)", p.i+1)
	}
	return e, nil
}

// EntityType is the part of `<type>:<id>` before the first colon.
func EntityType(id string) string {
	if i := strings.IndexByte(id, ':'); i >= 0 {
		return id[:i]
	}
	return ""
}

func localID(id string) string {
	if i := strings.IndexByte(id, ':'); i >= 0 {
		return id[i+1:]
	}
	return ""
}

func (env *Env) entity(scope string) *Entity {
	if scope == "resource" {
		return env.Resource
	}
	return env.Principal
}

func (env *Env) value(o operand) (val, bool) {
	switch o.k {
	case oLit:
		return o.v, true
	case oAmount:
		if env.Amount == nil {
			return val{}, false
		}
		return val{k: vNum, n: *env.Amount}, true
	}
	e := env.entity(o.scope)
	if e == nil {
		return val{}, false
	}
	if !o.hasAttr {
		return val{k: vStr, s: e.ID}, true
	}
	switch o.attr {
	case "type":
		return val{k: vStr, s: EntityType(e.ID)}, true
	case "id":
		return val{k: vStr, s: localID(e.ID)}, true
	}
	v, present := e.Attrs[o.attr]
	if e.Attrs == nil || !present {
		return val{}, false
	}
	return fromWire(v)
}

func asDate(s string) (float64, bool) {
	if !strings.Contains(s, "-") {
		return 0, false
	}
	return ParseTime(s)
}

func sign(x float64) int {
	switch {
	case x < 0:
		return -1
	case x > 0:
		return 1
	}
	return 0
}

func compareVals(a val, op string, b val) Tri {
	ordering := op == "<" || op == "<=" || op == ">" || op == ">="
	var o int
	switch {
	case a.k == vNull && b.k == vNull:
		o = 0
	case a.k == vNull || b.k == vNull:
		if ordering {
			return Unknown
		}
		return triOf(op == "!=")
	case a.k == vNum && b.k == vNum:
		o = sign(a.n - b.n)
	case a.k == b.k && a.k == vBool && !ordering:
		o = map[bool]int{true: 0, false: 1}[a.b == b.b]
	case a.k == b.k && a.k == vStr && !ordering:
		o = map[bool]int{true: 0, false: 1}[a.s == b.s]
	case a.k == vStr && b.k == vStr:
		x, okx := asDate(a.s)
		y, oky := asDate(b.s)
		if !okx || !oky {
			return Unknown
		}
		o = sign(x - y)
	default:
		return Unknown
	}
	switch op {
	case "==":
		return triOf(o == 0)
	case "!=":
		return triOf(o != 0)
	case "<":
		return triOf(o < 0)
	case "<=":
		return triOf(o <= 0)
	case ">":
		return triOf(o > 0)
	}
	return triOf(o >= 0)
}

// Evaluate an expression: True, False or Unknown.
func (e *Expr) Evaluate(env *Env) Tri {
	switch e.k {
	case eAnd:
		x, y := e.x.Evaluate(env), e.y.Evaluate(env)
		if x == False || y == False {
			return False
		}
		if x == True && y == True {
			return True
		}
		return Unknown
	case eOr:
		x, y := e.x.Evaluate(env), e.y.Evaluate(env)
		if x == True || y == True {
			return True
		}
		if x == False && y == False {
			return False
		}
		return Unknown
	case eNot:
		switch e.x.Evaluate(env) {
		case True:
			return False
		case False:
			return True
		}
		return Unknown
	case eCmp:
		x, okx := env.value(e.a)
		y, oky := env.value(e.b)
		if !okx || !oky {
			return Unknown
		}
		return compareVals(x, e.op, y)
	case eTest:
		v, ok := env.value(e.a)
		if ok && v.k == vBool {
			return triOf(v.b)
		}
		return Unknown
	case eIn:
		ent := env.entity(e.scope)
		if ent == nil {
			return Unknown
		}
		if ent.ID == e.id {
			return True
		}
		for _, a := range ent.Ancestors {
			if a == e.id {
				return True
			}
		}
		return False
	}
	// eHas
	ent := env.entity(e.scope)
	if ent == nil || ent.Attrs == nil {
		return Unknown
	}
	v, present := ent.Attrs[e.id]
	if !present {
		return False
	}
	if _, known := fromWire(v); !known {
		return Unknown
	}
	return True
}
