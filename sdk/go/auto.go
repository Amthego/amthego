// Polymorphic Amthe: an exact port of choose_format, encode_auto and
// decode_auto (sdk/python/amthe_compact.py, and the TypeScript SDK's
// auto.ts), with the forms the Go SDK still lacked:
//
//	complet    RELATION [type=..., ...]          the server's wire format
//	arbre_ids  list[N]#^: with parent ids         documents (older form)
//	objets     key: value, indented, no JSON      irregular data
//	strict     key: value, JSON values            the form models write best
//
// Polymorphic Amthe tries every form able to represent the data, keeps those
// that read back identical, and takes the cheapest in tokens (or the most
// reliable measured when a model reads or writes). The text starts with
// "#amthe <form>".
//
// Same text and same reading as Python: tested against
// sdk/typescript/test/auto_vectors.json (scripts/make_auto_vectors.py).
package amthe

import (
	"encoding/json"
	"errors"
	"regexp"
	"sort"
	"strconv"
	"strings"
	"unicode/utf8"
)

var (
	reABlock     = regexp.MustCompile(`^([A-Z_][A-Za-z0-9_]*)[` + sp + `]*\[([^\n]*)\][` + sp + `]*$`)
	reATreeHead  = regexp.MustCompile(`^([A-Za-z_][A-Za-z0-9_.]*)\[(\d+)\](#?)(\^?):((?:[` + sp + `]+[^` + sp + `]+)*)[` + sp + `]*$`)
	reAWords     = regexp.MustCompile(`[` + sp + `]+`)
	reATreeQ     = regexp.MustCompile(`[` + sp + `"#]`)
	reAKeySep    = regexp.MustCompile(`^([^\n]*?):(?: |$)`)
	reAQuotedFld = regexp.MustCompile(`^"(?:[^"\\]|\\[^\n])*":`)
	reABareFld   = regexp.MustCompile(`^[^ ][^\n]*?:(?: |$)`)
	reAToken     = regexp.MustCompile(` ?[A-Za-z]+| ?\p{Nd}{1,3}|[^` + sp + `A-Za-z\p{Nd}]+|[` + sp + `]+`)
	reAHeader    = regexp.MustCompile(`^[` + sp + `]*#amthe ([\p{L}\p{N}_]+)\n`)
)

var relationBlocks = map[string]bool{"RELATION": true, "VERIFICATION": true, "EMERGENCE_REPORT": true,
	"SEMANTIC_WARNING": true, "POLICY_RULE": true, "POLICY_IGNORED": true, "APPROVAL": true, "AGENT": true,
	"SIMULATION": true, "APPROVER": true, "PAIR": true, "VOTE": true, "CONFIRM": true}

// ------------------------------------------------------------ complet

func quoteIfNeeded(v string) string {
	if strings.ContainsAny(v, ",]") {
		return `"` + strings.ReplaceAll(v, `"`, `\"`) + `"`
	}
	return v
}

// EncodeFull writes relations as "RELATION [key=value, ...]" blocks, the server's wire format.
func EncodeFull(rels any) (string, error) {
	l, ok := rels.([]any)
	if !ok {
		return "", fErr("complet : liste de relations attendue")
	}
	var b strings.Builder
	for _, r := range l {
		o, ok := r.(Object)
		if !ok {
			return "", fErr("complet : chaque relation est un objet")
		}
		var parts []string
		for _, kv := range o {
			if kv.Value == nil {
				continue
			}
			s, ok := kv.Value.(string)
			if !ok {
				return "", fErr("complet : valeur texte attendue pour " + pyString(kv.Key))
			}
			parts = append(parts, kv.Key+"="+quoteIfNeeded(s))
		}
		b.WriteString("RELATION [" + strings.Join(parts, ", ") + "]\n")
	}
	return strings.TrimRight(b.String(), "\n"), nil
}

func splitTopLevel(value string) []string {
	var parts []string
	var cur strings.Builder
	in := false
	for _, c := range value {
		switch {
		case c == '"':
			in = !in
			cur.WriteRune(c)
		case c == ',' && !in:
			parts = append(parts, trim(cur.String()))
			cur.Reset()
		default:
			cur.WriteRune(c)
		}
	}
	if cur.Len() > 0 {
		parts = append(parts, trim(cur.String()))
	}
	out := parts[:0]
	for _, p := range parts {
		if p != "" {
			out = append(out, p)
		}
	}
	return out
}

// DecodeFull reads the relations of a wire-format text (the inverse of EncodeFull).
func DecodeFull(text string) []any {
	rels := []any{}
	for _, line := range splitLines(text) {
		line = trim(line)
		if line == "" || strings.HasPrefix(line, "#!") || line == "---END---" {
			continue
		}
		m := reABlock.FindStringSubmatch(line)
		if m == nil || !relationBlocks[m[1]] {
			continue
		}
		r := Object{}
		for _, part := range splitTopLevel(m[2]) {
			at := strings.Index(part, "=")
			if at < 0 {
				continue
			}
			key, val := trim(part[:at]), trim(part[at+1:])
			if utf8.RuneCountInString(val) >= 2 && strings.HasPrefix(val, `"`) && strings.HasSuffix(val, `"`) {
				val = val[1 : len(val)-1]
			}
			if key != "block" {
				r.set(key, val)
			}
		}
		rels = append(rels, r)
	}
	return rels
}

