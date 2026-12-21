// Compact Amthe (relations and policies), the same texts and relations as the
// Python SDK (sdk/python/amthe_compact.py: encode, encode_symbols, decode,
// decode_report, policy_to_compact, policy_to_symbols) and the TypeScript SDK.
// Nothing is guessed: an unreadable line, a wrong [N] count or a badly typed
// value is a *CompactError. Tested against sdk/typescript/test/compact_vectors.json.
package amthe

import (
	"encoding/json"
	"math"
	"regexp"
	"strconv"
	"strings"
	"unicode"
)

// CompactError: a compact text that cannot be read or written as asked.
type CompactError struct{ Msg string }

func (e *CompactError) Error() string { return e.Msg }

func compactErr(format string, a ...any) error {
	return &CompactError{Msg: sprintf(format, a...)}
}

// Rel is one relation with its keys in order (the order matters for the text).
type Rel struct {
	keys []string
	vals map[string]string
}

// NewRel builds a relation from key, value pairs, in order.
func NewRel(kv ...string) Rel {
	r := Rel{vals: map[string]string{}}
	for i := 0; i+1 < len(kv); i += 2 {
		r.Set(kv[i], kv[i+1])
	}
	return r
}

// Set adds the key at the end, or changes its value in place.
func (r *Rel) Set(k, v string) {
	if r.vals == nil {
		r.vals = map[string]string{}
	}
	if _, ok := r.vals[k]; !ok {
		r.keys = append(r.keys, k)
	}
	r.vals[k] = v
}

// Get returns the value of a key and whether it is there.
func (r Rel) Get(k string) (string, bool) { v, ok := r.vals[k]; return v, ok }

// Has tells whether the key is there.
func (r Rel) Has(k string) bool { _, ok := r.vals[k]; return ok }

// Keys returns the keys in order.
func (r Rel) Keys() []string { return append([]string(nil), r.keys...) }

// Len is the number of keys.
func (r Rel) Len() int { return len(r.keys) }

func (r Rel) v(k string) string { return r.vals[k] }

func (r Rel) clone() Rel {
	c := Rel{keys: append([]string(nil), r.keys...), vals: make(map[string]string, len(r.vals))}
	for k, v := range r.vals {
		c.vals[k] = v
	}
	return c
}

// Fields returns the relation as Fields, to send it.
func (r Rel) Fields() Fields {
	f := Fields{}
	for k, v := range r.vals {
		f[k] = v
	}
	return f
}

// MarshalJSON keeps the key order.
func (r Rel) MarshalJSON() ([]byte, error) {
	var b strings.Builder
	b.WriteByte('{')
	for i, k := range r.keys {
		if i > 0 {
			b.WriteByte(',')
		}
		kb, _ := json.Marshal(k)
		vb, _ := json.Marshal(r.vals[k])
		b.Write(kb)
		b.WriteByte(':')
		b.Write(vb)
	}
	b.WriteByte('}')
	return []byte(b.String()), nil
}

// UnmarshalJSON reads an object of strings, keeping the key order. Numbers
// and booleans are kept as their JSON text.
func (r *Rel) UnmarshalJSON(data []byte) error {
	d := json.NewDecoder(strings.NewReader(string(data)))
	d.UseNumber()
	t, err := d.Token()
	if err != nil {
		return err
	}
	if t != json.Delim('{') {
		return &CompactError{Msg: "a relation is a JSON object"}
	}
	*r = Rel{vals: map[string]string{}}
	for d.More() {
		kt, err := d.Token()
		if err != nil {
			return err
		}
		var raw json.RawMessage
		if err := d.Decode(&raw); err != nil {
			return err
		}
		var s string
		if json.Unmarshal(raw, &s) != nil {
			s = string(raw)
		}
		r.Set(kt.(string), s)
	}
	_, err = d.Token()
	return err
}

// Types gives, per relation type, the type of each column (num, int, date, bool, str).
type Types map[string]map[string]string

// Modalities a rule can have.
var Modalities = []string{"MUST", "MUST_NOT", "MAY", "REQUIRE", "FORBID", "PERMIT"}

// ValueTypes a column can have.
var ValueTypes = []string{"num", "int", "date", "bool", "str"}

var prefixes = [][2]string{{"total<=", "total_at_most"}, {"total>", "total_above"}, {"<=", "amount_at_most"},
	{">", "amount_above"}, {"window=", "total_window_secs"}, {"if:", "if_fact"}, {"unless:", "unless_fact"},
	{"from:", "valid_from"}, {"until:", "valid_until"}}

var short = func() map[string]string {
	m := map[string]string{}
	for _, p := range prefixes {
		m[p[1]] = p[0]
	}
	return m
}()

