// Trees (nested data) <-> Amthe relations, the same relations and hash as the
// Python SDK (amthe_compact.tree_to_relations / relations_to_tree /
// tree_hash) and the TypeScript SDK. Each element of a list of objects
// becomes one relation marked tree=<id>; the server checks the counts
// (tree_n) and, with a source, the committed hash (tree_commit). Whole
// numbers are of type int, others num. Tested against
// sdk/typescript/test/tree_vectors.json.
package amthe

import (
	"bytes"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"math"
	"regexp"
	"sort"
	"strconv"
	"strings"
	"unicode/utf8"
)

// TreeError: a tree that cannot be sent or read back as asked.
type TreeError struct{ Msg string }

func (e *TreeError) Error() string { return e.Msg }

// KV is one member of an Object.
type KV struct {
	Key   string
	Value any
}

// Object is a JSON object with its keys in order. Tree values are nil, bool,
// json.Number (or any Go number), string, []any, Object (or map[string]any,
// read in sorted key order).
type Object []KV

// Get returns the value of a key.
func (o Object) Get(k string) (any, bool) {
	for _, kv := range o {
		if kv.Key == k {
			return kv.Value, true
		}
	}
	return nil, false
}

func (o *Object) set(k string, v any) {
	for i := range *o {
		if (*o)[i].Key == k {
			(*o)[i].Value = v
			return
		}
	}
	*o = append(*o, KV{k, v})
}

// MarshalJSON keeps the key order.
func (o Object) MarshalJSON() ([]byte, error) { return []byte(pyJSON(o)), nil }

// ParseJSON reads a JSON document, keeping object key order (Object) and
// numbers as written (json.Number).
func ParseJSON(data []byte) (any, error) {
	d := json.NewDecoder(bytes.NewReader(data))
	d.UseNumber()
	v, err := parseValue(d, 0)
	if err != nil {
		return nil, err
	}
	if d.More() {
		return nil, &TreeError{Msg: "trailing data after the JSON document"}
	}
	return v, nil
}

// MaxJSONDepth bounds the nesting of a JSON document read by ParseJSON
// (2026-12-22, red team): without it, a 10 MB body of 5,000,000 nested arrays
// overflowed the goroutine stack, a fatal error that stops the whole process.
// ParseArgs has its own, lower limit (MaxArgsDepth).
const MaxJSONDepth = 1000

func parseValue(d *json.Decoder, depth int) (any, error) {
	if depth > MaxJSONDepth {
		return nil, &TreeError{Msg: "JSON nested deeper than 1000 levels"}
	}
	t, err := d.Token()
	if err != nil {
		return nil, err
	}
	switch x := t.(type) {
	case json.Delim:
		if x == '[' {
			out := []any{}
			for d.More() {
				v, err := parseValue(d, depth+1)
				if err != nil {
					return nil, err
				}
				out = append(out, v)
			}
			_, err := d.Token()
			return out, err
		}
		out := Object{}
		for d.More() {
			k, err := d.Token()
			if err != nil {
				return nil, err
			}
			v, err := parseValue(d, depth+1)
			if err != nil {
				return nil, err
			}
			out.set(k.(string), v)
		}
		_, err := d.Token()
		return out, err
	}
	return t, nil
}

var (
	reNameOK = regexp.MustCompile(`^[A-Za-z0-9_.\-]{1,128}$`)
	reNonce  = regexp.MustCompile(`^[0-9a-f]{32,128}$`)
	reserved = map[string]bool{"type": true, "subject": true, "object": true, "modality": true, "id": true,
		"sigma": true, "tau": true, "layer": true, "weight": true, "coref_with": true}
)

// WireChunk is the longest value a relation field carries; longer values are split.
const WireChunk = 250

