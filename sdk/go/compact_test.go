package amthe

import (
	"encoding/json"
	"os"
	"path/filepath"
	"reflect"
	"testing"
)

type compactVectors struct {
	Cases  []map[string]json.RawMessage `json:"cases"`
	Decode []struct {
		Text      string `json:"text"`
		Relations []Rel  `json:"relations"`
	} `json:"decode"`
	Errors []struct {
		Text string `json:"text"`
	} `json:"errors"`
	Policy        PolicyView `json:"policy"`
	PolicyCompact string     `json:"policy_compact"`
	PolicySymbols string     `json:"policy_symbols"`
}

func loadCompactVectors(t *testing.T) compactVectors {
	t.Helper()
	b, err := os.ReadFile(filepath.Join("..", "typescript", "test", "compact_vectors.json"))
	if err != nil {
		t.Fatal(err)
	}
	var v compactVectors
	if err := json.Unmarshal(b, &v); err != nil {
		t.Fatal(err)
	}
	return v
}

// sameRels compares relations with their key order.
func sameRels(a, b []Rel) bool {
	if len(a) != len(b) {
		return false
	}
	for i := range a {
		if !reflect.DeepEqual(a[i].Keys(), b[i].Keys()) || !reflect.DeepEqual(a[i].Fields(), b[i].Fields()) {
			return false
		}
	}
	return true
}

func TestCompactMatchesPython(t *testing.T) {
	v := loadCompactVectors(t)
	n := 0
	for _, c := range v.Cases {
		var rels []Rel
		if err := json.Unmarshal(c["relations"], &rels); err != nil {
			t.Fatal(err)
		}
		for _, name := range []string{"line", "table", "symbols"} {
			var want *string
			if err := json.Unmarshal(c[name], &want); err != nil {
				t.Fatal(err)
			}
			var got string
			var err error
			switch name {
			case "line":
				got, err = Encode(rels, false, nil)
			case "table":
				got, err = Encode(rels, true, nil)
			default:
				got, err = EncodeSymbols(rels, nil)
			}
			if want == nil {
				if _, ok := err.(*CompactError); !ok {
					t.Fatalf("%s: want a CompactError, got %v %q", name, err, got)
				}
				continue
			}
			if err != nil || got != *want {
				t.Fatalf("%s: %v\n got: %q\nwant: %q", name, err, got, *want)
			}
			var wantRels []Rel
			if err := json.Unmarshal(c[name+"_decoded"], &wantRels); err != nil {
				t.Fatal(err)
			}
			back, err := Decode(got)
			if err != nil || !sameRels(back, wantRels) {
				b1, _ := json.Marshal(back)
				b2, _ := json.Marshal(wantRels)
				t.Fatalf("%s decode: %v\n got: %s\nwant: %s", name, err, b1, b2)
			}
			n++
		}
	}
	if n < 800 {
		t.Fatalf("only %d cases", n)
	}
}

func TestCompactDecodeAndRefusals(t *testing.T) {
	v := loadCompactVectors(t)
	for _, d := range v.Decode {
		got, err := Decode(d.Text)
		if err != nil || !sameRels(got, d.Relations) {
			b, _ := json.Marshal(got)
			t.Fatalf("%q: %v %s", d.Text, err, b)
		}
	}
	for _, e := range v.Errors {
		if _, err := Decode(e.Text); err == nil {
			t.Fatalf("accepted: %q", e.Text)
		} else if _, ok := err.(*CompactError); !ok {
			t.Fatalf("%q: not a CompactError: %v", e.Text, err)
		}
	}
}

func TestPolicyCompactMatchesPython(t *testing.T) {
	v := loadCompactVectors(t)
	if got := PolicyToCompact(v.Policy); got != v.PolicyCompact {
		t.Fatalf("compact:\n%s\nwant:\n%s", got, v.PolicyCompact)
	}
	if got := PolicyToSymbols(v.Policy); got != v.PolicySymbols {
		t.Fatalf("symbols:\n%s\nwant:\n%s", got, v.PolicySymbols)
	}
}