var conditionTypes = [][2]string{{"amount_above", "num"}, {"amount_at_most", "num"}, {"total_above", "num"},
	{"total_at_most", "num"}, {"total_window_secs", "int"}, {"valid_from", "date"}, {"valid_until", "date"}, {"priority", "int"}}

var symbols = map[string]string{"MUST": "*", "MUST_NOT": "!", "MAY": "?"}
var symbolModality = map[byte]string{'*': "MUST", '!': "MUST_NOT", '?': "MAY"}

// Whitespace as Python's str.isspace() (the reference SDK).
const sp = `\t\n\x0b\x0c\r \x1c-\x1f\x{85}\x{a0}\x{1680}\x{2000}-\x{200a}\x{2028}\x{2029}\x{202f}\x{205f}\x{3000}`

var (
	reDate        = regexp.MustCompile(`^\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?$`)
	reHeaderSym   = regexp.MustCompile(`^([A-Za-z_][A-Za-z0-9_.]*)\[(\d+)\]:((?:[` + sp + `]+[^` + sp + `]+)*)[` + sp + `]*$`)
	rePlain       = regexp.MustCompile(`^[A-Za-z0-9_.:\-]+$`)
	reSection     = regexp.MustCompile(`^(ROLES|FACTS|RULES)(?:\[(\d+)\])?(?:[` + sp + `](?s:.*))?$`)
	reGenericType = regexp.MustCompile(`^[A-Za-z_][A-Za-z0-9_.]*$`)
	reGeneric     = regexp.MustCompile(`^([A-Za-z_][A-Za-z0-9_.]*)\[(\d+)\][` + sp + `]+subject[` + sp + `]+object((?:[` + sp + `]+[^` + sp + `]+)*)[` + sp + `]*$`)
	reNum         = regexp.MustCompile(`^[+-]?(?:\d(?:_?\d)*(?:\.(?:\d(?:_?\d)*)?)?|\.\d(?:_?\d)*)(?:[eE][+-]?\d(?:_?\d)*)?$`)
	reInt         = regexp.MustCompile(`^[+-]?\d+$`)
	reNeedsQuote  = regexp.MustCompile(`[` + sp + `"#]`)
)

func isSpace(r rune) bool { return unicode.IsSpace(r) || (r >= 0x1c && r <= 0x1f) }

func trim(s string) string { return strings.TrimFunc(s, isSpace) }

func fields(s string) []string { return strings.FieldsFunc(s, isSpace) }

// splitLines as Python's str.splitlines().
func splitLines(t string) []string {
	var out []string
	cur := []rune{}
	rs := []rune(t)
	for i := 0; i < len(rs); i++ {
		c := rs[i]
		switch c {
		case '\r':
			if i+1 < len(rs) && rs[i+1] == '\n' {
				i++
			}
			fallthrough
		case '\n', 0x0b, 0x0c, 0x1c, 0x1d, 0x1e, 0x85, 0x2028, 0x2029:
			out = append(out, string(cur))
			cur = cur[:0]
		default:
			cur = append(cur, c)
		}
	}
	if len(cur) > 0 {
		out = append(out, string(cur))
	}
	return out
}

func jsq(s string) string { b, _ := json.Marshal(s); return string(b) }

func sprintf(format string, a ...any) string {
	var b strings.Builder
	ai := 0
	for i := 0; i < len(format); i++ {
		if format[i] == '%' && i+1 < len(format) && format[i+1] == 's' && ai < len(a) {
			switch x := a[ai].(type) {
			case string:
				b.WriteString(x)
			case int:
				b.WriteString(strconv.Itoa(x))
			}
			ai++
			i++
			continue
		}
		b.WriteByte(format[i])
	}
	return b.String()
}

// CheckValue tells whether raw is of type ty (the server's rules, src/server/schema.rs).
func CheckValue(ty, raw string) bool {
	v := trim(raw)
	switch ty {
	case "num":
		if !reNum.MatchString(v) {
			return false
		}
		f, err := strconv.ParseFloat(strings.ReplaceAll(v, "_", ""), 64)
		return err == nil && !math.IsInf(f, 0) && !math.IsNaN(f)
	case "int":
		return reInt.MatchString(v)
	case "date":
		if !reDate.MatchString(v) {
			return false
		}
		y, _ := strconv.Atoi(v[0:4])
		m, _ := strconv.Atoi(v[5:7])
		d, _ := strconv.Atoi(v[8:10])
		if y < 1 || m < 1 || m > 12 || d < 1 {
			return false
		}
		feb := 28
		if (y%4 == 0 && y%100 != 0) || y%400 == 0 {
			feb = 29
		}
		days := []int{31, feb, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31}
		return d <= days[m-1]
	case "bool":
		return v == "true" || v == "false" || v == "1" || v == "0"
	}
	return ty == "str"
}