// normalize turns Go maps and numbers into Object and json.Number.
func normalize(v any) (any, error) {
	switch x := v.(type) {
	case nil, bool, string, json.Number:
		return x, nil
	case Object:
		out := make(Object, len(x))
		for i, kv := range x {
			n, err := normalize(kv.Value)
			if err != nil {
				return nil, err
			}
			out[i] = KV{kv.Key, n}
		}
		return out, nil
	case map[string]any:
		keys := make([]string, 0, len(x))
		for k := range x {
			keys = append(keys, k)
		}
		sort.Strings(keys)
		out := Object{}
		for _, k := range keys {
			n, err := normalize(x[k])
			if err != nil {
				return nil, err
			}
			out = append(out, KV{k, n})
		}
		return out, nil
	case []any:
		out := make([]any, len(x))
		for i, e := range x {
			n, err := normalize(e)
			if err != nil {
				return nil, err
			}
			out[i] = n
		}
		return out, nil
	case int:
		return json.Number(strconv.Itoa(x)), nil
	case int64:
		return json.Number(strconv.FormatInt(x, 10)), nil
	case float64:
		if math.IsInf(x, 0) || math.IsNaN(x) {
			return nil, &TreeError{Msg: "number not representable in JSON"}
		}
		return json.Number(pyFloat(x)), nil
	case []Object:
		out := make([]any, len(x))
		for i, e := range x {
			n, err := normalize(e)
			if err != nil {
				return nil, err
			}
			out[i] = n
		}
		return out, nil
	}
	return nil, &TreeError{Msg: "value not representable in JSON"}
}

// numText gives a number as Python writes it, and whether it is an int.
func numText(n json.Number) (string, bool, error) {
	s := string(n)
	if !strings.ContainsAny(s, ".eE") {
		i := strings.TrimLeft(strings.TrimPrefix(s, "-"), "0")
		if i == "" {
			i = "0"
		}
		if strings.HasPrefix(s, "-") && i != "0" {
			i = "-" + i
		}
		return i, true, nil
	}
	f, err := strconv.ParseFloat(s, 64)
	if err != nil || math.IsInf(f, 0) {
		return "", false, &TreeError{Msg: "number not representable in JSON: " + s}
	}
	return pyFloat(f), false, nil
}

// pyFloat writes a float as Python's repr().
func pyFloat(f float64) string {
	if f == 0 {
		if math.Signbit(f) {
			return "-0.0"
		}
		return "0.0"
	}
	e := strconv.FormatFloat(f, 'e', -1, 64) // -d.ddde±XX
	neg := strings.HasPrefix(e, "-")
	e = strings.TrimPrefix(e, "-")
	mant, expS, _ := strings.Cut(e, "e")
	exp, _ := strconv.Atoi(expS)
	digits := strings.Replace(mant, ".", "", 1)
	var out string
	if exp >= -4 && exp < 16 {
		if exp >= 0 {
			if len(digits) <= exp+1 {
				out = digits + strings.Repeat("0", exp+1-len(digits)) + ".0"
			} else {
				out = digits[:exp+1] + "." + digits[exp+1:]
			}
		} else {
			out = "0." + strings.Repeat("0", -exp-1) + digits
		}
	} else {
		m := digits[:1]
		if len(digits) > 1 {
			m += "." + digits[1:]
		}
		sign := "+"
		if exp < 0 {
			sign, exp = "-", -exp
		}
		es := strconv.Itoa(exp)
		if len(es) < 2 {
			es = "0" + es
		}
		out = m + "e" + sign + es
	}
	if neg {
		out = "-" + out
	}
	return out
}

// pyJSON is json.dumps(v, ensure_ascii=False, separators=(",", ":")).
func pyJSON(v any) string {
	var b strings.Builder
	writePyJSON(&b, v)
	return b.String()
}

func writePyJSON(b *strings.Builder, v any) {
	switch x := v.(type) {
	case nil:
		b.WriteString("null")
	case bool:
		if x {
			b.WriteString("true")
		} else {
			b.WriteString("false")
		}
	case json.Number:
		s, _, _ := numText(x)
		b.WriteString(s)
	case string:
		b.WriteString(pyString(x))
	case []any:
		b.WriteByte('[')
		for i, e := range x {
			if i > 0 {
				b.WriteByte(',')
			}
			writePyJSON(b, e)
		}
		b.WriteByte(']')
	case Object:
		b.WriteByte('{')
		for i, kv := range x {
			if i > 0 {
				b.WriteByte(',')
			}
			b.WriteString(pyString(kv.Key))
			b.WriteByte(':')
			writePyJSON(b, kv.Value)
		}
		b.WriteByte('}')
	}
}

func pyString(s string) string {
	var b strings.Builder
	b.WriteByte('"')
	for _, r := range s {
		switch r {
		case '"':
			b.WriteString(`\"`)
		case '\\':
			b.WriteString(`\\`)
		case '\n':
			b.WriteString(`\n`)
		case '\r':
			b.WriteString(`\r`)
		case '\t':
			b.WriteString(`\t`)
		case '\b':
			b.WriteString(`\b`)
		case '\f':
			b.WriteString(`\f`)
		default:
			if r < 0x20 {
				b.WriteString(`\u00`)
				b.WriteString(hex.EncodeToString([]byte{byte(r)}))
			} else {
				b.WriteRune(r)
			}
		}
	}
	b.WriteByte('"')
	return b.String()
}

