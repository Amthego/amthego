// SPDX-License-Identifier: Apache-2.0
package amthe

// Red team 2026-12-22: strict argument reading and the nesting limits.

import (
	"errors"
	"strings"
	"testing"
)

func TestParseArgsRefusesWhatOtherReadersReadDifferently(t *testing.T) {
	for _, body := range []string{
		`{"a":1,"a":2}`,                                 // encoding/json keeps the last value
		`{"a":"\ud800"}`,                                // encoding/json writes U+FFFD
		`{"a":9007199254740993}`,                        // encoding/json rounds it to ...992
		`{"a":1} x`, `{"a":01}`, ``, "{\"a\":\"\xff\"}", // trailing text, grammar, invalid UTF-8
		strings.Repeat("[", 101) + strings.Repeat("]", 101),
	} {
		_, err := ParseArgs([]byte(body))
		var ae *ArgsError
		if !errors.As(err, &ae) {
			t.Fatalf("%.40q accepte (%v)", body, err)
		}
	}
	v, err := ParseArgs([]byte(`{"order_id":42,"amount":80.0}`))
	if err != nil {
		t.Fatal(err)
	}
	h, _ := ArgsSHA256(v)
	w, _ := ArgsSHA256(map[string]any{"amount": 80, "order_id": 42})
	if h != w {
		t.Fatal("ParseArgs ne donne pas la meme empreinte que les valeurs Go")
	}
}

func TestParseJSONDepthIsBoundedInsteadOfCrashing(t *testing.T) {
	// Before: 5,000,000 nested arrays (10 MB) overflowed the goroutine stack,
	// a fatal error that no recover() catches.
	deep := strings.Repeat("[", 5_000_000) + strings.Repeat("]", 5_000_000)
	if _, err := ParseJSON([]byte(deep)); err == nil {
		t.Fatal("imbrication sans limite")
	}
	ok := strings.Repeat("[", MaxJSONDepth) + strings.Repeat("]", MaxJSONDepth)
	if _, err := ParseJSON([]byte(ok)); err != nil {
		t.Fatal(err)
	}
}

func TestArgsSHA256AcceptsParseJSONValues(t *testing.T) {
	v, err := ParseJSON([]byte(`{"b":[1,2.5,"x"],"a":true}`))
	if err != nil {
		t.Fatal(err)
	}
	h, err := ArgsSHA256(v)
	if err != nil {
		t.Fatal(err)
	}
	w, _ := ArgsSHA256(map[string]any{"a": true, "b": []any{1, 2.5, "x"}})
	if h != w {
		t.Fatal("empreinte differente")
	}
	// ParseJSON keeps the last of two equal keys (trees); an Object built
	// with a repeated key is refused, and ParseArgs refuses the body itself.
	if _, err := ArgsSHA256(Object{{"a", 1}, {"a", 2}}); err == nil {
		t.Fatal("cle repetee acceptee")
	}
}

func TestDecimalTrimsASCIISpaceOnly(t *testing.T) {
	if d, ok := Decimal(" \t80\n"); !ok || d != func() string { w, _ := Decimal("80"); return w }() {
		t.Fatal(d)
	}
	for _, s := range []string{"80\u00a0", "\u200b80", "٨٠", "８０", "8_0"} {
		if _, ok := Decimal(s); ok {
			t.Fatalf("%q accepte", s)
		}
	}
}