// ------------------------------------------------------------ arbre_ids

func treeCell(v any) (string, error) {
	switch x := v.(type) {
	case nil:
		return "null", nil
	case bool:
		if x {
			return "true", nil
		}
		return "false", nil
	case json.Number:
		s, _, err := numText(x)
		if err != nil {
			return "", fErr("nombre non representable en JSON : " + string(x))
		}
		return s, nil
	case []any, Object:
		return quote(pyJSON(v)) + "~", nil
	}
	s, ok := v.(string)
	if !ok {
		return "", fErr("valeur non representable en JSON")
	}
	switch s {
	case "", "-", "null", "true", "false":
		return quote(s), nil
	}
	if reNumLike.MatchString(s) || reATreeQ.MatchString(s) || strings.HasSuffix(s, "~") {
		return quote(s), nil
	}
	return s, nil
}

func treeValue(w word) (any, error) {
	text := w.text
	if w.quoted {
		return text, nil
	}
	if strings.HasSuffix(text, "~") && utf8.RuneCountInString(text) > 1 {
		v, err := loads(text[:len(text)-1])
		if err != nil {
			return nil, fErr("valeur JSON illisible : " + pyString(text))
		}
		return v, nil
	}
	switch text {
	case "null":
		return nil, nil
	case "true":
		return true, nil
	case "false":
		return false, nil
	}
	if reNumLike.MatchString(text) {
		if reLeadZero.MatchString(text) {
			return text, nil
		}
		if text[0] == '+' {
			return nil, fErr("nombre illisible : " + pyString(text))
		}
		return json.Number(text), nil
	}
	return text, nil
}

func childLists(o Object) []kidList {
	var out []kidList
	for _, kv := range o {
		if l, ok := isObjList(kv.Value); ok {
			out = append(out, kidList{kv.Key, l})
		}
	}
	return out
}

// EncodeTree writes a tree {list: [objects...]} as "list[N]#^: columns"
// sections (the arbre_ids form).
func EncodeTree(data any) (string, error) {
	root, ok := data.(Object)
	if ok {
		for _, kv := range root {
			if _, isList := kv.Value.([]any); !isList {
				ok = false
			}
		}
	}
	if !ok {
		return "", fErr("encodeTree attend {nom: [objets]} a la racine")
	}
	var order []string
	ownID := map[string]bool{}
	nested := map[string]bool{}
	cols := map[string][]string{}
	var shape func(key string, objs []any, isNested bool) error
	shape = func(key string, objs []any, isNested bool) error {
		if _, seen := ownID[key]; !seen {
			order = append(order, key)
			ownID[key], nested[key], cols[key] = true, false, nil
		}
		nested[key] = nested[key] || isNested
		for _, e := range objs {
			o, ok := e.(Object)
			if !ok {
				return fErr(key + " : une liste d'objets est attendue")
			}
			id, _ := o.Get("id")
			if s, ok := id.(string); !(ok && s != "" && !strings.Contains(s, ".")) {
				ownID[key] = false
			}
			kids := map[string]bool{}
			for _, k := range childLists(o) {
				kids[k.key] = true
			}
			for _, kv := range o {
				if !kids[kv.Key] && !strIn(kv.Key, cols[key]) {
					cols[key] = append(cols[key], kv.Key)
				}
			}
			for _, k := range childLists(o) {
				if err := shape(k.key, toAny(k.objs), true); err != nil {
					return err
				}
			}
		}
		return nil
	}
	for _, kv := range root {
		if err := shape(kv.Key, kv.Value.([]any), false); err != nil {
			return "", err
		}
	}
	type row struct {
		o      Object
		parent *string
	}
	rows := map[string][]row{}
	var assign func(key string, objs []Object, parent *string)
	assign = func(key string, objs []Object, parent *string) {
		for i, o := range objs {
			var oid string
			switch {
			case ownID[key]:
				oid = mustStr(o, "id")
			case parent != nil:
				oid = *parent + "." + strconv.Itoa(i)
			default:
				oid = strconv.Itoa(i)
			}
			rows[key] = append(rows[key], row{o, parent})
			id := oid
			for _, k := range childLists(o) {
				assign(k.key, k.objs, &id)
			}
		}
	}
	for _, kv := range root {
		objs, _ := isObjList(kv.Value)
		assign(kv.Key, objs, nil)
	}
	var lines []string
	for _, key := range order {
		isOwn, isNested := ownID[key], nested[key]
		var c []string
		for _, x := range cols[key] {
			if !(isOwn && x == "id") {
				c = append(c, x)
			}
		}
		head := key + "[" + strconv.Itoa(len(rows[key])) + "]"
		if isOwn {
			head += "#"
		}
		if isNested {
			head += "^"
		}
		head += ":"
		for _, x := range c {
			head += " " + x
		}
		lines = append(lines, head)
		for _, r := range rows[key] {
			var cells []string
			if isOwn {
				id, _ := r.o.Get("id")
				s, err := treeCell(id)
				if err != nil {
					return "", err
				}
				cells = append(cells, s)
			}
			if isNested {
				if r.parent != nil {
					s, _ := treeCell(*r.parent)
					cells = append(cells, s)
				} else {
					cells = append(cells, `""`)
				}
			}
			for _, x := range c {
				v, has := r.o.Get(x)
				if !has {
					cells = append(cells, "-")
					continue
				}
				s, err := treeCell(v)
				if err != nil {
					return "", err
				}
				cells = append(cells, s)
			}
			lines = append(lines, "  "+strings.Join(cells, " "))
		}
	}
	return strings.Join(lines, "\n"), nil
}

