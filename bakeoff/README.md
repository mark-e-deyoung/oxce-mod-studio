# OXCE Wasm bake-off

A controlled comparison of build variants ("arms") for the stock OXCE
browser WebAssembly engine, run on public GitHub Actions runners from
`.github/workflows/wasm-bakeoff.yml`.

**Starting a run:** GitHub only registers `workflow_dispatch` for
workflows on the default branch, and this bake-off lives entirely on the
`wasm-bakeoff` branch. A run is therefore started by pushing a change to
the sentinel file `bakeoff/RUN.txt` (the workflow triggers on pushes to
that path, and only that path). The `workflow_dispatch` trigger is also
declared, for if the workflow is ever promoted to the default branch;
there the boot probe is controlled by the `run_boot_test` input, while
sentinel-push runs always include it.

## What is being compared

Every arm builds the same pinned engine with the same pinned toolchain:

- engine: `MeridianOXC/OpenXcom` at `668880bb756852f0734cfe92e438e400080a2f4d`
  (the OXCE 8.6.5 pin; this is the stock variant of the production recipe —
  the ModLab overlay variant is the same engine plus six overlay files and
  is out of scope for round 1 so the arms stay comparable)
- toolchain: Emscripten **4.0.10**, via `emscripten-core/emsdk` at
  `62a853cd3b3134398ce85cde8bb5cbb2ef0194cb`
- recipe: this repository's `rdte/browser-runtime/build-abi.sh` and
  `build-engine.sh`, unchanged. Dependencies (SDL12-compat, SDL_mixer,
  SDL_image, SDL_gfx, Emscripten ports for libpng/libjpeg/zlib/ogg/vorbis)
  are fetched by those scripts at their own pins.

Arms change **flags only**. `bakeoff/patch_adapter.py` applies each arm's
changes to a throwaway copy of `rdte/browser-runtime`, with every change
anchored on an exact string from the recipe; if an anchor is missing the
arm fails closed rather than silently building the baseline. The patch
report for each arm is recorded in its results.

## Metrics and the judging rule

The four metrics are (1) download size, (2) startup time to a playable
menu, (3) runtime frame performance, (4) peak memory.

**Size is judged Brotli-first.** The primary size number is the
Brotli quality-11 byte count of the `.wasm`; raw and gzip-9 bytes are
recorded as secondary metrics and never decide an arm on their own.
Measured cases exist (in other codebases) where an optimizer shrank the
raw module by 11–24% while *increasing* the Brotli download by up to
~20% — an arm that wins on raw bytes and loses on Brotli is a regression,
not a win. JS glue bytes are reported alongside.

Round 1 measures size and verification for all arms. Startup, frame
performance and peak memory are **NOT_RUN** in round 1 — see "Boot/perf
harness" below.

## Verification stack

Byte-equality is never used: this engine's Wasm output hashes differ
between functionally identical builds. Instead, every arm must pass
**structural** verification (`bakeoff/verify.py`):

1. `wasm-validate` (WABT) accepts the module, and
2. structural statistics — section sizes and type/import/function/table/
   memory/global/export/element/code/data counts — are recorded and
   diffed against the A0 baseline in the combined results (the
   "WAT-diff" column). Deltas are reported, not hidden: an arm that
   legitimately inlines or reorders will show count/size deltas, and the
   diff is how a human confirms they are the expected kind.

## Round-1 arms

