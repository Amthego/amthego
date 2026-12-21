package amthe

// Keys that are special in JavaScript (__proto__, constructor, toString,
// hasOwnProperty) are plain keys in Amthe: same text and same reading as the
// Python and TypeScript SDKs (sdk/typescript/test/own.test.ts).

import (
	"encoding/json"
	"testing"
)

var specialDocs = []string{
	`{"__proto__":"x","n":1}`,
	`{"t":[{"__proto__":"v","k":1}]}`,
	`{"__proto__":[{"id":1},{"id":2}]}`,
	`{"a":{"__proto__":1,"b":2}}`,
	`{"t":[{"k":1,"__proto__":"a\nb"}]}`,
	`{"t":[{"k":1},{"k":2,"__proto__":{"x":1}}]}`,
	`{"constructor":"c","toString":{"valueOf":1},"hasOwnProperty":[{"prototype":2}]}`,
}

func TestSpecialKeysTreeRoundTrip(t *testing.T) {
	for _, d := range specialDocs {
		doc, err := ParseJSON([]byte(d))
		if err != nil {
			t.Fatal(err)
		}
		rels, err := TreeToRelations(doc, "t1", TreeOptions{})
		if err != nil {
			t.Fatalf("%s: %v", d, err)
		}
		back, err := RelationsToTree(rels, "t1")
		if err != nil || pyJSON(back) != pyJSON(doc) {
			t.Fatalf("relations %s -> %s (%v)", d, pyJSON(back), err)
		}
		text, err := EncodeTreeIndented(doc, IndentedOptions{})
		if err != nil {
			t.Fatalf("%s: %v", d, err)
		}
		back, err = DecodeTreeIndented(text, DecodeOptions{})
		if err != nil || pyJSON(back) != pyJSON(doc) {
			t.Fatalf("indented %s -> %s (%v)", d, pyJSON(back), err)
		}
	}
}

func TestSpecialKeysCompact(t *testing.T) {
	jsonOf := func(rels []Rel) string {
		b, _ := json.Marshal(rels)
		return string(b)
	}
	rels, err := Decode("agent MAY refund __proto__=5 max=3")
	if err != nil || jsonOf(rels) != `[{"type":"PERFORM","subject":"agent","object":"refund","modality":"MAY","__proto__":"5","max":"3"}]` {
		t.Fatalf("decode: %s %v", jsonOf(rels), err)
	}
	in := []Rel{NewRel("type", "ship", "subject", "o1", "object", "c1"), NewRel("type", "ship", "subject", "o2", "object", "c2", "__proto__", "7")}
	text, err := Encode(in, true, nil)
	if err != nil || text != "ship[2] subject object __proto__\n  o1 c1 -\n  o2 c2 7" {
		t.Fatalf("encode: %q %v", text, err)
	}
	if back, err := Decode(text); err != nil || jsonOf(back) != jsonOf(in) {
		t.Fatalf("relu: %s %v", jsonOf(back), err)
	}
	rels, err = Decode("ship[1]: __proto__:int\n  o1 c1 3")
	if err != nil || jsonOf(rels) != `[{"type":"ship","subject":"o1","object":"c1","__proto__":"3"}]` {
		t.Fatalf("typed: %s %v", jsonOf(rels), err)
	}
}

func TestSpecialKeysWire(t *testing.T) {
	f := SplitFields("a=1, __proto__=x, constructor=y")
	if len(f) != 3 || f["__proto__"] != "x" || f["constructor"] != "y" {
		t.Fatalf("%v", f)
	}
}
