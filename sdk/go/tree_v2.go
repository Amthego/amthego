// The Amthe tree, version 2 (2027-01-02): a JSON document in far fewer tokens,
// without loss. Same text, same reading, same refusals and same guide as the
// Python SDK (amthe_tree2), tested against
// conformance/tree_v2/vectors.json. Rules: docs/AMTHE_TREE_V2_SPEC_EN.md.
// Values are the tree values of tree.go: Object, []any, json.Number, string,
// bool, nil.
package amthe

import (
	"encoding/json"
	"fmt"
	"regexp"
	"sort"
	"strconv"
	"strings"
	"unicode/utf8"
)

// TreeV2Levels are the levels of EncodeTreeV2: three cells at most, then every field named on its line, and a list on the
// line of its parent (names, for small models); every useful column, and one table per child list (columns, the default);
// common beginnings and ends too, date=2026-01-{}T00:00:00Z (max, the fewest tokens). In the header: common values (not at
// names), and fields made of other fields, url=https://x.io/{id}.
var TreeV2Levels = []string{"names", "columns", "max"}

const (
	v2MaxExpanded = 50_000_000 // characters the rules of a text may produce
	v2MaxRefs     = 8          // references in a template
	v2MaxDepth    = 100        // levels of nesting
	v2MaxDigits   = 4300       // digits of an integer (the limit of Python)
	v2Few         = 3          // cells of a line at the level "names"
)

// v2Mark is a value that is not there.
type v2Mark int

const (
	v2Miss v2Mark = iota // missing field
	v2Kid                // value written on the lines below
)

// v2Fail stops the writing or the reading; v2Catch turns it into an error.
func v2Fail(format string, args ...any) { panic(v2Err(format, args...)) }

func v2Err(format string, args ...any) *TreeIndentedError {
	return &TreeIndentedError{Msg: fmt.Sprintf(format, args...)}
}

func v2Catch(err *error) {
	if r := recover(); r != nil {
		e, ok := r.(*TreeIndentedError)
		if !ok {
			panic(r)
		}
		*err = e
	}
}

// --- text ------------------------------------------------------------------

const (
	v2Space = " \t\r" // separates words; \n ends a line
	v2Stop  = v2Space + `"[]{}^=,:>.`
	// Spaces and control characters: never bare.
	v2Gap = `\x00-\x20\x7f-\xa0\x{1680}\x{2000}-\x{200a}\x{2028}\x{2029}\x{202f}\x{205f}\x{3000}\x{feff}`
)

var (
	v2Words    = map[string]bool{"": true, "-": true, ".": true, "?": true, "null": true, "true": true, "false": true}
	v2Escape   = strings.NewReplacer("{", "{{", "}", "}}")
	reV2Num    = regexp.MustCompile(`^-?(0|[1-9][0-9]*)(\.[0-9]+)?([eE][+-]?[0-9]+)?$`)
	reV2Like   = regexp.MustCompile(`^[+-]?([0-9]+(\.[0-9]*)?|\.[0-9]+)([eE][+-]?[0-9]+)?$`)
	reV2IntKey = regexp.MustCompile(`^(0|-?[1-9][0-9]{0,14})$`)
	reV2Count  = regexp.MustCompile(`^[0-9]{0,15}$`)
	reV2Name   = regexp.MustCompile(`[` + v2Gap + `"\[\]{}^=,:>.]|^@`)    // never bare in a name
	reV2Cell   = regexp.MustCompile(`[` + v2Gap + `"]|^[\[{@]|[=?][\[{]`) // never bare in a cell
	reV2In     = regexp.MustCompile(`[` + v2Gap + `"\[\]{},]`)            // never bare in brackets
	reV2Rule   = regexp.MustCompile(`[` + v2Gap + `"]|^[\[?]|\{\{|\}\}`)  // never bare in a rule
	reV2Named  = regexp.MustCompile(`^[^` + v2Gap + `"\[\]{}^=,:>]+=`)    // "name=..."
	reV2Quoted = regexp.MustCompile(`"(?:[^"\\]|\\.)*"`)                  // for the guide
	reV2Gone   = regexp.MustCompile(`(^|[ ={])-($|[ }])`)                 // for the guide
	reV2Extra  = regexp.MustCompile(`(?:^| )([^ {}=]+)=`)                 // for the guide
	reV2Unk    = regexp.MustCompile(`(^|[ =[{])\?($|[\] }{])`)            // for the guide
)

func v2Alpha(c byte) bool { return c|0x20 >= 'a' && c|0x20 <= 'z' }
func v2Digit(c byte) bool { return c >= '0' && c <= '9' }

// v2Cost is the estimated number of tokens: the matches of
// " ?[A-Za-z]+| ?[0-9]{1,3}|[^ A-Za-z0-9]+| +".
func v2Cost(s string) int {
	n := 0
	for i := 0; i < len(s); n++ {
		j := i
		if s[j] == ' ' {
			j++
		}
		switch {
		case j < len(s) && v2Alpha(s[j]):
			for j < len(s) && v2Alpha(s[j]) {
				j++
			}
		case j < len(s) && v2Digit(s[j]):
			for k := 0; k < 3 && j < len(s) && v2Digit(s[j]); k++ {
				j++
			}
		case j > i:
			for j < len(s) && s[j] == ' ' {
				j++
			}
		default:
			for j < len(s) && s[j] != ' ' && !v2Alpha(s[j]) && !v2Digit(s[j]) {
				j++
			}
		}
		i = j
	}
	return n
}

// v2Show quotes the beginning of a text, for an error message.
func v2Show(s string) string {
	n := 0
	for i := range s {
		if n == 80 {
			s = s[:i]
			break
		}
		n++
	}
	return pyString(s)
}

func v2Name(k string) string {
	if v2Words[k] || reV2Name.MatchString(k) {
		return pyString(k)
	}
	return k
}

// v2Path writes a path, "a.b"; it is also its key in the maps below.
func v2Path(p []string) string {
	names := make([]string, len(p))
	for i, k := range p {
		names[i] = v2Name(k)
	}
	return strings.Join(names, ".")
}

var reV2End = regexp.MustCompile("^end[^.]*")

// v2Title is the name of a table at the start of a line, in quotes if it begins like @end: a text cut there would look whole.
func v2Title(p []string) string {
	return reV2End.ReplaceAllString(v2Path(p), `"$0"`)
}

// v2Inline writes a value in brackets: [a b c], {name=value name2=value2}, ?{...}.
func v2Inline(v any) string {
	if s, ok := scalarOut(v); ok {
		return s
	}
	switch x := v.(type) {
	case []any:
		parts := make([]string, len(x))
		for i, e := range x {
			parts[i] = v2Inline(e)
		}
		return "[" + strings.Join(parts, " ") + "]"
	case Object:
		head := ""
		if IsUnknown(x) {
			head, x = "?", x[0].Value.(Object)
			if len(x) == 0 {
				return head
			}
		}
		parts := make([]string, len(x))
		for i, kv := range x {
			parts[i] = v2Name(kv.Key) + "=" + v2Inline(kv.Value)
		}
		return head + "{" + strings.Join(parts, " ") + "}"
	}
	s := v.(string)
	if v2Words[s] || s[0] == '?' || reV2Like.MatchString(s) || reV2In.MatchString(s) {
		return pyString(s)
	}
	return s
}

// v2Bare tells whether a text can be a cell without quotes.
func v2Bare(s string, inside bool) bool {
	return !(v2Words[s] || reV2Cell.MatchString(s) || reV2Named.MatchString(s) || inside && reV2In.MatchString(s))
}

func v2Cell(v any, inside bool) string {
	s, ok := v.(string)
	if !ok {
		return v2Inline(v)
	}
	if v2Bare(s, inside) && !reV2Like.MatchString(s) {
		return s
	}
	return pyString(s)
}

// v2Word writes a cell that is always read as text (a key, the variable part of a text): 007 stays bare.
func v2Word(s string, inside bool) string {
	if v2Bare(s, inside) {
		return s
	}
	return pyString(s)
}

// v2RuleText writes the text of a rule "name=text", bare if possible.
func v2RuleText(t string) string {
	if v2Words[t] || reV2Rule.MatchString(t) || reV2Like.MatchString(t) {
		return pyString(t)
	}
	return t
}

// v2Text is the text of a value a template cites: a text, or a number as it is written.
func v2Text(v any) (string, bool) {
	switch x := v.(type) {
	case string:
		return x, true
	case json.Number:
		return scalarOut(x)
	}
	return "", false
}

// v2KeyValue is the value of {key} alone: an integer if the key is one, the key otherwise.
func v2KeyValue(k string) any {
	if reV2IntKey.MatchString(k) {
		return json.Number(k)
	}
	return k
}

// --- shape of the data -----------------------------------------------------

func v2Deeper(depth int) int {
	if depth >= v2MaxDepth {
		v2Fail("nested deeper than %d levels", v2MaxDepth)
	}
	return depth + 1
}

// v2Check refuses data nested too deep, or a number JSON cannot hold.
func v2Check(v any, depth int) {
	switch x := v.(type) {
	case []any:
		v2Deeper(depth)
		for _, e := range x {
			v2Check(e, depth+1)
		}
	case Object:
		v2Deeper(depth)
		for _, kv := range x {
			v2Check(kv.Value, depth+1)
		}
	case json.Number:
		if !v2Fits(x) {
			v2Fail("value JSON cannot represent: %s", v2Show(string(x)))
		}
	}
}

// v2Fits tells whether every SDK with exact integers can hold the number.
func v2Fits(n json.Number) bool {
	s, whole, err := numText(n)
	return err == nil && (!whole || len(strings.TrimPrefix(s, "-")) <= v2MaxDigits)
}

func v2Rows(v any) ([]Object, bool) {
	rows, ok := isObjList(v)
	for _, o := range rows {
		ok = ok && !IsUnknown(o)
	}
	return rows, ok
}

func v2Filled(v any) (Object, bool) {
	o, ok := v.(Object)
	return o, ok && len(o) > 0 && !IsUnknown(o)
}

