#!/usr/bin/env bash
# Stage one arm's engine output for the round-2 boot/perf harness.
#
#   stage-boot.sh <arm-dist-dir> <content-pipeline-dir> <work-dir> <commit>
#
# <arm-dist-dir> is the contents of the arm's dist/stock (openxcom.wasm,
# openxcom.mjs, runtime-engine.json, data/, ...). <content-pipeline-dir>
# is the Signal Frontier content pipeline output (pipeline-receipt.json
# + signal-frontier-source.zip) produced by
# rdte/runtime-host/build-content.mjs.
#
# The staging itself is the production one: rdte/browser-runtime/
# stage-smoke.py verifies the content archive against its pipeline
# receipt, extracts the game files next to the engine's bundled data,
# writes smoke-input.json and the native save fixture into
# <work-dir>/dist, which becomes the harness serve root. Both host pages
# (the production engine-smoke.html and the bake-off split-host.html)
# are copied to the serve root; perf-test.mjs picks per arm.
set -euo pipefail
dist_src=${1:?arm dist dir}
stage=${2:?content pipeline dir}
work=${3:?work dir}
commit=${4:?source commit (label recorded in smoke-input.json)}
repo=$(pwd)
work=$(mkdir -p "$work" && cd "$work" && pwd)

mkdir -p "$work/dist" "$work/evidence"
cp -a "$dist_src" "$work/dist/stock"
python3 "$repo/rdte/browser-runtime/stage-smoke.py" "$work" "$stage" "$commit"
cp "$repo/rdte/browser-runtime/engine-smoke.html" "$work/dist/engine-smoke.html"
cp "$repo/bakeoff/split-host.html" "$work/dist/split-host.html"
cp "$repo/bakeoff/perf-host.html" "$work/dist/perf-host.html"
# Round 3 (R3-3): the Battlescape save fixture, when present, is staged
# at the serve root as battle-fixture.asav. perf-test.mjs detects it
# there and runs the Battlescape scenario (it points the host pages'
# smoke-input.json nativeSave at this file for the battle boots only).
if [ -f "$repo/bakeoff/fixtures/native-battle-save.asav" ]; then
  cp "$repo/bakeoff/fixtures/native-battle-save.asav" "$work/dist/battle-fixture.asav"
fi
echo "staged $(find "$work/dist" -type f | wc -l) files under $work/dist"
