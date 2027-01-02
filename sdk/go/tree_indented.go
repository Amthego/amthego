// The indented Amthe tree: the same text and the same reading as the Python
// SDK (amthe_compact.encode_tree_indented / decode_tree_indented) and the
// TypeScript SDK. Tested against sdk/typescript/test/tree_indented_vectors.json.
// Numbers are written as Python writes them. Values are the tree values of
// tree.go: Object, []any, json.Number, string, bool, nil.
package amthe

import (
	"encoding/json"
	"regexp"
	"strconv"
	"strings"
)

// TreeIndentedError: an indented tree that cannot be written or read as asked.
type TreeIndentedError struct{ Msg string }

func (e *TreeIndentedError) Error() string { return e.Msg }

func tiErr(msg string) error { return &TreeIndentedError{Msg: msg} }

// UnknownKey is the key of an unknown value (the "speaking void"), distinct from null: {"$unknown": {...}}.
const UnknownKey = "$unknown"

var (
	reIKeyOK   = regexp.MustCompile(`^[A-Za-z0-9_.\-]+$`)
	reITableOK = regexp.MustCompile(`^[A-Za-z_][A-Za-z0-9_.]*$`)
	reIBlock   = regexp.MustCompile(`^\|(\d+)$`)
	reNumLike  = regexp.MustCompile(`^[+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?$`)
	reLeadZero = regexp.MustCompile(`^[+-]?0\d`)
	reHead     = regexp.MustCompile(`^@([A-Za-z_][A-Za-z0-9_.]*)(?:\[(\d+)\])?(?:\^([A-Za-z0-9_.,-]+))?:((?:[` + sp + `]+[^` + sp + `]+)*)[` + sp + `]*$`)
	reInlineQ  = regexp.MustCompile(`[` + sp + `",\[\]{}:\\]`)
	reCellQ    = regexp.MustCompile(`[` + sp + `"#=]`)
	reEnd      = regexp.MustCompile(`^@end([` + sp + `]|$)`)
	reSlashN   = regexp.MustCompile(`^/\d+$`)
	reDigits   = regexp.MustCompile(`^\d+$`)
	reCountTag = regexp.MustCompile(`\[\d+\]`)
)

// UnknownValue builds an unknown value with optional details.
func UnknownValue(details Object) Object {
	if details == nil {
		details = Object{}
	}
	return Object{{UnknownKey, details}}
}

// IsUnknown tells whether v is an unknown value.
func IsUnknown(v any) bool {
	o, ok := v.(Object)
	if !ok || len(o) != 1 || o[0].Key != UnknownKey {
		return false
	}
	_, ok = o[0].Value.(Object)
	return ok
}

type kidList struct {
	key  string
	objs []Object
}

func kidsOf(o Object) []kidList {
	var out []kidList
	for _, kv := range o {
		if l, ok := isObjList(kv.Value); ok && reITableOK.MatchString(kv.Key) {
			out = append(out, kidList{kv.Key, l})
		}
	}
	return out
}

func scalarOut(v any) (string, bool) {
	switch x := v.(type) {
	case nil:
		return "null", true
	case bool:
		if x {
			return "true", true
		}
		return "false", true
	case json.Number:
		s, _, _ := numText(x)
		return s, true
	}
	return "", false
}

func inline(v any) string {
	if s, ok := scalarOut(v); ok {
		return s
	}
	if IsUnknown(v) {
		d := v.(Object)[0].Value.(Object)
		if len(d) > 0 {
			return "?" + inline(d)
		}
		return "?"
	}
	switch x := v.(type) {
	case []any:
		parts := make([]string, len(x))
		for i, e := range x {
			parts[i] = inline(e)
		}
		return "[" + strings.Join(parts, ",") + "]"
	case Object:
		parts := make([]string, len(x))
		for i, kv := range x {
			parts[i] = iname(kv.Key) + ":" + inline(kv.Value)
		}
		return "{" + strings.Join(parts, ",") + "}"
	}
	s, _ := v.(string)
	if s == "" || s == "null" || s == "true" || s == "false" || reNumLike.MatchString(s) || s[0] == '?' || reInlineQ.MatchString(s) {
		return pyString(s)
	}
	return s
}