| Arm | What changes |
|---|---|
| **A0** baseline | Today's recipe, unchanged. |
| **A1** mixed-level | `-flto` at compile and link, link at `-Os`, plus a `--strip-all` stripped binary (the unstripped binary is kept and used for verification/WAT statistics; the table's headline sizes for A1 are the stripped candidate). Recorded form: *link-level only* — per-file hot/cold optimization levels are not applied, because the engine builds as one CMake target set and per-file flags would require rewriting `src/CMakeLists.txt`. `--closure 1` on the JS glue was in the original arm definition and was **removed after round-1 run 1**: the link failed in the Closure compiler with `JSC_UNDEFINED_VARIABLE` errors for `allocate` and `ALLOC_NORMAL` referenced by the generated glue (`openxcom.jso1.js:9239`) — the recipe's JS is not closure-clean under Emscripten 4.0.10 and fixing that is a code change, not a flag change. |
| **A2** tuned wasm-opt | Post-processing of the exact A0 binary, no recompile: Binaryen `-Oz` with function reordering for compressibility (`--reorder-functions-by-name`, falling back to `--reorder-functions` if the bundled Binaryen lacks it) and the optimizing inliner at an adjusted threshold (`--pass-arg=inlining-optimizing-threshold@25`), then a second `-Oz` pass. Exact commands are in the arm's `wasmopt.log`. Judged on Brotli. |
| **A3** native exceptions | `-fwasm-exceptions` replaces `-fexceptions` at all three recipe sites (dependency compile, engine compile, engine link). The baseline's exception mode, for the record, is Emscripten's JS-emulated `-fexceptions`. |
| **A4** SIMD | Baseline plus `-msimd128` at dependency compile, engine compile and link. |

Each arm uploads a `results-<arm>.json`; the `combine` job merges them
into a single `results.json` + `results.md` (the `bakeoff-results`
artifact), Brotli column first. An arm whose build fails appears in the
table as `BUILD_FAILED` with a pointer to its job log.

## Boot/perf harness — status: NOT_RUN in round 1

`bakeoff/boot-test.mjs` + `bakeoff/boot-host.html` implement a headless
Chromium probe: they stage one arm's stock output with only the engine's
own bundled data, load the real factory (`createOpenXcom`), call native
main, and record how far startup gets (factory load, instantiation, main,
first canvas content, engine log, exit/failure, JS heap figures). The
`boot-test` workflow job runs it against the A0 output when the
`run_boot_test` dispatch input is enabled; it is `continue-on-error` and
never gates the size results.

What it does **not** yet do, and why the startup/frame/memory metrics are
NOT_RUN rather than measured badly: a boot that reaches the playable menu
needs the Signal Frontier game content staged the way the production
replay does it — the content build in `rdte/runtime-host/build-content.mjs`
producing the staged archive and pipeline receipt that
`rdte/browser-runtime/stage-smoke.py` consumes, in front of
`rdte/browser-runtime/engine-smoke.html`. The probe's stock-data-only
staging is expected to stop at the engine's data checks; its job is to
record exactly where. Wiring the full content staging into the bake-off
is round-2 work, together with the scripted scenario timing (frame
performance) and peak-memory measurement under play, which only make
sense once a menu-reaching boot exists.

## Round-1 results (final: run 52959020467, 2026-12-31)

Four sentinel-push runs were needed; runs 1–3 each exposed one harness
defect, fixed before the next run (closure incompatibility in A1's
original definition; wasm-opt feature enables missing at two sites;
boot-probe staging). The table below is run 4's `bakeoff-results`
artifact. Baseline noise band: A0's Brotli count across runs 1/2/4 was
2,776,796 / 2,777,391 / 2,776,315 (±0.04%) — the known build
non-determinism of this engine.

| Arm | Brotli q11 | Δ vs A0 | Raw | Verdict |
|---|---|---|---|---|
| A0 baseline | 2,776,315 | — | 18,501,803 | reference |
| A1 LTO + link -Os (unstripped) | 2,914,212 | **+4.97%** | 18,468,726 | reject |
| A1 as shipped (with strip step) | 3,070,424 | **+10.59%** | 18,713,101 | reject |
| A2 tuned wasm-opt on A0 | 2,769,315 | −0.25% | 17,220,590 (−6.93%) | marginal win |
| A3 native exceptions | — | — | — | cannot build (below) |
| A4 +SIMD | 2,771,920 | −0.16% | 18,485,235 | size-neutral |

Findings:

- **A1 loses, twice over.** LTO + link `-Os` cut the function count
  (16,404 → 12,905) but the merged code compresses worse: +4.97%
  Brotli. The `--strip-*` post-pass made it worse again (+10.59%
  total): the production binary carries almost no strippable custom
  sections, and wasm-opt's re-encode is larger than its input here.
  The sweep's warning — judge on Brotli, not raw — is now confirmed on
  this codebase, not just in the literature.
- **A2 is a real but small win.** Raw size fell 6.93% while Brotli fell
  only 0.25% (7,000 bytes): most of the raw win is exactly the part
  Brotli was already compressing away. The tuned pipeline at least
  avoided the compressed-size *regression* the sweep documented for
  stock `-Oz --converge` elsewhere. Cost: ~15 minutes of CI
  post-processing per build.
- **A3 cannot be built with this toolchain.** Compilation succeeds;
  the link fails when Emscripten's internal wasm-opt post-processing
  (the Asyncify pass) aborts with SIGABRT on the `-fwasm-exceptions`
  module. ASYNCIFY and native Wasm exception handling are incompatible
  in the Binaryen shipped with Emscripten 4.0.10. A successor arm
  (round 2 candidate) would pair `-fwasm-exceptions` with `-sJSPI`
  instead of ASYNCIFY — a bigger recipe change than a flag flip, so it
  needs its own decision.
- **A4 is size-neutral** (−0.16% Brotli, ~4× the noise band). Its case
  would rest on runtime performance, which is NOT_RUN (below).
- **Boot probe (A0 output, headless Chromium):** factory load
  ~7–8 ms, Wasm instantiation ~195–219 ms, native main entered and
  argument/folder setup logged, then the engine stalls on a black
  canvas with only the bundled stock data — no menu, as expected
  without the Signal Frontier content staging. JS heap at that point
  ~292 MB, dominated by the recipe's 256 MiB `INITIAL_MEMORY`.
  Time-to-menu, frame performance and in-play peak memory remain
  **NOT_RUN**; the instantiation figure is the one startup number the
  probe did establish.

## Round-2 TODOs

- **Module split arm** (deferred from round 1 by design): split the
  module so the menu/Geoscape code is the primary download and the
  Battlescape code is a deferred secondary module (build-time call-graph
  rules, Adobe-style), and measure time-to-playable-menu. Highest-risk
  arm in the catalog: indirect/virtual-call misses can defer functions
  that startup actually reaches, so it needs the boot harness first.
- **Boot/perf wiring**: stage the Signal Frontier content build into the
  boot job so the probe reaches the menu; then add time-to-menu, a
  scripted deterministic scenario for frame timing, and peak-memory
  capture for every arm, not just A0.
- **A3 successor (JSPI)**: `-fwasm-exceptions` with `-sJSPI` in place of
  `-sASYNCIFY=1`, per the round-1 link failure above. Changes the
  engine's suspension mechanism, so it needs a deliberate decision and
  a boot check, not just a flag flip.
- **Feature/subsystem trimming** at the source level (the other large
  size lever from the research sweep) — needs a deliberate decision
  about which engine facilities the web build can drop.
- Re-run A2's pipeline against the round-1 winner instead of A0 if a
  compile arm beats the baseline on Brotli.

## Provenance

The arm set and the Brotli-first rule come from the December 2026
multilingual research sweep on Wasm optimization/minimization and
translation-based verification for this engine (ranked technique catalog:
delivery compression and caching, mixed-level + LTO builds, tuned
wasm-opt judged on compressed size, module splitting, native
exceptions). Techniques the sweep rejected for this workload — memory64,
threads, Wasm GC, profile-guided optimization — are deliberately not
arms.
