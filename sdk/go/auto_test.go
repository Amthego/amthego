package amthe

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
)

// Polymorphic Amthe: same choice of form, same text, same reading and same
// refusals as the Python SDK (vectors from scripts/make_auto_vectors.py).
func loadAutoVectors(t *testing.T) Object {
	t.Helper()
	b, err := os.ReadFile(filepath.Join("..", "typescript", "test", "auto_vectors.json"))
	if err != nil {
		t.Fatal(err)
	}
	v, err := ParseJSON(b)
	if err != nil {
		t.Fatal(err)
	}
	return v.(Object)
}

func TestAutoCandidatesAndKind(t *testing.T) {
	v := loadAutoVectors(t)
	for k, e := range vget(v, "docs").([]any) {
		data := vget(e, "data")
		got := Candidates(data, formOrder)
		want := vget(e, "candidates").(Object)
		if len(got) != len(want) {
			t.Errorf("document %d: forms %v, Python %v", k, keysOf(got), objKeys(want))
		}
		for _, kv := range want {
			if got[kv.Key] != kv.Value.(string) {
				t.Errorf("document %d, %s:\n got %q\nwant %q", k, kv.Key, got[kv.Key], kv.Value)
			}
		}
		if kind := DataKind(data); kind != vget(e, "kind").(string) {
			t.Errorf("document %d: kind %s, Python %s", k, kind, vget(e, "kind"))
		}
	}
}

func keysOf(m map[string]string) []string {
	var out []string
	for k := range m {
		out = append(out, k)
	}
	return out
}

func TestAutoChoice(t *testing.T) {
	v := loadAutoVectors(t)
	n := 0
	for k, e := range vget(v, "docs").([]any) {
		data := vget(e, "data")
		for _, kv := range vget(e, "auto").(Object) {
			task := kv.Key
			if task == "None" {
				task = ""
			}
			name := pyJSON(k) + " task " + kv.Key
			form, text, detail, err := ChooseFormat(data, task, nil)
			if vhas(kv.Value, "error") {
				if err == nil || !isCompact(err) {
					t.Errorf("document %s: %v, Python refuses", name, err)
				}
				continue
			}
			if err != nil {
				t.Errorf("document %s: refused (%v)", name, err)
				continue
			}
			if form != vget(kv.Value, "form").(string) || text != vget(kv.Value, "text").(string) {
				t.Errorf("document %s: %s %q, Python %s %q", name, form, text, vget(kv.Value, "form"), vget(kv.Value, "text"))
				continue
			}
			for _, tk := range vget(kv.Value, "tokens").(Object) {
				if c, _ := pyInt(tk.Value); int(c) != detail.Tokens[tk.Key] {
					t.Errorf("document %s: tokens %s %d, Python %v", name, tk.Key, detail.Tokens[tk.Key], tk.Value)
				}
			}
			fia := vget(kv.Value, "fiabilite").(Object)
			if len(fia) != len(detail.Reliability) {
				t.Errorf("document %s: reliability %v, Python %v", name, detail.Reliability, pyJSON(fia))
			}
			for _, r := range fia {
				if !pyEq(r.Value, floatNumber(detail.Reliability[r.Key])) {
					t.Errorf("document %s: reliability %s %v, Python %v", name, r.Key, detail.Reliability[r.Key], r.Value)
				}
			}
			if auto, _ := EncodeAuto(data, task, nil); auto != "#amthe "+form+"\n"+text {
				t.Errorf("document %s: EncodeAuto %q", name, auto)
			}
			n++
		}
	}
	if n < 1000 {
		t.Errorf("only %d choices", n)
	}
}

func TestAutoDecode(t *testing.T) {
	v := loadAutoVectors(t)
	for k, d := range vget(v, "decode").([]any) {
		text := vget(d, "text").(string)
		got, err := DecodeAuto(text, DecodeOptions{})
		expectOutcome(t, "text "+pyJSON(k)+" "+pyString(firstRunes(text, 80)), got, err, d)
	}
}

func TestAutoPortedForms(t *testing.T) {
	doc, _ := ParseJSON([]byte(`{"nom":"Ada","__proto__":{"x":1},"constructor":"c","liste":[1,{"a":"b c"},[2]],"texte":"l1\nl2","vide":{},"?":null}`))
	for name, pair := range map[string][2]func(any) (string, error){"strict": {EncodeStrict}, "objets": {EncodeObjects}} {
		text, err := pair[0](doc)
		if err != nil {
			t.Fatal(name, err)
		}
		dec := DecodeStrict
		if name == "objets" {
			dec = DecodeObjects
		}
		back, err := dec(text)
		if err != nil || pyJSON(back) != pyJSON(doc) {
			t.Errorf("%s: %s (%v)", name, pyJSON(back), err)
		}
	}
	tree, _ := ParseJSON([]byte(`{"orders":[{"id":"o1","total":5,"lines":[{"qty":1},{"qty":2}]}]}`))
	text, err := EncodeTree(tree)
	if err != nil || text != "orders[1]#: total\n  o1 5\nlines[2]^: qty\n  o1 1\n  o1 2" {
		t.Errorf("EncodeTree: %q %v", text, err)
	}
	if back, err := DecodeTree(text); err != nil || pyJSON(back) != pyJSON(tree) {
		t.Errorf("DecodeTree: %s %v", pyJSON(back), err)
	}
	rels := []any{Object{{"type", "ROLE"}, {"subject", "a"}, {"object", "x, y"}}}
	if s, _ := EncodeFull(rels); s != `RELATION [type=ROLE, subject=a, object="x, y"]` || pyJSON(DecodeFull(s)) != pyJSON(rels) {
		t.Errorf("EncodeFull: %q", s)
	}
	if n := EstimateTokens("agent_a !wipe_db >100"); n != 11 {
		t.Errorf("EstimateTokens: %d", n)
	}
	if _, _, _, err := ChooseFormat(Object{{"a", "1"}}, "parler", nil); !isCompact(err) {
		t.Errorf("unknown task: %v", err)
	}
	if _, err := DecodeAuto("#amthe inconnue\nx", DecodeOptions{}); err == nil || !strings.Contains(err.Error(), "unknown AMTHE form") {
		t.Errorf("unknown form: %v", err)
	}
	// A node that is its own parent is unreachable from the root, as in Python.
	if v, err := DecodeTree("a[1]#^: v\n  x x 1"); err != nil || pyJSON(v) != "{}" {
		t.Errorf("cycle: %s %v", pyJSON(v), err)
	}
}
