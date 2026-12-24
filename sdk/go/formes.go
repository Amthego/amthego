// Specialised Amthe forms: an exact port of sdk/python/amthe_formes.py (and of
// the TypeScript SDK's formes.ts). Same text and same reading as Python,
// tested against sdk/typescript/test/formes_vectors.json.
//
//	serie         time series: start, step, then only the values
//	graphe        nodes in a table, edges "a>b"
//	conversation  messages {role, content}: "#role" then the raw text
//	appels        tool calls {name, arguments}: call syntax
//	matrice       vectors and matrices of numbers
//	mixte         object structure, lists of objects as tables of JSON cells
//	changements   JSON Patch operations (RFC 6902); Diff and Apply
//	relationnel   irregular data: condensed paths, strict tables, "?"
//
// Values are the tree values of tree.go: Object, []any, json.Number, string,
// bool, nil. A date format read back knows only %Y %m %d %H %M %S %%.
package amthe

import (
	"encoding/json"
	"errors"
	"math"
	"regexp"
	"strconv"
	"strings"
	"time"
	"unicode/utf16"
	"unicode/utf8"
)

func fErr(msg string) error { return &CompactError{Msg: msg} }

// fWrap turns errors of the indented tree into CompactError, as in Python.
func fWrap(err error) error {
	var ti *TreeIndentedError
	if errors.As(err, &ti) {
		return fErr(ti.Msg)
	}
	return err
}

var (
	reFName   = regexp.MustCompile(`^[A-Za-z_][A-Za-z0-9_.]*\n?$`)
	reFInt    = regexp.MustCompile(`^[+-]?\d+(?:_\d+)*$`)
	reSerieN  = regexp.MustCompile(`^([^` + sp + `]+)\[(\d+)\]$`)
	reNoeuds  = regexp.MustCompile(`^@noeuds ([^` + sp + `]+)\[(\d+)\]:([^\n]*)$`)
	reAretes  = regexp.MustCompile(`^@aretes ([^` + sp + `]+)\[(\d+)\] ([^` + sp + `]+)>([^` + sp + `]+):([^\n]*)$`)
	reCall    = regexp.MustCompile(`^([A-Za-z_][A-Za-z0-9_.]*)\(`)
	reArgName = regexp.MustCompile(`^[A-Za-z_][A-Za-z0-9_.]*`)
	reVecteur = regexp.MustCompile(`^@vecteur (\d+)$`)
	reMatrice = regexp.MustCompile(`^@matrice (\d+)x(\d+)$`)
	reMKey    = regexp.MustCompile(`^[^` + sp + `"?=#\-\[\]][^` + sp + `"]*$`)
	reMName   = regexp.MustCompile(`^[A-Za-z_][A-Za-z0-9_.\-]*$`)
	reCountE  = regexp.MustCompile(`\[\d+\]$`)
	reJSeq    = regexp.MustCompile(`^(?:"(?:[^"\\\n]|\\[^\n])*"|[A-Za-z_][A-Za-z0-9_.\-]*)=`)
	reMHead   = regexp.MustCompile(`^("(?:[^"\\\n]|\\[^\n])*"|[^` + sp + `"]*?)\[(\d+)\]:([^\n]*)$`)
	reMKeyOf  = regexp.MustCompile(`^([^\n]*?)(:(?: |$)|\[\d+\]:)`)
	reCountC  = regexp.MustCompile(`^\[\d+\]:`)
	reRKey    = regexp.MustCompile(`^[^` + sp + `"?=#\-\[\]{>](?:(?:[^` + sp + `">\[\]]| )*[^` + sp + `">\[\]])?$`)
	reRHead   = regexp.MustCompile(`^("(?:[^"\\\n]|\\[^\n])*"|[^` + sp + `"\[](?:[^"\[\n]*?[^` + sp + `"\[])??)(?:\[(\d+)\])?:((?: [^\n]*)?)$`)
	reRRoot   = regexp.MustCompile(`^\[(\d+)\]:([^\n]*)$`)
	reSpace   = regexp.MustCompile(`[` + sp + `]`)
)

// ------------------------------------------------------------ values

func asObj(v any) (Object, bool) { o, ok := v.(Object); return o, ok }

func objHas(o Object, k string) bool { _, ok := o.Get(k); return ok }

func objKeys(o Object) []string {
	out := make([]string, len(o))
	for i, kv := range o {
		out[i] = kv.Key
	}
	return out
}

func sameKeys(a, b Object) bool {
	if len(a) != len(b) {
		return false
	}
	for i := range a {
		if a[i].Key != b[i].Key {
			return false
		}
	}
	return true
}

func strIn(s string, list []string) bool {
	for _, x := range list {
		if x == s {
			return true
		}
	}
	return false
}

func copyObj(o Object) Object { return append(Object{}, o...) }

// fJ is json.dumps(v, ensure_ascii=False, separators=(",", ":")).
func fJ(v any) string { return pyJSON(v) }

func isNonFinite(n json.Number) bool {
	return n == "NaN" || n == "Infinity" || n == "-Infinity"
}

// numInt tells whether a number is a Python int (written without . e E).
func numInt(n json.Number) bool {
	return !isNonFinite(n) && !strings.ContainsAny(string(n), ".eE")
}

func numFloat(n json.Number) float64 {
	switch n {
	case "NaN":
		return math.NaN()
	case "Infinity":
		return math.Inf(1)
	case "-Infinity":
		return math.Inf(-1)
	}
	f, _ := strconv.ParseFloat(string(n), 64)
	return f
}

// floatNumber writes a float as Python does (NaN and Infinity included).
func floatNumber(f float64) json.Number {
	switch {
	case math.IsNaN(f):
		return "NaN"
	case math.IsInf(f, 1):
		return "Infinity"
	case math.IsInf(f, -1):
		return "-Infinity"
	}
	return json.Number(pyFloat(f))
}

func finiteNum(v any) bool {
	n, ok := v.(json.Number)
	if !ok || isNonFinite(n) {
		return false
	}
	f := numFloat(n)
	return !math.IsInf(f, 0) && !math.IsNaN(f)
}

func pyTruthy(v any) bool {
	switch x := v.(type) {
	case nil:
		return false
	case bool:
		return x
	case string:
		return x != ""
	case json.Number:
		f := numFloat(x)
		return f != 0 || math.IsNaN(f)
	case []any:
		return len(x) > 0
	case Object:
		return len(x) > 0
	}
	return true
}

// pyEq is Python's == between JSON values (True == 1, key order ignored).
func pyEq(a, b any) bool {
	num := func(x any) (json.Number, bool) {
		switch y := x.(type) {
		case json.Number:
			return y, true
		case bool:
			if y {
				return "1", true
			}
			return "0", true
		}
		return "", false
	}
	if na, ok := num(a); ok {
		nb, ok := num(b)
		if !ok {
			return false
		}
		if numInt(na) && numInt(nb) {
			ta, _, _ := numText(na)
			tb, _, _ := numText(nb)
			return ta == tb
		}
		return numFloat(na) == numFloat(nb)
	}
	switch x := a.(type) {
	case nil:
		return b == nil
	case string:
		y, ok := b.(string)
		return ok && x == y
	case []any:
		y, ok := b.([]any)
		if !ok || len(x) != len(y) {
			return false
		}
		for i := range x {
			if !pyEq(x[i], y[i]) {
				return false
			}
		}
		return true
	case Object:
		y, ok := b.(Object)
		if !ok || len(x) != len(y) {
			return false
		}
		for _, kv := range x {
			w, ok := y.Get(kv.Key)
			if !ok || !pyEq(kv.Value, w) {
				return false
			}
		}
		return true
	}
	return false
}

// PyEqual tells whether two JSON values are equal as Python compares them
// (1 == 1.0 == True, object key order ignored).
func PyEqual(a, b any) bool { return pyEq(a, b) }

func pyInt(v any) (int64, error) {
	if n, ok := v.(json.Number); ok && numInt(n) {
		return strconv.ParseInt(string(n), 10, 64)
	}
	s, ok := v.(string)
	if !ok {
		return 0, fErr("entier attendu : " + fJ(v))
	}
	t := trim(s)
	if !reFInt.MatchString(t) {
		return 0, fErr("entier attendu : " + pyString(s))
	}
	i, err := strconv.ParseInt(strings.ReplaceAll(t, "_", ""), 10, 64)
	if err != nil {
		return 0, fErr("entier trop grand : " + pyString(s))
	}
	return i, nil
}

// ------------------------------------------------------------ Python JSON

const jsonWS = " \t\n\r"

func skipJWS(s string, i int) int {
	for i < len(s) && strings.IndexByte(jsonWS, s[i]) >= 0 {
		i++
	}
	return i
}

var reJNumber = regexp.MustCompile(`^-?(?:0|[1-9][0-9]*)(\.[0-9]+)?([eE][-+]?[0-9]+)?`)

func jsonErr(s string, i int, what string) error {
	end := i + 40
	if end > len(s) {
		end = len(s)
	}
	if i > len(s) {
		i = len(s)
	}
	return fErr(what + " : " + pyString(s[i:end]))
}

