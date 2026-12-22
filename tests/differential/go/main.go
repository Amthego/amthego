// Lecteur Go : read args|std|amt < corpus. "std" lit avec encoding/json, ce
// qu'un integrateur faisait avant ParseArgs (pour garder la preuve de l'ecart).
package main

import (
	"bufio"
	"encoding/json"
	"fmt"
	"os"

	amthe "github.com/oliviergoyette30-commits/amthego/sdk/go"
)

func main() {
	mode := os.Args[1]
	sc := bufio.NewScanner(os.Stdin)
	sc.Buffer(make([]byte, 1<<20), 1<<24)
	w := bufio.NewWriter(os.Stdout)
	defer w.Flush()
	for sc.Scan() {
		if mode == "amt" {
			var p [2]string
			_ = json.Unmarshal(sc.Bytes(), &p)
			x, ok1 := amthe.Decimal(p[0])
			y, ok2 := amthe.Decimal(p[1])
			if ok1 && ok2 && x == y {
				fmt.Fprintln(w, "eq")
			} else {
				fmt.Fprintln(w, "ne")
			}
			continue
		}
		var body string
		_ = json.Unmarshal(sc.Bytes(), &body)
		var v any
		var err error
		if mode == "std" {
			err = json.Unmarshal([]byte(body), &v)
		} else {
			v, err = amthe.ParseArgs([]byte(body))
		}
		h := "ERR"
		if err == nil {
			if s, err := amthe.ArgsSHA256(v); err == nil {
				h = s
			}
		}
		fmt.Fprintln(w, h)
	}
}
