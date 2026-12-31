#!/usr/bin/env bash
# A2: tuned Binaryen post-processing of the A0 (baseline) binary.
# No recompilation: the input is the exact .wasm the A0 arm produced.
#
# Pipeline: -Oz with function reordering for compressibility and the
# optimizing inliner (with an adjusted inlining threshold), then a second
# -Oz pass. The arm is judged on Brotli-compressed bytes, never raw bytes:
# measured cases exist where a stock -Oz pipeline shrank the raw module
# while making the compressed download bigger.
#
# Usage: wasmopt-tuned.sh <input.wasm> <output.wasm> <emsdk-dir> <log-file>
set -euo pipefail
input=${1:?input wasm}
output=${2:?output wasm}
emsdk=${3:?emsdk directory}
log=${4:?log file}

wasm_opt=$(find "$emsdk/upstream" -name wasm-opt -type f | head -n 1)
test -n "$wasm_opt"
{
  echo "wasm-opt: $wasm_opt"
  "$wasm_opt" --version || true
} > "$log" 2>&1

# --reorder-functions-by-name exists in recent Binaryen; fall back to the
# older --reorder-functions pass and record which one actually ran.
reorder=--reorder-functions-by-name
if ! "$wasm_opt" --help 2>&1 | grep -q -- '--reorder-functions-by-name'; then
  reorder=--reorder-functions
fi
echo "reorder pass: $reorder" >> "$log"

tmp1=$(mktemp --suffix=.wasm)
tmp2=$(mktemp --suffix=.wasm)
trap 'rm -f "$tmp1" "$tmp2"' EXIT

# The A0 binary's target-features section was stripped by Emscripten's own
# post-processing, so wasm-opt must be told the feature set explicitly —
# these are the same enables Emscripten itself passes to wasm-opt for this
# recipe. Without them the validator rejects the module's memory.copy /
# memory.fill (bulk memory) operations, as round-1 run 1 demonstrated.
features=(--enable-bulk-memory --enable-bulk-memory-opt
  --enable-call-indirect-overlong --enable-exception-handling
  --enable-multivalue --enable-mutable-globals
  --enable-nontrapping-float-to-int --enable-reference-types
  --enable-sign-ext)

cmd1=("$wasm_opt" "$input" "${features[@]}" -Oz "$reorder" --inlining-optimizing \
  --pass-arg=inlining-optimizing-threshold@25 -o "$tmp1")
echo "pass 1: ${cmd1[*]}" >> "$log"
"${cmd1[@]}"

cmd2=("$wasm_opt" "$tmp1" "${features[@]}" -Oz -o "$tmp2")
echo "pass 2: ${cmd2[*]}" >> "$log"
"${cmd2[@]}"

cp "$tmp2" "$output"
test -s "$output"
ls -la "$input" "$output" >> "$log"