func mustStr(o Object, k string) string {
	v, _ := o.Get(k)
	s, _ := v.(string)
	return s
}

func toAny(objs []Object) []any {
	out := make([]any, len(objs))
	for i, o := range objs {
		out[i] = o
	}
	return out
}

// DecodeTree reads EncodeTree's text back; a wrong line, line count or parent is a CompactError.
func DecodeTree(text string) (any, error) {
	v, err := decodeTree0(text)
	return v, fWrap(err)
}

func decodeTree0(text string) (any, error) {
	type numbered struct {
		n     int
		words []word
	}
	type sec struct {
		key         string
		n           int
		own, nested bool
		cols        []string
		rows        []numbered
	}
	var sections []*sec
	var cur *sec
	for idx, line := range splitLines(text) {
		n := idx + 1
		if trim(line) == "" {
			continue
		}
		first, _ := utf8.DecodeRuneInString(line)
		if !isSpace(first) {
			m := reATreeHead.FindStringSubmatch(trim(line))
			if m == nil {
				return nil, fErr("line " + strconv.Itoa(n) + ": section header expected: " + pyString(line))
			}
			cnt, _ := strconv.Atoi(m[2])
			var cs []string
			for _, x := range reAWords.Split(m[5], -1) {
				if x != "" {
					cs = append(cs, x)
				}
			}
			cur = &sec{key: m[1], n: cnt, own: m[3] != "", nested: m[4] != "", cols: cs}
			sections = append(sections, cur)
			continue
		}
		if cur == nil {
			return nil, fErr("line " + strconv.Itoa(n) + ": data line outside a section")
		}
		ws, err := isplit(line)
		if err != nil {
			return nil, err
		}
		cur.rows = append(cur.rows, numbered{n, ws})
	}
	nodes := map[string]*Object{}
	type link struct {
		key    string
		obj    *Object
		parent *string
		n      int
	}
	var links []link
	for _, s := range sections {
		if len(s.rows) != s.n {
			return nil, fErr(s.key + "[" + strconv.Itoa(s.n) + "] announced, " + strconv.Itoa(len(s.rows)) + " line(s) written")
		}
		width := len(s.cols)
		if s.own {
			width++
		}
		if s.nested {
			width++
		}
		pos := map[string]int{}
		for _, r := range s.rows {
			words := r.words
			if len(words) != width {
				return nil, fErr("line " + strconv.Itoa(r.n) + ": " + s.key + " expects " + strconv.Itoa(width) +
					" values, " + strconv.Itoa(len(words)) + " read")
			}
			i := 0
			obj := &Object{}
			var parent *string
			if s.own {
				v, err := treeValue(words[0])
				if err != nil {
					return nil, err
				}
				obj.set("id", v)
				i = 1
			}
			if s.nested {
				if !(words[i].text == "" && words[i].quoted) {
					v, err := treeValue(words[i])
					if err != nil {
						return nil, err
					}
					p := pyStr(v)
					parent = &p
				}
				i++
			}
			for k, c := range s.cols {
				w := words[i+k]
				if w.text == "-" && !w.quoted {
					continue
				}
				v, err := treeValue(w)
				if err != nil {
					return nil, err
				}
				obj.set(c, v)
			}
			pk := "\x00root"
			if parent != nil {
				pk = *parent
			}
			k := pos[pk]
			pos[pk] = k + 1
			var oid string
			switch {
			case s.own:
				id, _ := obj.Get("id")
				oid = pyStr(id)
			case parent != nil:
				oid = *parent + "." + strconv.Itoa(k)
			default:
				oid = strconv.Itoa(k)
			}
			if _, dup := nodes[oid]; dup {
				return nil, fErr("line " + strconv.Itoa(r.n) + ": duplicate id " + pyString(oid))
			}
			nodes[oid] = obj
			links = append(links, link{s.key, obj, parent, r.n})
		}
	}
	// Children are attached after every node is read; objects are written
	// back bottom-up so that each parent holds its finished children.
	children := map[*Object][]KV{}
	var rootKids []KV
	for _, l := range links {
		if l.parent == nil {
			rootKids = append(rootKids, KV{l.key, l.obj})
			continue
		}
		p, ok := nodes[*l.parent]
		if !ok {
			return nil, fErr("line " + strconv.Itoa(l.n) + ": unknown parent " + pyString(*l.parent))
		}
		children[p] = append(children[p], KV{l.key, l.obj})
	}
	busy := map[*Object]bool{}
	var build func(o *Object) (Object, error)
	build = func(o *Object) (Object, error) {
		if busy[o] {
			return nil, fErr("a node is its own ancestor")
		}
		busy[o] = true
		defer delete(busy, o)
		out := copyObj(*o)
		for _, kv := range children[o] {
			kid, err := build(kv.Value.(*Object))
			if err != nil {
				return nil, err
			}
			if err := appendKid(&out, kv.Key, kid); err != nil {
				return nil, err
			}
		}
		return out, nil
	}
	root := Object{}
	for _, kv := range rootKids {
		kid, err := build(kv.Value.(*Object))
		if err != nil {
			return nil, err
		}
		if err := appendKid(&root, kv.Key, kid); err != nil {
			return nil, err
		}
	}
	return root, nil
}

