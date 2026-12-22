// SPDX-License-Identifier: Apache-2.0
package amthe

// Strict reading of an action's arguments (2026-12-22, red team of the Go
// guard). The token binds the hash of the arguments; the guard is only as
// good as the agreement between what it hashes and what the tool runs. The
// usual Go reader, encoding/json into map[string]any, disagrees with a strict
// reader in three ways that change the value without an error:
//   - a repeated key keeps the last value (other readers keep the first);
//   - an integer beyond 2^53 is rounded to a nearby one (9007199254740993
//     reads as 9007199254740992, and both get the same hash);
//   - a lone UTF-16 surrogate or invalid UTF-8 becomes U+FFFD.
// ParseArgs refuses all three, as Python's strict_json_loads and TypeScript's
// strictJsonCheck do, and keeps numbers exact (json.Number).

import (
	"bytes"
	"encoding/json"
	"strconv"
	"strings"
	"unicode/utf8"
)

// ParseArgs reads the JSON body of a call into the arguments to hash and to
// run: objects as map[string]any, arrays as []any, numbers as json.Number.
// It refuses invalid UTF-8, lone surrogates, repeated keys, integers beyond
// 2^53, trailing data and nesting deeper than MaxArgsDepth (*ArgsError).
// Pass its result both to the guard (CheckOptions.Args) and to the tool.
func ParseArgs(body []byte) (any, error) {
	if !utf8.Valid(body) {
		return nil, &ArgsError{"corps qui n'est pas de l'UTF-8 valide"}
	}
	if err := checkSurrogates(body); err != nil {
		return nil, err
	}
	d := json.NewDecoder(bytes.NewReader(body))
	d.UseNumber()
	v, err := argsValue(d, 0)
	if err != nil {
		return nil, err
	}
	if len(bytes.Trim(body[d.InputOffset():], " \t\n\r")) != 0 {
		return nil, &ArgsError{"texte apres la valeur JSON"}
	}
	if _, err := CanonicalArgs(v); err != nil { // integers beyond 2^53, non-finite numbers
		return nil, err
	}
	return v, nil
}

// MaxArgsDepth bounds the nesting of an argument body read by ParseArgs: 100
// arrays or objects, the same in the five SDKs (2026-12-22, red team).
const MaxArgsDepth = 100

// argsValue reads one value; depth counts the arrays and objects around it.
func argsValue(d *json.Decoder, depth int) (any, error) {
	t, err := d.Token()
	if err != nil {
		return nil, &ArgsError{"JSON illisible : " + err.Error()}
	}
	delim, ok := t.(json.Delim)
	if ok && depth >= MaxArgsDepth {
		return nil, &ArgsError{"arguments imbriques sur plus de 100 niveaux"}
	}
	if !ok {
		return t, nil
	}
	if delim == '[' {
		out := []any{}
		for d.More() {
			v, err := argsValue(d, depth+1)
			if err != nil {
				return nil, err
			}
			out = append(out, v)
		}
		if _, err := d.Token(); err != nil {
			return nil, &ArgsError{"JSON illisible : " + err.Error()}
		}
		return out, nil
	}
	out := map[string]any{}
	for d.More() {
		k, err := d.Token()
		if err != nil {
			return nil, &ArgsError{"JSON illisible : " + err.Error()}
		}
		key := k.(string)
		if _, dup := out[key]; dup {
			return nil, &ArgsError{"cle repetee : " + key}
		}
		v, err := argsValue(d, depth+1)
		if err != nil {
			return nil, err
		}
		out[key] = v
	}
	if _, err := d.Token(); err != nil {
		return nil, &ArgsError{"JSON illisible : " + err.Error()}
	}
	return out, nil
}

// checkSurrogates refuses a \uD800-\uDFFF escape that is not a well-formed
// pair: encoding/json would turn it into U+FFFD without a word.
func checkSurrogates(body []byte) error {
	inString := false
	for i := 0; i < len(body); i++ {
		c := body[i]
		if !inString {
			if c == '"' {
				inString = true
			}
			continue
		}
		switch c {
		case '"':
			inString = false
		case '\\':
			if i+1 < len(body) && body[i+1] == 'u' {
				u, ok := hex4(body, i+2)
				if ok && u >= 0xD800 && u <= 0xDBFF {
					low, ok2 := uint16(0), false
					if i+7 < len(body) && body[i+6] == '\\' && body[i+7] == 'u' {
						low, ok2 = hex4(body, i+8)
					}
					if !ok2 || low < 0xDC00 || low > 0xDFFF {
						return &ArgsError{"demi-caractere UTF-16 isole"}
					}
					i += 11
					continue
				}
				if ok && u >= 0xDC00 && u <= 0xDFFF {
					return &ArgsError{"demi-caractere UTF-16 isole"}
				}
			}
			i++ // skip the escaped character
		}
	}
	return nil
}

func hex4(b []byte, at int) (uint16, bool) {
	if at+4 > len(b) {
		return 0, false
	}
	v, err := strconv.ParseUint(string(b[at:at+4]), 16, 16)
	return uint16(v), err == nil
}

// canonNumber writes a number exactly as Python and TypeScript do: an
// integer literal must stay within 2^53 (it is never rounded), any other
// literal is the double it reads as.
func canonNumber(b *strings.Builder, lit string) error {
	if !strings.ContainsAny(lit, ".eE") {
		i, err := strconv.ParseInt(lit, 10, 64)
		if err != nil {
			return &ArgsError{"entier au-dela de 2^53"}
		}
		return canonInt(b, i)
	}
	f, err := strconv.ParseFloat(lit, 64)
	if err != nil {
		return &ArgsError{"nombre hors limites : " + lit}
	}
	s, err := esNumber(f)
	if err != nil {
		return err
	}
	b.WriteString(s)
	return nil
}