func scalarIn(text string, quoted bool) (any, error) {
	if quoted {
		return text, nil
	}
	switch text {
	case "null":
		return nil, nil
	case "true":
		return true, nil
	case "false":
		return false, nil
	}
	if reNumLike.MatchString(text) && !reLeadZero.MatchString(text) {
		if text[0] == '+' {
			return nil, tiErr("nombre illisible : " + pyString(text))
		}
		return json.Number(text), nil
	}
	return text, nil
}

func parseInline(s []rune, i int) (any, int, error) {
	str := string(s)
	if i >= len(s) {
		return nil, 0, tiErr("valeur en ligne incomplete : " + pyString(str))
	}
	ch := s[i]
	if ch == '?' && (i+1 == len(s) || strings.ContainsRune(",]}{", s[i+1])) {
		if i+1 < len(s) && s[i+1] == '{' {
			d, j, err := parseInline(s, i+1)
			if err != nil {
				return nil, 0, err
			}
			return Object{{UnknownKey, d}}, j, nil
		}
		return Object{{UnknownKey, Object{}}}, i + 1, nil
	}
	if ch == '"' {
		j := i + 1
		for j < len(s) && s[j] != '"' {
			if s[j] == '\\' {
				j += 2
			} else {
				j++
			}
		}
		if j >= len(s) {
			return nil, 0, tiErr("guillemets mal fermes : " + pyString(str))
		}
		var out string
		if err := json.Unmarshal([]byte(string(s[i:j+1])), &out); err != nil {
			return nil, 0, tiErr("chaine illisible : " + string(s[i:j+1]))
		}
		return out, j + 1, nil
	}
	if ch == '[' || ch == '{' {
		closeCh := ']'
		if ch == '{' {
			closeCh = '}'
		}
		arr := []any{}
		obj := Object{}
		result := func() any {
			if ch == '[' {
				return arr
			}
			return obj
		}
		i++
		if i < len(s) && s[i] == closeCh {
			return result(), i + 1, nil
		}
		for {
			if ch == '{' {
				var key any
				if i < len(s) && s[i] == '"' {
					k, j, err := parseInline(s, i)
					if err != nil {
						return nil, 0, err
					}
					key, i = k, j
				} else {
					j := i
					for j < len(s) && !strings.ContainsRune(":,]}", s[j]) {
						j++
					}
					key, i = string(s[i:j]), j
				}
				ks, ok := key.(string)
				if !ok || i >= len(s) || s[i] != ':' {
					return nil, 0, tiErr("« cle:valeur » attendu : " + pyString(str))
				}
				val, j, err := parseInline(s, i+1)
				if err != nil {
					return nil, 0, err
				}
				obj.set(ks, val)
				i = j
			} else {
				val, j, err := parseInline(s, i)
				if err != nil {
					return nil, 0, err
				}
				arr = append(arr, val)
				i = j
			}
			if i < len(s) && s[i] == ',' {
				i++
				continue
			}
			if i < len(s) && s[i] == closeCh {
				return result(), i + 1, nil
			}
			return nil, 0, tiErr("« , » ou « " + string(closeCh) + " » attendu : " + pyString(str))
		}
	}
	j := i
	for j < len(s) && !strings.ContainsRune(",]}", s[j]) {
		j++
	}
	word := string(s[i:j])
	if word == "" {
		return nil, 0, tiErr("valeur vide en ligne : " + pyString(str))
	}
	v, err := scalarIn(word, false)
	return v, j, err
}

func icell(v any, blocks *[][]string) string {
	if s, ok := scalarOut(v); ok {
		return s
	}
	switch v.(type) {
	case []any, Object:
		return inline(v)
	}
	s, _ := v.(string)
	if strings.Contains(s, "\n") {
		part := strings.Split(s, "\n")
		*blocks = append(*blocks, part)
		return "|" + strconv.Itoa(len(part))
	}
	switch s {
	case "", "-", ".", "null", "true", "false":
		return quote(s)
	}
	if reNumLike.MatchString(s) || reCellQ.MatchString(s) || strings.ContainsAny(s[:1], "[{|@/?") {
		return quote(s)
	}
	return s
}