func appendKid(o *Object, key string, kid Object) error {
	cur, has := o.Get(key)
	if !has {
		o.set(key, []any{kid})
		return nil
	}
	l, ok := cur.([]any)
	if !ok {
		return fErr(key + " : une liste est attendue")
	}
	o.set(key, append(l, kid))
	return nil
}

// ------------------------------------------------------------ objets / strict

func okey(k string) string {
	if k == "" || strings.Contains(k, ": ") || strings.ContainsAny(k, "\n\r#") || strings.HasSuffix(k, ":") {
		return pyString(k)
	}
	first, _ := utf8.DecodeRuneInString(k)
	last, _ := utf8.DecodeLastRuneInString(k)
	if strings.ContainsRune("-\"?= \t", first) || strings.ContainsRune(" \t", last) {
		return pyString(k)
	}
	return k
}

func osimple(v any) (string, bool) {
	switch x := v.(type) {
	case Object:
		if len(x) == 0 {
			return "{}", true
		}
		if IsUnknown(x) {
			return inline(x), true
		}
		return "", false
	case []any:
		if len(x) == 0 {
			return "[]", true
		}
		for _, e := range x {
			_, sc := scalarOut(e)
			_, str := e.(string)
			if !sc && !str {
				return "", false
			}
		}
		return inline(x), true
	}
	return "", false
}

func isContainer(v any) bool {
	switch v.(type) {
	case Object, []any:
		return true
	}
	return false
}

func encodeObjects0(data any, jsonValues bool) (string, error) {
	var lines []string
	dumps := func(v any) string {
		if IsUnknown(v) {
			d := v.(Object)[0].Value.(Object)
			if len(d) > 0 {
				return "?" + pyJSON(d)
			}
			return "?"
		}
		return pyJSON(v)
	}
	var numErr error
	checkNums := func(v any) {
		if numErr == nil {
			if !finiteDeep(v) {
				numErr = fErr("nombre non representable en JSON")
			}
		}
	}
	scalarCell := func(v any, ind string) (string, []string) {
		checkNums(v)
		if jsonValues {
			return dumps(v), nil
		}
		var blocks [][]string
		c := icell(v, &blocks)
		var extra []string
		for _, part := range blocks {
			for _, t := range part {
				if t != "" {
					extra = append(extra, ind+"  | "+t)
				} else {
					extra = append(extra, ind+"  |")
				}
			}
		}
		return c, extra
	}
	simpleOf := func(v any) (string, bool) {
		if jsonValues {
			if o, ok := v.(Object); ok && len(o) > 0 && !IsUnknown(o) {
				return "", false
			}
			if l, ok := v.([]any); ok && len(l) > 0 {
				for _, x := range l {
					if isContainer(x) {
						return "", false
					}
				}
			}
			if isContainer(v) {
				checkNums(v)
				return dumps(v), true
			}
			return "", false
		}
		if isContainer(v) {
			checkNums(v)
		}
		return osimple(v)
	}
	var field func(k string, v any, ind string)
	var obj func(o Object, ind string)
	var items func(seq []any, ind string)
	field = func(k string, v any, ind string) {
		if simple, ok := simpleOf(v); ok {
			lines = append(lines, ind+okey(k)+": "+simple)
			return
		}
		switch x := v.(type) {
		case Object:
			lines = append(lines, ind+okey(k)+":")
			obj(x, ind+"  ")
		case []any:
			lines = append(lines, ind+okey(k)+":")
			items(x, ind+"  ")
		default:
			c, extra := scalarCell(v, ind)
			lines = append(lines, ind+okey(k)+": "+c)
			lines = append(lines, extra...)
		}
	}
	obj = func(o Object, ind string) {
		for _, kv := range o {
			field(kv.Key, kv.Value, ind)
		}
	}
	items = func(seq []any, ind string) {
		for _, x := range seq {
			if o, ok := x.(Object); ok && len(o) > 0 && !IsUnknown(o) {
				for i, kv := range o {
					if i == 0 {
						before := len(lines)
						field(kv.Key, kv.Value, ind+"  ")
						lines[before] = ind + "- " + lines[before][len(ind)+2:]
					} else {
						field(kv.Key, kv.Value, ind+"  ")
					}
				}
				continue
			}
			if l, ok := x.([]any); ok && len(l) > 0 {
				if _, simple := simpleOf(l); !simple {
					lines = append(lines, ind+"-")
					items(l, ind+"  ")
					continue
				}
			}
			if isContainer(x) {
				if simple, ok := simpleOf(x); ok {
					lines = append(lines, ind+"- "+simple)
					continue
				}
			}
			c, extra := scalarCell(x, ind)
			lines = append(lines, ind+"- "+c)
			lines = append(lines, extra...)
		}
	}
	if o, ok := data.(Object); ok && len(o) > 0 && !(jsonValues && IsUnknown(o)) {
		obj(o, "")
	} else if l, ok := data.([]any); ok && len(l) > 0 && func() bool { _, s := simpleOf(l); return !s }() {
		items(l, "")
	} else {
		var out string
		if isContainer(data) {
			if simple, ok := simpleOf(data); ok {
				out = simple
			}
		}
		if out == "" {
			checkNums(data)
			if jsonValues {
				out = dumps(data)
			} else {
				out = inline(data)
			}
		}
		if numErr != nil {
			return "", numErr
		}
		return "= " + out, nil
	}
	if numErr != nil {
		return "", numErr
	}
	return strings.Join(lines, "\n"), nil
}

