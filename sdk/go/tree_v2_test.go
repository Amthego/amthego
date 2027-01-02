package amthe

import (
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

type treeV2Vectors struct {
	Encode []struct {
		Data    json.RawMessage `json:"data"`
		SHA256  string          `json:"sha256"`
		Names   string          `json:"names"`
		Columns string          `json:"columns"`
		Max     string          `json:"max"`
	} `json:"encode"`
	Decode []struct {
		Text     string          `json:"text"`
		Data     json.RawMessage `json:"data"`
		Lenient  json.RawMessage `json:"lenient"`
		Warnings int             `json:"warnings"`
	} `json:"decode"`
	Guide []struct {
		Text  *string `json:"text"`
		Guide string  `json:"guide"`
	} `json:"guide"`
}

// Same text, same reading, same refusals and same guide as the Python SDK: scripts/make_tree_v2_vectors.py.
func loadTreeV2(t *testing.T) treeV2Vectors {
	t.Helper()
	file := os.Getenv("AMTHE_TREE_V2_VECTORS")
	if file == "" {
		file = filepath.Join("..", "..", "conformance", "tree_v2", "vectors.json")
	}
	b, err := os.ReadFile(file)
	if err != nil {
		t.Fatal(err)
	}
	var v treeV2Vectors
	if err := json.Unmarshal(b, &v); err != nil {
		t.Fatal(err)
	}
	return v
}

func TestTreeV2MatchesPython(t *testing.T) {
	v := loadTreeV2(t)
	if len(v.Encode) < 200 {
		t.Fatalf("only %d documents", len(v.Encode))
	}
	for _, c := range v.Encode {
		data, err := ParseJSON(c.Data)
		if err != nil {
			t.Fatal(err)
		}
		for i, want := range []string{c.Names, c.Columns, c.Max} {
			got, err := EncodeTreeV2(data, TreeV2Levels[i])
			if err != nil || got != want {
				t.Fatalf("%s of %s: %v\n got: %s\nwant: %s", TreeV2Levels[i], c.Data, err, got, want)
			}
			back, err := DecodeTreeV2(got, TreeV2Options{})
			if err != nil || sortedJSON(back) != sortedJSON(data) {
				t.Fatalf("read back: %v\n%s\n got: %s\nwant: %s", err, got, pyJSON(back), pyJSON(data))
			}
			if back, err := DecodeTreeIndented(got, DecodeOptions{}); err != nil || sortedJSON(back) != sortedJSON(data) || !IsTreeV2(got) {
				t.Fatalf("not recognized: %v\n%s", err, got)
			}
			if sum, err := ArgsSHA256(back); err != nil || sum != c.SHA256 { // one fingerprint, whatever the text
				t.Fatalf("fingerprint %s, %s expected: %v\n%s", sum, c.SHA256, err, got)
			}
		}
	}
}

func TestTreeV2ReadsAndRefusesLikePython(t *testing.T) {
	v := loadTreeV2(t)
	if len(v.Decode) < 400 {
		t.Fatalf("only %d texts", len(v.Decode))
	}
	for _, c := range v.Decode {
		for _, lenient := range []bool{false, true} {
			want := c.Data
			if lenient {
				want = c.Lenient
			}
			var warnings []string
			got, err := DecodeTreeV2(c.Text, TreeV2Options{Lenient: lenient, Warnings: &warnings})
			if want == nil {
				if _, ok := err.(*TreeIndentedError); !ok {
					t.Fatalf("accepted (lenient %v): %q\n got: %s %v", lenient, c.Text, pyJSON(got), err)
				}
				continue
			}
			data, err2 := ParseJSON(want)
			if err2 != nil {
				t.Fatal(err2)
			}
			if err != nil || sortedJSON(got) != sortedJSON(data) || lenient && len(warnings) != c.Warnings {
				t.Fatalf("lenient %v: %v, warnings %q, %d expected\n%s\n got: %s\nwant: %s", lenient, err, warnings, c.Warnings, c.Text, pyJSON(got), want)
			}
		}
	}
}

// With the last line @end, a text cut anywhere is refused.
func TestTreeV2End(t *testing.T) {
	for _, c := range loadTreeV2(t).Encode {
		whole := c.Columns + "\n@end"
		got, err := DecodeTreeV2(whole, TreeV2Options{End: true})
		want, _ := DecodeTreeV2(c.Columns, TreeV2Options{})
		if err != nil || pyJSON(got) != pyJSON(want) {
			t.Fatalf("%v\n%s", err, whole)
		}
		said, err := TreeV2Guide(whole)
		if same, _ := TreeV2Guide(c.Columns); err != nil || said != same {
			t.Fatalf("guide: %v\n%s", err, whole)
		}
		for i := 0; i < len(whole); i++ {
			if i%7 > 0 && i < len(whole)-9 && whole[i] != '\n' {
				continue
			}
			if _, err := DecodeTreeV2(whole[:i], TreeV2Options{End: true}); err == nil || !strings.Contains(err.Error(), "may be cut") {
				t.Fatalf("cut, and accepted: %v\n%s", err, whole[:i])
			}
		}
	}
}

func TestTreeV2Guide(t *testing.T) {
	for _, c := range loadTreeV2(t).Guide {
		text := ""
		if c.Text != nil {
			text = *c.Text
		}
		if got, err := TreeV2Guide(text); err != nil || got != c.Guide {
			t.Fatalf("%v\n got: %s\nwant: %s", err, got, c.Guide)
		}
	}
}

func TestTreeV1IsNeverTakenForV2(t *testing.T) {
	for _, c := range loadTreeV2(t).Encode {
		data, _ := ParseJSON(c.Data)
		for _, counts := range []string{"head", "end", "line"} {
			if text, err := EncodeTreeIndented(data, IndentedOptions{Counts: counts}); err == nil && IsTreeV2(text) {
				t.Fatal(text)
			}
		}
	}
}

func TestTreeV2IsTheFormArbre2(t *testing.T) {
	data, _ := ParseJSON([]byte(`{"orders":[{"id":"o1","url":"https://x.io/o1","country":"CA"},{"id":"o2","url":"https://x.io/o2","country":"CA"},` +
		`{"id":"o3","url":"https://x.io/o3","country":"CA"},{"id":"o4","url":"https://x.io/o4","country":"CA"}]}`))
	text, err := EncodeAuto(data, "", []string{"arbre2"})
	if err != nil || !strings.HasPrefix(text, "#amthe arbre2\n@orders[4] url=https://x.io/{id} country=CA id\no1\n") {
		t.Fatal(err, text)
	}
	if back, err := DecodeAuto(text, DecodeOptions{}); err != nil || sortedJSON(back) != sortedJSON(data) {
		t.Fatal(err, back)
	}
	if _, chosen := Candidates(data, nil)["arbre2"]; chosen {
		t.Fatal("arbre2 is offered without being asked for")
	}
}

func TestTreeV2HostileTextsCostLittle(t *testing.T) {
	join := func(n int, f string) string {
		var b strings.Builder
		for i := 0; i < n; i++ {
			b.WriteString(strings.ReplaceAll(f, "#", string(rune('a'+i%26))+strings.Repeat("x", i/26%40)+string(rune('a'+i/1040))) + " ")
		}
		return b.String()
	}
	for _, text := range []string{
		"@[] " + join(6000, "#=1") + "\n" + strings.Repeat(".\n", 25000),
		"@[] " + join(5000, "a.#=1") + "\n" + strings.Repeat("a=-\n", 12000),
		"@[] z " + join(1500, "#="+strings.Repeat("{z}", 8)) + "\n" + strings.Repeat("x", 50000),
	} {
		start := time.Now()
		_, err := DecodeTreeV2(text, TreeV2Options{MaxExpanded: 5_000_000})
		if err == nil || !strings.Contains(err.Error(), "too much data") || time.Since(start) > 5*time.Second {
			t.Fatal(err, time.Since(start))
		}
	}
	for _, text := range []string{
		"@= " + strings.Repeat("[", 200_000), "@[] " + strings.Repeat("a{", 200_000), "@[] x=" + strings.Repeat("{", 500_001),
		"@" + strings.Repeat("a.", 200_000) + "[1] x", "@" + strings.Repeat("a,", 200_000) + "[1] x", `@= "` + strings.Repeat(`\`, 1_000_001),
		"@[] " + join(20000, "#={a b=1}"),
	} {
		start := time.Now()
		if _, err := DecodeTreeV2(text, TreeV2Options{}); err == nil || time.Since(start) > 5*time.Second {
			t.Fatal(err, time.Since(start))
		}
	}
	var keys strings.Builder // an object of 200,000 keys
	keys.WriteString("@{} key\n")
	for i := 0; i < 200_000; i++ {
		keys.WriteString(string(rune('a'+i%26)) + string(rune('a'+i/26%26)) + string(rune('a'+i/676%26)) + string(rune('a'+i/17576)) + "\n")
	}
	start := time.Now()
	if v, err := DecodeTreeV2(keys.String(), TreeV2Options{}); err != nil || len(v.(Object)) != 200_000 || time.Since(start) > 5*time.Second {
		t.Fatal(err, time.Since(start))
	}
}

// 1 and 1.0, 0.0 and -0.0 are different numbers: a common value never replaces one by the other.
func TestTreeV2KeepsEachNumber(t *testing.T) {
	for _, odd := range []string{"1.0", "-0.0", "1e5", "12345678901234567890"} {
		for _, same := range []string{"1", "0.0", "100000.0", "12345678901234567891"} {
			src := `[{"a":` + same + `},{"a":` + same + `},{"a":` + same + `},{"a":` + odd + `},{"a":` + same + `}]`
			data, _ := ParseJSON([]byte(src))
			for _, level := range TreeV2Levels {
				text, err := EncodeTreeV2(data, level)
				if err != nil {
					t.Fatal(err)
				}
				if back, err := DecodeTreeV2(text, TreeV2Options{}); err != nil || pyJSON(back) != pyJSON(data) {
					t.Fatalf("%v\n%s\n got: %s\nwant: %s", err, text, pyJSON(back), pyJSON(data))
				}
			}
		}
	}
}

func TestTreeV2WritesOnlyJSON(t *testing.T) {
	var deep any = 1
	for i := 0; i < 101; i++ {
		deep = []any{deep}
	}
	for _, bad := range []any{deep, json.Number("1e999"), map[string]any{"a": make(chan int)}} {
		if _, err := EncodeTreeV2(bad, ""); err == nil {
			t.Fatalf("accepted: %v", bad)
		} else if _, ok := err.(*TreeIndentedError); !ok {
			t.Fatalf("not a TreeIndentedError: %v", err)
		}
	}
	if _, err := EncodeTreeV2(Object{}, "turbo"); err == nil || !strings.Contains(err.Error(), "unknown level") {
		t.Fatal(err)
	}
	if text, err := EncodeTreeV2(map[string]any{"a": 1, "b": []any{}}, ""); err != nil || text != "@ a=1 b=[]" {
		t.Fatal(err, text)
	}
}