func iname(k string) string {
	if reIKeyOK.MatchString(k) {
		return k
	}
	return pyString(k)
}

func isplit(line string) ([]word, error) {
	ws, err := splitWords(line)
	if err != nil {
		return nil, tiErr("guillemets mal fermes : " + pyString(line))
	}
	return ws, nil
}

func cellIn(raw string) (any, int, error) {
	if m := reIBlock.FindStringSubmatch(raw); m != nil {
		n, _ := strconv.Atoi(m[1])
		return nil, n, nil
	}
	if strings.HasPrefix(raw, "[") || strings.HasPrefix(raw, "{") || raw == "?" || strings.HasPrefix(raw, "?{") {
		rs := []rune(raw)
		v, j, err := parseInline(rs, 0)
		if err != nil {
			return nil, -1, err
		}
		if j != len(rs) {
			return nil, -1, tiErr("texte en trop apres la valeur en ligne : " + pyString(raw))
		}
		return v, -1, nil
	}
	ws, err := isplit(raw)
	if err != nil {
		return nil, -1, err
	}
	if len(ws) == 0 {
		return "", -1, nil
	}
	v, err := scalarIn(ws[0].text, ws[0].quoted)
	return v, -1, err
}

func named(tok string) (string, string, error) {
	if strings.HasPrefix(tok, `"`) {
		rs := []rune(tok)
		name, j, err := parseInline(rs, 0)
		ns, ok := name.(string)
		if err != nil || !ok || j >= len(rs) || rs[j] != '=' {
			return "", "", tiErr("« nom=valeur » attendu : " + pyString(tok))
		}
		return ns, string(rs[j+1:]), nil
	}
	at := strings.Index(tok, "=")
	if at <= 0 {
		return "", "", tiErr("« nom=valeur » attendu : " + pyString(tok))
	}
	return tok[:at], tok[at+1:], nil
}

func isNamed(tok string) bool {
	if strings.HasPrefix(tok, `"`) {
		rs := []rune(tok)
		name, j, err := parseInline(rs, 0)
		_, ok := name.(string)
		return err == nil && ok && j < len(rs) && rs[j] == '='
	}
	head, _, _ := strings.Cut(tok, "=")
	return strings.Contains(tok, "=") && head != "" && reIKeyOK.MatchString(head)
}

func rawTokens(line string) ([]string, error) {
	var out []string
	var cur []rune
	quoted := false
	depth := 0
	rs := []rune(line)
	for i := 0; i < len(rs); {
		ch := rs[i]
		if depth > 0 && !quoted && isSpace(ch) {
			var prev rune
			for k := len(cur) - 1; k >= 0; k-- {
				if !isSpace(cur[k]) {
					prev = cur[k]
					break
				}
			}
			j := i
			for j < len(rs) && isSpace(rs[j]) {
				j++
			}
			var nxt rune
			if j < len(rs) {
				nxt = rs[j]
			}
			if (prev != 0 && strings.ContainsRune("[{,:", prev)) || (nxt != 0 && strings.ContainsRune("]},:", nxt)) {
				i = j
				continue
			}
			return nil, tiErr("espace dans une valeur en ligne (mettre le texte entre guillemets) : " + pyString(line))
		}
		if !quoted && (ch == '[' || ch == '{') && (depth > 0 || len(cur) == 0 || strings.ContainsRune("=?", cur[len(cur)-1])) {
			depth++
		} else if !quoted && (ch == ']' || ch == '}') && depth > 0 {
			depth--
		}
		switch {
		case quoted:
			cur = append(cur, ch)
			if ch == '\\' && i+1 < len(rs) {
				cur = append(cur, rs[i+1])
				i += 2
				continue
			}
			if ch == '"' {
				quoted = false
			}
		case ch == '"':
			quoted = true
			cur = append(cur, ch)
		case isSpace(ch):
			if len(cur) > 0 {
				out = append(out, string(cur))
				cur = nil
			}
		default:
			cur = append(cur, ch)
		}
		i++
	}
	if quoted {
		return nil, tiErr("guillemets mal fermes : " + pyString(line))
	}
	if len(cur) > 0 {
		out = append(out, string(cur))
	}
	return out, nil
}