// finiteDeep tells whether every number in v is finite (JSON can write it).
func finiteDeep(v any) bool {
	switch x := v.(type) {
	case json.Number:
		_, _, err := numText(x)
		return err == nil
	case []any:
		for _, e := range x {
			if !finiteDeep(e) {
				return false
			}
		}
	case Object:
		for _, kv := range x {
			if !finiteDeep(kv.Value) {
				return false
			}
		}
	}
	return true
}

func lstripSpaces(s string) string { return strings.TrimLeft(s, " ") }

func indentSpaces(s string) int { return len(s) - len(lstripSpaces(s)) }

func lineErr(n int, msg string) error { return fErr("line " + strconv.Itoa(n) + ": " + msg) }

func headRune(s string) rune {
	r, _ := utf8.DecodeRuneInString(s)
	return r
}

func decodeObjects0(text string, jsonValues bool) (any, error) {
	lines := strings.Split(text, "\n")
	pos := 0
	valueOf := func(raw0 string, n int) (any, error) {
		raw := trim(raw0)
		if raw != "" && strings.ContainsRune("[{", headRune(raw)) && !jsonValues {
			toks, err := rawTokens(raw)
			if err != nil {
				return nil, err
			}
			raw = strings.Join(toks, "")
		}
		if jsonValues {
			if strings.HasPrefix(raw, "?") {
				var details any = Object{}
				if trim(raw[1:]) != "" {
					d, err := loads(raw[1:])
					if err != nil {
						return nil, lineErr(n, "unreadable unknown value: "+pyString(firstRunes(raw, 60))+" ("+errText(err)+")")
					}
					details = d
				}
				d, ok := details.(Object)
				if !ok {
					return nil, lineErr(n, "details of an unknown value: JSON object expected")
				}
				return UnknownValue(d), nil
			}
			if !reIBlock.MatchString(raw) {
				v, err := loads(raw)
				if err != nil {
					return nil, lineErr(n, "JSON value expected: "+pyString(firstRunes(raw, 60))+" ("+errText(err)+")")
				}
				return v, nil
			}
		}
		if raw != "" && !strings.ContainsRune("\"[{?|", headRune(raw)) {
			toks, err := rawTokens(raw)
			if err != nil {
				return nil, err
			}
			if len(toks) > 1 {
				return raw, nil
			}
		}
		if raw == "" {
			return "", nil
		}
		val, blk, err := cellIn(raw)
		if err != nil {
			return nil, err
		}
		if blk < 0 {
			return val, nil
		}
		part := make([]string, 0, blk)
		for b := 0; b < blk; b++ {
			if pos >= len(lines) {
				return nil, lineErr(n, "incomplete '|' block")
			}
			body := lstripSpaces(lines[pos])
			switch {
			case body == "|":
				part = append(part, "")
			case strings.HasPrefix(body, "| "):
				part = append(part, body[2:])
			default:
				return nil, lineErr(pos+1, "'|' block line expected")
			}
			pos++
		}
		return strings.Join(part, "\n"), nil
	}
	splitKey := func(body string, n int) (string, string, error) {
		if strings.HasPrefix(body, `"`) {
			rs := []rune(body)
			key, j, err := parseInline(rs, 0)
			ks, ok := key.(string)
			if err != nil || !ok || j >= len(rs) || rs[j] != ':' {
				return "", "", lineErr(n, "'key: value' expected")
			}
			return ks, string(rs[j+1:]), nil
		}
		m := reAKeySep.FindStringSubmatch(body)
		if m == nil || m[1] == "" || strings.ContainsRune("-\"?= \t", headRune(m[1])) {
			return "", "", lineErr(n, "'key: value' expected: "+pyString(body))
		}
		return m[1], body[len(m[0]):], nil
	}
	skipBlank := func() {
		for pos < len(lines) && trim(lines[pos]) == "" {
			pos++
		}
	}
	var block func(ind int) (any, error)
	var obj func(ind int, firstBody *string) (Object, error)
	var items func(ind int) ([]any, error)
	block = func(ind int) (any, error) {
		skipBlank()
		if pos >= len(lines) || indentSpaces(lines[pos]) != ind {
			return nil, lineErr(pos+1, "block indented by "+strconv.Itoa(ind)+" spaces expected")
		}
		if strings.HasPrefix(lstripSpaces(lines[pos]), "-") {
			return items(ind)
		}
		return obj(ind, nil)
	}
	obj = func(ind int, firstBody *string) (Object, error) {
		out := Object{}
		for {
			var body string
			var n int
			if firstBody != nil {
				body, n, firstBody = *firstBody, pos, nil
			} else {
				skipBlank()
				if pos >= len(lines) || indentSpaces(lines[pos]) < ind {
					return out, nil
				}
				if indentSpaces(lines[pos]) > ind {
					return nil, lineErr(pos+1, "unexpected indentation")
				}
				body = lines[pos][ind:]
				if strings.HasPrefix(body, "-") {
					return out, nil
				}
				pos++
				n = pos
			}
			key, rest, err := splitKey(body, n)
			if err != nil {
				return nil, err
			}
			if objHas(out, key) {
				return nil, lineErr(n, "duplicate key "+pyString(key))
			}
			var v any
			if trim(rest) != "" {
				v, err = valueOf(rest, n)
			} else {
				v, err = block(ind + 2)
			}
			if err != nil {
				return nil, err
			}
			out = append(out, KV{key, v})
		}
	}
	items = func(ind int) ([]any, error) {
		out := []any{}
		for {
			skipBlank()
			if pos >= len(lines) || indentSpaces(lines[pos]) != ind || !strings.HasPrefix(lines[pos][ind:], "-") {
				if pos < len(lines) && trim(lines[pos]) != "" && indentSpaces(lines[pos]) > ind {
					return nil, lineErr(pos+1, "unexpected indentation")
				}
				return out, nil
			}
			body := lines[pos][ind+1:]
			pos++
			n := pos
			var v any
			var err error
			switch {
			case trim(body) == "":
				v, err = block(ind + 2)
			case !strings.HasPrefix(body, " "):
				return nil, lineErr(n, "'-' followed by a space expected")
			default:
				body = body[1:]
				var looksField bool
				if strings.HasPrefix(body, `"`) {
					looksField = reAQuotedFld.MatchString(body)
				} else {
					looksField = body != "" && !strings.ContainsRune("\"[{?", headRune(body)) && reABareFld.MatchString(body)
				}
				if looksField {
					var o Object
					o, err = obj(ind+2, &body)
					v = o
				} else {
					v, err = valueOf(body, n)
				}
			}
			if err != nil {
				return nil, err
			}
			out = append(out, v)
		}
	}
	textBody := strings.Trim(text, "\n")
	if strings.HasPrefix(textBody, "= ") {
		if jsonValues {
			return valueOf(textBody[2:], 1)
		}
		v, _, err := parseInline([]rune(trim(textBody[2:])), 0)
		return v, err
	}
	if trim(textBody) == "" {
		return Object{}, nil
	}
	var result any
	var err error
	if strings.HasPrefix(lstripSpaces(textBody), "-") {
		result, err = items(0)
	} else {
		result, err = obj(0, nil)
	}
	if err != nil {
		return nil, err
	}
	skipBlank()
	if pos < len(lines) {
		return nil, lineErr(pos+1, "extra text")
	}
	return result, nil
}