// v2Alike tells whether the objects share most (70 %) of their fields.
func v2Alike(objs []Object) bool {
	names := map[string]bool{}
	n := 0
	for _, o := range objs {
		n += len(o)
		for _, kv := range o {
			names[kv.Key] = true
		}
	}
	return 10*n >= 7*len(names)*len(objs)
}

// v2Kind says what is written as a table: "list", a list of objects; "map", an object of similar objects; "lists", an
// object of lists of similar objects; "" otherwise.
func v2Kind(v any) string {
	if _, ok := v2Rows(v); ok {
		return "list"
	}
	o, ok := v2Filled(v)
	if !ok {
		return ""
	}
	objs, flat, lists := []Object{}, []Object{}, 0
	for _, kv := range o {
		if x, ok := v2Filled(kv.Value); ok {
			objs = append(objs, x)
		} else if x, ok := v2Rows(kv.Value); ok {
			flat = append(flat, x...)
			lists++
		}
	}
	if len(o) > 2 && len(objs) == len(o) && v2Alike(objs) {
		return "map"
	}
	if len(o) > 1 && lists == len(o) {
		names := map[string]bool{}
		for _, x := range flat {
			if _, ok := v2Filled(x); !ok {
				return ""
			}
			for _, kv := range x {
				names[kv.Key] = true
			}
		}
		if len(flat) < len(o)*len(names) && v2Alike(flat) {
			return "lists"
		}
	}
	return ""
}

// v2Same is the equality of JSON values: 1, 1.0 and true are three different values, 0.0 and -0.0 two.
func v2Same(a, b any) bool {
	switch x := a.(type) {
	case []any:
		y, ok := b.([]any)
		if !ok || len(x) != len(y) {
			return false
		}
		for i := range x {
			if !v2Same(x[i], y[i]) {
				return false
			}
		}
		return true
	case Object:
		y, ok := b.(Object)
		if !ok || len(x) != len(y) {
			return false
		}
		for i, kv := range x {
			v := y[i].Value
			if y[i].Key != kv.Key {
				if v, ok = y.Get(kv.Key); !ok {
					return false
				}
			}
			if !v2Same(kv.Value, v) {
				return false
			}
		}
		return true
	case json.Number:
		y, ok := b.(json.Number)
		if !ok {
			return false
		}
		s, _ := scalarOut(x)
		t, _ := scalarOut(y)
		return x == y || s == t
	}
	switch b.(type) {
	case []any, Object:
		return false
	}
	return a == b
}

// --- tables ----------------------------------------------------------------

// v2Table: rows are objects; keys, their keys (in a map); ups, the numbers of their parent rows; parents, the parent
// tables (nil: the root); count, the number of keys; whole: each row says everything, nothing in the header.
type v2Table struct {
	path    []string
	kind    string
	rows    []Object
	keys    []string
	ups     []int
	parents []*v2Table
	kids    []*v2Table
	count   int
	cols    *v2Cols
	solid   []*v2Col
	refs    []*v2Ref
	whole   bool
}

type v2Tables struct {
	list []*v2Table
	at   map[string]*v2Table
}

type v2Placed struct {
	depth, row int
	t, up      *v2Table
}

func v2Join(path []string, k string) []string {
	return append(path[:len(path):len(path)], k)
}

// v2Kids gives the child lists of an object, in the order of its fields.
func v2Kids(o Object, path []string, yield func(path []string, v any, kind string)) {
	for _, kv := range o {
		if kind := v2Kind(kv.Value); kind != "" {
			yield(v2Join(path, kv.Key), kv.Value, kind)
		} else if x, ok := v2Filled(kv.Value); ok {
			v2Kids(x, v2Join(path, kv.Key), yield)
		}
	}
}

// v2Gather gives the tables of a section, and all its rows in order. At the level "names" there is no child table: a
// small model reads a list better on the line of its parent, and that line then says everything
// (docs/BENCHMARK_ARBRE_V2.md).
func v2Gather(root []string, value any, kind string, level int) (*v2Tables, []v2Placed) {
	tabs, order := &v2Tables{at: map[string]*v2Table{}}, []v2Placed{}
	var add func(path []string, v any, kind string, up *v2Table, at, depth int)
	add = func(path []string, v any, kind string, up *v2Table, at, depth int) {
		id := v2Path(path)
		t := tabs.at[id]
		if t == nil {
			t = &v2Table{path: path, kind: kind}
			tabs.at[id], tabs.list = t, append(tabs.list, t)
		}
		if t.kind != kind {
			return // stays inline in its parent
		}
		known := false
		for _, p := range t.parents {
			known = known || p == up
		}
		if !known {
			t.parents = append(t.parents, up)
			if up != nil {
				up.kids = append(up.kids, t)
			}
		}
		one := func(key string, o Object) {
			i := len(t.rows)
			t.rows, t.keys, t.ups = append(t.rows, o), append(t.keys, key), append(t.ups, at)
			order = append(order, v2Placed{depth, i, t, up})
			v2Kids(o, nil, func(p []string, x any, k string) {
				if level > 0 {
					add(p, x, k, t, i, depth+1)
				} else {
					t.whole = true
				}
			})
		}
		if kind == "list" {
			for _, o := range v.([]any) {
				one("", o.(Object))
			}
			return
		}
		t.count += len(v.(Object))
		for _, kv := range v.(Object) {
			if kind == "map" {
				one(kv.Key, kv.Value.(Object))
				continue
			}
			for _, o := range kv.Value.([]any) {
				one(kv.Key, o.(Object))
			}
		}
	}
	add(root, value, kind, nil, 0, 0)
	return tabs, order
}

// v2Strip gives a value without its child lists; v2Miss for an object that held nothing else.
func v2Strip(v any, path []string, tabs *v2Tables) any {
	if kind := v2Kind(v); kind != "" {
		if t := tabs.at[v2Path(path)]; t != nil && t.kind == kind {
			return v2Kid
		}
		return v
	}
	o, ok := v2Filled(v)
	if !ok {
		return v
	}
	out := Object{}
	for _, kv := range o {
		if x := v2Strip(kv.Value, v2Join(path, kv.Key), tabs); x != any(v2Kid) && x != any(v2Miss) {
			out = append(out, KV{kv.Key, x})
		}
	}
	if len(out) == 0 {
		return v2Miss
	}
	return out
}

// --- columns ---------------------------------------------------------------

// v2ByRow holds values by row number, in the order of the rows.
type v2ByRow[T any] struct {
	rows []int
	at   map[int]T
}

func (b *v2ByRow[T]) set(i int, v T) {
	if b.at == nil {
		b.at = map[int]T{}
	}
	b.rows = append(b.rows, i)
	b.at[i] = v
}

func (b *v2ByRow[T]) has(i int) bool { _, ok := b.at[i]; return ok }

// v2Col is a field of a table. vals: its values; alive: the rows where its object exists; cells: the text of its cell.
// An object written in columns has its fields in kids. mode:
//
//	opt   name=value, on the line            def   common value, in the header
//	pos   a cell                             tpl   template made of other values, in the header
//	part  a cell, the variable part of a text whose beginning and end are in the header
//	in    inside an object written inline
type v2Col struct {
	path     []string
	id, name string
	alive    *v2ByRow[Object]
	vals     v2ByRow[any]
	cells    v2ByRow[string]
	kids     *v2Cols // nil: not an object written in columns
	solid    []*v2Col
	mode     string
	rule     *string
	want     v2ByRow[any]
	price    int
	cited    bool
}

type v2Cols struct {
	list []*v2Col
	at   map[string]*v2Col
}

func (c *v2Col) cell() bool { return c.mode == "pos" || c.mode == "part" }

// v2Fields gives the fields of a series of objects. An object present in at least half of the rows, with nearly always
// the same fields, is written in columns.
func v2Fields(objs *v2ByRow[Object], path []string, tabs *v2Tables, flat *[]*v2Col) *v2Cols {
	cols := &v2Cols{at: map[string]*v2Col{}}
	for _, i := range objs.rows {
		for _, kv := range objs.at[i] {
			c := cols.at[kv.Key]
			if c == nil {
				p := v2Join(path, kv.Key)
				c = &v2Col{path: p, id: v2Path(p), name: v2Name(kv.Key), alive: objs}
				cols.at[kv.Key], cols.list = c, append(cols.list, c)
			}
			c.vals.set(i, kv.Value)
		}
	}
	for _, c := range cols.list {
		subs, list, whole := &v2ByRow[Object]{}, []Object{}, true
		for _, i := range c.vals.rows {
			if o, ok := v2Filled(c.vals.at[i]); ok {
				subs.set(i, o)
				list = append(list, o)
			} else if c.vals.at[i] != nil {
				whole = false
			}
		}
		whole = whole && len(objs.rows) > 1 && 2*len(list) >= len(objs.rows)
		for k := 0; whole && k < len(list); k++ {
			whole = v2Kind(list[k]) == ""
		}
		if whole && v2Alike(list) {
			c.kids = v2Fields(subs, c.path, tabs, flat)
		} else {
			v2Leaf(c, tabs)
			*flat = append(*flat, c)
		}
	}
	return cols
}

func v2Leaf(c *v2Col, tabs *v2Tables) {
	old := c.vals
	c.kids, c.vals = nil, v2ByRow[any]{}
	for _, i := range old.rows {
		if v := v2Strip(old.at[i], c.path, tabs); v != any(v2Miss) {
			c.vals.set(i, v)
		}
	}
	v2SetCells(c)
}

func v2SetCells(c *v2Col) {
	c.cells = v2ByRow[string]{}
	for _, i := range c.vals.rows {
		if v := c.vals.at[i]; v != any(v2Kid) {
			c.cells.set(i, v2Cell(v, len(c.path) > 1))
		}
	}
}

func v2InWord(c byte) bool { return c > 0x7f || v2Alpha(c) || v2Digit(c) }

