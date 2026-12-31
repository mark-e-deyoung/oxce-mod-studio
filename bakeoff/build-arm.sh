#!/usr/bin/env bash
# Build one compile arm (A0/A1/A3/A4) of the OXCE Wasm bake-off.
#
# The build is the repository's own production recipe
# (rdte/browser-runtime/build-abi.sh + build-engine.sh, stock variant),
# run from a per-arm copy of the adapter directory so patch_adapter.py can
# apply the arm's flag changes without touching the checked-out tree.
#
# Usage: build-arm.sh <arm> <work-dir>
# On success the engine output is in <work-dir>/build/dist/stock and the
# arm's patch report is at <work-dir>/patch-report.json.
set -euo pipefail
arm=${1:?arm id (A0|A1|A3|A4)}
work=${2:?work directory}
repo=$(pwd)
work=$(mkdir -p "$work" && cd "$work" && pwd)

cp -a "$repo/rdte/browser-runtime" "$work/adapter"
python3 "$repo/bakeoff/patch_adapter.py" "$work/adapter" "$arm" | tee "$work/patch-report.json"

bash "$work/adapter/build-abi.sh" "$work/build"
bash "$work/adapter/build-engine.sh" "$work/build"

stock="$work/build/dist/stock"
test -s "$stock/openxcom.wasm"
test -s "$stock/openxcom.mjs"

if [ "$arm" = A1 ]; then
  # Stripped candidate for A1; the unstripped binary stays in place and is
  # what verification/WAT statistics run against.
  wasm_opt=$(find "$work/build/emsdk/upstream" -name wasm-opt -type f | head -n 1)
  echo "A1 strip via: $wasm_opt"
  # Binaryen has no --strip-all (that is llvm-strip syntax; run 2 of the
  # bake-off failed on exactly that). The Binaryen equivalent is the three
  # section-stripping flags below. The explicit feature enables are the
  # ones Emscripten itself uses for this recipe: without them wasm-opt
  # loads the module as MVP and its validator rejects the module's own
  # trunc_sat / bulk-memory instructions (run 3 failed on exactly that).
  "$wasm_opt" --enable-bulk-memory --enable-bulk-memory-opt \
    --enable-call-indirect-overlong --enable-exception-handling \
    --enable-multivalue --enable-mutable-globals \
    --enable-nontrapping-float-to-int --enable-reference-types \
    --enable-sign-ext \
    --strip-debug --strip-producers --strip-target-features \
    "$stock/openxcom.wasm" -o "$stock/openxcom.stripped.wasm"
  test -s "$stock/openxcom.stripped.wasm"
fi
ls -la "$stock"
