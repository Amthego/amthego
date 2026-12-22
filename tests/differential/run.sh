#!/usr/bin/env bash
# Test differentiel des lecteurs d'arguments et de montants des cinq SDK
# (red team 2026-12-22, docs/RED_TEAM_2026-12-22.md). Chaque SDK lit les memes
# corps avec son lecteur strict ; l'empreinte (ou le refus) doit etre celle de
# Python. Usage : tests/differential/run.sh [GRAINE] [NOMBRE] [DOSSIER]
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
repo="$here/../.."
seed="${1:-20261222}"; count="${2:-20000}"; out="${3:-$(mktemp -d)}"
mkdir -p "$out"
echo "sorties : $out"
python3 "$here/gen.py" "$out" "$seed" "$count"
log="$out/build.log"
(cd "$repo/sdk/typescript" && npx tsc -p tsconfig.json) >>"$log" 2>&1
(cd "$here/go" && go build -o "$out/read_go" .) >>"$log" 2>&1
(cd "$repo/sdk/java" && mvn -q -o compile) >>"$log" 2>&1
javac -d "$out" -cp "$repo/sdk/java/target/classes" "$here/java/Read.java" >>"$log" 2>&1
cargo build -q --release --manifest-path "$here/rust/Cargo.toml" --target-dir "$out/rust-target" >>"$log" 2>&1
J="java -Xss512k -cp $repo/sdk/java/target/classes:$out Read"
export JAVA_TOOL_OPTIONS= _JAVA_OPTIONS=
for m in args amt; do
  c="$out/$([ $m = args ] && echo args || echo amounts).jsonl"
  python3 "$here/read.py" $m < "$c" > "$out/$m.py.txt"
  node "$here/read.mjs" $m < "$c" > "$out/$m.ts.txt"
  "$out/read_go" $m < "$c" > "$out/$m.go.txt"
  $J $m < "$c" > "$out/$m.java.txt"
  "$out/rust-target/release/differential" $m < "$c" > "$out/$m.rust.txt"
done
status=0
echo "== corps d'arguments"
python3 "$here/compare.py" "$out/args.jsonl" "$out/args.py.txt" "$out"/args.{ts,go,java,rust}.txt || status=1
echo "== montants"
python3 "$here/compare.py" "$out/amounts.jsonl" "$out/amt.py.txt" "$out"/amt.{ts,go,java,rust}.txt || status=1
# Les lecteurs permissifs, pour memoire : ce que lisait un integrateur avant les lecteurs stricts.
"$out/read_go" std < "$out/args.jsonl" > "$out/lenient.go.txt"
$J lenient < "$out/args.jsonl" > "$out/lenient.java.txt"
"$out/rust-target/release/differential" serde < "$out/args.jsonl" > "$out/lenient.rust.txt"
echo "== lecteurs permissifs (attendu : des ecarts)"
python3 "$here/compare.py" "$out/args.jsonl" "$out/args.py.txt" "$out"/lenient.{go,java,rust}.txt || true
exit $status