// IndentedOptions: Counts is "head" ([N] in the headers, the default), "end"
// (an @end line) or "line" (/N on each parent line); RootLines writes each
// root field on its own line.
type IndentedOptions struct {
	Counts    string
	RootLines bool
}

// EncodeTreeIndented writes a JSON document as an indented Amthe tree, without loss.
func EncodeTreeIndented(data any, opts IndentedOptions) (string, error) {
	data, err := normalize(data)
	if err != nil {
		return "", err
	}
	counts := opts.Counts
	if counts == "" {
		counts = "head"
	}
	if counts != "head" && counts != "end" && counts != "line" {
		return "", tiErr("counts : head, end ou line, pas " + counts)
	}
	var head []string
	var tables []kidList
	var fieldsOut []KV
	if l, ok := isObjList(data); ok {
		head = []string{"@@list"}
		tables = []kidList{{"_", l}}
	} else if o, ok := data.(Object); ok {
		kids := map[string]bool{}
		for _, k := range kidsOf(o) {
			kids[k.key] = true
		}
		for _, kv := range o {
			if kids[kv.Key] {
				l, _ := isObjList(kv.Value)
				tables = append(tables, kidList{kv.Key, l})
			} else {
				fieldsOut = append(fieldsOut, kv)
			}
		}
		if len(tables) == 0 && len(fieldsOut) == 0 {
			return "@@= {}", nil
		}
	} else {
		return "@@= " + inline(data), nil
	}

	var order []string
	parents := map[string][]*string{}
	countOf := map[string]int{}
	dense := map[string][]string{}
	denseSet := map[string]bool{}
	kidsByList := map[string][]string{}
	const rootKey = "\x00root"
	for _, t := range tables {
		kidsByList[rootKey] = append(kidsByList[rootKey], t.key)
	}
	var shape func(key string, objs []Object, parent *string)
	shape = func(key string, objs []Object, parent *string) {
		if _, ok := countOf[key]; !ok {
			order = append(order, key)
			countOf[key] = 0
		}
		has := false
		for _, p := range parents[key] {
			if (p == nil && parent == nil) || (p != nil && parent != nil && *p == *parent) {
				has = true
			}
		}
		if !has {
			parents[key] = append(parents[key], parent)
		}
		for _, o := range objs {
			countOf[key]++
			kids := kidsOf(o)
			kidNames := map[string]bool{}
			for _, k := range kids {
				kidNames[k.key] = true
			}
			var cols []string
			for _, kv := range o {
				if !kidNames[kv.Key] && reIKeyOK.MatchString(kv.Key) {
					cols = append(cols, kv.Key)
				}
			}
			if !denseSet[key] {
				dense[key], denseSet[key] = cols, true
			} else {
				var keep []string
				for _, c := range dense[key] {
					if contains(cols, c) {
						keep = append(keep, c)
					}
				}
				dense[key] = keep
			}
			for _, k := range kids {
				if !contains(kidsByList[key], k.key) {
					kidsByList[key] = append(kidsByList[key], k.key)
				}
				kp := key
				shape(k.key, k.objs, &kp)
			}
		}
	}
	for _, t := range tables {
		shape(t.key, t.objs, nil)
	}

	lines := append([]string{}, head...)
	emit := func(prefix string, cells []string, blocks [][]string, depth int) {
		lines = append(lines, prefix+strings.Join(cells, " "))
		for _, part := range blocks {
			for _, t := range part {
				l := strings.Repeat("  ", depth+1) + "|"
				if t != "" {
					l += " " + t
				}
				lines = append(lines, l)
			}
		}
	}
	if len(fieldsOut) > 0 && opts.RootLines {
		for _, kv := range fieldsOut {
			var blocks [][]string
			emit("@@ ", []string{iname(kv.Key) + "=" + icell(kv.Value, &blocks)}, blocks, -1)
		}
	} else if len(fieldsOut) > 0 {
		var blocks [][]string
		var cells []string
		for _, kv := range fieldsOut {
			cells = append(cells, iname(kv.Key)+"="+icell(kv.Value, &blocks))
		}
		emit("@@ ", cells, blocks, -1)
	}
	for _, key := range order {
		ps := parents[key]
		tag := ""
		if !(len(ps) == 1 && ps[0] == nil) {
			var names []string
			for _, p := range ps {
				if p == nil {
					names = append(names, ".")
				} else {
					names = append(names, *p)
				}
			}
			tag = "^" + strings.Join(names, ",")
		}
		n := ""
		if counts == "head" {
			n = "[" + strconv.Itoa(countOf[key]) + "]"
		}
		var cols strings.Builder
		for _, c := range dense[key] {
			cols.WriteString(" " + c)
		}
		lines = append(lines, "@"+key+n+tag+":"+cols.String())
	}
	var rows func(key string, objs []Object, parent string, depth int)
	rows = func(key string, objs []Object, parent string, depth int) {
		tag := ""
		if len(kidsByList[parent]) > 1 {
			tag = key + "> "
		}
		cols := dense[key]
		for _, o := range objs {
			kids := kidsOf(o)
			kidNames := map[string]bool{}
			for _, k := range kids {
				kidNames[k.key] = true
			}
			var blocks [][]string
			var cells []string
			for _, c := range cols {
				v, _ := o.Get(c)
				cells = append(cells, icell(v, &blocks))
			}
			for _, kv := range o {
				if !contains(cols, kv.Key) && !kidNames[kv.Key] {
					cells = append(cells, iname(kv.Key)+"="+icell(kv.Value, &blocks))
				}
			}
			if counts == "line" && len(kids) > 0 {
				if len(cells) == 0 {
					cells = []string{"."}
				}
				total := 0
				for _, k := range kids {
					total += len(k.objs)
				}
				cells = append(cells, "/"+strconv.Itoa(total))
			}
			if len(cells) == 0 {
				cells = []string{"."}
			}
			emit(strings.Repeat("  ", depth)+tag, cells, blocks, depth)
			for _, k := range kids {
				rows(k.key, k.objs, key, depth+1)
			}
		}
	}
	for _, t := range tables {
		rows(t.key, t.objs, rootKey, 0)
	}
	if counts == "end" {
		var b strings.Builder
		b.WriteString("@end")
		for _, k := range order {
			b.WriteString(" " + k + "=" + strconv.Itoa(countOf[k]))
		}
		lines = append(lines, b.String())
	} else if counts == "line" {
		lines = append(lines, "@end")
	}
	return strings.Join(lines, "\n"), nil
}