func isObjList(v any) ([]Object, bool) {
	l, ok := v.([]any)
	if !ok || len(l) == 0 {
		return nil, false
	}
	out := make([]Object, len(l))
	for i, e := range l {
		o, ok := e.(Object)
		if !ok {
			return nil, false
		}
		out[i] = o
	}
	return out, true
}

func fieldName(k string) (string, error) {
	if !reNameOK.MatchString(k) {
		return "", &TreeError{Msg: "field name not transmissible to the server: " + jsq(k)}
	}
	if reserved[k] || strings.HasPrefix(k, "f_") || strings.HasPrefix(k, "tree") {
		return "f_" + k, nil
	}
	return k, nil
}

var reWireQuote = regexp.MustCompile(`["\[\]\n\r\\]`)

func wireValue(v any) (string, string, error) {
	switch x := v.(type) {
	case nil:
		return "", "null", nil
	case bool:
		if x {
			return "true", "bool", nil
		}
		return "false", "bool", nil
	case json.Number:
		s, isInt, err := numText(x)
		if err != nil {
			return "", "", err
		}
		if isInt {
			return s, "int", nil
		}
		return s, "num", nil
	case string:
		if !reWireQuote.MatchString(x) {
			return x, "", nil
		}
	}
	return base64.RawURLEncoding.EncodeToString([]byte(pyJSON(v))), "json", nil
}

func putWire(rel *Rel, types *[]string, name string, v any) error {
	out, t0, err := wireValue(v)
	if err != nil {
		return err
	}
	var parts []string
	rs := []rune(out)
	for i := 0; i < len(rs); i += WireChunk {
		end := i + WireChunk
		if end > len(rs) {
			end = len(rs)
		}
		parts = append(parts, string(rs[i:end]))
	}
	if len(parts) == 0 {
		parts = []string{""}
	}
	rel.Set(name, parts[0])
	for i, p := range parts[1:] {
		rel.Set("tree_c"+strconv.Itoa(i+1)+"_"+name, p)
	}
	t := t0
	if len(parts) > 1 {
		if t == "" {
			t = "str"
		}
		t += "/" + strconv.Itoa(len(parts))
	}
	if t != "" {
		*types = append(*types, name+":"+t)
	}
	return nil
}

func putTypes(rel *Rel, types []string) {
	var chunks []string
	cur := ""
	for _, t := range types {
		if cur != "" && utf8.RuneCountInString(cur)+1+utf8.RuneCountInString(t) > WireChunk {
			chunks = append(chunks, cur)
			cur = t
		} else if cur != "" {
			cur += " " + t
		} else {
			cur = t
		}
	}
	if cur != "" {
		chunks = append(chunks, cur)
	}
	for i, c := range chunks {
		if i == 0 {
			rel.Set("tree_types", c)
		} else {
			rel.Set("tree_t"+strconv.Itoa(i), c)
		}
	}
}

// TreeOptions: an optional source (the agent whose committed hash the
// server checks) and nonce (32 to 128 hex digits).
type TreeOptions struct {
	Source string
	Nonce  string
}

