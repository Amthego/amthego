package amthe

import (
	"encoding/json"
	"os"
	"path/filepath"
	"testing"
)

type treeVector struct {
	TreeID    string                         `json:"tree_id"`
	Data      json.RawMessage                `json:"data"`
	Opts      struct{ Source, Nonce string } `json:"opts"`
	Relations []Rel                          `json:"relations"`
	Hash      string                         `json:"hash"`
}

func loadTreeVectors(t *testing.T) []treeVector {
	t.Helper()
	b, err := os.ReadFile(filepath.Join("..", "typescript", "test", "tree_vectors.json"))
	if err != nil {
		t.Fatal(err)
	}
	var v []treeVector
	if err := json.Unmarshal(b, &v); err != nil {
		t.Fatal(err)
	}
	return v
}

func TestTreeMatchesPython(t *testing.T) {
	for _, v := range loadTreeVectors(t) {
		data, err := ParseJSON(v.Data)
		if err != nil {
			t.Fatal(err)
		}
		rels, err := TreeToRelations(data, v.TreeID, TreeOptions{Source: v.Opts.Source, Nonce: v.Opts.Nonce})
		if err != nil {
			t.Fatalf("%s: %v", v.TreeID, err)
		}
		if !sameRels(rels, v.Relations) {
			b1, _ := json.Marshal(rels)
			b2, _ := json.Marshal(v.Relations)
			t.Fatalf("%s relations\n got: %s\nwant: %s", v.TreeID, b1, b2)
		}
		if h := TreeHash(rels, v.TreeID); h != v.Hash {
			t.Fatalf("%s hash %s, want %s", v.TreeID, h, v.Hash)
		}
		back, err := RelationsToTree(v.Relations, v.TreeID)
		if err != nil {
			t.Fatalf("%s: %v", v.TreeID, err)
		}
		if pyJSON(back) != pyJSON(data) {
			t.Fatalf("%s read back\n got: %s\nwant: %s", v.TreeID, pyJSON(back), pyJSON(data))
		}
	}
}

func TestTreeRefusals(t *testing.T) {
	v := loadTreeVectors(t)[0]
	var missing []Rel
	for _, r := range v.Relations {
		if r.v("subject") != "o2.0" {
			missing = append(missing, r)
		}
	}
	if _, err := RelationsToTree(missing, v.TreeID); err == nil {
		t.Fatal("an incomplete tree was read")
	}
	bad := Object{{"bad name", []any{Object{{"a", json.Number("1")}}}}, {"x y", json.Number("1")}}
	if _, err := TreeToRelations(bad, "t", TreeOptions{}); err == nil {
		t.Fatal("a bad field name was accepted")
	}
	if _, err := TreeToRelations(Object{{"a", json.Number("1")}}, "bad id", TreeOptions{}); err == nil {
		t.Fatal("a bad tree id was accepted")
	}
}

func TestPyFloat(t *testing.T) {
	for f, want := range map[float64]string{12.5: "12.5", 100: "100.0", 1e16: "1e+16", 1e-5: "1e-05",
		0.0001: "0.0001", 1234567.0: "1234567.0", -2.75: "-2.75", 0.1: "0.1", 1.5e300: "1.5e+300"} {
		if got := pyFloat(f); got != want {
			t.Errorf("pyFloat(%v) = %s, want %s", f, got, want)
		}
	}
}
