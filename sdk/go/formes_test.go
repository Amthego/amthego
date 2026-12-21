package amthe

import (
	"errors"
	"os"
	"path/filepath"
	"testing"
)

// The specialised forms: same text, same reading and same refusals as the
// Python SDK (vectors from scripts/make_formes_vectors.py).
func loadFormesVectors(t *testing.T) Object {
	t.Helper()
	b, err := os.ReadFile(filepath.Join("..", "typescript", "test", "formes_vectors.json"))
	if err != nil {
		t.Fatal(err)
	}
	v, err := ParseJSON(b)
	if err != nil {
		t.Fatal(err)
	}
	return v.(Object)
}

func vget(o any, k string) any {
	v, _ := o.(Object).Get(k)
	return v
}

func vhas(o any, k string) bool {
	_, ok := o.(Object).Get(k)
	return ok
}

func isCompact(err error) bool {
	var ce *CompactError
	return errors.As(err, &ce)
}

// expectOutcome checks a reading against Python's: {"json": ...} or {"error": true}.
func expectOutcome(t *testing.T, name string, got any, err error, want any) {
	t.Helper()
	if vhas(want, "error") {
		if err == nil {
			t.Errorf("%s: read %s, Python refuses", name, pyJSON(got))
		} else if !isCompact(err) {
			t.Errorf("%s: %T instead of CompactError: %v", name, err, err)
		}
		return
	}
	if err != nil {
		t.Errorf("%s: refused (%v), Python reads %s", name, err, vget(want, "json"))
		return
	}
	if g := pyJSON(got); g != vget(want, "json").(string) {
		t.Errorf("%s: read %s, Python reads %s", name, g, vget(want, "json"))
	}
}

func TestFormesEncode(t *testing.T) {
	v := loadFormesVectors(t)
	n := 0
	for k, e := range vget(v, "encode").([]any) {
		data := vget(e, "data")
		for _, kv := range vget(e, "forms").(Object) {
			name := pyJSON(k) + " " + kv.Key
			text, err := FormEncoders[kv.Key](data)
			if kv.Value == nil {
				if err == nil {
					t.Errorf("document %s: wrote %q, Python refuses", name, text)
				}
				continue
			}
			if err != nil {
				t.Errorf("document %s: refused (%v)", name, err)
				continue
			}
			if want := vget(kv.Value, "text").(string); text != want {
				t.Errorf("document %s:\n got %q\nwant %q", name, text, want)
				continue
			}
			got, err := FormDecoders[kv.Key](text)
			expectOutcome(t, "document "+name+" read back", got, err, kv.Value)
			n++
		}
	}
	if n < 1000 {
		t.Fatalf("only %d encodings", n)
	}
}

func TestFormesDecode(t *testing.T) {
	v := loadFormesVectors(t)
	for k, d := range vget(v, "decode").([]any) {
		form := vget(d, "form").(string)
		text := vget(d, "text").(string)
		got, err := FormDecoders[form](text)
		expectOutcome(t, "text "+pyJSON(k)+" ("+form+") "+pyString(text), got, err, d)
	}
}

func TestFormesDiffApply(t *testing.T) {
	v := loadFormesVectors(t)
	for k, d := range vget(v, "diff").([]any) {
		ops := Diff(vget(d, "old"), vget(d, "new"))
		if g := pyJSON(ops); g != vget(d, "ops").(string) {
			t.Errorf("pair %d: diff %s, Python %s", k, g, vget(d, "ops"))
			continue
		}
		out, err := Apply(vget(d, "old"), ops)
		if err != nil || pyJSON(out) != vget(d, "result").(string) {
			t.Errorf("pair %d: apply %s (%v), Python %s", k, pyJSON(out), err, vget(d, "result"))
		}
	}
	for k, a := range vget(v, "apply").([]any) {
		out, err := Apply(vget(a, "doc"), vget(a, "ops").([]any))
		expectOutcome(t, "list "+pyJSON(k)+" "+pyJSON(vget(a, "ops")), out, err, a)
	}
}

func TestApplyKeepsTheDocument(t *testing.T) {
	doc := Object{{"a", []any{1, 2}}}
	out, err := Apply(doc, []any{Object{{"op", "add"}, {"path", "/a/-"}, {"value", 3}},
		Object{{"op", "add"}, {"path", "/__proto__"}, {"value", Object{{"x", 1}}}}})
	if err != nil {
		t.Fatal(err)
	}
	if nd, _ := normalize(doc); pyJSON(nd) != `{"a":[1,2]}` {
		g := pyJSON(nd)
		t.Fatalf("document changed: %s", g)
	}
	if g := pyJSON(out); g != `{"a":[1,2,3],"__proto__":{"x":1}}` {
		t.Fatalf("got %s", g)
	}
	text, err := EncodeConversation([]any{map[string]any{"role": "user", "content": "#titre\nligne"}})
	if err != nil || text != "@conversation\n#user\n\\#titre\nligne" {
		t.Fatalf("conversation: %q %v", text, err)
	}
	if _, err := DecodeAppels("@appel\nf(a=1, a=2)"); !isCompact(err) {
		t.Fatalf("a repeated argument must be refused: %v", err)
	}
}