// TreeToRelations turns a JSON document into relations marked tree=<treeID>.
func TreeToRelations(data any, treeID string, opts TreeOptions) ([]Rel, error) {
	if !reNameOK.MatchString(treeID) {
		return nil, &TreeError{Msg: "invalid tree id: " + treeID}
	}
	data, err := normalize(data)
	if err != nil {
		return nil, err
	}
	var rels []Rel
	seen := map[string]bool{}
	type list struct {
		key  string
		objs []Object
	}
	var lists []list
	extra := Object{}
	var kind string
	if objs, ok := isObjList(data); ok {
		kind = "list"
		lists = []list{{"_", objs}}
	} else if o, ok := data.(Object); ok {
		for _, kv := range o {
			if objs, ok := isObjList(kv.Value); ok && reNameOK.MatchString(kv.Key) {
				lists = append(lists, list{kv.Key, objs})
			} else {
				extra.set(kv.Key, kv.Value)
			}
		}
		kind = "tables"
		if len(extra) > 0 {
			kind = "fields"
		}
	} else {
		kind = "value"
		extra = Object{{"v", data}}
	}
	root := NewRel("type", "tree_root", "subject", "tree_root", "object", "-", "tree", treeID, "tree_kind", kind)
	if opts.Source != "" {
		if !reNameOK.MatchString(opts.Source) {
			return nil, &TreeError{Msg: "invalid source name: " + opts.Source}
		}
		root.Set("tree_source", opts.Source)
	}
	if opts.Nonce != "" {
		if !reNonce.MatchString(opts.Nonce) {
			return nil, &TreeError{Msg: "nonce: 32 to 128 hex digits"}
		}
		root.Set("tree_nonce", opts.Nonce)
	}
	var rootTypes []string
	for _, kv := range extra {
		name, err := fieldName(kv.Key)
		if err != nil {
			return nil, err
		}
		if err := putWire(&root, &rootTypes, name, kv.Value); err != nil {
			return nil, err
		}
	}
	if len(rootTypes) > 0 {
		putTypes(&root, rootTypes)
	}
	total := 0
	for _, l := range lists {
		total += len(l.objs)
	}
	root.Set("tree_n", strconv.Itoa(total))
	rels = append(rels, root)

	var walk func(key string, objs []Object, parent string) error
	walk = func(key string, objs []Object, parent string) error {
		if !reNameOK.MatchString(key) {
			return &TreeError{Msg: "list name not transmissible: " + key}
		}
		for i, o := range objs {
			idv, _ := o.Get("id")
			ids, own := idv.(string)
			own = own && ids != "" && !strings.Contains(ids, ".")
			oid := key + "." + strconv.Itoa(i)
			if own {
				oid = ids
			} else if parent != "-" {
				oid = parent + "." + strconv.Itoa(i)
			}
			if seen[oid] {
				return &TreeError{Msg: "duplicate id in the tree: " + oid}
			}
			seen[oid] = true
			rel := NewRel("type", key, "subject", oid, "object", parent, "tree", treeID)
			if own {
				rel.Set("tree_id", "1")
			}
			var types []string
			var kids []list
			for _, kv := range o {
				if own && kv.Key == "id" {
					continue
				}
				if objs, ok := isObjList(kv.Value); ok {
					kids = append(kids, list{kv.Key, objs})
					continue
				}
				name, err := fieldName(kv.Key)
				if err != nil {
					return err
				}
				if err := putWire(&rel, &types, name, kv.Value); err != nil {
					return err
				}
			}
			if len(types) > 0 {
				putTypes(&rel, types)
			}
			if len(kids) > 0 {
				n := 0
				for _, k := range kids {
					n += len(k.objs)
				}
				rel.Set("tree_n", strconv.Itoa(n))
			}
			rels = append(rels, rel)
			for _, k := range kids {
				if err := walk(k.key, k.objs, oid); err != nil {
					return err
				}
			}
		}
		return nil
	}
	for _, l := range lists {
		if err := walk(l.key, l.objs, "-"); err != nil {
			return nil, err
		}
	}
	return rels, nil
}

var treeSkip = map[string]bool{"type": true, "subject": true, "object": true, "tree": true, "tree_id": true,
	"tree_types": true, "tree_kind": true, "tree_n": true, "tree_source": true, "tree_nonce": true, "block": true}

func treeFromWire(v, t string) (any, error) {
	switch t {
	case "json":
		raw, err := base64.RawURLEncoding.DecodeString(strings.TrimRight(v, "="))
		if err != nil {
			return nil, &TreeError{Msg: "unreadable json value"}
		}
		return ParseJSON(raw)
	case "null":
		return nil, nil
	case "bool":
		return v == "true", nil
	case "int", "num":
		return json.Number(v), nil
	}
	return v, nil
}

func getWire(r Rel, name, t string) (any, error) {
	v := r.v(name)
	if strings.Contains(t, "/") {
		base, nS, _ := strings.Cut(t, "/")
		n, _ := strconv.Atoi(nS)
		for i := 1; i < n; i++ {
			part, ok := r.Get("tree_c" + strconv.Itoa(i) + "_" + name)
			if !ok {
				return nil, &TreeError{Msg: "incomplete long value: " + name + " (" + nS + " parts announced)"}
			}
			v += part
		}
		t = base
		if base == "str" {
			t = ""
		}
	}
	return treeFromWire(v, t)
}