// v2Affix gives the beginning and the end all the texts share, never cut inside a word (12px: two words).
func v2Affix(vs []string) (string, string) {
	first, short := vs[0], len(vs[0])
	for _, v := range vs {
		short = min(short, len(v))
	}
	all := func(same func(v string) bool) bool {
		for _, v := range vs {
			if !same(v) {
				return false
			}
		}
		return true
	}
	i, j := 0, 0
	for i < short && all(func(v string) bool { return v[i] == first[i] }) {
		i++
	}
	for i > 0 && v2InWord(first[i-1]) {
		i--
	}
	for i+j < short && all(func(v string) bool { return v[len(v)-1-j] == first[len(first)-1-j] }) {
		j++
	}
	unit := func(v string) bool { return len(v) > j && v2Digit(v[len(v)-j-1]) }
	for j > 0 && v2InWord(first[len(first)-j]) && !(v2Alpha(first[len(first)-j]) && all(unit)) {
		j--
	}
	return first[:i], first[len(first)-j:]
}

// v2Holds: a rule must be true for at least three rows out of four.
func v2Holds(n int, c *v2Col) bool { return 4*n >= 3*len(c.alive.rows) }

// v2Shared tells whether every row has the same value, and not an empty object.
func v2Shared(c *v2Col) bool {
	if len(c.cells.rows) < 2 || len(c.cells.rows) < len(c.alive.rows) {
		return false
	}
	v := c.vals.at[c.cells.rows[0]]
	if o, ok := v.(Object); ok && len(o) == 0 {
		return false
	}
	for _, i := range c.cells.rows {
		if !v2Same(v, c.vals.at[i]) {
			return false
		}
	}
	return true
}

// v2Exceptions is the cost of the rows that contradict a rule.
func v2Exceptions(c *v2Col, want *v2ByRow[any]) int {
	named, n := v2Cost(" "+c.name+"="), 0
	for _, i := range c.cells.rows {
		if !want.has(i) || !v2Same(c.vals.at[i], want.at[i]) {
			n += named + v2Cost(" "+c.cells.at[i])
		}
	}
	for _, i := range want.rows {
		if !c.vals.has(i) {
			n += named + 1
		}
	}
	return n
}

func (c *v2Col) use(mode string, price int, rule *string, want v2ByRow[any]) {
	c.mode, c.price, c.rule, c.want = mode, price, rule, want
}

// v2Choose takes the cheapest writing of a field, templates aside. kinds: 0, named on every row; 1, or a column; 2, or once
// in the header, if all the rows have the same value; 3, or a column without its common beginning and end.
func v2Choose(c *v2Col, kinds int) {
	total, cells, rows := 0, len(c.cells.rows), len(c.alive.rows)
	for _, x := range c.cells.at {
		total += v2Cost(" " + x)
	}
	c.use("opt", v2Cost(" "+c.name+"=")*cells+total, nil, v2ByRow[any]{})
	column := v2Cost(" "+c.name) + rows - cells
	if kinds > 0 && column+total <= c.price {
		c.use("pos", column+total, nil, v2ByRow[any]{})
	}
	if kinds > 1 && v2Shared(c) {
		v := c.vals.at[c.cells.rows[0]]
		var text string
		if s, ok := v.(string); ok {
			text = v2RuleText(v2Escape.Replace(s))
		} else {
			text = v2Inline(v)
		}
		if p := v2Cost(" " + c.id + "=" + text); p <= c.price {
			want := v2ByRow[any]{}
			for _, i := range c.alive.rows {
				want.set(i, v)
			}
			c.use("def", p, &text, want)
		}
	}
	if kinds < 3 || cells < 3 || 2*cells <= rows {
		return
	}
	texts := make([]string, 0, cells)
	for _, i := range c.vals.rows {
		s, ok := c.vals.at[i].(string)
		if !ok {
			return
		}
		texts = append(texts, s)
	}
	pre, post := v2Affix(texts)
	parts := v2ByRow[string]{}
	text := v2RuleText(v2Escape.Replace(pre) + "{}" + v2Escape.Replace(post))
	p := column + v2Cost(" "+c.id+"="+text)
	for k, i := range c.vals.rows {
		core := texts[k][len(pre) : len(texts[k])-len(post)]
		if core == "" {
			return
		}
		w := v2Word(core, len(c.path) > 1)
		parts.set(i, w)
		p += v2Cost(" " + w)
	}
	if p < c.price {
		c.use("part", p, &text, v2ByRow[any]{})
		c.cells = parts
	}
}

// v2Ref is a value a template can cite: a field of the row, its key, or those of the parent row.
type v2Ref struct {
	name  string
	col   *v2Col
	vals  map[int]any
	texts v2ByRow[string]
}

// v2OwnRefs gives the fields of a table a template can cite, and its key.
func v2OwnRefs(t *v2Table, flat []*v2Col) []*v2Ref {
	var out []*v2Ref
	for _, c := range flat {
		if c.mode == "def" || c.mode == "tpl" || t.kind != "list" && c.id == "key" {
			continue
		}
		r := &v2Ref{name: c.id, col: c, vals: c.vals.at}
		for _, i := range c.vals.rows {
			if s, ok := v2Text(c.vals.at[i]); ok {
				r.texts.set(i, s)
			}
		}
		out = append(out, r)
	}
	if t.kind != "list" {
		r := &v2Ref{name: "key", vals: map[int]any{}}
		for i, k := range t.keys {
			r.vals[i] = v2KeyValue(k)
			r.texts.set(i, k)
		}
		out = append(out, r)
	}
	return out
}

// v2Refs gives all that the templates of a table can cite, with the fields of the parent row.
func v2Refs(t *v2Table) []*v2Ref {
	refs := append([]*v2Ref{}, t.refs...)
	if up := t.parents[0]; len(t.parents) == 1 && up != nil {
		for _, r := range up.refs {
			x := &v2Ref{name: "^" + r.name, vals: map[int]any{}}
			for i, at := range t.ups {
				if s, ok := r.texts.at[at]; ok {
					x.vals[i] = r.vals[at]
					x.texts.set(i, s)
				}
			}
			refs = append(refs, x)
		}
	}
	out := refs[:0]
	for _, r := range refs {
		for _, i := range r.texts.rows {
			if r.texts.at[i] != r.texts.at[r.texts.rows[0]] {
				out = append(out, r)
				break
			}
		}
	}
	return out
}

type v2Piece struct {
	text string
	ref  *v2Ref // nil: the text
}

type v2Model struct {
	ok   int
	rule string
	want v2ByRow[any]
	used []*v2Ref
}

// v2Template writes a field with other values of the row.
func v2Template(c *v2Col, refs []*v2Ref) *v2Model {
	texts, idx := map[int]string{}, []int{}
	for _, i := range c.vals.rows {
		if s, ok := v2Text(c.vals.at[i]); ok && utf8.RuneCountInString(s) > 1 {
			texts[i], idx = s, append(idx, i)
		}
	}
	if len(idx) < 2 || !v2Holds(len(idx), c) {
		return nil
	}
	var some []int
	for k := 0; k < len(idx); k += max(1, len(idx)/16) {
		some = append(some, idx[k])
	}
	type found struct {
		ref  *v2Ref
		text string
	}
	var best *v2Model
	tried := map[int]bool{}
	for _, p := range []int{idx[0], idx[len(idx)/2], idx[len(idx)-1]} {
		if tried[p] {
			continue
		}
		tried[p] = true
		var all, here []found
		for _, r := range refs {
			if x := r.texts.at[p]; utf8.RuneCountInString(x) > 1 && strings.Contains(texts[p], x) {
				all = append(all, found{r, x})
			}
		}
		sort.SliceStable(all, func(a, b int) bool {
			return utf8.RuneCountInString(all[a].text) > utf8.RuneCountInString(all[b].text)
		})
		seen := map[string]bool{}
		for _, f := range all {
			if seen[f.text] || f.ref.col == c || f.ref.col != nil && f.ref.col.mode == "tpl" {
				continue
			}
			n := 0
			for _, i := range some {
				if x := f.ref.texts.at[i]; x != "" && strings.Contains(texts[i], x) {
					n++
				}
			}
			if 2*n >= len(some) {
				seen[f.text] = true
				here = append(here, f)
			}
		}
		if len(here) > 4 {
			here = here[:4]
		}
		for _, most := range []int{2, -1} { // each value cited once, then everywhere
			parts := []v2Piece{{text: texts[p]}}
			for _, f := range here {
				var out []v2Piece
				done := false
				for _, y := range parts {
					if y.ref != nil || !strings.Contains(y.text, f.text) || done && most > 0 {
						out = append(out, y)
						continue
					}
					done = true
					for k, b := range strings.SplitN(y.text, f.text, most) {
						if k > 0 {
							out = append(out, v2Piece{ref: f.ref})
						}
						if b != "" {
							out = append(out, v2Piece{text: b})
						}
					}
				}
				parts = out
			}
			m := &v2Model{}
			text := ""
			for _, y := range parts {
				if y.ref != nil {
					m.used = append(m.used, y.ref)
					text += "{" + y.ref.name + "}"
				} else {
					text += v2Escape.Replace(y.text)
				}
			}
			if len(m.used) == 0 || len(m.used) > v2MaxRefs {
				continue
			}
			alias := len(parts) == 1 && v2Same(m.used[0].vals[p], c.vals.at[p])
			if _, ok := c.vals.at[p].(string); !ok && !alias {
				continue
			}
			for _, i := range c.alive.rows {
				var b strings.Builder
				whole := true
				for _, y := range parts {
					s := y.text
					if y.ref != nil {
						var ok bool
						s, ok = y.ref.texts.at[i]
						whole = whole && ok
					}
					b.WriteString(s)
				}
				if !whole {
					continue
				}
				var v any = b.String()
				if alias {
					v = m.used[0].vals[i]
				}
				m.want.set(i, v)
				if c.cells.has(i) && v2Same(v, c.vals.at[i]) {
					m.ok++
				}
			}
			if v2Holds(m.ok, c) && (best == nil || m.ok > best.ok) {
				switch {
				case alias:
					m.rule = text
				case len(parts) == 1:
					m.rule = pyString(text)
				default:
					m.rule = v2RuleText(text)
				}
				best = m
			}
		}
	}
	return best
}