func firstRunes(s string, n int) string {
	rs := []rune(s)
	if len(rs) > n {
		rs = rs[:n]
	}
	return string(rs)
}

func errText(err error) string {
	var ce *CompactError
	if errors.As(err, &ce) {
		return ce.Msg
	}
	return err.Error()
}

// EncodeObjects writes a JSON document in the "objets" form (key: value, indented), without loss.
func EncodeObjects(data any) (string, error) {
	s, err := encodeObjects0(data, false)
	return s, fWrap(err)
}

// DecodeObjects reads the "objets" form back.
func DecodeObjects(text string) (any, error) {
	v, err := decodeObjects0(text, false)
	return v, fWrap(err)
}

// EncodeStrict writes the "strict" form: the structure of "objets", each value in JSON.
func EncodeStrict(data any) (string, error) {
	s, err := encodeObjects0(data, true)
	return s, fWrap(err)
}

// DecodeStrict reads the "strict" form back (also the older name "objets_json").
func DecodeStrict(text string) (any, error) {
	v, err := decodeObjects0(text, true)
	return v, fWrap(err)
}

// ------------------------------------------------------------ choosing the form

// EstimateTokens estimates the tokens of a text, close to BPE tokenizers (the same estimate as Python).
func EstimateTokens(text string) int { return len(reAToken.FindAllStringIndex(text, -1)) }

// FormsRelations are the forms of a list of relations; FormsDocument those of any JSON document.
var (
	FormsRelations = []string{"complet", "lignes", "tableau", "symboles"}
	FormsDocument  = []string{"arbre", "arbre_n", "arbre_ids", "objets", "strict",
		"serie", "graphe", "conversation", "appels", "matrice", "mixte", "changements", "relationnel"}
)

// Reliability holds the measured (successes, trials) of each form when a model
// reads or writes: see docs/BENCHMARK_AMTHE.md.
var Reliability = map[string]map[string][2]int{
	"relations/lire":    {"lignes": {26, 48}, "symboles": {25, 48}, "complet": {22, 48}, "tableau": {18, 48}},
	"relations/ecrire":  {"complet": {24, 48}, "symboles": {21, 48}, "lignes": {17, 48}, "tableau": {15, 48}},
	"tabulaire/lire":    {"arbre_n": {108, 144}, "arbre": {99, 144}, "arbre_ids": {85, 144}},
	"tabulaire/ecrire":  {"arbre_n": {107, 120}, "arbre": {80, 120}},
	"irregulier/ecrire": {"strict": {48, 48}, "relationnel": {40, 48}, "mixte": {37, 48}, "objets": {29, 48}, "arbre_n": {25, 48}},
	"irregulier/lire":   {"arbre": {519, 525}, "arbre_n": {517, 525}},
}