// RelationsToTree is the inverse of TreeToRelations (relations in the order
// they were sent); it checks the tree_n counts. treeID "" takes them all.
func RelationsToTree(rels []Rel, treeID string) (any, error) {
	var mine []Rel
	for _, r := range rels {
		if treeID == "" || r.v("tree") == treeID {
			mine = append(mine, r)
		}
	}
	nodes := map[string]*Object{}
	root := Object{}
	kind := ""
	extra := &Object{}
	appendTo := func(o *Object, key string, child *Object) {
		cur, _ := o.Get(key)
		l, _ := cur.([]any)
		o.set(key, append(l, child))
	}
	for _, r := range mine {
		all := []string{r.v("tree_types")}
		for i := 1; ; i++ {
			t, ok := r.Get("tree_t" + strconv.Itoa(i))
			if !ok {
				break
			}
			all = append(all, t)
		}
		types := map[string]string{}
		for _, t := range fields(strings.Join(all, " ")) {
			if j := strings.Index(t, ":"); j > 0 {
				types[t[:j]] = t[j+1:]
			}
		}
		o := &Object{}
		if r.v("tree_id") == "1" {
			o.set("id", r.v("subject"))
		}
		for _, k := range r.keys {
			if treeSkip[k] || strings.HasPrefix(k, "tree_c") || strings.HasPrefix(k, "tree_t") {
				continue
			}
			v, err := getWire(r, k, types[k])
			if err != nil {
				return nil, err
			}
			o.set(strings.TrimPrefix(k, "f_"), v)
		}
		if r.v("tree_kind") != "" {
			kind = r.v("tree_kind")
			extra = o
			continue
		}
		nodes[r.v("subject")] = o
		if r.v("object") == "-" {
			appendTo(&root, r.v("type"), o)
		} else if p, ok := nodes[r.v("object")]; ok {
			appendTo(p, r.v("type"), o)
		} else {
			return nil, &TreeError{Msg: "unknown parent " + r.v("object") + " for " + r.v("subject")}
		}
	}
	kids := map[string]int{}
	for _, r := range mine {
		if r.v("tree_kind") == "" {
			kids[r.v("object")]++
		}
	}
	for _, r := range mine {
		n, ok := r.Get("tree_n")
		if !ok {
			continue
		}
		at := r.v("subject")
		if r.v("tree_kind") != "" {
			at = "-"
		}
		if strconv.Itoa(kids[at]) != n {
			return nil, &TreeError{Msg: "incomplete tree: " + r.v("subject") + " announces " + n + " child(ren), " + strconv.Itoa(kids[at]) + " read"}
		}
	}
	switch kind {
	case "value":
		v, _ := extra.Get("v")
		return deref(v), nil
	case "list":
		v, ok := root.Get("_")
		if !ok {
			return []any{}, nil
		}
		return deref(v), nil
	}
	out := Object{}
	for _, kv := range *extra {
		out.set(kv.Key, kv.Value)
	}
	for _, kv := range root {
		out.set(kv.Key, kv.Value)
	}
	return deref(out), nil
}

// deref replaces the *Object used while building by Object values.
func deref(v any) any {
	switch x := v.(type) {
	case *Object:
		return deref(*x)
	case Object:
		out := make(Object, len(x))
		for i, kv := range x {
			out[i] = KV{kv.Key, deref(kv.Value)}
		}
		return out
	case []any:
		out := make([]any, len(x))
		for i, e := range x {
			out[i] = deref(e)
		}
		return out
	}
	return v
}

// TreeHash is the canonical hash of a tree's relations
// (amthe_compact.tree_hash, tree_check::canonical_hash on the server).
func TreeHash(rels []Rel, treeID string) string {
	var lines []string
	for _, r := range rels {
		if r.v("tree") != treeID {
			continue
		}
		var keys []string
		for _, k := range r.keys {
			if k != "block" {
				keys = append(keys, k)
			}
		}
		sort.Slice(keys, func(i, j int) bool { return codepointLess(keys[i], keys[j]) })
		parts := make([]string, len(keys))
		for i, k := range keys {
			parts[i] = k + "=" + r.vals[k]
		}
		lines = append(lines, strings.Join(parts, "\x1f"))
	}
	sum := sha256.Sum256([]byte(strings.Join(lines, "\x1e")))
	return "sha256:" + hex.EncodeToString(sum[:])
}

// codepointLess: Go compares UTF-8 bytes, which orders as code points do.
func codepointLess(a, b string) bool { return a < b }