// v2Simple tells whether a field has no list and no object.
func v2Simple(c *v2Col) bool {
	for _, v := range c.vals.at {
		switch v.(type) {
		case nil, string, bool, json.Number:
		default:
			return false
		}
	}
	return true
}

// v2Columns gives the columns of a table, and the cheapest writing of each.
func v2Columns(t *v2Table, tabs *v2Tables, level int) {
	var flat []*v2Col
	rows := &v2ByRow[Object]{}
	for i, o := range t.rows {
		rows.set(i, o)
	}
	t.cols = v2Fields(rows, nil, tabs, &flat)
	kinds := 0
	if level > 0 {
		kinds = level + 1
	}
	for _, c := range flat {
		v2Choose(c, kinds)
	}
	some := flat
	if level == 0 { // "names": nothing inside the objects
		some = nil
		for _, c := range flat {
			if len(c.path) == 1 {
				some = append(some, c)
			}
		}
	}
	t.refs = v2OwnRefs(t, some)
	if len(t.rows) > 1 && !t.whole {
		refs := v2Refs(t)
		for k := len(some) - 1; k >= 0; k-- {
			c := some[k]
			if c.cited {
				continue
			}
			m := v2Template(c, refs)
			if m == nil {
				continue
			}
			p := v2Cost(" "+c.id+"="+m.rule) + v2Exceptions(c, &m.want)
			if p >= c.price {
				continue
			}
			if c.mode == "part" {
				v2SetCells(c)
			}
			c.use("tpl", p, &m.rule, m.want)
			for _, r := range m.used {
				if r.col != nil {
					r.col.cited = true
				}
			}
		}
	}
	if level == 0 { // three cells at most (the key is one), of simple fields
		few := 0
		if t.kind != "list" {
			few++
		}
		for _, c := range some {
			if few < v2Few && c.mode == "opt" && v2Simple(c) {
				if v2Choose(c, 1); c.mode == "pos" {
					few++
				}
			}
		}
	}
	var settle func(cols *v2Cols) []*v2Col
	settle = func(cols *v2Cols) []*v2Col {
		var out []*v2Col
		for _, c := range cols.list {
			if c.kids != nil {
				c.solid = settle(c.kids)
				if len(c.solid) == 0 { // a field a template cites stays visible on the line
					for _, k := range c.kids.list {
						if k.cited {
							k.mode = "pos"
							c.solid = append(c.solid, k)
						}
					}
				}
				if len(c.solid) > 0 {
					c.mode = "def"
					for _, k := range c.solid {
						if k.cell() {
							c.mode = "pos"
						}
					}
				} else { // no field in a column: object written inline
					for _, k := range c.kids.list {
						k.mode = "in"
					}
					v2Leaf(c, tabs)
					v2Choose(c, 2*min(level, 1))
				}
			}
			if c.mode != "opt" {
				out = append(out, c)
			}
		}
		return out
	}
	t.solid = settle(t.cols)
	refs := t.refs[:0]
	for _, r := range t.refs {
		if r.col == nil || r.col.mode != "tpl" && r.col.mode != "in" {
			refs = append(refs, r)
		}
	}
	t.refs = refs
}

// --- writer ----------------------------------------------------------------

// v2HeadOf gives the columns and the rules of a header.
func v2HeadOf(cols []*v2Col, names, rules *[]string) {
	for _, c := range cols {
		if c.kids != nil {
			var inner []string
			v2HeadOf(c.solid, &inner, rules)
			if len(inner) > 0 {
				*names = append(*names, c.name+"{"+strings.Join(inner, " ")+"}")
			}
		} else if c.cell() {
			*names = append(*names, c.name)
		}
		if c.rule != nil {
			*rules = append(*rules, c.id+"="+*c.rule)
		}
	}
}

// v2RowOf gives the cells, then the "name=value", of an object of the i-th row.
func v2RowOf(cols *v2Cols, solid []*v2Col, o Object, i int) []string {
	var cells, named []string
	for _, c := range solid {
		v, there := c.vals.at[i]
		switch {
		case c.kids != nil:
			x, full := v2Filled(v)
			var inner []string
			if full {
				inner = v2RowOf(c.kids, c.solid, x, i)
			}
			switch {
			case c.mode == "pos" && full:
				cells = append(cells, "{"+strings.Join(inner, " ")+"}")
			case c.mode == "pos" && there:
				cells = append(cells, "null")
			case c.mode == "pos":
				cells = append(cells, "-")
			case full:
				for _, w := range inner {
					named = append(named, c.name+"."+w)
				}
			case there:
				named = append(named, c.name+"=null")
			default:
				named = append(named, c.name+"=-")
			}
		case c.cell():
			if s, ok := c.cells.at[i]; ok {
				cells = append(cells, s)
			} else {
				cells = append(cells, "-")
			}
		case !there:
			if c.want.has(i) {
				named = append(named, c.name+"=-")
			}
		case v != any(v2Kid) && !(c.want.has(i) && v2Same(v, c.want.at[i])):
			named = append(named, c.name+"="+c.cells.at[i])
		}
	}
	for _, kv := range o {
		c := cols.at[kv.Key]
		if s, ok := c.cells.at[i]; ok && c.mode == "opt" {
			named = append(named, c.name+"="+s)
		}
	}
	return append(cells, named...)
}

// v2Section writes a root table and its child lists: the headers, then the rows.
func v2Section(root []string, value any, kind string, level int, lines *[]string) {
	tabs, order := v2Gather(root, value, kind, level)
	lists := tabs // where child lists go
	if level == 0 {
		lists = &v2Tables{}
	}
	for _, t := range tabs.list {
		v2Columns(t, lists, level)
		head := "@" + v2Title(t.path)
		if t.kind != "list" {
			head += "{" + strconv.Itoa(t.count) + "}"
		}
		if t.kind != "map" {
			head += "[" + strconv.Itoa(len(t.rows)) + "]"
		}
		if len(t.parents) > 1 || t.parents[0] != nil {
			ups := make([]string, len(t.parents))
			for i, p := range t.parents {
				if p == nil {
					ups[i] = "."
				} else if ups[i] = v2Path(p.path); ups[i] == "" {
					ups[i] = "@"
				}
			}
			head += "^" + strings.Join(ups, ",")
		}
		var names, rules []string
		if t.kind != "list" {
			names = append(names, "key")
		}
		v2HeadOf(t.solid, &names, &rules)
		*lines = append(*lines, strings.Join(append(append([]string{head}, rules...), names...), " ")) // read better than rules last
	}
	for _, p := range order {
		var words []string
		if p.t.kind != "list" {
			words = append(words, v2Word(p.t.keys[p.row], false))
		}
		words = append(words, v2RowOf(p.t.cols, p.t.solid, p.t.rows[p.row], p.row)...)
		if len(words) == 0 {
			words = append(words, ".")
		}
		if p.up != nil && len(p.up.kids) > 1 {
			words[0] = v2Path(p.t.path) + "> " + words[0]
		}
		*lines = append(*lines, strings.Repeat(" ", p.depth)+strings.Join(words, " "))
	}
}

type v2Root struct {
	path  []string
	value any
	kind  string
}

// v2SplitRoot takes the tables (even in nested objects) out of the root, and gives its simple fields.
func v2SplitRoot(o Object, path []string, roots *[]v2Root) Object {
	rest := Object{}
	for _, kv := range o {
		p := v2Join(path, kv.Key)
		if kind := v2Kind(kv.Value); kind != "" {
			*roots = append(*roots, v2Root{p, kv.Value, kind})
		} else if x, ok := v2Filled(kv.Value); ok {
			before := len(*roots)
			if left := v2SplitRoot(x, p, roots); len(left) > 0 || len(*roots) == before {
				rest = append(rest, KV{kv.Key, left})
			}
		} else {
			rest = append(rest, kv)
		}
	}
	return rest
}

// EncodeTreeV2 writes a JSON document as an Amthe tree, version 2, without loss. level is one of TreeV2Levels; "" is
// "columns".
func EncodeTreeV2(data any, level string) (text string, err error) {
	defer v2Catch(&err)
	n := 1
	if level != "" {
		for n = len(TreeV2Levels) - 1; n >= 0 && TreeV2Levels[n] != level; n-- {
		}
	}
	if n < 0 {
		v2Fail("unknown level: %s, one of %s", v2Show(level), strings.Join(TreeV2Levels, ", "))
	}
	data, err = normalize(data)
	if err != nil {
		return "", v2Err("%s", err)
	}
	v2Check(data, 0)
	var roots []v2Root
	var rest Object
	if kind := v2Kind(data); kind != "" {
		roots = []v2Root{{nil, data, kind}}
	} else if o, ok := v2Filled(data); ok {
		rest = v2SplitRoot(o, nil, &roots)
	} else {
		return "@= " + v2Inline(data), nil
	}
	var lines []string
	if len(rest) > 0 {
		words := []string{"@"}
		for _, kv := range rest {
			words = append(words, v2Name(kv.Key)+"="+v2Cell(kv.Value, false))
		}
		lines = append(lines, strings.Join(words, " "))
	}
	for _, r := range roots {
		v2Section(r.path, r.value, r.kind, n, &lines)
	}
	return strings.Join(lines, "\n"), nil
}

// --- reader ----------------------------------------------------------------

// v2Dict and v2List hold the objects and lists being read. A text can hold an object of a million fields: past 16
// fields, they are found by an index.
type v2Dict struct {
	kv Object
	at map[string]int
}

type v2List struct{ items []any }

func (d *v2Dict) get(k string) (any, bool) {
	if d.at == nil {
		return d.kv.Get(k)
	}
	if i, ok := d.at[k]; ok {
		return d.kv[i].Value, true
	}
	return nil, false
}