func relsOf(d any) ([]Rel, error) {
	l, ok := d.([]any)
	if !ok {
		return nil, fErr("liste de relations attendue")
	}
	out := make([]Rel, len(l))
	for i, e := range l {
		o, ok := e.(Object)
		if !ok {
			return nil, fErr("chaque relation est un objet")
		}
		r := Rel{}
		for _, kv := range o {
			s, ok := kv.Value.(string)
			if !ok {
				return nil, fErr("valeur texte attendue pour " + pyString(kv.Key))
			}
			r.Set(kv.Key, s)
		}
		out[i] = r
	}
	return out, nil
}

func relsAny(rels []Rel) []any {
	out := make([]any, len(rels))
	for i, r := range rels {
		o := Object{}
		for _, k := range r.Keys() {
			v, _ := r.Get(k)
			o = append(o, KV{k, v})
		}
		out[i] = o
	}
	return out
}

func indented(counts string) func(any) (string, error) {
	return func(d any) (string, error) {
		s, err := EncodeTreeIndented(d, IndentedOptions{Counts: counts})
		return s, fWrap(err)
	}
}

func decodeRels(t string) (any, error) {
	rels, err := Decode(t)
	if err != nil {
		return nil, err
	}
	return relsAny(rels), nil
}

func decodeIndented(t string) (any, error) {
	v, err := DecodeTreeIndented(t, DecodeOptions{})
	return v, fWrap(err)
}

var autoEncoders = map[string]func(any) (string, error){
	"complet": EncodeFull,
	"lignes": func(d any) (string, error) {
		r, err := relsOf(d)
		if err != nil {
			return "", err
		}
		return Encode(r, false, nil)
	},
	"tableau": func(d any) (string, error) {
		r, err := relsOf(d)
		if err != nil {
			return "", err
		}
		return Encode(r, true, nil)
	},
	"symboles": func(d any) (string, error) {
		r, err := relsOf(d)
		if err != nil {
			return "", err
		}
		return EncodeSymbols(r, nil)
	},
	"arbre":     indented(""),
	"arbre_n":   indented("line"),
	"arbre_ids": EncodeTree,
	"objets":    EncodeObjects,
	"strict":    EncodeStrict,
	"arbre2": func(d any) (string, error) { // only if forms asks for it: a reader up to 0.2.19 does not know it
		s, err := EncodeTreeV2(d, "")
		return s, fWrap(err)
	},
}

var autoDecoders = map[string]func(string) (any, error){
	"complet":     func(t string) (any, error) { return DecodeFull(t), nil },
	"lignes":      decodeRels,
	"tableau":     decodeRels,
	"symboles":    decodeRels,
	"arbre":       decodeIndented,
	"arbre_n":     decodeIndented,
	"arbre_ids":   DecodeTree,
	"objets":      DecodeObjects,
	"strict":      DecodeStrict,
	"objets_json": DecodeStrict,
	"arbre2":      decodeIndented,
}

func init() {
	for k, f := range FormEncoders {
		autoEncoders[k] = f
	}
	for k, f := range FormDecoders {
		autoDecoders[k] = f
	}
}

var formOrder = append(append([]string{}, FormsRelations...), FormsDocument...)

func formIndex(f string) int {
	for i, x := range formOrder {
		if x == f {
			return i
		}
	}
	return len(formOrder)
}

// safely runs an encoder or decoder: a panic is a refusal, as in Python.
func safely[T any](fn func() (T, error)) (out T, err error) {
	defer func() {
		if r := recover(); r != nil {
			err = fErr("erreur interne")
		}
	}()
	return fn()
}

func roundTrips(form string, data any) (string, bool) {
	enc, ok := autoEncoders[form]
	if !ok {
		return "", false
	}
	text, err := safely(func() (string, error) { return enc(data) })
	if err != nil {
		return "", false
	}
	back, err := safely(func() (any, error) { return autoDecoders[form](text) })
	if err != nil || !pyEq(back, data) {
		return "", false
	}
	return text, true
}

func isRelations(data any) bool {
	l, ok := data.([]any)
	if !ok || len(l) == 0 {
		return false
	}
	for _, e := range l {
		o, ok := e.(Object)
		if !ok {
			return false
		}
		for _, k := range []string{"type", "subject", "object"} {
			v, _ := o.Get(k)
			if _, ok := v.(string); !ok {
				return false
			}
		}
		for _, kv := range o {
			if _, ok := kv.Value.(string); !ok {
				return false
			}
		}
	}
	return true
}

// Candidates gives {form: text} for each Amthe form that represents the data
// without loss (read back identical). forms nil: every form that fits.
func Candidates(data any, forms []string) map[string]string {
	pool := forms
	if len(pool) == 0 {
		if isRelations(data) {
			pool = formOrder
		} else {
			pool = FormsDocument
		}
	}
	out := map[string]string{}
	for _, f := range pool {
		if text, ok := roundTrips(f, data); ok {
			out[f] = text
		}
	}
	return out
}