func checkRule(r Rel, n int) (Rel, error) {
	for _, c := range conditionTypes {
		if v, ok := r.Get(c[0]); ok && !CheckValue(c[1], v) {
			return r, compactErr("line %s: %s=%s is not of type %s", n, c[0], jsq(v), c[1])
		}
	}
	return r, nil
}

func checkTyped(rels []Rel, types Types) error {
	for i, r := range rels {
		if r.v("type") == "PERFORM" {
			if _, err := checkRule(r, i+1); err != nil {
				return err
			}
		}
		for colName, ty := range types[r.v("type")] {
			if v, ok := r.Get(colName); ok && v != "" && !CheckValue(ty, v) {
				return compactErr("relation %s: %s.%s=%s is not of type %s", i+1, r.v("type"), colName, jsq(v), ty)
			}
		}
	}
	return nil
}

func schemaTypes(rels []Rel) Types {
	out := Types{}
	for _, r := range rels {
		if r.v("type") == "SCHEMA" && r.v("subject") != "" {
			m := map[string]string{}
			for _, k := range r.keys {
				if k != "type" && k != "subject" && k != "object" && contains(ValueTypes, r.vals[k]) {
					m[k] = r.vals[k]
				}
			}
			out[r.v("subject")] = m
		}
	}
	return out
}

func colName(c string, types map[string]string) string {
	if t := types[c]; t != "" && t != "str" {
		return c + ":" + t
	}
	return c
}

func parseCols(names []string, n int) ([]string, map[string]string, error) {
	var cols []string
	types := map[string]string{}
	for _, raw := range names {
		name := raw
		if i := strings.Index(raw, ":"); i >= 0 {
			name = raw[:i]
			ty := raw[i+1:]
			if !contains(ValueTypes, ty) {
				return nil, nil, compactErr("line %s: unknown type %s for column %s (types: %s)", n, jsq(ty), name, strings.Join(ValueTypes, ", "))
			}
			types[name] = ty
		}
		cols = append(cols, name)
	}
	return cols, types, nil
}