func scanJString(s string, i int) (string, int, error) {
	// i: just after the opening quote
	var b strings.Builder
	for {
		j := i
		for j < len(s) && s[j] != '"' && s[j] != '\\' && s[j] >= 0x20 {
			j++
		}
		b.WriteString(s[i:j])
		if j >= len(s) {
			return "", 0, jsonErr(s, i, "chaine JSON non terminee")
		}
		switch s[j] {
		case '"':
			return b.String(), j + 1, nil
		case '\\':
		default:
			return "", 0, jsonErr(s, j, "caractere de controle dans une chaine JSON")
		}
		if j+1 >= len(s) {
			return "", 0, jsonErr(s, j, "echappement invalide")
		}
		e := s[j+1]
		simple := map[byte]string{'"': `"`, '\\': `\`, '/': "/", 'b': "\b", 'f': "\f", 'n': "\n", 'r': "\r", 't': "\t"}
		if r, ok := simple[e]; ok {
			b.WriteString(r)
			i = j + 2
			continue
		}
		if e != 'u' {
			return "", 0, jsonErr(s, j, "echappement invalide")
		}
		hex4 := func(at int) (rune, bool) {
			if at+4 > len(s) {
				return 0, false
			}
			v, err := strconv.ParseUint(s[at:at+4], 16, 16)
			return rune(v), err == nil
		}
		r, ok := hex4(j + 2)
		if !ok {
			return "", 0, jsonErr(s, j, "echappement \\u invalide")
		}
		i = j + 6
		if utf16.IsSurrogate(r) && r < 0xdc00 && i+6 <= len(s) && s[i] == '\\' && s[i+1] == 'u' {
			if lo, ok := hex4(i + 2); ok && lo >= 0xdc00 && lo <= 0xdfff {
				r = utf16.DecodeRune(r, lo)
				i += 6
			}
		}
		b.WriteRune(r)
	}
}

// rawDecode is json.JSONDecoder().raw_decode(s, i): one JSON value starting at i.
func rawDecode(s string, i int) (any, int, error) {
	if i >= len(s) {
		return nil, 0, jsonErr(s, i, "valeur JSON attendue")
	}
	switch s[i] {
	case '"':
		return scanJString(s, i+1)
	case '{':
		obj := Object{}
		i = skipJWS(s, i+1)
		if i < len(s) && s[i] == '}' {
			return obj, i + 1, nil
		}
		for {
			if i >= len(s) || s[i] != '"' {
				return nil, 0, jsonErr(s, i, "nom de champ JSON attendu")
			}
			key, j, err := scanJString(s, i+1)
			if err != nil {
				return nil, 0, err
			}
			i = skipJWS(s, j)
			if i >= len(s) || s[i] != ':' {
				return nil, 0, jsonErr(s, i, "« : » attendu")
			}
			val, j, err := rawDecode(s, skipJWS(s, i+1))
			if err != nil {
				return nil, 0, err
			}
			obj.set(key, val)
			i = skipJWS(s, j)
			if i < len(s) && s[i] == '}' {
				return obj, i + 1, nil
			}
			if i >= len(s) || s[i] != ',' {
				return nil, 0, jsonErr(s, i, "« , » ou « } » attendu")
			}
			i = skipJWS(s, i+1)
		}
	case '[':
		arr := []any{}
		i = skipJWS(s, i+1)
		if i < len(s) && s[i] == ']' {
			return arr, i + 1, nil
		}
		for {
			val, j, err := rawDecode(s, i)
			if err != nil {
				return nil, 0, err
			}
			arr = append(arr, val)
			i = skipJWS(s, j)
			if i < len(s) && s[i] == ']' {
				return arr, i + 1, nil
			}
			if i >= len(s) || s[i] != ',' {
				return nil, 0, jsonErr(s, i, "« , » ou « ] » attendu")
			}
			i = skipJWS(s, i+1)
		}
	}
	for _, w := range []struct {
		word string
		val  any
	}{{"null", nil}, {"true", true}, {"false", false}, {"NaN", json.Number("NaN")},
		{"Infinity", json.Number("Infinity")}, {"-Infinity", json.Number("-Infinity")}} {
		if strings.HasPrefix(s[i:], w.word) {
			return w.val, i + len(w.word), nil
		}
	}
	if m := reJNumber.FindString(s[i:]); m != "" {
		return json.Number(m), i + len(m), nil
	}
	return nil, 0, jsonErr(s, i, "valeur JSON attendue")
}

// loads is json.loads(s).
func loads(s string) (any, error) {
	v, end, err := rawDecode(s, skipJWS(s, 0))
	if err != nil {
		return nil, err
	}
	if skipJWS(s, end) != len(s) {
		return nil, jsonErr(s, end, "texte en trop apres la valeur JSON")
	}
	return v, nil
}

// ------------------------------------------------------------ cells

func fCell(v any) (string, error) {
	var blocks [][]string
	c := icell(v, &blocks)
	if len(blocks) > 0 {
		return "", fErr("texte multiligne : forme non adaptee")
	}
	return c, nil
}

func cells(o Object, cols []string) (string, error) {
	var blocks [][]string
	var out []string
	for _, c := range cols {
		v, _ := o.Get(c)
		out = append(out, icell(v, &blocks))
	}
	for _, kv := range o {
		if !strIn(kv.Key, cols) {
			out = append(out, iname(kv.Key)+"="+icell(kv.Value, &blocks))
		}
	}
	if len(blocks) > 0 {
		return "", fErr("texte multiligne : forme non adaptee")
	}
	if len(out) == 0 {
		return ".", nil
	}
	return strings.Join(out, " "), nil
}

func cellValue(raw string) (any, error) {
	v, _, err := cellIn(raw)
	return v, err
}

func uncells(line string, cols []string, n int) (Object, error) {
	toks, err := rawTokens(trim(line))
	if err != nil {
		return nil, err
	}
	if len(toks) == 1 && toks[0] == "." {
		toks = nil
	}
	if len(toks) < len(cols) {
		return nil, fErr("ligne " + strconv.Itoa(n) + " : " + strconv.Itoa(len(cols)) + " valeurs attendues")
	}
	obj := Object{}
	for k, c := range cols {
		val, blk, err := cellIn(toks[k])
		if err != nil {
			return nil, err
		}
		if blk >= 0 {
			return nil, fErr("ligne " + strconv.Itoa(n) + " : bloc non permis ici")
		}
		obj.set(c, val)
	}
	if err := namedInto(&obj, toks[len(cols):]); err != nil {
		return nil, err
	}
	return obj, nil
}

func namedInto(obj *Object, toks []string) error {
	for _, t := range toks {
		name, raw, err := named(t)
		if err != nil {
			return err
		}
		var val any = ""
		if raw != "" {
			if val, err = cellValue(raw); err != nil {
				return err
			}
		}
		obj.set(name, val)
	}
	return nil
}

// colNames reads header columns as cells, then as text (Python str()).
func colNames(toks []string) ([]string, error) {
	out := make([]string, len(toks))
	for i, t := range toks {
		v, err := cellValue(t)
		if err != nil {
			return nil, err
		}
		out[i] = pyStr(v)
	}
	return out, nil
}

// pyStr is Python's str() of a value read back.
func pyStr(v any) string {
	switch x := v.(type) {
	case nil:
		return "None"
	case bool:
		if x {
			return "True"
		}
		return "False"
	case string:
		return x
	case json.Number:
		s, _, _ := numText(x)
		return s
	}
	return fJ(v)
}

func rootFields(d Object, skip []string) ([]string, error) {
	var extra []string
	var blocks [][]string
	for _, kv := range d {
		if !strIn(kv.Key, skip) {
			extra = append(extra, iname(kv.Key)+"="+icell(kv.Value, &blocks))
		}
	}
	if len(extra) == 0 {
		return nil, nil
	}
	if len(blocks) > 0 {
		return nil, fErr("texte multiligne a la racine : forme non adaptee")
	}
	return []string{"@@ " + strings.Join(extra, " ")}, nil
}

func head(lines []string) (Object, int, error) {
	if len(lines) > 0 && strings.HasPrefix(lines[0], "@@ ") {
		toks, err := rawTokens(trim(lines[0][3:]))
		if err != nil {
			return nil, 0, err
		}
		out := Object{}
		if err := namedInto(&out, toks); err != nil {
			return nil, 0, err
		}
		return out, 1, nil
	}
	return Object{}, 0, nil
}

// ------------------------------------------------------------ dates (strptime / strftime)

var (
	timeKeys   = []string{"t", "time", "timestamp", "ts", "date", "datetime", "heure", "instant"}
	isoFormats = []string{"%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S+00:00",
		"%Y-%m-%dT%H:%MZ", "%Y-%m-%dT%H:%M", "%Y-%m-%d"}
	directives = map[byte]string{
		'Y': `(\d\d\d\d)`, 'm': `(1[0-2]|0[1-9]|[1-9])`, 'd': `(3[01]|[12]\d|0[1-9]|[1-9]| [1-9])`,
		'H': `(2[0-3]|[0-1]\d|\d| \d)`, 'M': `([0-5]\d|\d)`, 'S': `(6[0-1]|[0-5]\d|\d)`,
	}
	yearOne = time.Date(1, 1, 1, 0, 0, 0, 0, time.UTC).Unix()
	yearEnd = time.Date(9999, 12, 31, 23, 59, 59, 0, time.UTC).Unix()
)

func utcSecs(y, mo, d, h, mi, s int) (int64, error) {
	t := time.Date(y, time.Month(mo), d, h, mi, s, 0, time.UTC)
	if t.Year() != y || int(t.Month()) != mo || t.Day() != d || s > 59 {
		return 0, fErr("date invalide")
	}
	return t.Unix(), nil
}

// emptyO: Python 3.13 gives %OH, %OM, %OS, %Od, %Oe, %Om an empty pattern
// in the C locale (nothing is read).
var emptyO = map[string]bool{"OH": true, "OM": true, "OS": true, "Od": true, "Oe": true, "Om": true}

// strptime is datetime.strptime(s, fmt), in seconds UTC (Python 3.13). A
// directive is `%[-_0#]*[0-9]*[OE]?.`: flags and width change nothing when
// reading; `^` is refused, as Python does.
func strptime(s, f string) (int64, error) {
	var re strings.Builder
	var order []byte
	rs := []rune(f)
	for i := 0; i < len(rs); i++ {
		ch := rs[i]
		switch {
		case ch == '%':
			k := i + 1
			for k < len(rs) && strings.ContainsRune("-_0#", rs[k]) {
				k++
			}
			for k < len(rs) && rs[k] >= '0' && rs[k] <= '9' {
				k++
			}
			key := ""
			if k < len(rs) && (rs[k] == 'O' || rs[k] == 'E') {
				key = string(rs[k])
				k++
			}
			if k < len(rs) {
				key += string(rs[k])
				k++
			}
			i = k - 1
			if key == "e" {
				key = "d" // %e: the same group as %d
			}
			if key == "%" {
				re.WriteString("%")
				continue
			}
			if emptyO[key] {
				continue
			}
			pat, ok := "", false
			if len(key) == 1 {
				pat, ok = directives[key[0]]
			}
			if !ok {
				return 0, fErr("format de date non pris en charge : %" + key)
			}
			for _, o := range order {
				if o == key[0] {
					return 0, fErr("format de date : %" + key + " en double")
				}
			}
			re.WriteString(pat)
			order = append(order, key[0])
		case isSpace(ch):
			for i+1 < len(rs) && isSpace(rs[i+1]) {
				i++
			}
			re.WriteString(`[` + sp + `]+`)
		default:
			re.WriteString(regexp.QuoteMeta(string(ch)))
		}
	}
	rx, err := regexp.Compile(`(?i)^` + re.String() + `$`)
	if err != nil {
		return 0, fErr("format de date illisible")
	}
	m := rx.FindStringSubmatch(s)
	if m == nil {
		return 0, fErr("date " + pyString(s) + " hors du format " + pyString(f))
	}
	v := map[byte]int{'Y': 1900, 'm': 1, 'd': 1, 'H': 0, 'M': 0, 'S': 0}
	for k, d := range order {
		n, _ := strconv.Atoi(strings.TrimSpace(m[k+1]))
		v[d] = n
	}
	return utcSecs(v['Y'], v['m'], v['d'], v['H'], v['M'], v['S'])
}

// strftime is datetime.strftime(fmt), as glibc: `%[_-0^#]*[0-9]*[EO]?c`.
// The last of `_`, `-`, `0` picks the padding; the width fills with zeros
// (`0`, or no flag) or spaces. %Y has no leading zeros, %e pads with spaces.
func strftime(secs int64, f string) (string, error) {
	if secs < yearOne || secs > yearEnd {
		return "", fErr("date hors de l'intervalle des annees 1 a 9999")
	}
	t := time.Unix(secs, 0).UTC()
	var b strings.Builder
	rs := []rune(f)
	for i := 0; i < len(rs); i++ {
		if rs[i] != '%' {
			b.WriteRune(rs[i])
			continue
		}
		k := i + 1
		pad := rune(0)
		for k < len(rs) && strings.ContainsRune("_-0^#", rs[k]) {
			if strings.ContainsRune("_-0", rs[k]) {
				pad = rs[k]
			}
			k++
		}
		width := 0
		for k < len(rs) && rs[k] >= '0' && rs[k] <= '9' {
			width = width*10 + int(rs[k]-'0')
			k++
			if width > 1024 {
				return "", fErr("format de date : largeur trop grande")
			}
		}
		mod := rune(0)
		if k < len(rs) && (rs[k] == 'E' || rs[k] == 'O') {
			mod = rs[k]
			k++
		}
		c := rune(0)
		if k < len(rs) {
			c = rs[k]
		}
		directive := string(rs[i:min(k+1, len(rs))])
		i = k
		fill := func(text string) string {
			delta := width - len(text)
			if delta <= 0 {
				return text
			}
			ch := " "
			if pad == '0' {
				ch = "0"
			}
			return strings.Repeat(ch, delta) + text
		}
		num := func(digits, v int) string {
			text := strconv.Itoa(v)
			if padding := max(digits, width) - len(text); pad != '-' && padding > 0 {
				ch := "0"
				if pad == '_' {
					ch = " "
				}
				text = strings.Repeat(ch, padding) + text
			}
			return fill(text)
		}
		switch {
		case c == 'Y' && mod != 'O':
			b.WriteString(num(1, t.Year()))
		case c == 'm' && mod != 'E':
			b.WriteString(num(2, int(t.Month())))
		case c == 'd' && mod != 'E':
			b.WriteString(num(2, t.Day()))
		case c == 'e' && mod != 'E':
			if pad == 0 {
				pad = '_'
			}
			b.WriteString(num(2, t.Day()))
		case c == 'H' && mod != 'E':
			b.WriteString(num(2, t.Hour()))
		case c == 'M' && mod != 'E':
			b.WriteString(num(2, t.Minute()))
		case c == 'S' && mod != 'E':
			b.WriteString(num(2, t.Second()))
		case c == '%' && mod == 0:
			b.WriteString(fill("%"))
		default:
			return "", fErr("format de date non pris en charge : " + directive)
		}
	}
	return b.String(), nil
}

func isoFormat(s string) string {
	for _, f := range isoFormats {
		t, err := strptime(s, f)
		if err != nil {
			continue
		}
		if back, err := strftime(t, f); err == nil && back == s {
			return f
		}
	}
	return ""
}

// stepSecs guards t0 + k*step against overflow (Python would then fail on the date range).
func stepSecs(t0, k, step int64) (int64, error) {
	if step != 0 && (k > math.MaxInt64/abs64(step)) {
		return 0, fErr("date hors de l'intervalle des annees 1 a 9999")
	}
	return t0 + k*step, nil
}

func abs64(x int64) int64 {
	if x < 0 {
		return -x
	}
	return x
}

// ------------------------------------------------------------ serie

func seriesParts(data any) (string, []any, Object, error) {
	if l, ok := data.([]any); ok {
		return "_", l, Object{}, nil
	}
	if o, ok := asObj(data); ok {
		var lists []string
		for _, kv := range o {
			if l, ok := kv.Value.([]any); ok && len(l) >= 3 {
				all := true
				for _, x := range l {
					if _, ok := asObj(x); !ok {
						all = false
					}
				}
				if all {
					lists = append(lists, kv.Key)
				}
			}
		}
		if len(lists) == 1 && reFName.MatchString(lists[0]) {
			root := Object{}
			for _, kv := range o {
				if kv.Key != lists[0] {
					root.set(kv.Key, kv.Value)
				}
			}
			l, _ := o.Get(lists[0])
			return lists[0], l.([]any), root, nil
		}
	}
	return "", nil, nil, fErr("pas une serie")
}

func encodeSerie(data any) (string, error) {
	name, pts0, root, err := seriesParts(data)
	if err != nil {
		return "", err
	}
	if len(pts0) < 3 {
		return "", fErr("pas une serie")
	}
	pts := make([]Object, len(pts0))
	for i, p := range pts0 {
		o, ok := asObj(p)
		if !ok {
			return "", fErr("pas une serie")
		}
		pts[i] = o
	}
	for _, p := range pts {
		if !sameKeys(p, pts[0]) {
			return "", fErr("serie : champs differents d'un point a l'autre")
		}
	}
	tkey, found := "", false
	for _, k := range objKeys(pts[0]) {
		if strIn(strings.ToLower(k), timeKeys) {
			tkey, found = k, true
			break
		}
	}
	if !found {
		return "", fErr("serie : pas de champ de temps")
	}
	ts := make([]any, len(pts))
	allInt, allStr := true, true
	for i, p := range pts {
		ts[i], _ = p.Get(tkey)
		n, ok := ts[i].(json.Number)
		if !ok || !numInt(n) {
			allInt = false
		}
		if _, ok := ts[i].(string); !ok {
			allStr = false
		}
	}
	var fmt_, de string
	var step int64
	switch {
	case allInt:
		ns := make([]int64, len(ts))
		for i, t := range ts {
			v, err := strconv.ParseInt(string(t.(json.Number)), 10, 64)
			if err != nil {
				return "", fErr("serie : entier trop grand")
			}
			ns[i] = v
		}
		step = ns[1] - ns[0]
		for i, t := range ns {
			if t != ns[0]+int64(i)*step {
				return "", fErr("serie : pas irregulier")
			}
		}
		de = fJ(ts[0])
	case allStr:
		s0 := ts[0].(string)
		fmt_ = isoFormat(s0)
		if fmt_ == "" {
			return "", fErr("serie : dates de formats differents")
		}
		for _, t := range ts {
			if isoFormat(t.(string)) != fmt_ {
				return "", fErr("serie : dates de formats differents")
			}
		}
		d0, err := strptime(s0, fmt_)
		if err != nil {
			return "", err
		}
		d1, err := strptime(ts[1].(string), fmt_)
		if err != nil {
			return "", err
		}
		step = d1 - d0
		for i, t := range ts {
			at, err := stepSecs(d0, int64(i), step)
			if err != nil {
				return "", err
			}
			got, err := strftime(at, fmt_)
			if err != nil {
				return "", err
			}
			if got != t.(string) {
				return "", fErr("serie : pas irregulier")
			}
		}
		de = s0
	default:
		return "", fErr("serie : temps ni entier ni date ISO")
	}
	var cols []string
	for _, k := range objKeys(pts[0]) {
		if k != tkey {
			cols = append(cols, k)
		}
	}
	deText := de
	if fmt_ != "" {
		if deText, err = fCell(de); err != nil {
			return "", err
		}
	}
	h := "@serie " + name + "[" + strconv.Itoa(len(pts)) + "] " + iname(tkey) + " de=" + deText + " pas=" + strconv.FormatInt(step, 10)
	if fmt_ != "" {
		fc, err := fCell(fmt_)
		if err != nil {
			return "", err
		}
		h += " format=" + fc
	}
	h += " :"
	for _, c := range cols {
		h += " " + iname(c)
	}
	lines, err := rootFields(root, nil)
	if err != nil {
		return "", err
	}
	lines = append(lines, h)
	for _, p := range pts {
		o := Object{}
		for _, c := range cols {
			v, _ := p.Get(c)
			o.set(c, v)
		}
		line, err := cells(o, cols)
		if err != nil {
			return "", err
		}
		lines = append(lines, line)
	}
	return strings.Join(lines, "\n"), nil
}

func decodeSerie(text string) (any, error) {
	lines := strings.Split(text, "\n")
	root, i, err := head(lines)
	if err != nil {
		return nil, err
	}
	h := ""
	if i < len(lines) {
		h = lines[i]
	}
	bad := fErr("ligne " + strconv.Itoa(i+1) + " : en-tete de serie illisible")
	if !strings.HasPrefix(h, "@serie ") || !strings.Contains(h, ":") {
		return nil, bad
	}
	toks, err := rawTokens(h[len("@serie "):])
	if err != nil {
		return nil, err
	}
	colon := -1
	for k, t := range toks {
		if t == ":" {
			colon = k
			break
		}
	}
	if colon < 0 {
		return nil, fErr("ligne " + strconv.Itoa(i+1) + " : « : » attendu avant les colonnes")
	}
	cols, err := colNames(toks[colon+1:])
	if err != nil {
		return nil, err
	}
	mm := reSerieN.FindStringSubmatch(toks[0])
	if mm == nil || len(toks) < 4 {
		return nil, bad
	}
	name := mm[1]
	n, err := strconv.Atoi(mm[2])
	if err != nil {
		return nil, bad
	}
	tv, err := cellValue(toks[1])
	if err != nil {
		return nil, err
	}
	tkey := pyStr(tv)
	nm := map[string]string{}
	hi := colon
	if hi < 2 {
		hi = 2
	}
	for _, t := range toks[2:hi] {
		k, v, err := named(t)
		if err != nil {
			return nil, err
		}
		nm[k] = v
	}
	pas, ok := nm["pas"]
	if !ok {
		return nil, fErr("ligne " + strconv.Itoa(i+1) + " : « pas= » attendu")
	}
	step, err := pyInt(pas)
	if err != nil {
		return nil, err
	}
	var fmtV any
	if f, ok := nm["format"]; ok {
		if fmtV, err = cellValue(f); err != nil {
			return nil, err
		}
	}
	rows := lines[i+1:]
	if len(rows) != n {
		return nil, fErr("serie : " + strconv.Itoa(n) + " points annonces, " + strconv.Itoa(len(rows)) + " ecrits")
	}
	deRaw, ok := nm["de"]
	if !ok {
		return nil, fErr("ligne " + strconv.Itoa(i+1) + " : « de= » attendu")
	}
	times := make([]any, 0, n)
	if pyTruthy(fmtV) {
		de, err := cellValue(deRaw)
		if err != nil {
			return nil, err
		}
		fs, ok1 := fmtV.(string)
		ds, ok2 := de.(string)
		if !ok1 || !ok2 {
			return nil, fErr("serie : format et debut : texte attendu")
		}
		d0, err := strptime(ds, fs)
		if err != nil {
			return nil, err
		}
		for k := 0; k < n; k++ {
			at, err := stepSecs(d0, int64(k), step)
			if err != nil {
				return nil, err
			}
			s, err := strftime(at, fs)
			if err != nil {
				return nil, err
			}
			times = append(times, s)
		}
	} else {
		start, err := loads(deRaw)
		if err != nil {
			return nil, err
		}
		if b, ok := start.(bool); ok {
			start = json.Number("0")
			if b {
				start = json.Number("1")
			}
		}
		for k := 0; k < n; k++ {
			sn, ok := start.(json.Number)
			if !ok {
				return nil, fErr("serie : debut : nombre attendu")
			}
			if numInt(sn) {
				v, err := strconv.ParseInt(string(sn), 10, 64)
				if err != nil {
					return nil, fErr("serie : entier trop grand")
				}
				times = append(times, json.Number(strconv.FormatInt(v+int64(k)*step, 10)))
			} else {
				times = append(times, floatNumber(numFloat(sn)+float64(int64(k)*step)))
			}
		}
	}
	pts := make([]any, len(rows))
	for k, row := range rows {
		u, err := uncells(row, cols, i+2+k)
		if err != nil {
			return nil, err
		}
		p := Object{{tkey, times[k]}}
		for _, kv := range u {
			p.set(kv.Key, kv.Value)
		}
		pts[k] = p
	}
	if name == "_" {
		return pts, nil
	}
	out := copyObj(root)
	out.set(name, pts)
	return out, nil
}

// ------------------------------------------------------------ graphe

var (
	nodeKeys  = []string{"nodes", "noeuds", "vertices"}
	edgeKeys  = []string{"edges", "links", "aretes"}
	graphEnds = [][2]string{{"source", "target"}, {"from", "to"}, {"src", "dst"}}
)

func objList(v any) ([]Object, bool) {
	l, ok := v.([]any)
	if !ok {
		return nil, false
	}
	out := make([]Object, len(l))
	for i, x := range l {
		o, ok := asObj(x)
		if !ok {
			return nil, false
		}
		out[i] = o
	}
	return out, true
}

func encodeGraphe(data any) (string, error) {
	d, ok := asObj(data)
	if !ok {
		return "", fErr("pas un graphe")
	}
	firstList := func(keys []string) string {
		for _, k := range keys {
			if v, ok := d.Get(k); ok {
				if _, ok := v.([]any); ok {
					return k
				}
			}
		}
		return ""
	}
	nk, ek := firstList(nodeKeys), firstList(edgeKeys)
	if nk == "" || ek == "" {
		return "", fErr("pas un graphe")
	}
	nv, _ := d.Get(nk)
	ev, _ := d.Get(ek)
	nodes, ok1 := objList(nv)
	edges, ok2 := objList(ev)
	if !ok1 || !ok2 || len(edges) == 0 {
		return "", fErr("pas un graphe")
	}
	var ends [2]string
	found := false
	for _, p := range graphEnds {
		all := true
		for _, e := range edges {
			if !objHas(e, p[0]) || !objHas(e, p[1]) {
				all = false
				break
			}
		}
		if all {
			ends, found = p, true
			break
		}
	}
	if found {
		for _, e := range edges {
			a, _ := e.Get(ends[0])
			b, _ := e.Get(ends[1])
			as, ok1 := a.(string)
			bs, ok2 := b.(string)
			if !ok1 || !ok2 || strings.Contains(as, ">") || as == "" || bs == "" {
				found = false
				break
			}
		}
	}
	if !found {
		return "", fErr("graphe : aretes sans source/cible textuelles")
	}
	var ncols, ecols []string
	if len(nodes) > 0 {
		for _, k := range objKeys(nodes[0]) {
			all := true
			for _, x := range nodes {
				if !objHas(x, k) {
					all = false
				}
			}
			if all {
				ncols = append(ncols, k)
			}
		}
	}
	isEnd := func(k string) bool { return k == ends[0] || k == ends[1] }
	for _, k := range objKeys(edges[0]) {
		if isEnd(k) {
			continue
		}
		all := true
		for _, x := range edges {
			if !objHas(x, k) {
				all = false
			}
		}
		if all {
			ecols = append(ecols, k)
		}
	}
	lines, err := rootFields(d, []string{nk, ek})
	if err != nil {
		return "", err
	}
	h := "@noeuds " + nk + "[" + strconv.Itoa(len(nodes)) + "]:"
	for _, c := range ncols {
		h += " " + iname(c)
	}
	lines = append(lines, h)
	for _, x := range nodes {
		line, err := cells(x, ncols)
		if err != nil {
			return "", err
		}
		lines = append(lines, line)
	}
	h = "@aretes " + ek + "[" + strconv.Itoa(len(edges)) + "] " + ends[0] + ">" + ends[1] + ":"
	for _, c := range ecols {
		h += " " + iname(c)
	}
	lines = append(lines, h)
	for _, e := range edges {
		av, _ := e.Get(ends[0])
		bv, _ := e.Get(ends[1])
		a, err := fCell(av)
		if err != nil {
			return "", err
		}
		b, err := fCell(bv)
		if err != nil {
			return "", err
		}
		if strings.HasPrefix(a, `"`) || strings.HasPrefix(b, `"`) {
			return "", fErr("graphe : identifiant de noeud a guillemets")
		}
		o := Object{}
		for _, kv := range e {
			if !isEnd(kv.Key) {
				o.set(kv.Key, kv.Value)
			}
		}
		rest, err := cells(o, ecols)
		if err != nil {
			return "", err
		}
		if rest == "." {
			lines = append(lines, a+">"+b)
		} else {
			lines = append(lines, a+">"+b+" "+rest)
		}
	}
	return strings.Join(lines, "\n"), nil
}

func decodeGraphe(text string) (any, error) {
	lines := strings.Split(text, "\n")
	root, i, err := head(lines)
	if err != nil {
		return nil, err
	}
	at := func(k int) string {
		if k < len(lines) {
			return lines[k]
		}
		return ""
	}
	m := reNoeuds.FindStringSubmatch(at(i))
	if m == nil {
		return nil, fErr("ligne " + strconv.Itoa(i+1) + " : « @noeuds » attendu")
	}
	nk := m[1]
	nn, _ := strconv.Atoi(m[2])
	ncols, err := colNames(fields(m[3]))
	if err != nil {
		return nil, err
	}
	nodes := make([]any, 0, nn)
	for k := 0; k < nn; k++ {
		if i+1+k >= len(lines) {
			return nil, fErr("ligne " + strconv.Itoa(i+2+k) + " : noeud attendu")
		}
		u, err := uncells(lines[i+1+k], ncols, i+2+k)
		if err != nil {
			return nil, err
		}
		nodes = append(nodes, u)
	}
	j := i + 1 + nn
	m = reAretes.FindStringSubmatch(at(j))
	if m == nil {
		return nil, fErr("ligne " + strconv.Itoa(j+1) + " : « @aretes » attendu")
	}
	ek := m[1]
	ne, _ := strconv.Atoi(m[2])
	sKey, tKey := m[3], m[4]
	ecols, err := colNames(fields(m[5]))
	if err != nil {
		return nil, err
	}
	if len(lines) != j+1+ne {
		return nil, fErr("graphe : " + strconv.Itoa(ne) + " aretes annoncees, " + strconv.Itoa(len(lines)-j-1) + " ecrites")
	}
	edges := make([]any, 0, ne)
	for k, line := range lines[j+1:] {
		hd, rest, _ := strings.Cut(line, " ")
		a, b, hasGt := strings.Cut(hd, ">")
		if !hasGt || a == "" || b == "" {
			return nil, fErr("ligne " + strconv.Itoa(j+2+k) + " : « source>cible » attendu")
		}
		av, err := cellValue(a)
		if err != nil {
			return nil, err
		}
		bv, err := cellValue(b)
		if err != nil {
			return nil, err
		}
		e := Object{}
		e.set(sKey, av)
		e.set(tKey, bv)
		if rest == "" {
			rest = "."
		}
		u, err := uncells(rest, ecols, j+2+k)
		if err != nil {
			return nil, err
		}
		for _, kv := range u {
			e.set(kv.Key, kv.Value)
		}
		edges = append(edges, e)
	}
	out := copyObj(root)
	out.set(nk, nodes)
	out.set(ek, edges)
	return out, nil
}

// ------------------------------------------------------------ conversation

func encodeConversation(data any) (string, error) {
	var msgs []any
	root := Object{}
	wrapped := false
	if l, ok := data.([]any); ok {
		msgs = l
	} else if o, ok := asObj(data); ok {
		v, has := o.Get("messages")
		l, isList := v.([]any)
		if !has || !isList {
			return "", fErr("pas une conversation")
		}
		msgs, wrapped = l, true
		for _, kv := range o {
			if kv.Key != "messages" {
				root.set(kv.Key, kv.Value)
			}
		}
	} else {
		return "", fErr("pas une conversation")
	}
	if len(msgs) == 0 {
		return "", fErr("conversation : messages sans role")
	}
	for _, m := range msgs {
		o, ok := asObj(m)
		r, _ := o.Get("role")
		rs, isStr := r.(string)
		if !ok || !isStr || !reFName.MatchString(rs) {
			return "", fErr("conversation : messages sans role")
		}
	}
	lines, err := rootFields(root, nil)
	if err != nil {
		return "", err
	}
	if wrapped {
		lines = append(lines, "@messages")
	} else {
		lines = append(lines, "@conversation")
	}
	for _, m := range msgs {
		msg := m.(Object)
		role, _ := msg.Get("role")
		h := "#" + role.(string)
		content, hasContent := msg.Get("content")
		var extra Object
		for _, kv := range msg {
			if kv.Key != "role" && kv.Key != "content" {
				extra = append(extra, kv)
			}
		}
		cs, isStr := content.(string)
		if !hasContent {
			h += " !"
		} else if !isStr {
			extra = append(Object{{"content", content}}, extra...)
		}
		var blocks [][]string
		for _, kv := range extra {
			h += " " + iname(kv.Key) + "=" + icell(kv.Value, &blocks)
		}
		if len(blocks) > 0 {
			return "", fErr("conversation : champ multiligne hors du texte")
		}
		lines = append(lines, h)
		if hasContent && isStr {
			for _, ln := range strings.Split(cs, "\n") {
				if strings.HasPrefix(ln, "#") || strings.HasPrefix(ln, `\`) {
					ln = `\` + ln
				}
				lines = append(lines, ln)
			}
		}
	}
	return strings.Join(lines, "\n"), nil
}

func decodeConversation(text string) (any, error) {
	lines := strings.Split(text, "\n")
	root, i, err := head(lines)
	if err != nil {
		return nil, err
	}
	if i >= len(lines) || (lines[i] != "@conversation" && lines[i] != "@messages") {
		return nil, fErr("ligne " + strconv.Itoa(i+1) + " : « @conversation » attendu")
	}
	wrapped := lines[i] == "@messages"
	var msgs []any
	var cur Object
	var body []string
	open, inBody := false, false
	closeMsg := func() {
		if open {
			if inBody {
				cur.set("content", strings.Join(body, "\n"))
			}
			msgs = append(msgs, cur)
		}
	}
	for k, ln := range lines[i+1:] {
		n := i + 2 + k
		if strings.HasPrefix(ln, "#") {
			closeMsg()
			toks, err := rawTokens(ln[1:])
			if err != nil {
				return nil, err
			}
			if len(toks) == 0 || !reFName.MatchString(toks[0]) {
				return nil, fErr("ligne " + strconv.Itoa(n) + " : « #role » attendu")
			}
			c := Object{{"role", toks[0]}}
			rest := toks[1:]
			noContent := len(rest) > 0 && rest[0] == "!"
			if noContent {
				rest = rest[1:]
			}
			if err := namedInto(&c, rest); err != nil {
				return nil, err
			}
			cur, open = c, true
			inBody = !(noContent || objHas(c, "content"))
			body = []string{}
		} else {
			if !open || !inBody {
				return nil, fErr("ligne " + strconv.Itoa(n) + " : texte hors d'un message")
			}
			if strings.HasPrefix(ln, `\`) {
				ln = ln[1:]
			}
			body = append(body, ln)
		}
	}
	closeMsg()
	if msgs == nil {
		msgs = []any{}
	}
	if !wrapped {
		if len(root) > 0 {
			return nil, fErr("conversation : champs de racine sans « @messages »")
		}
		return msgs, nil
	}
	out := copyObj(root)
	out.set("messages", msgs)
	return out, nil
}

// ------------------------------------------------------------ appels

func encodeAppels(data any) (string, error) {
	var calls []any
	many := false
	if o, ok := asObj(data); ok {
		calls = []any{o}
	} else if l, ok := data.([]any); ok && len(l) > 0 {
		calls, many = l, true
	} else {
		return "", fErr("pas un appel")
	}
	lines := []string{"@appel"}
	if many {
		lines[0] = "@appels"
	}
	key := func(k string) string {
		if reFName.MatchString(k) {
			return k
		}
		return fJ(k)
	}
	for _, c := range calls {
		o, ok := asObj(c)
		bad := fErr("appel : {name, arguments} attendu, dans cet ordre")
		if !ok || len(o) < 2 || o[0].Key != "name" || o[1].Key != "arguments" {
			return "", bad
		}
		name, isStr := o[0].Value.(string)
		args, isObj := asObj(o[1].Value)
		if !isStr || !reFName.MatchString(name) || !isObj {
			return "", bad
		}
		var as, ex []string
		for _, kv := range args {
			as = append(as, key(kv.Key)+"="+fJ(kv.Value))
		}
		for _, kv := range o[2:] {
			ex = append(ex, key(kv.Key)+"="+fJ(kv.Value))
		}
		line := name + "(" + strings.Join(as, ", ") + ")"
		if len(ex) > 0 {
			line += " " + strings.Join(ex, " ")
		}
		lines = append(lines, line)
	}
	return strings.Join(lines, "\n"), nil
}

// kvList reads key=JSON pairs separated by "," (or spaces) up to stop.
func kvList(s string, i int, stop byte, n int) (Object, int, error) {
	out := Object{}
	ln := strconv.Itoa(n)
	for {
		for i < len(s) && (s[i] == ' ' || s[i] == ',') {
			i++
		}
		if i >= len(s) {
			if stop != 0 {
				return nil, 0, fErr("ligne " + ln + " : « " + string(stop) + " » manquant")
			}
			return out, i, nil
		}
		if stop != 0 && s[i] == stop {
			return out, i + 1, nil
		}
		var k string
		if s[i] == '"' {
			v, j, err := rawDecode(s, i)
			if err != nil {
				return nil, 0, err
			}
			k, i = pyStr(v), j
		} else {
			m := reArgName.FindString(s[i:])
			if m == "" {
				return nil, 0, fErr("ligne " + ln + " : nom d'argument attendu")
			}
			k = m
			i += len(m)
		}
		if i >= len(s) || s[i] != '=' {
			return nil, 0, fErr("ligne " + ln + " : « = » attendu apres " + pyString(k))
		}
		val, j, err := rawDecode(s, i+1)
		if err != nil {
			return nil, 0, fErr("ligne " + ln + " : valeur JSON attendue pour " + pyString(k))
		}
		i = j
		if objHas(out, k) {
			return nil, 0, fErr("ligne " + ln + " : " + pyString(k) + " en double")
		}
		out.set(k, val)
	}
}

func decodeAppels(text string) (any, error) {
	lines := strings.Split(text, "\n")
	if lines[0] != "@appel" && lines[0] != "@appels" {
		return nil, fErr("ligne 1 : « @appel » ou « @appels » attendu")
	}
	calls := []any{}
	for k, ln := range lines[1:] {
		n := k + 2
		m := reCall.FindStringSubmatch(ln)
		if m == nil {
			return nil, fErr("ligne " + strconv.Itoa(n) + " : « nom(...) » attendu")
		}
		args, i, err := kvList(ln, len(m[0]), ')', n)
		if err != nil {
			return nil, err
		}
		extra, _, err := kvList(ln, i, 0, n)
		if err != nil {
			return nil, err
		}
		c := Object{{"name", m[1]}, {"arguments", args}}
		for _, kv := range extra {
			c.set(kv.Key, kv.Value)
		}
		calls = append(calls, c)
	}
	if lines[0] == "@appel" {
		if len(calls) != 1 {
			return nil, fErr("« @appel » : un seul appel attendu")
		}
		return calls[0], nil
	}
	return calls, nil
}

// ------------------------------------------------------------ matrice

func encodeMatrice(data any) (string, error) {
	l, ok := data.([]any)
	if ok && len(l) > 0 {
		allNum := true
		for _, x := range l {
			if !finiteNum(x) {
				allNum = false
			}
		}
		if allNum {
			parts := make([]string, len(l))
			for i, x := range l {
				parts[i] = fJ(x)
			}
			return "@vecteur " + strconv.Itoa(len(l)) + "\n" + strings.Join(parts, " "), nil
		}
		width := -1
		rows := make([]string, len(l))
		good := true
		for i, r := range l {
			rl, ok := r.([]any)
			if !ok || len(rl) == 0 || (width >= 0 && len(rl) != width) {
				good = false
				break
			}
			width = len(rl)
			parts := make([]string, len(rl))
			for k, x := range rl {
				if !finiteNum(x) {
					good = false
					break
				}
				parts[k] = fJ(x)
			}
			rows[i] = strings.Join(parts, " ")
		}
		if good {
			return "@matrice " + strconv.Itoa(len(l)) + "x" + strconv.Itoa(width) + "\n" + strings.Join(rows, "\n"), nil
		}
	}
	return "", fErr("pas un vecteur ni une matrice de nombres")
}

func decodeMatrice(text string) (any, error) {
	lines := strings.Split(text, "\n")
	if m := reVecteur.FindStringSubmatch(lines[0]); m != nil {
		vals := []any{}
		for _, w := range fields(strings.Join(lines[1:], " ")) {
			v, err := loads(w)
			if err != nil {
				return nil, err
			}
			vals = append(vals, v)
		}
		n, _ := strconv.Atoi(m[1])
		if len(vals) != n {
			return nil, fErr("vecteur : taille ou nombre illisible")
		}
		for _, v := range vals {
			if !finiteNum(v) {
				return nil, fErr("vecteur : taille ou nombre illisible")
			}
		}
		return vals, nil
	}
	m := reMatrice.FindStringSubmatch(lines[0])
	if m == nil {
		return nil, fErr("ligne 1 : « @vecteur N » ou « @matrice RxC » attendu")
	}
	r, _ := strconv.Atoi(m[1])
	c, _ := strconv.Atoi(m[2])
	rows := []any{}
	for _, ln := range lines[1:] {
		row := []any{}
		for _, w := range fields(ln) {
			v, err := loads(w)
			if err != nil {
				return nil, err
			}
			row = append(row, v)
		}
		rows = append(rows, row)
	}
	if len(rows) != r {
		return nil, fErr("matrice : dimensions differentes de l'en-tete")
	}
	for _, row := range rows {
		if len(row.([]any)) != c {
			return nil, fErr("matrice : dimensions differentes de l'en-tete")
		}
	}
	return rows, nil
}

// ------------------------------------------------------------ mixte

func onlyUnknownKey(o Object) bool { return len(o) == 1 && o[0].Key == UnknownKey }

func mkey(k string) string {
	if k != "" && reMKey.MatchString(k) && !strings.HasSuffix(k, ":") && !strings.Contains(k, ": ") && !reCountE.MatchString(k) {
		return k
	}
	return fJ(k)
}

func mcol(k string) string {
	if reMName.MatchString(k) {
		return k
	}
	return fJ(k)
}

func tableOk(v any) ([]Object, bool) {
	l, ok := objList(v)
	if !ok || len(l) < 2 {
		return nil, false
	}
	for _, x := range l {
		if len(x) == 0 || onlyUnknownKey(x) {
			return nil, false
		}
	}
	return l, true
}

func encodeMixte(data any) (string, error) {
	var lines []string
	table := func(key string, rows []Object, ind string) {
		var cols []string
		for _, k := range objKeys(rows[0]) {
			all := true
			for _, r := range rows {
				if !objHas(r, k) {
					all = false
				}
			}
			if all {
				cols = append(cols, k)
			}
		}
		h := ind + key + "[" + strconv.Itoa(len(rows)) + "]:"
		for _, c := range cols {
			h += " " + mcol(c)
		}
		lines = append(lines, h)
		for _, r := range rows {
			var cs []string
			for _, c := range cols {
				v, _ := r.Get(c)
				cs = append(cs, fJ(v))
			}
			for _, kv := range r {
				if !strIn(kv.Key, cols) {
					cs = append(cs, mcol(kv.Key)+"="+fJ(kv.Value))
				}
			}
			if len(cs) == 0 {
				lines = append(lines, ind+"  .")
			} else {
				lines = append(lines, ind+"  "+strings.Join(cs, " "))
			}
		}
	}
	var obj func(d Object, ind string)
	obj = func(d Object, ind string) {
		for _, kv := range d {
			key := mkey(kv.Key)
			v := kv.Value
			if rows, ok := tableOk(v); ok {
				table(key, rows, ind)
				continue
			}
			if o, ok := asObj(v); ok && len(o) > 0 && !onlyUnknownKey(o) {
				lines = append(lines, ind+key+":")
				obj(o, ind+"  ")
				continue
			}
			if l, ok := v.([]any); ok && len(l) > 0 && anyContainer(l) {
				lines = append(lines, ind+key+":")
				for _, x := range l {
					lines = append(lines, ind+"  - "+fJ(x))
				}
				continue
			}
			lines = append(lines, ind+key+": "+fJ(v))
		}
	}
	if o, ok := asObj(data); ok && len(o) > 0 && !onlyUnknownKey(o) {
		obj(o, "")
	} else if rows, ok := tableOk(data); ok {
		table("", rows, "")
	} else {
		return "= " + fJ(data), nil
	}
	return strings.Join(lines, "\n"), nil
}

func anyContainer(l []any) bool {
	for _, x := range l {
		switch x.(type) {
		case Object, []any:
			return true
		}
	}
	return false
}

// jsonSeq reads JSON values separated by spaces, then name=value pairs.
func jsonSeq(s string, i, n int) ([]any, Object, error) {
	var vals []any
	nm := Object{}
	ln := strconv.Itoa(n)
	for {
		for i < len(s) && s[i] == ' ' {
			i++
		}
		if i >= len(s) {
			return vals, nm, nil
		}
		if m := reJSeq.FindString(s[i:]); m != "" {
			key := m[:len(m)-1]
			if strings.HasPrefix(key, `"`) {
				kv, err := loads(key)
				if err != nil {
					return nil, nil, err
				}
				key = pyStr(kv)
			}
			v, j, err := rawDecode(s, i+len(m))
			if err != nil {
				return nil, nil, fErr("ligne " + ln + " : valeur JSON attendue apres " + key + "=")
			}
			i = j
			nm.set(key, v)
			continue
		}
		if len(nm) > 0 {
			return nil, nil, fErr("ligne " + ln + " : valeur apres un champ nom=valeur")
		}
		v, j, err := rawDecode(s, i)
		if err != nil {
			return nil, nil, fErr("ligne " + ln + " : valeur JSON attendue")
		}
		i = j
		vals = append(vals, v)
	}
}

func indentOf(ln string) int {
	i := 0
	for i < len(ln) && ln[i] == ' ' {
		i++
	}
	return i
}

func sliceFrom(s string, i int) string {
	if i >= len(s) {
		return ""
	}
	return s[i:]
}

func sliceRange(s string, i, j int) string {
	if i >= len(s) {
		return ""
	}
	if j > len(s) {
		j = len(s)
	}
	return s[i:j]
}

func decodeMixte(text string) (any, error) {
	lines := strings.Split(text, "\n")
	pos := 0
	readTable := func(body string, ind int) ([]any, error) {
		m := reMHead.FindStringSubmatch(body)
		if m == nil {
			return nil, fErr("ligne " + strconv.Itoa(pos) + " : en-tete de table illisible")
		}
		toks, err := rawTokens(m[3])
		if err != nil {
			return nil, err
		}
		cols := make([]string, len(toks))
		for k, t := range toks {
			if strings.HasPrefix(t, `"`) {
				v, err := loads(t)
				if err != nil {
					return nil, err
				}
				t = pyStr(v)
			}
			cols[k] = t
		}
		count, _ := strconv.Atoi(m[2])
		rows := []any{}
		for k := 0; k < count; k++ {
			if pos >= len(lines) || indentOf(lines[pos]) != ind+2 {
				return nil, fErr("ligne " + strconv.Itoa(pos+1) + " : ligne de table attendue")
			}
			row := lines[pos][ind+2:]
			pos++
			var vals []any
			nm := Object{}
			if trim(row) != "." {
				if vals, nm, err = jsonSeq(row, 0, pos); err != nil {
					return nil, err
				}
			}
			if len(vals) != len(cols) {
				return nil, fErr("ligne " + strconv.Itoa(pos) + " : " + strconv.Itoa(len(cols)) + " valeurs attendues")
			}
			r := Object{}
			for x, c := range cols {
				r.set(c, vals[x])
			}
			for _, kv := range nm {
				r.set(kv.Key, kv.Value)
			}
			rows = append(rows, r)
		}
		return rows, nil
	}
	keyOf := func(body string, n int) (string, string, error) {
		if strings.HasPrefix(body, `"`) {
			v, j, err := rawDecode(body, 0)
			if err != nil {
				return "", "", err
			}
			return pyStr(v), body[j:], nil
		}
		m := reMKeyOf.FindStringSubmatch(body)
		if m == nil || m[1] == "" {
			return "", "", fErr("ligne " + strconv.Itoa(n) + " : « cle: valeur » attendu")
		}
		return m[1], body[len(m[1]):], nil
	}
	var obj func(ind int) (Object, error)
	obj = func(ind int) (Object, error) {
		out := Object{}
		for pos < len(lines) {
			ln := lines[pos]
			if trim(ln) == "" {
				pos++
				continue
			}
			if indentOf(ln) < ind {
				break
			}
			if indentOf(ln) > ind {
				return nil, fErr("ligne " + strconv.Itoa(pos+1) + " : indentation inattendue")
			}
			body := ln[ind:]
			pos++
			n := pos
			key, rest, err := keyOf(body, n)
			if err != nil {
				return nil, err
			}
			if objHas(out, key) {
				return nil, fErr("ligne " + strconv.Itoa(n) + " : cle en double " + pyString(key))
			}
			switch {
			case reCountC.MatchString(rest):
				src := body
				if strings.HasPrefix(body, `"`) {
					src = fJ(key) + rest
				}
				rows, err := readTable(src, ind)
				if err != nil {
					return nil, err
				}
				out.set(key, rows)
			case rest == ":":
				if pos < len(lines) && sliceRange(lines[pos], ind+2, ind+4) == "- " && indentOf(lines[pos]) == ind+2 {
					items := []any{}
					for pos < len(lines) && indentOf(lines[pos]) == ind+2 && strings.HasPrefix(sliceFrom(lines[pos], ind+2), "- ") {
						v, err := loads(sliceFrom(lines[pos], ind+4))
						if err != nil {
							return nil, fErr("ligne " + strconv.Itoa(pos+1) + " : valeur JSON attendue apres « - »")
						}
						items = append(items, v)
						pos++
					}
					out.set(key, items)
				} else {
					o, err := obj(ind + 2)
					if err != nil {
						return nil, err
					}
					out.set(key, o)
				}
			case strings.HasPrefix(rest, ": "):
				v, err := loads(rest[2:])
				if err != nil {
					return nil, fErr("ligne " + strconv.Itoa(n) + " : valeur JSON attendue")
				}
				out.set(key, v)
			default:
				return nil, fErr("ligne " + strconv.Itoa(n) + " : « : » attendu apres la cle")
			}
		}
		return out, nil
	}
	restBlank := func() bool {
		for _, ln := range lines[pos:] {
			if trim(ln) != "" {
				return false
			}
		}
		return true
	}
	if strings.HasPrefix(text, "= ") {
		return loads(text[2:])
	}
	if reMHead.MatchString(lines[0]) && strings.HasPrefix(lines[0], "[") {
		pos = 1
		rows, err := readTable(lines[0], 0)
		if err != nil {
			return nil, err
		}
		if !restBlank() {
			return nil, fErr("ligne " + strconv.Itoa(pos+1) + " : texte en trop")
		}
		return rows, nil
	}
	result, err := obj(0)
	if err != nil {
		return nil, err
	}
	if pos < len(lines) && !restBlank() {
		return nil, fErr("ligne " + strconv.Itoa(pos+1) + " : texte en trop")
	}
	return result, nil
}

// ------------------------------------------------------------ changements

var (
	patchOps  = map[string]string{"replace": "~", "add": "+", "remove": "-", "move": ">", "copy": "&", "test": "="}
	patchSym  = map[byte]string{'~': "replace", '+': "add", '-': "remove", '>': "move", '&': "copy", '=': "test"}
	patchWant = map[string][]string{
		"replace": {"op", "path", "value"}, "add": {"op", "path", "value"}, "test": {"op", "path", "value"},
		"remove": {"op", "path"}, "move": {"op", "from", "path"}, "copy": {"op", "from", "path"},
	}
)

func patchPath(p string) string {
	if p != "" && !strings.Contains(p, " ") && !strings.HasPrefix(p, `"`) && !strings.Contains(p, "\n") && !strings.Contains(p, "\t") {
		return p
	}
	return fJ(p)
}

func encodeChangements(data any) (string, error) {
	l, ok := data.([]any)
	if !ok || len(l) == 0 {
		return "", fErr("pas une liste d'operations")
	}
	lines := []string{"@changements"}
	for _, x := range l {
		op, ok := asObj(x)
		if !ok {
			return "", fErr("operation JSON Patch attendue")
		}
		kv, _ := op.Get("op")
		kind, ok1 := kv.(string)
		pv, hasPath := op.Get("path")
		p, ok2 := pv.(string)
		if !ok1 || !ok2 || !hasPath {
			return "", fErr("operation JSON Patch attendue")
		}
		sym, known := patchOps[kind]
		if !known {
			return "", fErr("operation JSON Patch attendue")
		}
		want := patchWant[kind]
		if len(op) != len(want) {
			return "", fErr("operation " + kind + " : champs attendus")
		}
		for _, w := range want {
			if !objHas(op, w) {
				return "", fErr("operation " + kind + " : champs attendus")
			}
		}
		switch kind {
		case "move", "copy":
			fv, _ := op.Get("from")
			from, ok := fv.(string)
			if !ok {
				return "", fErr("from : texte attendu")
			}
			lines = append(lines, sym+" "+patchPath(from)+" "+patchPath(p))
		case "remove":
			lines = append(lines, "- "+patchPath(p))
		default:
			v, _ := op.Get("value")
			lines = append(lines, sym+" "+patchPath(p)+" "+fJ(v))
		}
	}
	return strings.Join(lines, "\n"), nil
}

func decodeChangements(text string) (any, error) {
	lines := strings.Split(text, "\n")
	if lines[0] != "@changements" {
		return nil, fErr("ligne 1 : « @changements » attendu")
	}
	out := []any{}
	pathAt := func(s string, i int) (string, int, error) {
		if i < len(s) && s[i] == '"' {
			v, j, err := rawDecode(s, i)
			if err != nil {
				return "", 0, err
			}
			return pyStr(v), j, nil
		}
		j := strings.IndexByte(s[i:], ' ')
		if j < 0 {
			return s[i:], len(s), nil
		}
		return s[i : i+j], i + j, nil
	}
	for k, ln := range lines[1:] {
		n := strconv.Itoa(k + 2)
		kind, known := "", false
		if len(ln) > 0 {
			kind, known = patchSym[ln[0]]
		}
		if utf8.RuneCountInString(ln) < 3 || !known || ln[1] != ' ' {
			return nil, fErr("ligne " + n + " : « ~ + - > & = » suivi d'un espace attendu")
		}
		rest := ln[2:]
		p1, i, err := pathAt(rest, 0)
		if err != nil {
			return nil, err
		}
		if kind == "remove" {
			if i != len(rest) {
				return nil, fErr("ligne " + n + " : texte en trop apres le chemin")
			}
			out = append(out, Object{{"op", kind}, {"path", p1}})
			continue
		}
		if i >= len(rest) || rest[i] != ' ' {
			return nil, fErr("ligne " + n + " : deuxieme element attendu")
		}
		if kind == "move" || kind == "copy" {
			p2, j, err := pathAt(rest, i+1)
			if err != nil {
				return nil, err
			}
			if j != len(rest) {
				return nil, fErr("ligne " + n + " : texte en trop")
			}
			out = append(out, Object{{"op", kind}, {"from", p1}, {"path", p2}})
			continue
		}
		val, j, err := rawDecode(rest, i+1)
		if err != nil {
			return nil, fErr("ligne " + n + " : valeur JSON attendue")
		}
		if j != len(rest) {
			return nil, fErr("ligne " + n + " : texte en trop apres la valeur")
		}
		out = append(out, Object{{"op", kind}, {"path", p1}, {"value", val}})
	}
	return out, nil
}

func esc(k string) string {
	return strings.ReplaceAll(strings.ReplaceAll(k, "~", "~0"), "/", "~1")
}

// pyType names the Python type of a JSON value (int and float are distinct).
func pyType(v any) string {
	switch x := v.(type) {
	case nil:
		return "none"
	case bool:
		return "bool"
	case string:
		return "str"
	case json.Number:
		if numInt(x) {
			return "int"
		}
		return "float"
	case []any:
		return "list"
	case Object:
		return "dict"
	}
	return "?"
}

// Diff gives the JSON Patch operations that turn old into next
// (Apply(old, Diff(old, next)) has the value of next). Objects field by
// field; lists element by element, then additions or removals at the end;
// otherwise a replacement.
func Diff(old, next any) []any {
	o, _ := normalize(old)
	n, _ := normalize(next)
	return diffAt(o, n, "")
}

func diffAt(old, next any, at string) []any {
	ops := []any{}
	if a, ok := asObj(old); ok {
		if b, ok := asObj(next); ok {
			for _, kv := range a {
				w, has := b.Get(kv.Key)
				if !has {
					ops = append(ops, Object{{"op", "remove"}, {"path", at + "/" + esc(kv.Key)}})
				} else {
					ops = append(ops, diffAt(kv.Value, w, at+"/"+esc(kv.Key))...)
				}
			}
			for _, kv := range b {
				if !objHas(a, kv.Key) {
					ops = append(ops, Object{{"op", "add"}, {"path", at + "/" + esc(kv.Key)}, {"value", kv.Value}})
				}
			}
			return ops
		}
	}
	if a, ok := old.([]any); ok {
		if b, ok := next.([]any); ok {
			m := len(a)
			if len(b) < m {
				m = len(b)
			}
			for i := 0; i < m; i++ {
				ops = append(ops, diffAt(a[i], b[i], at+"/"+strconv.Itoa(i))...)
			}
			for i := len(a) - 1; i > len(b)-1; i-- {
				ops = append(ops, Object{{"op", "remove"}, {"path", at + "/" + strconv.Itoa(i)}})
			}
			for i := len(a); i < len(b); i++ {
				ops = append(ops, Object{{"op", "add"}, {"path", at + "/-"}, {"value", b[i]}})
			}
			return ops
		}
	}
	if pyType(old) == pyType(next) && pyEq(old, next) {
		return ops
	}
	return append(ops, Object{{"op", "replace"}, {"path", at}, {"value", next}})
}

func cloneJSON(v any) any {
	switch x := v.(type) {
	case []any:
		out := make([]any, len(x))
		for i, e := range x {
			out[i] = cloneJSON(e)
		}
		return out
	case Object:
		out := make(Object, len(x))
		for i, kv := range x {
			out[i] = KV{kv.Key, cloneJSON(kv.Value)}
		}
		return out
	}
	return v
}

type impossible struct{ msg string }

func (e *impossible) Error() string { return e.msg }

func listIndex(d []any, k string, insert bool) (int, error) {
	i64, err := pyInt(k)
	if err != nil {
		return 0, &impossible{"index invalide : " + pyString(k)}
	}
	// Clamped to just outside the list before the int conversion
	// (CodeQL go/incorrect-integer-conversion); the checks below decide.
	if n := int64(len(d)); i64 > n+1 {
		i64 = n + 1
	} else if i64 < -n-1 {
		i64 = -n - 1
	}
	i := int(i64)
	if i < 0 {
		i += len(d)
	}
	if insert {
		if i < 0 {
			i = 0
		}
		if i > len(d) {
			i = len(d)
		}
		return i, nil
	}
	if i < 0 || i >= len(d) {
		return 0, &impossible{"index hors de la liste : " + k}
	}
	return i, nil
}

func stepInto(d any, k string) (any, error) {
	switch x := d.(type) {
	case *[]any:
		i, err := listIndex(*x, k, false)
		if err != nil {
			return nil, err
		}
		return (*x)[i], nil
	case *Object:
		v, ok := x.Get(k)
		if !ok {
			return nil, &impossible{"champ absent : " + pyString(k)}
		}
		return v, nil
	}
	return nil, &impossible{"ni objet ni liste sous " + pyString(k)}
}

// Apply applies JSON Patch operations (add, remove, replace, move, copy,
// test) to a copy of doc. It returns a CompactError if an operation fails.
func Apply(doc any, ops []any) (any, error) {
	d0, err := normalize(doc)
	if err != nil {
		return nil, fErr(err.Error())
	}
	nops, err := normalize(ops)
	if err != nil {
		return nil, fErr(err.Error())
	}
	out, err := applyOps(toMutable(cloneJSON(d0)), nops.([]any))
	if err != nil {
		var im *impossible
		if errors.As(err, &im) {
			return nil, fErr("operation impossible : " + im.msg)
		}
		return nil, err
	}
	return fromMutable(out), nil
}

// toMutable turns lists and objects into pointers, so they can be changed in place.
func toMutable(v any) any {
	switch x := v.(type) {
	case []any:
		out := make([]any, len(x))
		for i, e := range x {
			out[i] = toMutable(e)
		}
		return &out
	case Object:
		out := make(Object, len(x))
		for i, kv := range x {
			out[i] = KV{kv.Key, toMutable(kv.Value)}
		}
		return &out
	}
	return v
}

func fromMutable(v any) any {
	switch x := v.(type) {
	case *[]any:
		out := make([]any, len(*x))
		for i, e := range *x {
			out[i] = fromMutable(e)
		}
		return out
	case *Object:
		out := make(Object, len(*x))
		for i, kv := range *x {
			out[i] = KV{kv.Key, fromMutable(kv.Value)}
		}
		return out
	}
	return v
}

func applyOps(d any, ops []any) (any, error) {
	parts := func(p any) ([]string, error) {
		if s, ok := p.(string); ok && s == "" {
			return nil, nil
		}
		s, ok := p.(string)
		if !ok || !strings.HasPrefix(s, "/") {
			return nil, fErr("chemin invalide : " + fJ(p))
		}
		ps := strings.Split(s[1:], "/")
		for i, x := range ps {
			ps[i] = strings.ReplaceAll(strings.ReplaceAll(x, "~1", "/"), "~0", "~")
		}
		return ps, nil
	}
	get := func(x any, ps []string) (any, error) {
		var err error
		for _, k := range ps {
			if x, err = stepInto(x, k); err != nil {
				return nil, err
			}
		}
		return x, nil
	}
	field := func(op any, k string) (any, error) {
		o, ok := asObj(fromMutable(op))
		if !ok {
			return nil, &impossible{"champ " + k + " absent de l'operation"}
		}
		v, ok := o.Get(k)
		if !ok {
			return nil, &impossible{"champ " + k + " absent de l'operation"}
		}
		return v, nil
	}
	remove := func(par any, last string) error {
		switch x := par.(type) {
		case *[]any:
			i, err := listIndex(*x, last, false)
			if err != nil {
				return err
			}
			*x = append((*x)[:i], (*x)[i+1:]...)
		case *Object:
			if !objHas(*x, last) {
				return &impossible{"champ absent : " + pyString(last)}
			}
			out := Object{}
			for _, kv := range *x {
				if kv.Key != last {
					out = append(out, kv)
				}
			}
			*x = out
		default:
			return &impossible{"ni objet ni liste"}
		}
		return nil
	}
	for _, op := range ops {
		pv, err := field(op, "path")
		if err != nil {
			return nil, err
		}
		ps, err := parts(pv)
		if err != nil {
			return nil, err
		}
		kv, err := field(op, "op")
		if err != nil {
			return nil, err
		}
		kind, _ := kv.(string)
		var value any
		haveValue := false
		if kind == "move" || kind == "copy" {
			fv, err := field(op, "from")
			if err != nil {
				return nil, err
			}
			fp, err := parts(fv)
			if err != nil {
				return nil, err
			}
			v, err := get(d, fp)
			if err != nil {
				return nil, err
			}
			value, haveValue = toMutable(cloneJSON(fromMutable(v))), true
			if kind == "move" {
				par, err := get(d, fp[:max(0, len(fp)-1)])
				if err != nil {
					return nil, err
				}
				if len(fp) == 0 {
					return nil, &impossible{"chemin vide"}
				}
				if err := remove(par, fp[len(fp)-1]); err != nil {
					return nil, err
				}
			}
			kind = "add"
		}
		val := func() (any, error) {
			if haveValue {
				return value, nil
			}
			v, err := field(op, "value")
			if err != nil {
				return nil, err
			}
			return toMutable(cloneJSON(v)), nil
		}
		if kind == "test" {
			got, err := get(d, ps)
			if err != nil {
				return nil, err
			}
			want, err := field(op, "value")
			if err != nil {
				return nil, err
			}
			if !pyEq(fromMutable(got), want) {
				return nil, fErr("test echoue : " + pyStr(pv))
			}
			continue
		}
		if len(ps) == 0 {
			if kind == "remove" {
				return nil, fErr("retrait de la racine")
			}
			if d, err = val(); err != nil {
				return nil, err
			}
			continue
		}
		par, err := get(d, ps[:len(ps)-1])
		if err != nil {
			return nil, err
		}
		last := ps[len(ps)-1]
		switch x := par.(type) {
		case *[]any:
			switch kind {
			case "add":
				v, err := val()
				if err != nil {
					return nil, err
				}
				if last == "-" {
					*x = append(*x, v)
				} else {
					at, err := listIndex(*x, last, true)
					if err != nil {
						return nil, err
					}
					*x = append((*x)[:at], append([]any{v}, (*x)[at:]...)...)
				}
			case "remove":
				if err := remove(x, last); err != nil {
					return nil, err
				}
			default:
				at, err := listIndex(*x, last, false)
				if err != nil {
					return nil, err
				}
				v, err := val()
				if err != nil {
					return nil, err
				}
				(*x)[at] = v
			}
		case *Object:
			switch {
			case kind == "remove":
				if err := remove(x, last); err != nil {
					return nil, err
				}
			case kind == "replace" && !objHas(*x, last):
				return nil, fErr("replace sur un champ absent : " + pyStr(pv))
			default:
				v, err := val()
				if err != nil {
					return nil, err
				}
				x.set(last, v)
			}
		default:
			return nil, &impossible{"ni objet ni liste"}
		}
	}
	return d, nil
}

// ------------------------------------------------------------ relationnel

func rkeyBare(k string) bool {
	return k != "" && reRKey.MatchString(k) && !strings.HasSuffix(k, ":") && !strings.Contains(k, ": ") &&
		!strings.Contains(k, "  ") && !reCountE.MatchString(k)
}

func rkey(k string) string {
	if rkeyBare(k) {
		return k
	}
	return fJ(k)
}

func rcol(k string) string {
	if rkeyBare(k) && !reSpace.MatchString(k) {
		return k
	}
	return fJ(k)
}

func nonEmpty(x any) bool {
	switch y := x.(type) {
	case []any:
		return len(y) > 0
	case Object:
		return len(y) > 0
	}
	return false
}

func rval(v any) string {
	if IsUnknown(v) {
		d := v.(Object)[0].Value.(Object)
		if len(d) > 0 {
			return "?" + fJ(d)
		}
		return "?"
	}
	return fJ(v)
}

func regularTable(v any) ([]Object, []string) {
	l, ok := objList(v)
	if !ok || len(l) < 2 {
		return nil, nil
	}
	for _, x := range l {
		if len(x) == 0 || IsUnknown(x) || !sameKeys(x, l[0]) {
			return nil, nil
		}
	}
	return l, objKeys(l[0])
}

func nestedItems(l []any) bool {
	for _, x := range l {
		if nonEmpty(x) && !IsUnknown(x) {
			return true
		}
	}
	return false
}

func encodeRelationnel(data any) (string, error) {
	var lines []string
	var obj func(d Object, ind string)
	var items func(seq []any, ind string)
	valueLines := func(key string, v any, ind string) {
		p := []string{key}
		for {
			o, ok := asObj(v)
			if !ok || len(o) != 1 || IsUnknown(o) || !rkeyBare(p[len(p)-1]) || !rkeyBare(o[0].Key) {
				break
			}
			p = append(p, o[0].Key)
			v = o[0].Value
		}
		h := ind + rkey(key)
		if len(p) > 1 {
			h = ind + strings.Join(p, ">")
		}
		if rows, cols := regularTable(v); rows != nil {
			line := h + "[" + strconv.Itoa(len(rows)) + "]:"
			for _, c := range cols {
				line += " " + rcol(c)
			}
			lines = append(lines, line)
			for _, x := range rows {
				vals := make([]string, len(cols))
				for i, c := range cols {
					cv, _ := x.Get(c)
					vals[i] = rval(cv)
				}
				lines = append(lines, ind+"  "+strings.Join(vals, " "))
			}
		} else if l, ok := v.([]any); ok && len(l) > 0 && nestedItems(l) {
			lines = append(lines, h+"["+strconv.Itoa(len(l))+"]:")
			items(l, ind+"  ")
		} else if o, ok := asObj(v); ok && len(o) > 0 && !IsUnknown(o) {
			lines = append(lines, h+":")
			obj(o, ind+"  ")
		} else {
			lines = append(lines, h+": "+rval(v))
		}
	}
	obj = func(d Object, ind string) {
		for _, kv := range d {
			valueLines(kv.Key, kv.Value, ind)
		}
	}
	items = func(seq []any, ind string) {
		for _, x := range seq {
			if o, ok := asObj(x); ok && len(o) > 0 && !IsUnknown(o) {
				start := len(lines)
				obj(o, ind+"  ")
				lines[start] = ind + "- " + lines[start][len(ind)+2:]
			} else {
				lines = append(lines, ind+"- "+rval(x))
			}
		}
	}
	if o, ok := asObj(data); ok && len(o) > 0 && !IsUnknown(o) {
		obj(o, "")
		return strings.Join(lines, "\n"), nil
	}
	if rows, cols := regularTable(data); rows != nil {
		line := "[" + strconv.Itoa(len(rows)) + "]:"
		for _, c := range cols {
			line += " " + rcol(c)
		}
		lines = append(lines, line)
		for _, x := range rows {
			vals := make([]string, len(cols))
			for i, c := range cols {
				cv, _ := x.Get(c)
				vals[i] = rval(cv)
			}
			lines = append(lines, "  "+strings.Join(vals, " "))
		}
		return strings.Join(lines, "\n"), nil
	}
	if l, ok := data.([]any); ok && len(l) > 0 && nestedItems(l) {
		lines = append(lines, "["+strconv.Itoa(len(l))+"]:")
		items(l, "  ")
		return strings.Join(lines, "\n"), nil
	}
	return "= " + rval(data), nil
}

func rparseValue(raw string, n int) (any, error) {
	raw = trim(raw)
	ln := strconv.Itoa(n)
	if strings.HasPrefix(raw, "?") {
		rest := raw[1:]
		var details any = Object{}
		if rest != "" {
			v, err := loads(rest)
			if err != nil {
				return nil, fErr("ligne " + ln + " : « ?{...} » attendu")
			}
			details = v
		}
		d, ok := asObj(details)
		if !ok {
			return nil, fErr("ligne " + ln + " : details de l'inconnu : objet JSON attendu")
		}
		return Object{{UnknownKey, d}}, nil
	}
	v, err := loads(raw)
	if err != nil {
		return nil, fErr("ligne " + ln + " : valeur JSON attendue")
	}
	return v, nil
}

func rsplitKey(body string, n int) ([]string, int, string, error) {
	m := reRHead.FindStringSubmatchIndex(body)
	if m == nil {
		return nil, 0, "", fErr("ligne " + strconv.Itoa(n) + " : « cle: valeur » attendu")
	}
	raw := body[m[2]:m[3]]
	var p []string
	if strings.HasPrefix(raw, `"`) {
		v, err := loads(raw)
		if err != nil {
			return nil, 0, "", err
		}
		p = []string{pyStr(v)}
	} else {
		p = strings.Split(raw, ">")
		for _, x := range p {
			if x == "" {
				return nil, 0, "", fErr("ligne " + strconv.Itoa(n) + " : chemin invalide : " + pyString(raw))
			}
		}
	}
	count := -1
	if m[4] >= 0 {
		count, _ = strconv.Atoi(body[m[4]:m[5]])
	}
	return p, count, body[m[6]:m[7]], nil
}

func mergeRel(a, b any, key string, n int) (any, error) {
	ao, ok1 := asObj(a)
	bo, ok2 := asObj(b)
	if ok1 && ok2 && !IsUnknown(ao) && !IsUnknown(bo) {
		out := copyObj(ao)
		for _, kv := range bo {
			if cur, has := out.Get(kv.Key); has {
				m, err := mergeRel(cur, kv.Value, kv.Key, n)
				if err != nil {
					return nil, err
				}
				out.set(kv.Key, m)
			} else {
				out.set(kv.Key, kv.Value)
			}
		}
		return out, nil
	}
	return nil, fErr("ligne " + strconv.Itoa(n) + " : cle en double " + pyString(key))
}

func isJSONScalar(body string) bool {
	if _, err := loads(body); err == nil {
		return true
	}
	return strings.HasPrefix(body, "?")
}

func rowValues(row string, n int) ([]any, error) {
	var vals []any
	i := 0
	for i < len(row) {
		for i < len(row) && row[i] == ' ' {
			i++
		}
		if i >= len(row) {
			break
		}
		if row[i] == '?' {
			j := i + 1
			var details any = Object{}
			if j < len(row) && row[j] == '{' {
				v, k, err := rawDecode(row, j)
				if err != nil {
					return nil, err
				}
				details, j = v, k
			}
			vals = append(vals, Object{{UnknownKey, details}})
			i = j
			continue
		}
		v, j, err := rawDecode(row, i)
		if err != nil {
			return nil, fErr("ligne " + strconv.Itoa(n) + " : valeur JSON attendue")
		}
		vals = append(vals, v)
		i = j
	}
	return vals, nil
}

func decodeRelationnel(text string) (any, error) {
	lines := strings.Split(text, "\n")
	pos := 0
	nest := func(p []string, value any) (string, any) {
		for k := len(p) - 1; k >= 1; k-- {
			value = Object{{p[k], value}}
		}
		return p[0], value
	}
	var obj func(ind int, first *string) (Object, error)
	var items func(ind int) ([]any, error)
	entry := func(body string, ind, n int) (string, any, error) {
		p, count, rest, err := rsplitKey(body, n)
		if err != nil {
			return "", nil, err
		}
		if count >= 0 {
			if colsText := trim(rest); colsText != "" {
				toks, err := rawTokens(colsText)
				if err != nil {
					return "", nil, err
				}
				cols := make([]string, len(toks))
				for k, t := range toks {
					if strings.HasPrefix(t, `"`) {
						v, err := loads(t)
						if err != nil {
							return "", nil, err
						}
						t = pyStr(v)
					}
					cols[k] = t
				}
				rows := []any{}
				for k := 0; k < count; k++ {
					if pos >= len(lines) || indentOf(lines[pos]) != ind+2 {
						return "", nil, fErr("ligne " + strconv.Itoa(pos+1) + " : ligne de table attendue")
					}
					row := lines[pos][ind+2:]
					pos++
					vals, err := rowValues(row, pos)
					if err != nil {
						return "", nil, err
					}
					if len(vals) != len(cols) {
						return "", nil, fErr("ligne " + strconv.Itoa(pos) + " : " + strconv.Itoa(len(cols)) + " valeurs attendues")
					}
					r := Object{}
					for x, c := range cols {
						r.set(c, vals[x])
					}
					rows = append(rows, r)
				}
				k, v := nest(p, rows)
				return k, v, nil
			}
			got, err := items(ind + 2)
			if err != nil {
				return "", nil, err
			}
			if len(got) != count {
				return "", nil, fErr("ligne " + strconv.Itoa(n) + " : [" + strconv.Itoa(count) + "] annonce")
			}
			k, v := nest(p, got)
			return k, v, nil
		}
		if trim(rest) != "" {
			v, err := rparseValue(rest, n)
			if err != nil {
				return "", nil, err
			}
			k, v := nest(p, v)
			return k, v, nil
		}
		o, err := obj(ind+2, nil)
		if err != nil {
			return "", nil, err
		}
		k, v := nest(p, o)
		return k, v, nil
	}
	obj = func(ind int, first *string) (Object, error) {
		out := Object{}
		for {
			var body string
			var n int
			if first != nil {
				body, n, first = *first, pos, nil
			} else {
				for pos < len(lines) && trim(lines[pos]) == "" {
					pos++
				}
				if pos >= len(lines) || indentOf(lines[pos]) < ind {
					break
				}
				if indentOf(lines[pos]) > ind {
					return nil, fErr("ligne " + strconv.Itoa(pos+1) + " : indentation inattendue")
				}
				body = lines[pos][ind:]
				if strings.HasPrefix(body, "- ") || body == "-" {
					break
				}
				pos++
				n = pos
			}
			key, value, err := entry(body, ind, n)
			if err != nil {
				return nil, err
			}
			if cur, has := out.Get(key); has {
				if value, err = mergeRel(cur, value, key, n); err != nil {
					return nil, err
				}
			}
			out.set(key, value)
		}
		if len(out) == 0 {
			return nil, fErr("ligne " + strconv.Itoa(pos+1) + " : objet vide (ecrire {})")
		}
		return out, nil
	}
	items = func(ind int) ([]any, error) {
		out := []any{}
		for pos < len(lines) && trim(lines[pos]) != "" && indentOf(lines[pos]) == ind && strings.HasPrefix(lines[pos][ind:], "- ") {
			body := lines[pos][ind+2:]
			pos++
			n := pos
			if reRHead.MatchString(body) && !strings.HasPrefix(body, "{") && !strings.HasPrefix(body, "[") && !isJSONScalar(body) {
				o, err := obj(ind+2, &body)
				if err != nil {
					return nil, err
				}
				out = append(out, o)
			} else {
				v, err := rparseValue(body, n)
				if err != nil {
					return nil, err
				}
				out = append(out, v)
			}
		}
		return out, nil
	}
	if strings.HasPrefix(text, "= ") {
		return rparseValue(text[2:], 1)
	}
	var result any
	if reRRoot.MatchString(lines[0]) {
		pos = 1
		_, v, err := entry("_root"+lines[0], 0, 1)
		if err != nil {
			return nil, err
		}
		result = v
	} else {
		o, err := obj(0, nil)
		if err != nil {
			return nil, err
		}
		result = o
	}
	for _, ln := range lines[pos:] {
		if trim(ln) != "" {
			return nil, fErr("ligne " + strconv.Itoa(pos+1) + " : texte en trop")
		}
	}
	return result, nil
}

// ------------------------------------------------------------ registry

// Forms lists the specialised forms, in the order of the Python SDK.
var Forms = []string{"serie", "graphe", "conversation", "appels", "matrice", "mixte", "changements", "relationnel"}

func guardEncode(fn func(any) (string, error)) func(any) (string, error) {
	return func(data any) (string, error) {
		d, err := normalize(data)
		if err != nil {
			return "", fErr(err.Error())
		}
		s, err := fn(d)
		return s, fWrap(err)
	}
}

func guardDecode(fn func(string) (any, error)) func(string) (any, error) {
	return func(text string) (any, error) {
		v, err := fn(text)
		return v, fWrap(err)
	}
}

// FormEncoders writes a document in each specialised form (CompactError if the form does not fit).
var FormEncoders = map[string]func(any) (string, error){
	"serie": guardEncode(encodeSerie), "graphe": guardEncode(encodeGraphe),
	"conversation": guardEncode(encodeConversation), "appels": guardEncode(encodeAppels),
	"matrice": guardEncode(encodeMatrice), "mixte": guardEncode(encodeMixte),
	"changements": guardEncode(encodeChangements), "relationnel": guardEncode(encodeRelationnel),
}

// FormDecoders reads each specialised form back.
var FormDecoders = map[string]func(string) (any, error){
	"serie": guardDecode(decodeSerie), "graphe": guardDecode(decodeGraphe),
	"conversation": guardDecode(decodeConversation), "appels": guardDecode(decodeAppels),
	"matrice": guardDecode(decodeMatrice), "mixte": guardDecode(decodeMixte),
	"changements": guardDecode(decodeChangements), "relationnel": guardDecode(decodeRelationnel),
}

// EncodeSerie writes a time series: start, step, then only the values.
func EncodeSerie(data any) (string, error) { return FormEncoders["serie"](data) }

// DecodeSerie reads a time series back.
func DecodeSerie(text string) (any, error) { return FormDecoders["serie"](text) }

// EncodeGraphe writes a graph: nodes in a table, edges "a>b".
func EncodeGraphe(data any) (string, error) { return FormEncoders["graphe"](data) }

// DecodeGraphe reads a graph back.
func DecodeGraphe(text string) (any, error) { return FormDecoders["graphe"](text) }

// EncodeConversation writes messages {role, content}: "#role" then the raw text.
func EncodeConversation(data any) (string, error) { return FormEncoders["conversation"](data) }

// DecodeConversation reads a conversation back.
func DecodeConversation(text string) (any, error) { return FormDecoders["conversation"](text) }

// EncodeAppels writes tool calls {name, arguments} in call syntax.
func EncodeAppels(data any) (string, error) { return FormEncoders["appels"](data) }

// DecodeAppels reads tool calls back.
func DecodeAppels(text string) (any, error) { return FormDecoders["appels"](text) }

// EncodeMatrice writes a vector or a matrix of numbers.
func EncodeMatrice(data any) (string, error) { return FormEncoders["matrice"](data) }

// DecodeMatrice reads a vector or a matrix back.
func DecodeMatrice(text string) (any, error) { return FormDecoders["matrice"](text) }

// EncodeMixte writes an object structure, lists of objects as tables of JSON cells.
func EncodeMixte(data any) (string, error) { return FormEncoders["mixte"](data) }

// DecodeMixte reads the mixte form back.
func DecodeMixte(text string) (any, error) { return FormDecoders["mixte"](text) }

// EncodeChangements writes JSON Patch operations.
func EncodeChangements(data any) (string, error) { return FormEncoders["changements"](data) }

// DecodeChangements reads JSON Patch operations back.
func DecodeChangements(text string) (any, error) { return FormDecoders["changements"](text) }

// EncodeRelationnel writes irregular data: condensed paths, strict tables, "?".
func EncodeRelationnel(data any) (string, error) { return FormEncoders["relationnel"](data) }

// DecodeRelationnel reads the relationnel form back.
func DecodeRelationnel(text string) (any, error) { return FormDecoders["relationnel"](text) }