// DataKind is the kind of data: relations, a specialised form, tabulaire or irregulier.
func DataKind(data any) string {
	if isRelations(data) {
		return "relations"
	}
	for _, form := range []string{"changements", "appels", "conversation", "serie", "graphe", "matrice"} {
		if _, ok := roundTrips(form, data); ok {
			return form
		}
	}
	t, err := safely(func() (string, error) { return EncodeTreeIndented(data, IndentedOptions{}) })
	if err != nil {
		return "irregulier"
	}
	j := EstimateTokens(pyJSON(data))
	if j != 0 && float64(j-EstimateTokens(t))/float64(j) >= 0.25 {
		return "tabulaire"
	}
	return "irregulier"
}

// FormatDetail explains a choice: the kind of data, the task, the measured
// reliability of each candidate form and its estimated tokens.
type FormatDetail struct {
	Kind        string
	Task        string
	Reliability map[string]float64
	Tokens      map[string]int
}

// ChooseFormat picks the Amthe form for this data: (form, text, detail).
// task "" (between machines): the cheapest in tokens. "lire" or "ecrire" (a
// model reads or writes): the most reliable measured, and within 2 points,
// the cheapest. forms nil: the default pool for the kind of data.
func ChooseFormat(data any, task string, forms []string) (string, string, FormatDetail, error) {
	kind := DataKind(data)
	pool := forms
	if pool == nil {
		if kind == "relations" {
			pool = append(append([]string{}, FormsRelations...), "arbre", "arbre_n")
		} else {
			pool = FormsDocument
		}
	}
	cands := Candidates(data, pool)
	if len(cands) == 0 {
		return "", "", FormatDetail{}, fErr("no AMTHE form represents this data without loss")
	}
	names := make([]string, 0, len(cands))
	for f := range cands {
		names = append(names, f)
	}
	sort.Slice(names, func(a, b int) bool { return formIndex(names[a]) < formIndex(names[b]) })
	costs := map[string]int{}
	for _, f := range names {
		costs[f] = EstimateTokens(cands[f])
	}
	cheapest := func(fs []string) string {
		best := fs[0]
		for _, f := range fs[1:] {
			if costs[f] < costs[best] || (costs[f] == costs[best] && formIndex(f) < formIndex(best)) {
				best = f
			}
		}
		return best
	}
	if task == "" {
		best := cheapest(names)
		return best, cands[best], FormatDetail{Kind: kind, Reliability: map[string]float64{}, Tokens: costs}, nil
	}
	if task != "lire" && task != "ecrire" {
		return "", "", FormatDetail{}, fErr("unknown task: " + pyString(task) + " (read or write)")
	}
	table := Reliability[kind+"/"+task]
	rates := map[string]float64{}
	var rated []string
	for _, f := range names {
		if c, ok := table[f]; ok {
			if c[1] != 0 {
				rates[f] = float64(c[0]) / float64(c[1])
			} else {
				rates[f] = 0
			}
			rated = append(rated, f)
		}
	}
	choice := names
	if len(rated) > 0 {
		top := rates[rated[0]]
		for _, f := range rated {
			if rates[f] > top {
				top = rates[f]
			}
		}
		choice = nil
		for _, f := range rated {
			if rates[f] >= top-0.02 {
				choice = append(choice, f)
			}
		}
	}
	best := cheapest(choice)
	return best, cands[best], FormatDetail{Kind: kind, Task: task, Reliability: rates, Tokens: costs}, nil
}

// EncodeAuto is polymorphic Amthe: the form ChooseFormat picks, after a "#amthe <form>" line.
func EncodeAuto(data any, task string, forms []string) (string, error) {
	form, text, _, err := ChooseFormat(data, task, forms)
	if err != nil {
		return "", err
	}
	return "#amthe " + form + "\n" + text, nil
}

// DecodeAuto reads a text written by EncodeAuto ("#amthe <form>" first).
// Without that line: an indented tree if it starts with "@", the wire format
// if it contains "RELATION [". opts applies to the indented tree.
func DecodeAuto(text string, opts DecodeOptions) (any, error) {
	// Nothing is trimmed after the header: the end of the text may be data.
	var form, body string
	if m := reAHeader.FindStringSubmatchIndex(text); m != nil {
		form, body = text[m[2]:m[3]], text[m[1]:]
	} else {
		body = trim(text)
		switch {
		case strings.HasPrefix(body, "@"):
			form = "arbre"
		case strings.Contains(body, "RELATION ["):
			form = "complet"
		default:
			return nil, fErr("unknown AMTHE form: '#amthe <form>' is missing")
		}
	}
	dec, ok := autoDecoders[form]
	if !ok {
		return nil, fErr("unknown AMTHE form: " + pyString(form))
	}
	if form == "arbre" || form == "arbre_n" || form == "arbre2" {
		return safely(func() (any, error) {
			v, err := DecodeTreeIndented(body, opts)
			return v, fWrap(err)
		})
	}
	return safely(func() (any, error) { return dec(body) })
}