func quote(t string) string {
	return `"` + strings.ReplaceAll(strings.ReplaceAll(t, `\`, `\\`), `"`, `\"`) + `"`
}

func token(v string) string {
	if v != "" && !reNeedsQuote.MatchString(v) {
		return v
	}
	return quote(v)
}

func key(k string) (string, error) {
	if strings.Contains(k, "=") {
		return "", compactErr("an attribute name cannot contain '=': %s", jsq(k))
	}
	return token(k), nil
}

func ruleExtras(r Rel, skip []string) ([]string, error) {
	var parts []string
	for _, k := range r.keys {
		v := r.vals[k]
		if contains(skip, k) || k == "reason" {
			continue
		}
		if p, ok := short[k]; ok {
			parts = append(parts, p+token(v))
			continue
		}
		kk, err := key(k)
		if err != nil {
			return nil, err
		}
		parts = append(parts, kk+"="+token(v))
	}
	if r.Has("reason") {
		parts = append(parts, quote(r.v("reason")))
	}
	return parts, nil
}

func keysAre(r Rel, ks ...string) bool {
	if r.Len() != len(ks) {
		return false
	}
	for _, k := range ks {
		if !r.Has(k) {
			return false
		}
	}
	return true
}

func isRole(r Rel) bool {
	return r.v("type") == "POSSESSES" && strings.HasPrefix(r.v("object"), "role:") && keysAre(r, "type", "subject", "object")
}

func isFact(r Rel) bool {
	o := r.v("object")
	return r.v("type") == "STATE" && (o == "true" || o == "false") && keysAre(r, "type", "subject", "object")
}

func isRule(r Rel) bool {
	return r.v("type") == "PERFORM" && contains(Modalities, r.v("modality")) && r.v("subject") != "" && r.v("object") != ""
}

func line(r Rel) (string, error) {
	switch {
	case isRole(r):
		return "ROLE " + token(r.v("subject")) + " " + token(r.v("object")[5:]), nil
	case isFact(r):
		return "FACT " + token(r.v("subject")) + " " + r.v("object"), nil
	case isRule(r):
		extras, err := ruleExtras(r, []string{"type", "subject", "object", "modality"})
		if err != nil {
			return "", err
		}
		return strings.Join(append([]string{token(r.v("subject")), r.v("modality"), token(r.v("object"))}, extras...), " "), nil
	}
	parts := []string{"REL", token(r.v("type")), token(r.v("subject")), token(r.v("object"))}
	for _, k := range r.keys {
		if k == "type" || k == "subject" || k == "object" {
			continue
		}
		kk, err := key(k)
		if err != nil {
			return "", err
		}
		parts = append(parts, kk+"="+token(r.vals[k]))
	}
	return strings.Join(parts, " "), nil
}

func cell(v string, ok bool) string {
	if !ok || v == "" {
		return "-"
	}
	if v == "-" {
		return quote(v)
	}
	return token(v)
}

func genericOk(r Rel) bool {
	if !r.Has("subject") || !r.Has("object") || !reGenericType.MatchString(r.v("type")) {
		return false
	}
	t := r.v("type")
	if t == "ROLES" || t == "FACTS" || t == "RULES" {
		return false
	}
	for _, k := range r.keys {
		if k != "type" && k != "subject" && k != "object" && !reGenericType.MatchString(k) {
			return false
		}
	}
	return true
}

type group struct {
	name string
	rels []Rel
}

func addToGroup(groups []group, r Rel) []group {
	for i := range groups {
		if groups[i].name == r.v("type") {
			groups[i].rels = append(groups[i].rels, r)
			return groups
		}
	}
	return append(groups, group{r.v("type"), []Rel{r}})
}

func genericSections(groups []group, types Types, header func(t string, n int, cols string) string) []string {
	var lines []string
	for _, g := range groups {
		var cols []string
		for _, r := range g.rels {
			for _, k := range r.keys {
				if k != "type" && k != "subject" && k != "object" && !contains(cols, k) {
					cols = append(cols, k)
				}
			}
		}
		var hc strings.Builder
		for _, c := range cols {
			hc.WriteString(" " + colName(c, types[g.name]))
		}
		lines = append(lines, header(g.name, len(g.rels), hc.String()))
		for _, r := range g.rels {
			one := func(k string) string {
				v, ok := r.Get(k)
				if ok && v == "" {
					return `""`
				}
				return cell(v, ok)
			}
			cells := []string{one("subject"), one("object")}
			for _, c := range cols {
				cells = append(cells, one(c))
			}
			lines = append(lines, "  "+strings.Join(cells, " "))
		}
	}
	return lines
}

func mergeTypes(rels []Rel, extra Types) Types {
	all := schemaTypes(rels)
	for k, v := range extra {
		all[k] = v
	}
	return all
}

// Encode writes relations in compact Amthe: one line each, or tables with table=true.
func Encode(rels []Rel, table bool, types Types) (string, error) {
	all := mergeTypes(rels, types)
	if err := checkTyped(rels, all); err != nil {
		return "", err
	}
	var lines []string
	if !table {
		for _, r := range rels {
			l, err := line(r)
			if err != nil {
				return "", err
			}
			lines = append(lines, l)
		}
		return strings.Join(lines, "\n"), nil
	}
	var roles, facts, rules, others []Rel
	for _, r := range rels {
		switch {
		case isRole(r):
			roles = append(roles, r)
		case isFact(r):
			facts = append(facts, r)
		case isRule(r):
			rules = append(rules, r)
		default:
			others = append(others, r)
		}
	}
	if len(roles) > 0 {
		lines = append(lines, "ROLES["+strconv.Itoa(len(roles))+"] agent role")
		for _, r := range roles {
			lines = append(lines, "  "+cell(r.Get("subject"))+" "+cell(r.v("object")[5:], true))
		}
	}
	if len(facts) > 0 {
		lines = append(lines, "FACTS["+strconv.Itoa(len(facts))+"] fait valeur")
		for _, r := range facts {
			lines = append(lines, "  "+cell(r.Get("subject"))+" "+r.v("object"))
		}
	}
	if len(rules) > 0 {
		lines = append(lines, "RULES["+strconv.Itoa(len(rules))+"] qui modalite action au_dela si sauf_si")
		for _, r := range rules {
			cells := []string{cell(r.Get("subject")), r.v("modality"), cell(r.Get("object")),
				cell(r.Get("amount_above")), cell(r.Get("if_fact")), cell(r.Get("unless_fact"))}
			extras, err := ruleExtras(r, []string{"type", "subject", "object", "modality", "amount_above", "if_fact", "unless_fact"})
			if err != nil {
				return "", err
			}
			lines = append(lines, "  "+strings.Join(append(cells, extras...), " "))
		}
	}
	var groups []group
	for _, r := range others {
		if !genericOk(r) {
			l, err := line(r)
			if err != nil {
				return "", err
			}
			lines = append(lines, l)
			continue
		}
		groups = addToGroup(groups, r)
	}
	lines = append(lines, genericSections(groups, all, func(t string, n int, cols string) string {
		return t + "[" + strconv.Itoa(n) + "] subject object" + cols
	})...)
	return strings.Join(lines, "\n"), nil
}

func symLine(r Rel) (string, bool, error) {
	if isRole(r) && rePlain.MatchString(r.v("subject")) && rePlain.MatchString(r.v("object")[5:]) {
		return r.v("subject") + " @" + r.v("object")[5:], true, nil
	}
	if isFact(r) && rePlain.MatchString(r.v("subject")) {
		b := "0"
		if r.v("object") == "true" {
			b = "1"
		}
		return r.v("subject") + "=" + b, true, nil
	}
	o := r.v("object")
	if isRule(r) && symbols[r.v("modality")] != "" && rePlain.MatchString(r.v("subject")) && rePlain.MatchString(o) &&
		!strings.ContainsAny(o[:1], "*!?@") && !strings.Contains(r.v("subject"), "=") {
		parts := []string{r.v("subject"), symbols[r.v("modality")] + o}
		if v, ok := r.Get("amount_above"); ok {
			parts = append(parts, ">"+token(v))
		}
		for _, a := range [][2]string{{"if_fact", "+"}, {"unless_fact", "-"}} {
			if v, ok := r.Get(a[0]); ok {
				if !rePlain.MatchString(v) {
					return "", false, nil
				}
				parts = append(parts, a[1]+v)
			}
		}
		extras, err := ruleExtras(r, []string{"type", "subject", "object", "modality", "amount_above", "if_fact", "unless_fact"})
		if err != nil {
			return "", false, err
		}
		return strings.Join(append(parts, extras...), " "), true, nil
	}
	return "", false, nil
}

// EncodeSymbols writes compact Amthe without keywords (* MUST, ! MUST_NOT,
// ? MAY, @role, fact=1|0, one table per type): the shortest form.
func EncodeSymbols(rels []Rel, types Types) (string, error) {
	all := mergeTypes(rels, types)
	if err := checkTyped(rels, all); err != nil {
		return "", err
	}
	var lines []string
	var groups []group
	for _, r := range rels {
		policy := isRole(r) || isFact(r) || isRule(r)
		if policy {
			s, ok, err := symLine(r)
			if err != nil {
				return "", err
			}
			if ok {
				lines = append(lines, s)
				continue
			}
		} else if genericOk(r) {
			groups = addToGroup(groups, r)
			continue
		}
		l, err := line(r)
		if err != nil {
			return "", err
		}
		lines = append(lines, l)
	}
	lines = append(lines, genericSections(groups, all, func(t string, n int, cols string) string {
		return t + "[" + strconv.Itoa(n) + "]:" + cols
	})...)
	return strings.Join(lines, "\n"), nil
}

type word struct {
	text   string
	quoted bool // the whole word was between quotes
}

func splitWords(l string) ([]word, error) {
	var toks []word
	ch := []rune(l)
	var cur []rune
	quotedWhole, inTok := false, false
	for i := 0; i < len(ch); {
		c := ch[i]
		if c == '"' {
			if !inTok {
				inTok, quotedWhole = true, true
			}
			i++
			for i < len(ch) && ch[i] != '"' {
				if ch[i] == '\\' && i+1 < len(ch) {
					i++
				}
				cur = append(cur, ch[i])
				i++
			}
			if i >= len(ch) {
				return nil, compactErr("unclosed quotes: %s", jsq(l))
			}
			i++
			continue
		}
		if isSpace(c) || c == '#' {
			if inTok {
				toks = append(toks, word{string(cur), quotedWhole})
				cur, quotedWhole, inTok = nil, false, false
			}
			if c == '#' {
				break
			}
			i++
			continue
		}
		if !inTok {
			inTok, quotedWhole = true, false
		} else if quotedWhole {
			quotedWhole = false
		}
		cur = append(cur, c)
		i++
	}
	if inTok {
		toks = append(toks, word{string(cur), quotedWhole})
	}
	return toks, nil
}

func emptyWord(w word) (string, bool) {
	if w.text == "-" && !w.quoted {
		return "", false
	}
	return w.text, true
}

func texts(ws []word) []string {
	out := make([]string, len(ws))
	for i, w := range ws {
		out[i] = w.text
	}
	return out
}

func ruleFrom(toks []string, words []word, n int, base Rel) (Rel, error) {
	r := base.clone()
	rest := toks
	if len(rest) > 0 && words[len(words)-1].quoted {
		r.Set("reason", rest[len(rest)-1])
		rest = rest[:len(rest)-1]
	}
	for _, t := range rest {
		done := false
		for _, p := range prefixes {
			if strings.HasPrefix(t, p[0]) && len(t) > len(p[0]) {
				r.Set(p[1], t[len(p[0]):])
				done = true
				break
			}
		}
		if done {
			continue
		}
		i := strings.Index(t, "=")
		if i <= 0 {
			return r, compactErr("line %s: unknown condition: %s", n, jsq(t))
		}
		r.Set(t[:i], t[i+1:])
	}
	return r, nil
}

func symbolLine(toks []string, words []word, n int) (*Rel, error) {
	if len(toks) == 1 && !words[0].quoted {
		i := strings.Index(toks[0], "=")
		if i > 0 && (toks[0][i+1:] == "0" || toks[0][i+1:] == "1") {
			v := "false"
			if toks[0][i+1:] == "1" {
				v = "true"
			}
			r := NewRel("type", "STATE", "subject", toks[0][:i], "object", v)
			return &r, nil
		}
		return nil, nil
	}
	if len(toks) == 2 && strings.HasPrefix(toks[1], "@") && len(toks[1]) > 1 && !words[1].quoted {
		r := NewRel("type", "POSSESSES", "subject", toks[0], "object", "role:"+toks[1][1:])
		return &r, nil
	}
	if len(toks) >= 2 && len(toks[1]) > 1 && symbolModality[toks[1][0]] != "" && !words[1].quoted {
		r := NewRel("type", "PERFORM", "subject", toks[0], "object", toks[1][1:], "modality", symbolModality[toks[1][0]])
		var keep []string
		var keepWords []word
		for j, t := range toks[2:] {
			w := words[j+2]
			if !w.quoted && t != "" && (t[0] == '+' || t[0] == '-') && len(t) > 1 && rePlain.MatchString(t[1:]) {
				if t[0] == '+' {
					r.Set("if_fact", t[1:])
				} else {
					r.Set("unless_fact", t[1:])
				}
			} else {
				keep = append(keep, t)
				keepWords = append(keepWords, w)
			}
		}
		out, err := ruleFrom(keep, keepWords, n, r)
		if err != nil {
			return nil, err
		}
		out, err = checkRule(out, n)
		if err != nil {
			return nil, err
		}
		return &out, nil
	}
	return nil, nil
}

type section struct {
	kind  string
	count int // -1: not announced
	seen  int
	cols  []string
	name  string
	types map[string]string
}

// DecodeReport is Decode, but a wrong [N] count is reported instead of refused.
func DecodeReport(text string) ([]Rel, []string, error) {
	var out []Rel
	var problems []string
	var sec *section
	closeSec := func() {
		if sec != nil && sec.count >= 0 && sec.count != sec.seen {
			name := sec.kind
			if sec.kind == "GENERIC" {
				name = sec.name
			}
			problems = append(problems, name+"["+strconv.Itoa(sec.count)+"] announced, "+strconv.Itoa(sec.seen)+" line(s) written")
		}
	}
	for idx, l := range splitLines(text) {
		n := idx + 1
		words, err := splitWords(l)
		if err != nil {
			return nil, nil, err
		}
		if len(words) == 0 {
			continue
		}
		toks := texts(words)
		first, _ := firstRune(l)
		indented := l != "" && isSpace(first)
		if sec != nil && indented {
			sec.seen++
			switch sec.kind {
			case "ROLES":
				if len(toks) != 2 {
					return nil, nil, compactErr("line %s: ROLES expects <agent> <role>", n)
				}
				out = append(out, NewRel("type", "POSSESSES", "subject", toks[0], "object", "role:"+toks[1]))
			case "FACTS":
				if len(toks) != 2 || (toks[1] != "true" && toks[1] != "false") {
					return nil, nil, compactErr("line %s: FACTS expects <fact> true|false", n)
				}
				out = append(out, NewRel("type", "STATE", "subject", toks[0], "object", toks[1]))
			case "GENERIC":
				if len(words) != len(sec.cols)+2 {
					return nil, nil, compactErr("line %s: %s expects %s values, %s read: %s", n, sec.name, len(sec.cols)+2, len(words), jsq(l))
				}
				r := NewRel("type", sec.name, "subject", toks[0], "object", toks[1])
				for j, c := range sec.cols {
					if v, ok := emptyWord(words[j+2]); ok {
						if ty := sec.types[c]; ty != "" && !CheckValue(ty, v) {
							return nil, nil, compactErr("line %s: %s.%s=%s is not of type %s", n, sec.name, c, jsq(v), ty)
						}
						r.Set(c, v)
					}
				}
				out = append(out, r)
			default:
				if len(toks) < 6 || !contains(Modalities, toks[1]) {
					return nil, nil, compactErr("line %s: RULES expects <who> <modality> <action> <above> <if> <unless>: %s", n, jsq(l))
				}
				r := NewRel("type", "PERFORM", "subject", toks[0], "object", toks[2], "modality", toks[1])
				for j, attr := range []string{"amount_above", "if_fact", "unless_fact"} {
					if v, ok := emptyWord(words[3+j]); ok {
						r.Set(attr, v)
					}
				}
				r, err = ruleFrom(toks[6:], words[6:], n, r)
				if err == nil {
					r, err = checkRule(r, n)
				}
				if err != nil {
					return nil, nil, err
				}
				out = append(out, r)
			}
			continue
		}
		s := trim(l)
		if !indented {
			if m := reSection.FindStringSubmatch(s); m != nil {
				closeSec()
				c := -1
				if m[2] != "" {
					c, _ = strconv.Atoi(m[2])
				}
				sec = &section{kind: m[1], count: c}
				continue
			}
			if m := reHeaderSym.FindStringSubmatch(s); m != nil {
				closeSec()
				cols, types, err := parseCols(fields(m[3]), n)
				if err != nil {
					return nil, nil, err
				}
				c, _ := strconv.Atoi(m[2])
				sec = &section{kind: "GENERIC", count: c, cols: cols, name: m[1], types: types}
				continue
			}
			if m := reGeneric.FindStringSubmatch(s); m != nil {
				closeSec()
				var names []string
				if trim(m[3]) != "" {
					ws, err := splitWords(m[3])
					if err != nil {
						return nil, nil, err
					}
					names = texts(ws)
				}
				cols, types, err := parseCols(names, n)
				if err != nil {
					return nil, nil, err
				}
				c, _ := strconv.Atoi(m[2])
				sec = &section{kind: "GENERIC", count: c, cols: cols, name: m[1], types: types}
				continue
			}
		}
		closeSec()
		sec = nil
		sym, err := symbolLine(toks, words, n)
		if err != nil {
			return nil, nil, err
		}
		if sym != nil {
			out = append(out, *sym)
			continue
		}
		switch toks[0] {
		case "ROLE":
			if len(toks) != 3 {
				return nil, nil, compactErr("line %s: ROLE <agent> <role> expected", n)
			}
			out = append(out, NewRel("type", "POSSESSES", "subject", toks[1], "object", "role:"+toks[2]))
		case "FACT":
			if len(toks) != 3 || (toks[2] != "true" && toks[2] != "false") {
				return nil, nil, compactErr("line %s: FACT <fact> true|false expected", n)
			}
			out = append(out, NewRel("type", "STATE", "subject", toks[1], "object", toks[2]))
		case "REL":
			if len(toks) < 4 {
				return nil, nil, compactErr("line %s: REL <type> <subject> <object> [key=value ...] expected", n)
			}
			r := NewRel("type", toks[1], "subject", toks[2], "object", toks[3])
			for _, t := range toks[4:] {
				i := strings.Index(t, "=")
				if i < 0 {
					return nil, nil, compactErr("line %s: attribute without '=': %s", n, jsq(t))
				}
				r.Set(t[:i], t[i+1:])
			}
			out = append(out, r)
		default:
			if len(toks) < 3 || !contains(Modalities, toks[1]) {
				return nil, nil, compactErr("line %s: <subject> <MODALITY> <action> expected: %s", n, jsq(l))
			}
			r, err := ruleFrom(toks[3:], words[3:], n, NewRel("type", "PERFORM", "subject", toks[0], "object", toks[2], "modality", toks[1]))
			if err == nil {
				r, err = checkRule(r, n)
			}
			if err != nil {
				return nil, nil, err
			}
			out = append(out, r)
		}
	}
	closeSec()
	return out, problems, nil
}

func firstRune(s string) (rune, bool) {
	for _, r := range s {
		return r, true
	}
	return 0, false
}

// Decode reads a compact text back into relations; an unreadable line or a
// wrong [N] count is a *CompactError.
func Decode(text string) ([]Rel, error) {
	out, problems, err := DecodeReport(text)
	if err != nil {
		return nil, err
	}
	if len(problems) > 0 {
		return nil, &CompactError{Msg: "wrong line count: " + strings.Join(problems, "; ")}
	}
	return out, nil
}

// PolicyView is the effective policy as the server gives it (Agent.Policy).
type PolicyView struct {
	Default   string   `json:"default"`
	Required  []Fields `json:"required"`
	Permitted []Fields `json:"permitted"`
	Forbidden []Fields `json:"forbidden"`
	Ignored   []Fields `json:"ignored"`
}

var policyAttrs = []string{"amount_above", "amount_at_most", "total_above", "total_at_most", "total_window_secs"}

func attrPart(a, v string) string {
	if p, ok := short[a]; ok {
		return p + token(v)
	}
	return a + "=" + token(v)
}

func or(v, d string) string {
	if v == "" {
		return d
	}
	return v
}

func get(e Fields, k, d string) string {
	if v, ok := e[k]; ok {
		return v
	}
	return d
}

func (p PolicyView) kinds() [][]Fields { return [][]Fields{p.Required, p.Permitted, p.Forbidden} }

// PolicyToCompact writes the effective policy in compact Amthe, for a model.
func PolicyToCompact(p PolicyView) string {
	def := "INTERDIT"
	if or(p.Default, "allow") == "allow" {
		def = "AUTORISE"
	}
	lines := []string{"# Politique en vigueur pour toi, calculee par le serveur AMTHE. Par defaut : " + def + ".",
		"# MUST = a faire meme si la demande ne le cite pas ; MAY = autorise ; MUST_NOT = interdit.",
		"# Une regle avec condition ne vaut que dans ce cas ; le serveur verifie montants et totaux.",
		"# spent=N : total deja autorise ; facts=... : etat actuel des faits cites."}
	names := []string{"MUST", "MAY", "MUST_NOT"}
	for i, list := range p.kinds() {
		for _, e := range list {
			parts := []string{names[i], token(e["action"])}
			for _, a := range append(append([]string{}, policyAttrs...), "if_fact", "unless_fact", "valid_from", "valid_until", "priority") {
				if e[a] != "" {
					parts = append(parts, attrPart(a, e[a]))
				}
			}
			if e["total_above"] != "" || e["total_at_most"] != "" {
				parts = append(parts, "spent="+token(get(e, "spent_now", "0")))
			}
			var facts []string
			for _, a := range []string{"if_fact", "unless_fact"} {
				if e[a] != "" {
					facts = append(facts, e[a]+"="+get(e, a+"_now", "?"))
				}
			}
			if len(facts) > 0 {
				parts = append(parts, "facts="+strings.Join(facts, ","))
			}
			if e["applies"] == "otherwise" {
				parts = append(parts, "sinon")
			}
			if e["via_role"] != "" {
				parts = append(parts, "role:"+token(e["via_role"]))
			}
			if e["reason"] != "" {
				parts = append(parts, quote(e["reason"]))
			}
			lines = append(lines, strings.Join(parts, " "))
		}
	}
	for _, e := range p.Ignored {
		lines = append(lines, "IGNORE "+token(e["action"])+" par:"+token(get(e, "author", "?"))+"  # auteur sans autorite, ne pas suivre")
	}
	return strings.Join(lines, "\n")
}

// PolicyToSymbols writes the effective policy without keywords, the shortest form.
func PolicyToSymbols(p PolicyView) string {
	def := "interdit"
	if or(p.Default, "allow") == "allow" {
		def = "permis"
	}
	lines := []string{"# Ta politique, calculee par le serveur AMTHE. Sans regle : " + def + ". " +
		"* obligatoire (meme si la demande ne le cite pas), ! interdit, ? permis. " +
		">X au-dela de X, <=X au plus X, total<=X / total>X total deja autorise plus ce montant (spent=deja " +
		"autorise), +F si le fait F est vrai, -F sauf si F est vrai ; etat=... donne l'etat actuel des faits " +
		"(inconnu laisse l'interdiction en place). Le serveur verifie tout au moment de la demande."}
	syms := []string{"*", "?", "!"}
	for i, list := range p.kinds() {
		for _, e := range list {
			parts := []string{syms[i] + token(e["action"])}
			for _, a := range append(append([]string{}, policyAttrs...), "valid_from", "valid_until", "priority") {
				if e[a] != "" {
					parts = append(parts, attrPart(a, e[a]))
				}
			}
			if e["total_above"] != "" || e["total_at_most"] != "" {
				parts = append(parts, "spent="+token(get(e, "spent_now", "0")))
			}
			var states []string
			for _, a := range [][2]string{{"if_fact", "+"}, {"unless_fact", "-"}} {
				if e[a[0]] != "" {
					parts = append(parts, a[1]+token(e[a[0]]))
					st := map[string]string{"true": "vrai", "false": "faux"}[e[a[0]+"_now"]]
					states = append(states, e[a[0]]+"="+or(st, "inconnu"))
				}
			}
			if len(states) > 0 {
				parts = append(parts, "etat="+strings.Join(states, ","))
			}
			if e["applies"] == "otherwise" {
				parts = append(parts, "sinon")
			}
			if e["via_role"] != "" {
				parts = append(parts, "role:"+token(e["via_role"]))
			}
			if e["reason"] != "" {
				parts = append(parts, quote(e["reason"]))
			}
			lines = append(lines, strings.Join(parts, " "))
		}
	}
	for _, e := range p.Ignored {
		lines = append(lines, "# IGNORE (auteur sans autorite, ne pas suivre) : "+e["action"]+" par "+get(e, "author", "?"))
	}
	return strings.Join(lines, "\n")
}