// put adds a field that is not there yet.
func (d *v2Dict) put(k string, v any) {
	if d.at == nil && len(d.kv) == 16 {
		d.at = map[string]int{}
		for i, kv := range d.kv {
			d.at[kv.Key] = i
		}
	}
	if d.at != nil {
		d.at[k] = len(d.kv)
	}
	d.kv = append(d.kv, KV{k, v})
}

// v2Plain gives the value read, as Object and []any.
func v2Plain(v any) any {
	switch x := v.(type) {
	case *v2Dict:
		if x.kv == nil {
			return Object{}
		}
		for i := range x.kv {
			x.kv[i].Value = v2Plain(x.kv[i].Value)
		}
		return x.kv
	case *v2List:
		if x.items == nil {
			return []any{}
		}
		for i := range x.items {
			x.items[i] = v2Plain(x.items[i])
		}
		return x.items
	}
	return v
}

// v2At gives s[i], or 0 after the end.
func v2At(s string, i int) byte {
	if i < len(s) {
		return s[i]
	}
	return 0
}

// v2AtGap tells whether s[i] is a space or the end of the text.
func v2AtGap(s string, i int) bool { return i >= len(s) || strings.IndexByte(v2Space, s[i]) >= 0 }

// v2Skip gives the first position from i that is not a space.
func v2Skip(s string, i int) int {
	for i < len(s) && v2AtGap(s, i) {
		i++
	}
	return i
}

// v2String reads the quoted text that begins at i, and gives the position after it.
func v2String(s string, i int) (string, int, error) {
	j := i + 1
	for j < len(s) && s[j] != '"' {
		if s[j] == '\\' {
			j++
		}
		j++
	}
	if j >= len(s) {
		return "", 0, v2Err("unclosed quotes: %s", v2Show(s[i:]))
	}
	var out string
	if json.Unmarshal([]byte(s[i:j+1]), &out) != nil {
		return "", 0, v2Err("unreadable string: %s", v2Show(s[i:j+1]))
	}
	return out, j + 1, nil
}

func v2MustString(s string, i int) (string, int) {
	v, j, err := v2String(s, i)
	if err != nil {
		panic(err)
	}
	return v, j
}

// v2Closing gives the position after the bracket that closes the one at i.
func v2Closing(s string, i int) int {
	var want []byte
	for j := i; j < len(s); {
		switch c := s[j]; c {
		case '"':
			_, j = v2MustString(s, j)
			continue
		case '[', '{':
			want = append(want, c+2) // ']' is '['+2, '}' is '{'+2
		case ']', '}':
			if want[len(want)-1] != c {
				v2Fail("unbalanced brackets: %s", v2Show(s[i:]))
			}
			if want = want[:len(want)-1]; len(want) == 0 {
				return j + 1
			}
		}
		j++
	}
	v2Fail("unbalanced brackets: %s", v2Show(s[i:]))
	return 0
}

func v2Atom(w string) any {
	switch w {
	case "null":
		return nil
	case "true", "false":
		return w == "true"
	}
	if !reV2Num.MatchString(w) {
		return w
	}
	if !v2Fits(json.Number(w)) {
		v2Fail("number too large: %s", v2Show(w))
	}
	return json.Number(w)
}

// v2ReadName reads a bare or quoted name from i.
func v2ReadName(s string, i int) (string, int, error) {
	if v2At(s, i) == '"' {
		return v2String(s, i)
	}
	j := i
	for j < len(s) && strings.IndexByte(v2Stop, s[j]) < 0 {
		j++
	}
	if j == i {
		return "", 0, v2Err("name expected: %s", v2Show(s[i:]))
	}
	return s[i:j], j, nil
}

func v2ReadPath(s string, i int) (p []string, next int, err error) {
	for {
		k, j, err := v2ReadName(s, i)
		if err != nil {
			return nil, 0, err
		}
		p = append(p, k)
		if v2At(s, j) != '.' {
			return p, j, nil
		}
		if len(p) >= v2MaxDepth {
			return nil, 0, v2Err("nested deeper than %d levels", v2MaxDepth)
		}
		i = j + 1
	}
}

func v2MustPath(s string, i int) ([]string, int) {
	p, j, err := v2ReadPath(s, i)
	if err != nil {
		panic(err)
	}
	return p, j
}

// v2Value reads an inline value from i. It also reads the v1 writing: [a,b], {k:v}.
func v2Value(s string, i, depth int) (any, int) {
	c := v2At(s, i)
	switch {
	case c == '?' && (v2AtGap(s, i+1) || strings.IndexByte(",]}{", s[i+1]) >= 0):
		var d any = &v2Dict{}
		i++
		if v2At(s, i) == '{' {
			d, i = v2Value(s, i, v2Deeper(depth))
		}
		return &v2Dict{kv: Object{{UnknownKey, d}}}, i
	case c == '"':
		return v2MustString(s, i)
	case c == '[' || c == '{':
		list, obj := &v2List{}, &v2Dict{}
		depth = v2Deeper(depth)
		i++
		for {
			for i < len(s) && (s[i] == ',' || v2AtGap(s, i)) {
				i++
			}
			if i >= len(s) {
				v2Fail("'%c' expected: %s", c+2, v2Show(s))
			}
			if s[i] == c+2 {
				if c == '[' {
					return list, i + 1
				}
				return obj, i + 1
			}
			var v any
			if c == '[' {
				v, i = v2Value(s, i, depth)
				list.items = append(list.items, v)
				continue
			}
			var k string
			if s[i] == '"' {
				k, i = v2MustString(s, i)
			} else {
				j := i
				for j < len(s) && strings.IndexByte(v2Space+`,:="[]{}`, s[j]) < 0 {
					j++
				}
				k, i = s[i:j], j
			}
			if x := v2At(s, i); x != '=' && x != ':' {
				v2Fail("'name=value' expected: %s", v2Show(s))
			}
			if _, twice := obj.get(k); twice {
				v2Fail("field written twice: %s", v2Show(k))
			}
			v, i = v2Value(s, v2Skip(s, i+1), depth)
			obj.put(k, v)
		}
	}
	j := i
	for j < len(s) && strings.IndexByte(v2Space+`,]}"[{`, s[j]) < 0 {
		j++
	}
	if j == i {
		v2Fail("value expected: %s", v2Show(s))
	}
	return v2Atom(s[i:j]), j
}

// v2ReadCell gives the value of a cell; v2Miss for "-".
func v2ReadCell(w string) any {
	if w == "-" {
		return v2Miss
	}
	if w[0] == '"' || w[0] == '[' || w[0] == '{' || w == "?" || strings.HasPrefix(w, "?{") {
		v, j := v2Value(w, 0, 0)
		v2Ended(w, j)
		return v
	}
	return v2Atom(v2ReadWord(w))
}

// v2ReadWord reads a cell that is always a text.
func v2ReadWord(w string) string {
	if !strings.Contains(w, `"`) {
		return w
	}
	v, j := "", 0
	if w[0] == '"' {
		v, j = v2MustString(w, 0)
	}
	v2Ended(w, j)
	return v
}

func v2Ended(w string, j int) {
	if j != len(w) {
		v2Fail("unexpected text next to a value: %s", v2Show(w))
	}
}

// v2Split gives the words of a line; "...", [...] and {...} keep their spaces.
func v2Split(s, seps string) []string {
	var out []string
	for i := 0; i < len(s); {
		if strings.IndexByte(seps, s[i]) >= 0 {
			i++
			continue
		}
		a := i
		for i < len(s) && strings.IndexByte(seps, s[i]) < 0 {
			switch c := s[i]; {
			case c == '"':
				_, i = v2MustString(s, i)
			case (c == '[' || c == '{') && (i == a || s[i-1] == '=' || s[i-1] == '?'):
				i = v2Closing(s, i)
			default:
				i++
			}
		}
		out = append(out, s[a:i])
	}
	return out
}

// v2ReadNamed reads "name=value": the path, and the text of the value.
func v2ReadNamed(w string) ([]string, string, bool) {
	if !strings.Contains(w, "=") {
		return nil, "", false
	}
	p, j, err := v2ReadPath(w, 0)
	if err != nil || v2At(w, j) != '=' {
		return nil, "", false
	}
	return p, w[j+1:], true
}

// v2Part is a piece of a rule: a text, {name}, {^name} or {}.
type v2Part struct {
	text string
	id   string
	kind byte // 't' text, 'r' {name}, '^' {^name}, '{' {}
}

// v2ReadModel reads "a{b.c}d{^e}"; {{ and }} are braces.
func v2ReadModel(s string) []v2Part {
	var parts []v2Part
	var buf strings.Builder
	flush := func() {
		if buf.Len() > 0 {
			parts = append(parts, v2Part{text: buf.String(), kind: 't'})
			buf.Reset()
		}
	}
	for i := 0; i < len(s); {
		switch c := s[i]; {
		case (c == '{' || c == '}') && v2At(s, i+1) == c:
			buf.WriteByte(c)
			i += 2
		case c == '{':
			x, j := v2Part{kind: '{'}, i+1
			if v2At(s, j) != '}' {
				x.kind = 'r'
				if v2At(s, j) == '^' {
					x.kind = '^'
					j++
				}
				var p []string
				p, j = v2MustPath(s, j)
				x.id = v2Path(p)
			}
			if v2At(s, j) != '}' {
				v2Fail("'}' expected in a rule: %s", v2Show(s))
			}
			flush()
			parts = append(parts, x)
			i = j + 1
		case c == '}':
			v2Fail("lone '}' in a rule: %s", v2Show(s))
		default:
			buf.WriteByte(c)
			i++
		}
	}
	flush()
	return parts
}

// v2Start is the beginning of a header, "@path{K}[N]^parents". A parent is a path, "@" (the root list) or "." (the root).
type v2Start struct {
	path       []string
	keys, rows *string
	ups        []string
	at         int
}

