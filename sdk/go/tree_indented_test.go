package amthe

import (
	"encoding/json"
	"os"
	"path/filepath"
	"reflect"
	"sort"
	"testing"
)

type indentedVectors struct {
	Encode []struct {
		Name      string          `json:"name"`
		Data      json.RawMessage `json:"data"`
		Head      string          `json:"head"`
		End       string          `json:"end"`
		Line      string          `json:"line"`
		RootLines string          `json:"root_lines"`
	} `json:"encode"`
	Lenient []struct {
		Name string          `json:"name"`
		Text string          `json:"text"`
		Opts json.RawMessage `json:"opts"`
		Data json.RawMessage `json:"data"`
		Warn int             `json:"warnings"`
	} `json:"lenient"`
	Errors []struct {
		Name string          `json:"name"`
		Text string          `json:"text"`
		Opts json.RawMessage `json:"opts"`
	} `json:"errors"`
}

type rawDecodeOpts struct {
	Lenient bool     `json:"lenient"`
	Headers []string `json:"headers"`
}

func loadIndented(t *testing.T) indentedVectors {
	t.Helper()
	b, err := os.ReadFile(filepath.Join("..", "typescript", "test", "tree_indented_vectors.json"))
	if err != nil {
		t.Fatal(err)
	}
	var v indentedVectors
	if err := json.Unmarshal(b, &v); err != nil {
		t.Fatal(err)
	}
	return v
}

func TestTreeIndentedMatchesPython(t *testing.T) {
	v := loadIndented(t)
	for _, c := range v.Encode {
		data, err := ParseJSON(c.Data)
		if err != nil {
			t.Fatal(err)
		}
		for _, k := range []struct {
			opts IndentedOptions
			want string
		}{{IndentedOptions{}, c.Head}, {IndentedOptions{Counts: "end"}, c.End}, {IndentedOptions{Counts: "line"}, c.Line}, {IndentedOptions{RootLines: true}, c.RootLines}} {
			got, err := EncodeTreeIndented(data, k.opts)
			if err != nil || got != k.want {
				t.Fatalf("%s %+v: %v\n got: %q\nwant: %q", c.Name, k.opts, err, got, k.want)
			}
			back, err := DecodeTreeIndented(got, DecodeOptions{})
			if err != nil || sortedJSON(back) != sortedJSON(data) {
				t.Fatalf("%s read back: %v\n got: %s\nwant: %s", c.Name, err, pyJSON(back), pyJSON(data))
			}
		}
	}
	if len(v.Encode) < 20 {
		t.Fatalf("only %d documents", len(v.Encode))
	}
}

func TestTreeIndentedLenientAndRefusals(t *testing.T) {
	v := loadIndented(t)
	for _, c := range v.Lenient {
		var o rawDecodeOpts
		_ = json.Unmarshal(c.Opts, &o)
		var warnings []string
		got, err := DecodeTreeIndented(c.Text, DecodeOptions{Lenient: o.Lenient, Headers: o.Headers, Warnings: &warnings})
		want, _ := ParseJSON(c.Data)
		if err != nil || sortedJSON(got) != sortedJSON(want) || len(warnings) != c.Warn {
			t.Fatalf("%s: %v %d warnings %v\n got: %s\nwant: %s", c.Name, err, len(warnings), warnings, pyJSON(got), pyJSON(want))
		}
	}
	for _, c := range v.Errors {
		var o rawDecodeOpts
		_ = json.Unmarshal(c.Opts, &o)
		if _, err := DecodeTreeIndented(c.Text, DecodeOptions{Lenient: o.Lenient, Headers: o.Headers}); err == nil {
			t.Fatalf("%s: accepted", c.Name)
		} else if _, ok := err.(*TreeIndentedError); !ok {
			t.Fatalf("%s: not a TreeIndentedError: %v", c.Name, err)
		}
	}
}

func TestTreeHeaders(t *testing.T) {
	sample, _ := ParseJSON([]byte(`{"orders":[{"id":"o1","status":"partial","lines":[{"item":"gpu","qty":2}]}]}`))
	got, err := TreeHeaders(sample)
	if err != nil || !reflect.DeepEqual(got, []string{"@orders: id status", "@lines^orders: item qty"}) {
		t.Fatalf("%v %q", err, got)
	}
}

// sortedJSON writes v with object keys sorted: the same value, whatever the key order.
func sortedJSON(v any) string {
	var sortRec func(any) any
	sortRec = func(v any) any {
		switch x := v.(type) {
		case Object:
			out := make(Object, len(x))
			for i, kv := range x {
				out[i] = KV{kv.Key, sortRec(kv.Value)}
			}
			sort.Slice(out, func(i, j int) bool { return out[i].Key < out[j].Key })
			return out
		case []any:
			out := make([]any, len(x))
			for i, e := range x {
				out[i] = sortRec(e)
			}
			return out
		}
		return v
	}
	return pyJSON(sortRec(v))
}