func headName(line string) string {
	s := trim(line)
	s, _, _ = strings.Cut(s, ":")
	s, _, _ = strings.Cut(s, "[")
	s, _, _ = strings.Cut(s, "^")
	return s
}

func withExpectedHeaders(text string, headers []string, warnings *[]string) (string, error) {
	lines := strings.Split(text, "\n")
	declared := map[string]bool{}
	for _, l := range lines {
		t := trim(l)
		if strings.HasPrefix(t, "@") && !strings.HasPrefix(t, "@@") {
			declared[headName(l)] = true
		}
	}
	var missing []string
	for _, raw := range headers {
		h := trim(raw)
		if !strings.HasPrefix(h, "@") || strings.HasPrefix(h, "@@") {
			return "", tiErr("en-tete attendu illisible : " + pyString(h))
		}
		if !declared[headName(h)] {
			missing = append(missing, h)
		}
	}
	if len(missing) == 0 {
		return text, nil
	}
	at := 0
	for at < len(lines) && (trim(lines[at]) == "" || strings.HasPrefix(trim(lines[at]), "@")) {
		at++
	}
	if warnings != nil {
		for _, h := range missing {
			*warnings = append(*warnings, "en-tete absent, fourni par l'appelant : "+h)
		}
	}
	out := append(append(append([]string{}, lines[:at]...), missing...), lines[at:]...)
	return strings.Join(out, "\n"), nil
}