func v2ReadStart(s string) *v2Start {
	h, i := &v2Start{}, 1
	var err error
	if c := v2At(s, 1); c != '{' && c != '[' {
		if h.path, i, err = v2ReadPath(s, 1); err != nil {
			return nil
		}
	}
	for _, size := range []struct {
		open, end byte
		to        **string
	}{{'{', '}', &h.keys}, {'[', ']', &h.rows}} {
		if v2At(s, i) != size.open {
			continue
		}
		j := strings.IndexByte(s[i:], size.end)
		if j < 0 {
			return nil
		}
		n := s[i+1 : i+j]
		if !reV2Count.MatchString(n) {
			return nil
		}
		*size.to = &n
		i += j + 1
	}
	for next := byte('^'); v2At(s, i) == next; next = ',' {
		i++
		if c := v2At(s, i); c == '@' || c == '.' {
			h.ups = append(h.ups, string(c))
			i++
			continue
		}
		p, j, err := v2ReadPath(s, i)
		if err != nil {
			return nil
		}
		h.ups = append(h.ups, v2Path(p))
		i = j
	}
	if h.keys == nil && h.rows == nil || !v2AtGap(s, i) {
		return nil
	}
	h.at = i
	return h
}

type v2Column struct {
	name, id string
	object   bool
	kids     []*v2Column
}

// v2Rule is the rule of a field: a common value, or a template. ids: the keys of its beginnings (a, a.b, a.b.c).
type v2Rule struct {
	id    string
	path  []string
	ids   []string
	value any
	size  int
	parts []v2Part
	alias bool
}

// v2Head is a header. n, keys: the numbers announced (-1: none); seen, seenKeys: the numbers read.
type v2Head struct {
	path           []string
	id, kind       string
	cols           []*v2Column
	common, models []*v2Rule
	parts          map[string][2]string
	given          map[string]bool // the fields a common value or a template gives
	n, keys        int
	seen, seenKeys int
}

func v2ReadHead(body string, n int) (*v2Head, []string) {
	start := v2ReadStart(body)
	if start == nil {
		v2Fail("line %d: unreadable header: %s", n, v2Show(body))
	}
	num := func(s *string) int {
		if s == nil || *s == "" {
			return -1
		}
		x, _ := strconv.Atoi(*s)
		return x
	}
	h := &v2Head{path: start.path, id: v2Path(start.path), kind: "lists", n: num(start.rows), keys: num(start.keys),
		parts: map[string][2]string{}, given: map[string]bool{}}
	if start.keys == nil {
		h.kind = "list"
	} else if start.rows == nil {
		h.kind, h.n, h.keys = "map", h.keys, -1
	}
	v2ReadCols(body, start.at, h, &h.cols, nil, 0)
	if h.kind != "list" {
		if len(h.cols) == 0 || h.cols[0].name != "key" || h.cols[0].object {
			v2Fail("line %d: first column 'key' expected", n)
		}
		h.cols = h.cols[1:]
	}
	v2Once(h.cols)
	if len(h.parts) > 0 {
		cells := map[string]bool{}
		v2Cells(h.cols, cells)
		for id := range h.parts {
			if !cells[id] {
				v2Fail("line %d: no cell for '{}': %s", n, id)
			}
		}
	}
	return h, start.ups
}

func v2Cells(cols []*v2Column, out map[string]bool) {
	for _, c := range cols {
		if c.object {
			v2Cells(c.kids, out)
		} else {
			out[c.id] = true
		}
	}
}

func v2Once(cols []*v2Column) {
	seen := map[string]bool{}
	for _, c := range cols {
		if seen[c.name] {
			v2Fail("column declared twice: %s", v2Show(c.name))
		}
		seen[c.name] = true
	}
}

// v2ReadCols reads columns "name" and "name{...}", and rules "name=text", from i.
func v2ReadCols(s string, i int, h *v2Head, cols *[]*v2Column, path []string, depth int) int {
	for {
		i = v2Skip(s, i)
		if i >= len(s) || s[i] == '}' {
			if i < len(s) != (depth > 0) {
				v2Fail("unbalanced '{}' in a header: %s", v2Show(s))
			}
			return i + 1
		}
		p, j := v2MustPath(s, i)
		end := v2At(s, j)
		if end == '=' && depth == 0 {
			i = v2ReadRule(s, j+1, h, p)
			continue
		}
		if len(p) > 1 || !v2AtGap(s, j) && end != '{' && end != '}' {
			v2Fail("unreadable column: %s", v2Show(s[i:]))
		}
		here := v2Join(path, p[0])
		c := &v2Column{name: p[0], id: v2Path(here), object: end == '{'}
		i = j
		if c.object {
			i = v2ReadCols(s, j+1, h, &c.kids, here, v2Deeper(depth))
			v2Once(c.kids)
			if len(c.kids) == 0 {
				v2Fail("object without columns: %s", v2Show(c.name))
			}
		}
		*cols = append(*cols, c)
	}
}

// v2ReadRule reads the rule of the field p, whose text begins at i.
func v2ReadRule(s string, i int, h *v2Head, p []string) int {
	r := &v2Rule{id: v2Path(p), path: p}
	for k := range p {
		r.ids = append(r.ids, v2Path(p[:k+1]))
	}
	if _, part := h.parts[r.id]; part || h.given[r.id] {
		v2Fail("rule written twice: %s", r.id)
	}
	j := i
	if strings.HasPrefix(s[i:], "?{") {
		j++
	}
	if v2At(s, j) == '[' || v2IsObject(s, j) {
		j = v2Closing(s, j)
	}
	for !v2AtGap(s, j) { // a cited name can be quoted
		if s[j] == '"' {
			_, j = v2MustString(s, j)
		} else {
			j++
		}
	}
	w := s[i:j]
	if w == "" || w == "-" {
		v2Fail("value expected: %s=", r.id)
	}
	if w[0] == '[' || w == "?" || strings.HasPrefix(w, "?{") || v2IsObject(w, 0) {
		r.value = v2ReadCell(w)
		r.size = v2Weight(r.value)
		h.common, h.given[r.id] = append(h.common, r), true
		return j
	}
	quoted := w[0] == '"'
	text := w
	if quoted {
		text = v2ReadWord(w)
	}
	parts, refs, hole, plain := v2ReadModel(text), 0, -1, ""
	for k, x := range parts {
		switch {
		case x.kind != 't':
			refs++
			if x.kind == '{' {
				hole = k
			}
		case !quoted && strings.Contains(x.text, `"`):
			v2Ended(w, 0)
		default:
			plain += x.text
		}
	}
	switch {
	case hole >= 0:
		if refs > 1 {
			v2Fail("'{}' stands alone in a rule: %s", v2Show(w))
		}
		var pre, post string
		if hole > 0 {
			pre = parts[0].text
		}
		if hole+1 < len(parts) {
			post = parts[hole+1].text
		}
		h.parts[r.id] = [2]string{pre, post}
	case refs > v2MaxRefs:
		v2Fail("more than %d references in a rule: %s", v2MaxRefs, v2Show(w))
	case refs > 0:
		r.parts, r.alias = parts, len(parts) == 1 && !quoted
		h.models, h.given[r.id] = append(h.models, r), true
	default:
		r.value, r.size = plain, 16+len(plain)
		if !quoted {
			r.value = v2Atom(plain)
		}
		h.common, h.given[r.id] = append(h.common, r), true
	}
	return j
}

// v2IsObject: "{name=..." is an object; "{name}", "{^name}" and "{}" are references.
func v2IsObject(s string, i int) bool {
	if v2At(s, i) != '{' {
		return false
	}
	_, j, err := v2ReadPath(s, i+1)
	return err == nil && (v2At(s, j) == '=' || v2At(s, j) == ':')
}

// v2Weight is the weight of a value, to bound what the rules produce.
func v2Weight(v any) int {
	n := 16
	switch x := v.(type) {
	case string:
		n += len(x)
	case *v2List:
		for _, e := range x.items {
			n += v2Weight(e)
		}
	case *v2Dict:
		for _, kv := range x.kv {
			n += len(kv.Key) + v2Weight(kv.Value)
		}
	}
	return n
}

func v2Copy(v any) any {
	switch x := v.(type) {
	case *v2List:
		out := &v2List{items: make([]any, len(x.items))}
		for i, e := range x.items {
			out.items[i] = v2Copy(e)
		}
		return out
	case *v2Dict:
		out := &v2Dict{}
		for _, kv := range x.kv {
			out.put(kv.Key, v2Copy(kv.Value))
		}
		return out
	}
	return v
}

// v2Within gives the object o[k], made empty if it is not there.
func v2Within(o *v2Dict, k string, n int) *v2Dict {
	v, ok := o.get(k)
	if !ok {
		x := &v2Dict{}
		o.put(k, x)
		return x
	}
	x, ok := v.(*v2Dict)
	if !ok {
		v2Fail("line %d: %s is not an object", n, v2Show(k))
	}
	return x
}

func v2Write(o *v2Dict, path []string, v any, n int) {
	last := len(path) - 1
	for _, k := range path[:last] {
		o = v2Within(o, k, n)
	}
	if _, twice := o.get(path[last]); twice {
		v2Fail("line %d: field written twice: %s", n, v2Path(path))
	}
	o.put(path[last], v)
}

// v2Written tells whether the field is already there.
func v2Written(o *v2Dict, path []string) bool {
	var v any = o
	for _, k := range path {
		d, ok := v.(*v2Dict)
		if !ok {
			return false
		}
		if v, ok = d.get(k); !ok {
			return false
		}
	}
	return true
}

type v2Said struct {
	value any
	text  string
}

// v2Line is a row: its object, the values a template can cite, the closed fields ("-" or {}), those a rule filled, and
// the child lists already begun.
type v2Line struct {
	o                     *v2Dict
	head                  *v2Head
	said                  map[string]v2Said
	closed, filled, lists map[string]bool
}

// v2Add adds an id to a set.
func v2Add(set *map[string]bool, id string) {
	if *set == nil {
		*set = map[string]bool{}
	}
	(*set)[id] = true
}

// say notes a cited value: a text, or a number as it is written.
func (l *v2Line) say(id string, v any, w string) {
	switch x := v.(type) {
	case string:
		w = x
	case json.Number:
	default:
		return
	}
	if l.said == nil {
		l.said = map[string]v2Said{}
	}
	l.said[id] = v2Said{v, w}
}

