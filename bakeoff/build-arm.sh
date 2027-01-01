#!/usr/bin/env bash
# Build one compile arm (A0/A1/A3/A4 round 1; A5/A6/A7/A8 round 2;
# A9/A8b round 3) of the OXCE Wasm bake-off.
#
# The build is the repository's own production recipe
# (rdte/browser-runtime/build-abi.sh + build-engine.sh, stock variant),
# run from a per-arm copy of the adapter directory so patch_adapter.py can
# apply the arm's flag changes without touching the checked-out tree.
#
# Usage: build-arm.sh <arm> <work-dir>
# On success the engine output is in <work-dir>/build/dist/stock and the
# arm's patch report is at <work-dir>/patch-report.json. For A8/A8b the
# stock directory is post-processed by bakeoff/split.py: openxcom.wasm
# becomes the split PRIMARY module and openxcom.secondary.wasm sits
# beside it, so every downstream step (verify, measure, upload, boot)
# sees the split candidate in the usual place.
set -euo pipefail
arm=${1:?arm id (A0|A1|A3|A4|A5|A6|A7|A8|A9|A8b)}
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

if [ "$arm" = A8 ] || [ "$arm" = A8b ]; then
  # Module split (round 2, R2-3; round 3, R3-2 for A8b). split.py
  # computes the keep list from the -g module's call graph, runs
  # Binaryen wasm-split, strips both outputs, and rewrites dist/stock
  # so openxcom.wasm is the primary.
  if ! python3 "$repo/bakeoff/split.py" --dist "$stock" --emsdk "$work/build/emsdk" \
      --work "$work/split" --report "$work/split-report.json" --arm "$arm"; then
    # Land the attempt with its precise blocker as a SPLIT_NOT_RUN stub
    # (the workflow's failure step prefers this stub over its generic
    # one), then fail the job so no downstream step measures the unsplit
    # module as if it were the split candidate.
    python3 - "$work/split-report.json" "$work/results-$arm.json" "$arm" <<'PY'
import json, sys
try:
    report = json.load(open(sys.argv[1]))
    reason = report.get("blocker") or "split.py failed without a report"
except Exception as exc:  # noqa: BLE001
    reason = f"split.py failed and its report is unreadable: {exc}"
stub = {"arm": sys.argv[3], "status": "SPLIT_NOT_RUN", "error": reason}
with open(sys.argv[2], "w") as fh:
    json.dump(stub, fh, indent=2)
    fh.write("\n")
print(json.dumps(stub, indent=2))
PY
    exit 1
  fi
  python3 - "$work/patch-report.json" "$work/split-report.json" <<'PY'
import json, sys
patch_path, split_path = sys.argv[1], sys.argv[2]
patch = json.load(open(patch_path))
patch["split"] = json.load(open(split_path))
with open(patch_path, "w") as fh:
    json.dump(patch, fh, indent=2)
    fh.write("\n")
PY
fi
ls -la "$stock"