// TreeHeaders gives the header lines of a sample document's tree, without
// [N] (to pass to DecodeTreeIndented).
func TreeHeaders(sample any) ([]string, error) {
	text, err := EncodeTreeIndented(sample, IndentedOptions{})
	if err != nil {
		return nil, err
	}
	var out []string
	for _, l := range strings.Split(text, "\n") {
		if strings.HasPrefix(l, "@") && !strings.HasPrefix(l, "@@") && !strings.HasPrefix(l, "@end") {
			out = append(out, reCountTag.ReplaceAllLiteralString(l, ""))
		}
	}
	return out, nil
}

// DecodeOptions: Lenient accepts, for a text a model wrote, a wrong [N],
// missing last columns and another indentation; Warnings receives what was
// tolerated; Headers are the expected headers (a missing one is added, with
// a warning; one present is never replaced).
type DecodeOptions struct {
	Lenient  bool
	Warnings *[]string
	Headers  []string
}

type headInfo struct {
	n    int // -1: not announced
	cols []string
}

type entry struct {
	depth    int
	obj      *Object
	key      string
	expected int // -1: none
	seen     int
	line     int
}

// DecodeTreeIndented reads an indented Amthe tree back into a JSON document,
// without ever guessing: anything unreadable is a *TreeIndentedError. A tree of
// version 2 (EncodeTreeV2) is recognized by its first line and read too.
func DecodeTreeIndented(text string, opts DecodeOptions) (any, error) {
	lenient := opts.Lenient
	warn := func(msg string) {
		if opts.Warnings != nil {
			*opts.Warnings = append(*opts.Warnings, msg)
		}
	}
	if len(opts.Headers) > 0 {
		t, err := withExpectedHeaders(text, opts.Headers, opts.Warnings)
		if err != nil {
			return nil, err
		}
		text = t
	} else if IsTreeV2(text) {
		return DecodeTreeV2(text, TreeV2Options{Lenient: lenient, Warnings: opts.Warnings})
	}
	heads := map[string]*headInfo{}
	var headOrder []string
	kidsByList := map[string][]string{}
	var rootKeys []string
	root := &Object{}
	var stack []*entry
	seen := map[string]int{}
	asList := ""
	var value any
	ended := false
	widths := []int{0}
	lines := strings.Split(text, "\n")
	if lenient {
		for k, line := range lines {
			body := strings.TrimLeft(line, " \t")
			lines[k] = strings.ReplaceAll(line[:len(line)-len(body)], "\t", "    ") + body
		}
	}
	i := 0
	type pend struct {
		set   func(string)
		count int
	}
	takeBlocks := func(n int, pending []pend) error {
		for _, p := range pending {
			var part []string
			for k := 0; k < p.count; k++ {
				if i >= len(lines) {
					return tiErr("ligne " + strconv.Itoa(n) + " : bloc « | » incomplet")
				}
				body := strings.TrimLeft(lines[i], " ")
				switch {
				case body == "|":
					part = append(part, "")
				case strings.HasPrefix(body, "| "):
					part = append(part, body[2:])
				default:
					return tiErr("ligne " + strconv.Itoa(i+1) + " : ligne de bloc « | » attendue : " + pyString(lines[i]))
				}
				i++
			}
			p.set(strings.Join(part, "\n"))
		}
		return nil
	}
	closeEntry := func(e *entry) error {
		if e.expected >= 0 && e.expected != e.seen {
			msg := "ligne " + strconv.Itoa(e.line) + " : /" + strconv.Itoa(e.expected) + " annonce, " + strconv.Itoa(e.seen) + " enfant(s) ecrit(s)"
			if !lenient {
				return tiErr(msg)
			}
			warn(msg)
		}
		return nil
	}
	fill := func(obj *Object, toks, cols []string, n int) error {
		var pending []pend
		m := len(cols)
		if len(toks) < m {
			m = len(toks)
		}
		for k := 0; k < m; k++ {
			c := cols[k]
			val, blk, err := cellIn(toks[k])
			if err != nil {
				return err
			}
			obj.set(c, val)
			if blk >= 0 {
				pending = append(pending, pend{func(v string) { obj.set(c, v) }, blk})
			}
		}
		if len(toks) > len(cols) {
			for _, t := range toks[len(cols):] {
				name, raw, err := named(t)
				if err != nil {
					return err
				}
				var val any = ""
				blk := -1
				if raw != "" {
					if val, blk, err = cellIn(raw); err != nil {
						return err
					}
				}
				obj.set(name, val)
				if blk >= 0 {
					nm := name
					pending = append(pending, pend{func(v string) { obj.set(nm, v) }, blk})
				}
			}
		}
		return takeBlocks(n, pending)
	}
	ns := strconv.Itoa
	for i < len(lines) {
		line := lines[i]
		n := i + 1
		i++
		if trim(line) == "" {
			continue
		}
		if ended {
			return nil, tiErr("ligne " + ns(n) + " : contenu apres « @end »")
		}
		if reEnd.MatchString(line) {
			ended = true
			fs := fields(trim(line))
			for _, tok := range fs[1:] {
				name, numS, found := strings.Cut(tok, "=")
				if !found || !reDigits.MatchString(numS) {
					return nil, tiErr("ligne " + ns(n) + " : « @end nom=nombre ... » attendu : " + pyString(tok))
				}
				h := heads[name]
				if h == nil {
					return nil, tiErr("ligne " + ns(n) + " : liste inconnue dans « @end » : " + pyString(name))
				}
				v, _ := strconv.Atoi(numS)
				if h.n >= 0 && h.n != v {
					return nil, tiErr("ligne " + ns(n) + " : " + name + " compte deux fois, differemment")
				}
				h.n = v
			}
			continue
		}
		if strings.HasPrefix(line, "@@") {
			rest := line[2:]
			switch {
			case trim(rest) == "list":
				asList = "list"
			case strings.HasPrefix(rest, "="):
				body := []rune(trim(rest[1:]))
				j := 0
				var err error
				if len(body) > 0 {
					value, j, err = parseInline(body, 0)
					if err != nil {
						return nil, err
					}
				}
				if len(body) == 0 || j != len(body) {
					return nil, tiErr("ligne " + ns(n) + " : valeur de racine illisible : " + pyString(line))
				}
				asList = "value"
			default:
				toks, err := rawTokens(trim(rest))
				if err != nil {
					return nil, err
				}
				if err := fill(root, toks, nil, n); err != nil {
					return nil, err
				}
			}
			continue
		}
		if strings.HasPrefix(line, "@") {
			m := reHead.FindStringSubmatch(trim(line))
			if m == nil {
				return nil, tiErr("ligne " + ns(n) + " : en-tete illisible : " + pyString(line))
			}
			key := m[1]
			cnt := -1
			if m[2] != "" {
				cnt, _ = strconv.Atoi(m[2])
			}
			if heads[key] == nil {
				headOrder = append(headOrder, key)
			}
			heads[key] = &headInfo{n: cnt, cols: fields(m[4])}
			ps := []string{"."}
			if m[3] != "" {
				ps = strings.Split(m[3], ",")
			}
			for _, p := range ps {
				if p == "." {
					rootKeys = append(rootKeys, key)
				} else {
					kidsByList[p] = append(kidsByList[p], key)
				}
			}
			continue
		}
		indent := len(line) - len(strings.TrimLeft(line, " "))
		var depth int
		if !lenient {
			if indent%2 != 0 {
				return nil, tiErr("ligne " + ns(n) + " : indentation impaire")
			}
			depth = indent / 2
		} else {
			popped := false
			for len(widths) > 1 && indent < widths[len(widths)-1] {
				widths = widths[:len(widths)-1]
				popped = true
			}
			top := widths[len(widths)-1]
			if indent > top && popped {
				return nil, tiErr("ligne " + ns(n) + " : indentation incoherente")
			}
			if indent > top {
				widths = append(widths, indent)
			} else if indent != top {
				return nil, tiErr("ligne " + ns(n) + " : indentation incoherente")
			}
			depth = len(widths) - 1
		}
		for len(stack) > 0 && stack[len(stack)-1].depth >= depth {
			if err := closeEntry(stack[len(stack)-1]); err != nil {
				return nil, err
			}
			stack = stack[:len(stack)-1]
		}
		if depth > 0 && (len(stack) == 0 || stack[len(stack)-1].depth != depth-1) {
			return nil, tiErr("ligne " + ns(n) + " : element sans parent (indentation)")
		}
		cands := rootKeys
		if len(stack) > 0 {
			cands = kidsByList[stack[len(stack)-1].key]
		}
		toks, err := rawTokens(trim(line))
		if err != nil {
			return nil, err
		}
		expected := -1
		if len(toks) > 0 && reSlashN.MatchString(toks[len(toks)-1]) {
			expected, _ = strconv.Atoi(toks[len(toks)-1][1:])
			toks = toks[:len(toks)-1]
			if len(toks) == 0 {
				toks = []string{"."}
			}
		}
		var key string
		switch {
		case len(cands) > 1:
			if len(toks) == 0 || !strings.HasSuffix(toks[0], ">") || !contains(cands, strings.TrimSuffix(toks[0], ">")) {
				b, _ := json.Marshal(cands)
				return nil, tiErr("ligne " + ns(n) + " : « nom> » attendu parmi " + string(b))
			}
			key = strings.TrimSuffix(toks[0], ">")
			toks = toks[1:]
		case len(cands) == 1:
			key = cands[0]
		default:
			return nil, tiErr("ligne " + ns(n) + " : aucune liste d'enfants declaree ici")
		}
		cols := heads[key].cols
		if len(toks) == 1 && toks[0] == "." && len(cols) == 0 {
			toks = nil
		}
		if !lenient && len(toks) < len(cols) {
			return nil, tiErr("ligne " + ns(n) + " : " + key + " attend " + ns(len(cols)) + " valeurs")
		}
		npos := len(cols)
		if lenient {
			npos = len(toks)
			for k, t := range toks {
				if isNamed(t) {
					npos = k
					break
				}
			}
			namedSet := map[string]bool{}
			for _, t := range toks[npos:] {
				if isNamed(t) {
					nm, _, _ := named(t)
					namedSet[nm] = true
				}
			}
			var missingCols []string
			if npos < len(cols) {
				for _, c := range cols[npos:] {
					if !namedSet[c] {
						missingCols = append(missingCols, c)
					}
				}
			}
			if len(missingCols) > 0 {
				warn("ligne " + ns(n) + " : " + key + " sans " + strings.Join(missingCols, ", ") + " (colonnes absentes)")
			}
		}
		if npos > len(cols) {
			npos = len(cols)
		}
		obj := &Object{}
		if err := fill(obj, toks, cols[:npos], n); err != nil {
			return nil, err
		}
		holder := root
		if len(stack) > 0 {
			holder = stack[len(stack)-1].obj
		}
		cur, _ := holder.Get(key)
		l, ok := cur.([]any)
		if !ok {
			l = []any{}
		}
		holder.set(key, append(l, obj))
		seen[key]++
		if len(stack) > 0 {
			stack[len(stack)-1].seen++
		}
		stack = append(stack, &entry{depth: depth, obj: obj, key: key, expected: expected, line: n})
	}
	for len(stack) > 0 {
		if err := closeEntry(stack[len(stack)-1]); err != nil {
			return nil, err
		}
		stack = stack[:len(stack)-1]
	}
	for _, key := range headOrder {
		h := heads[key]
		if h.n >= 0 && seen[key] != h.n {
			msg := key + "[" + ns(h.n) + "] annonce, " + ns(seen[key]) + " element(s) ecrit(s)"
			if !lenient {
				return nil, tiErr(msg)
			}
			warn(msg)
		}
	}
	switch asList {
	case "value":
		if len(*root) > 0 || len(heads) > 0 {
			return nil, tiErr("« @@= » : la racine est une valeur, rien d'autre n'est attendu")
		}
		return deref(value), nil
	case "list":
		for _, kv := range *root {
			if kv.Key != "_" {
				return nil, tiErr("« @@list » : seule la liste « _ » est attendue")
			}
		}
		v, ok := root.Get("_")
		if !ok {
			return []any{}, nil
		}
		return deref(v), nil
	}
	return deref(*root), nil
}