type v2Family struct {
	list []*v2Head
	at   map[string]*v2Head
}

type v2Reader struct {
	lenient  bool
	warnings *[]string
	room     int
	data     *v2Dict
	whole    any // the root list or object, without a name; nil: none
	root     *v2Head
	heads    []*v2Head
	known    map[string]*v2Head
	kids     map[string]*v2Family
	cited    map[string]bool
	stack    []*v2Line
	widths   []int
	rows     map[string]int // rows read in each table, for the line @end
}

func (r *v2Reader) warn(format string, args ...any) {
	e := v2Err(format, args...)
	if !r.lenient {
		panic(e)
	}
	if r.warnings != nil {
		*r.warnings = append(*r.warnings, e.Msg)
	}
}

// givenValue reads the value of "name=text"; nothing after the = is a cut text.
func (r *v2Reader) givenValue(text, w string, n int) any {
	if text == "" {
		r.warn("line %d: value expected: %s", n, v2Show(w))
		return ""
	}
	return v2ReadCell(text)
}

// pay counts what the rules cost: a text of one MB must not produce thousands of them.
func (r *v2Reader) pay(n int) {
	if r.room -= n; r.room < 0 {
		v2Fail("the rules of this text produce too much data")
	}
}

// free tells whether the row lets a rule give this field.
func (r *v2Reader) free(l *v2Line, rule *v2Rule) bool {
	r.pay(16 * len(rule.path))
	o, last := l.o, len(rule.path)-1
	for k, name := range rule.path {
		if l.closed[rule.ids[k]] {
			return false
		}
		if o == nil { // the rest of the path is not there: only "closed" can refuse
			continue
		}
		v, there := o.get(name)
		switch {
		case k == last:
			return !there
		case !there:
			o = nil
		default:
			d, ok := v.(*v2Dict)
			if !ok {
				return false
			}
			o = d
		}
	}
	return true
}

// rules gives the common values, then the templates.
func (r *v2Reader) rules(l, up *v2Line, n int) {
	for _, rule := range l.head.common {
		if r.free(l, rule) {
			r.pay(rule.size)
			v2Write(l.o, rule.path, v2Copy(rule.value), n)
			v2Add(&l.filled, rule.id)
		}
	}
models:
	for _, rule := range l.head.models {
		if !r.free(l, rule) {
			continue
		}
		var out strings.Builder
		var v any
		for _, x := range rule.parts {
			if x.kind == 't' {
				out.WriteString(x.text)
				continue
			}
			at := l
			if x.kind == '^' {
				at = up
			}
			if at == nil {
				continue models
			}
			said, ok := at.said[x.id]
			if !ok { // neither a text nor a number: the rule says nothing
				continue models
			}
			v = said.value
			out.WriteString(said.text)
		}
		if !rule.alias {
			v = out.String()
		}
		if s, ok := v.(string); ok {
			r.pay(len(s))
		}
		v2Write(l.o, rule.path, v, n)
		v2Add(&l.filled, rule.id)
	}
}

// cells reads the cells in the order of the columns, then name=value.
func (r *v2Reader) cells(cols []*v2Column, words []string, path string, l *v2Line, n int) *v2Dict {
	o := &v2Dict{}
	for _, c := range cols {
		missing := len(words) == 0
		if !missing {
			_, _, missing = v2ReadNamed(words[0])
		}
		if missing {
			r.warn("line %d: value missing for %s", n, c.id)
			break
		}
		w := words[0]
		words = words[1:]
		part, isPart := l.head.parts[c.id]
		var v any
		switch {
		case c.object && w[0] == '{':
			v2Ended(w, v2Closing(w, 0))
			if inner := v2Split(w[1:len(w)-1], v2Space+","); len(inner) > 0 {
				v = r.cells(c.kids, inner, c.id, l, n)
			} else {
				v = &v2Dict{}
				v2Add(&l.closed, c.id)
			}
		case isPart && w != "-":
			v = part[0] + v2ReadWord(w) + part[1]
		default:
			v = v2ReadCell(w)
		}
		if v == any(v2Miss) {
			v2Add(&l.closed, c.id)
			continue
		}
		o.put(c.name, v)
		if r.cited[c.id] {
			l.say(c.id, v, w)
		}
	}
	for _, w := range words {
		p, text, ok := v2ReadNamed(w)
		if !ok {
			v2Fail("line %d: 'name=value' expected: %s (a text with a space needs quotes)", n, v2Show(w))
		}
		v, id := r.givenValue(text, w, n), v2Path(p)
		if path != "" {
			id = path + "." + id
		}
		if l.closed[id] || v2Written(o, p) {
			v2Fail("line %d: field written twice: %s", n, v2Path(p))
		}
		if v == any(v2Miss) {
			v2Add(&l.closed, id)
			continue
		}
		v2Write(o, p, v, n)
		if r.cited[id] {
			l.say(id, v, text)
		}
	}
	return o
}

func (r *v2Reader) header(body string, n int) {
	h, all := v2ReadHead(body, n)
	top := len(all) == 0
	var ups []string
	for _, u := range all {
		switch u {
		case ".":
			top = true
		case "@":
			ups = append(ups, "")
		default:
			ups = append(ups, u)
		}
	}
	if top {
		r.close()
		r.heads, r.known, r.kids, r.cited = nil, map[string]*v2Head{}, map[string]*v2Family{}, map[string]bool{}
		r.root, r.stack, r.widths = h, nil, []int{0}
		var box any = &v2Dict{}
		if h.kind == "list" {
			box = &v2List{}
		}
		if r.whole != nil || len(h.path) == 0 && len(r.data.kv) > 0 {
			v2Fail("line %d: the root is already written", n)
		}
		if len(h.path) > 0 {
			v2Write(r.data, h.path, box, n)
		} else {
			r.whole = box
		}
	} else if r.root == nil {
		v2Fail("line %d: child list without its parent list", n)
	}
	if r.known[h.id] != nil {
		v2Fail("line %d: list declared twice: %s", n, v2Label(h.id))
	}
	for _, u := range ups {
		f := r.kids[u]
		if f == nil {
			f = &v2Family{at: map[string]*v2Head{}}
			r.kids[u] = f
		}
		if f.at[h.id] == nil {
			f.list = append(f.list, h)
			f.at[h.id] = h
		}
	}
	r.heads, r.known[h.id] = append(r.heads, h), h
	for _, rule := range h.models {
		for _, x := range rule.parts {
			if x.kind == 't' {
				continue
			}
			r.cited[x.id] = true
			owners := []*v2Head{h}
			if x.kind == '^' {
				owners = nil
				for _, u := range ups {
					owners = append(owners, r.known[u])
				}
			}
			for _, t := range owners {
				if t != nil && t.given[x.id] && (t.kind == "list" || x.id != "key") {
					v2Fail("line %d: a rule cites %s, given by another rule", n, x.id)
				}
			}
		}
	}
}

func v2Label(id string) string {
	if id == "" {
		return "@"
	}
	return id
}

// close ends a section: are the numbers announced the right ones?
func (r *v2Reader) close() {
	for _, h := range r.heads {
		r.rows[h.id] += h.seen
		if h.n >= 0 && h.n != h.seen {
			r.warn("%s: %d rows announced, %d written", v2Label(h.id), h.n, h.seen)
		}
		if h.keys >= 0 && h.keys != h.seenKeys {
			r.warn("%s: %d keys announced, %d written", v2Label(h.id), h.keys, h.seenKeys)
		}
	}
}

func (r *v2Reader) row(line, body string, n int) {
	if r.root == nil {
		v2Fail("line %d: no list declared before this row", n)
	}
	depth := v2Skip(line, 0)
	if r.lenient {
		for len(r.widths) > 1 && depth < r.widths[len(r.widths)-1] {
			r.widths = r.widths[:len(r.widths)-1]
		}
		if depth > r.widths[len(r.widths)-1] {
			r.widths = append(r.widths, depth)
		}
		depth = len(r.widths) - 1
	}
	if depth > len(r.stack) {
		v2Fail("line %d: element without a parent (indentation)", n)
	}
	v2Deeper(depth)
	r.stack = r.stack[:depth]
	words, h := v2Split(body, v2Space), r.root
	var up *v2Line
	if depth > 0 {
		up = r.stack[depth-1]
		f := r.kids[up.head.id]
		if f == nil {
			v2Fail("line %d: no child list declared here", n)
		}
		h = f.list[0]
		if len(f.list) > 1 {
			h = nil
			if w := words[0]; w[len(w)-1] == '>' {
				if p, j := v2MustPath(w, 0); j == len(w)-1 {
					h = f.at[v2Path(p)]
				}
			}
			if h == nil {
				var names []string
				for i := 0; i < len(f.list) && i < 9; i++ {
					names = append(names, f.list[i].id)
				}
				v2Fail("line %d: 'name>' expected, one of %s", n, strings.Join(names, ", "))
			}
			words = words[1:]
		}
	}
	key := ""
	if h.kind != "list" {
		if len(words) == 0 {
			v2Fail("line %d: key expected", n)
		}
		key = v2ReadWord(words[0])
		words = words[1:]
	} else if len(words) == 1 && words[0] == "." {
		words = nil
	}
	l := &v2Line{head: h}
	l.o = r.cells(h.cols, words, "", l, n)
	if h.kind != "list" {
		l.say("key", "", "")
		l.said["key"] = v2Said{v2KeyValue(key), key}
	}
	r.rules(l, up, n)
	r.store(h, key, l.o, up, n)
	r.stack = append(r.stack, l)
}

// store puts an element in the list (or the object) that holds it.
func (r *v2Reader) store(h *v2Head, key string, o *v2Dict, up *v2Line, n int) {
	box := r.whole
	if up != nil {
		parent, last := up.o, len(h.path)-1
		for _, k := range h.path[:last] {
			parent = v2Within(parent, k, n)
		}
		v, there := parent.get(h.path[last])
		if !up.lists[h.id] {
			if there && !up.filled[h.id] {
				v2Fail("line %d: field written twice: %s", n, h.id)
			}
			v2Add(&up.lists, h.id)
			v = &v2Dict{}
			if h.kind == "list" {
				v = &v2List{}
			}
			if there { // a common value gives way to the list
				for i := range parent.kv {
					if parent.kv[i].Key == h.path[last] {
						parent.kv[i].Value = v
					}
				}
			} else {
				parent.put(h.path[last], v)
			}
		}
		box = v
	} else if len(h.path) > 0 {
		box = r.data
		for _, k := range h.path {
			box, _ = box.(*v2Dict).get(k)
		}
	}
	h.seen++
	if h.kind == "list" {
		list := box.(*v2List)
		list.items = append(list.items, o)
		return
	}
	dict := box.(*v2Dict)
	v, there := dict.get(key)
	if h.kind == "map" {
		if there {
			v2Fail("line %d: key written twice: %s", n, v2Show(key))
		}
		dict.put(key, o)
		return
	}
	if !there {
		h.seenKeys++
		v = &v2List{}
		dict.put(key, v)
	}
	list := v.(*v2List)
	list.items = append(list.items, o)
}

// TreeV2Options: Lenient accepts a wrong number of rows, cells missing at the end of a line and any width of
// indentation, and adds each of these to Warnings. MaxExpanded bounds what the rules of the headers may produce
// (0: 50,000,000 characters).
type TreeV2Options struct {
	Lenient     bool
	Warnings    *[]string
	MaxExpanded int
	// End demands the last line @end, tree + "\n@end": a text cut anywhere is then refused. This line may say the counts
	// again, "@end orders=8 lines=21": they are checked.
	End bool
}

// v2Numbered is a line of a text: its number, as it is, and without the spaces around it.
type v2Numbered struct {
	n          int
	line, body string
}

// v2Lines gives the lines of a text, but the empty ones, and the words of the line @end that ends it. end: this line has
// to be there.
func v2Lines(text string, end bool) (lines []v2Numbered, foot []string) {
	for i, line := range strings.Split(text, "\n") {
		if body := strings.Trim(line, v2Space); body != "" {
			lines = append(lines, v2Numbered{i + 1, line, body})
		}
	}
	if last := len(lines) - 1; last >= 0 && strings.HasPrefix(lines[last].line, "@end") && v2AtGap(lines[last].line, 4) {
		return lines[:last], v2Split(lines[last].body, v2Space)[1:]
	}
	if end {
		v2Fail("no @end: this text may be cut")
	}
	return lines, nil
}

// DecodeTreeV2 reads an Amthe tree, version 2, back into a JSON document, without ever guessing: anything unreadable is
// a *TreeIndentedError.
func DecodeTreeV2(text string, opts TreeV2Options) (data any, err error) {
	defer v2Catch(&err)
	r := &v2Reader{lenient: opts.Lenient, warnings: opts.Warnings, room: opts.MaxExpanded, data: &v2Dict{}, rows: map[string]int{}}
	if r.room <= 0 {
		r.room = v2MaxExpanded
	}
	lines, foot := v2Lines(text, opts.End)
	for _, l := range lines {
		switch {
		case strings.HasPrefix(l.line, "@="):
			v, j := v2Value(l.body, v2Skip(l.body, 2), 0)
			if j != len(l.body) || len(lines) > 1 || len(foot) > 0 {
				v2Fail("line %d: a root value stands alone", l.n)
			}
			return v2Plain(v), nil
		case l.line[0] != '@':
			r.row(l.line, l.body, l.n)
		case !v2AtGap(l.line, 1):
			r.header(l.body, l.n)
		default:
			if r.root != nil {
				v2Fail("line %d: root fields come first", l.n)
			}
			words := v2Split(l.body[1:], v2Space)
			if len(words) == 0 {
				words = []string{""}
			}
			for _, w := range words {
				p, rest, ok := v2ReadNamed(w)
				if !ok || len(p) != 1 {
					v2Fail("line %d: 'name=value' expected: %s", l.n, v2Show(w))
				}
				if v := r.givenValue(rest, w, l.n); v != any(v2Miss) {
					v2Write(r.data, p, v, l.n)
				}
			}
		}
	}
	r.close()
	for _, w := range foot {
		p, said, ok := v2ReadNamed(w)
		if !ok {
			v2Fail("@end: 'name=rows' expected: %s", v2Show(w))
		}
		if seen := r.rows[v2Path(p)]; said != strconv.Itoa(seen) {
			r.warn("@end: %s: %s rows announced, %d written", v2Path(p), v2Show(said), seen)
		}
	}
	if r.whole != nil {
		return v2Plain(r.whole), nil
	}
	return v2Plain(r.data), nil
}

// IsTreeV2 tells whether the text is an Amthe tree, version 2. Its first line in @ is enough: "@ name=", "@=", or a
// header without ":" (a v1 header always has one, and a v1 root begins with @@).
func IsTreeV2(text string) bool {
	i := 0
	if !strings.HasPrefix(text, "@") {
		if i = strings.Index(text, "\n@") + 1; i == 0 {
			return false
		}
	}
	line, _, _ := strings.Cut(text[i:], "\n")
	line = strings.Trim(line, v2Space)
	return v2AtGap(line, 1) || line[1] == '=' || v2ReadStart(line) != nil
}

// --- guide -----------------------------------------------------------------

const v2Demo = `{"status":"open","orders":[` +
	`{"id":"o1","client":"Anne Roy","total":12.5,"ship":{"city":"Laval","zip":"H7A"},"currency":"CAD",` +
	`"url":"https://x.io/o/o1","lines":[{"sku":"A7","qty":2},{"sku":"B1","qty":1}]},` +
	`{"id":"o2","client":"Cote","total":8,"ship":{"city":"Levis","zip":"G6V"},"currency":"CAD","note":"gift","url":"https://x.io/o/o2"},` +
	`{"id":"o3","client":"Morin","total":4,"currency":"CAD","url":"https://x.io/o/o3","lines":[{"sku":"A7","qty":9}]},` +
	`{"id":"o4","client":"Gagnon","total":31,"ship":{"city":"Gaspe","zip":"G4X"},"currency":"CAD","url":"https://x.io/o/o4"}]}`

var v2Guide = []struct{ use, text string }{
	{"", "AMTHE tree, same content as JSON:"},
	{"root", "`@ a=1`: document fields."},
	{"table", "`@name[N] a b`: N items, one per line, values in the order of columns a b."},
	{"missing", "`-`: no such field."},
	{"named", "`c=v` on a line: one more field."},
	{"object", "`o{x y}`: object o with fields x y, also in `{ }` on the lines."},
	{"map", "`@name{N} key a`: N entries, each line starts with its key."},
	{"child", "`@name[N]^parent`: child list, indented under its parent."},
	{"tag", "`name>`: line of the list name."},
	{"except", "`c=v` on an `@` line: every item has it, unless its line says `c=...`."},
	{"model", "`{id}` there: the item's id."},
	{"parent", "`{^id}` there: the parent's id."},
	{"part", "`{}` there: what the line gives; answer with the whole text."},
	{"inline", "`[a b]`: list. `{x=1}`: object."},
	{"unknown", "`?`: unknown."},
}

// v2Features gives the writings of a tree that need an explanation. The others (columns, name=value, lists...) are read
// better without one: measured on small models, docs/BENCHMARK_ARBRE_V2.md.
func v2Features(text string) map[string]bool {
	out, parents, given := map[string]bool{"": true}, map[string]bool{}, map[string]bool{}
	lines, _ := v2Lines(text, false)
	for _, l := range lines {
		line, row := l.line, l.line[0] != '@'
		if !row && !v2AtGap(line, 1) && line[1] != '=' {
			h, ups := v2ReadHead(l.body, l.n)
			out["part"] = out["part"] || len(h.parts) > 0
			for _, c := range h.cols {
				out["object"] = out["object"] || c.object
			}
			for _, u := range ups {
				out["tag"] = out["tag"] || u != "." && parents[u]
				out["child"] = out["child"] || u != "."
			}
			for _, u := range ups {
				parents[u] = true
			}
			for _, r := range h.models {
				for _, x := range r.parts {
					out["model"] = out["model"] || x.kind == 'r'
					out["parent"] = out["parent"] || x.kind == '^'
				}
			}
			for _, r := range append(append([]*v2Rule{}, h.common...), h.models...) {
				given[reV2Quoted.ReplaceAllString(v2Name(r.path[len(r.path)-1]), `""`)] = true
			}
			var values []string
			for _, r := range h.common {
				switch r.value.(type) {
				case *v2List, *v2Dict:
					values = append(values, v2Inline(v2Plain(r.value)))
				}
			}
			line = strings.Join(values, " ")
		}
		line = reV2Quoted.ReplaceAllString(line, `""`)
		out["missing"] = out["missing"] || row && reV2Gone.MatchString(line)
		out["unknown"] = out["unknown"] || reV2Unk.MatchString(line)
		if row {
			for _, m := range reV2Extra.FindAllStringSubmatch(line, -1) { // this row may contradict the header
				out["except"] = out["except"] || given[m[1][strings.LastIndex(m[1], ".")+1:]]
			}
		}
	}
	return out
}

// TreeV2Guide is the instruction for a model that READS an Amthe tree, version 2: one sentence, and only the rules of the
// text that cannot be guessed. Without a text (""): all the rules, and a demonstration.
func TreeV2Guide(text string) (guide string, err error) {
	defer v2Catch(&err)
	var used map[string]bool
	if text != "" {
		used = v2Features(text)
	}
	var out []string
	for _, g := range v2Guide {
		if used == nil || used[g.use] {
			out = append(out, g.text)
		}
	}
	if used == nil {
		demo, err := ParseJSON([]byte(v2Demo))
		if err != nil {
			return "", err
		}
		written, err := EncodeTreeV2(demo, "")
		if err != nil {
			return "", err
		}
		out = append(out, "Example, "+v2Demo+" is written:\n"+written)
	}
	return strings.Join(out, "\n"), nil
}
