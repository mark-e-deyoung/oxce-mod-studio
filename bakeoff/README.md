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

## Round-2 results (final: run 53122205250, 2027-01-01)

Round 2 built the four items scoped after round 1: the Signal
Frontier boot/perf harness (R2-1), initial-memory right-sizing
(R2-2), a build-time module split (R2-3), and the JSPI successor arm
(R2-4). Four runs were needed; every defect found on the way is
logged in RUN.txt and summarised under "Harness defects" below. The
final run's combined table (generated by bakeoff/combine2.py from
that run's own artifacts) is reproduced verbatim, followed by the
per-item findings the table cannot carry.

| Arm | Status | Brotli q11 (bytes) | Δ Brotli vs A0 | Menu cold | Menu warm | Time-to-Geoscape | Scenario (frames changed / rAF mean) | Peak memory | wasm-validate | Boot-to-menu | Verdict |
|---|---|---|---|---|---|---|---|---|---|---|---|
| A0 baseline (round-1 recipe) | BUILT | 2,777,789 | +0.00% | 3.1 s | 3.2 s | 3.2 s | 33 frames | 580.4 MB | PASS | PASS | reference |
| A4 +SIMD (round-1 arm, perf measured now) | BUILT | 2,772,893 | -0.18% | 3.1 s | 3.1 s | 3.0 s | 33 frames | 580.9 MB | PASS | PASS | canvas frame changes 33 vs baseline 33 over the idle window (rAF instrumentation inert on this engine build); size-neutral, no runtime case established |
| A5 initial memory 128 MiB + growth (R2-2) | BUILT | 2,779,655 | +0.07% | 3.0 s | 3.2 s | 3.0 s | 33 frames | 324.5 MB | PASS | PASS | peak memory 324.5 MB vs baseline 580.4 MB (-44.09%); scenario completed |
| A6 initial memory 80 MiB + growth (R2-2; 64 MiB is below the link floor) | BUILT | 2,776,861 | -0.03% | 3.1 s | 3.3 s | 3.0 s | 33 frames | 345.1 MB | PASS | PASS | peak memory 345.1 MB vs baseline 580.4 MB (-40.54%); scenario completed |
| A7 native exceptions + JSPI, no Asyncify (R2-4) | BUILT | 1,912,839 | -31.14% | 2.4 s | 2.4 s | 2.3 s | 33 frames | 572.0 MB | PASS | PASS | boots to the menu under JSPI in Chromium 141.0.7390.37 (evidence only; suspension-mechanism change is an owner decision) |
| A8 module split, primary module (R2-3) | BUILT | 803,035 | -71.09% | 3.0 s | 3.2 s | 3.0 s | 33 frames | 572.7 MB | PASS | PASS | primary is the headline size; secondary 18,102,138 raw bytes deferred; guard clean: no placeholder calls during boot or scenario |

Precise figures behind the table (final run): time-to-menu cold/warm
in milliseconds — A0 3070/3184, A4 3095/3125, A5 3019/3219, A6
3075/3257, A7 2354/2375, A8 3019/3168. Time-to-Geoscape 2319–3174 ms
across arms (A7 fastest). Peak totals (JS heap + Wasm memory, bytes):
A0 608,628,801; A4 609,132,108; A5 340,257,227; A6 361,870,229; A7
599,809,512; A8 600,522,409. Baseline A0 Brotli across round 2's four
runs: 2,776,801 / 2,777,085 / 2,777,384 / 2,777,789 — inside the
round-1 noise band (±0.04%), so cross-run comparisons are sound.

### R2-1 — Signal Frontier boot/perf harness: DONE

The content job runs the repository's own pipeline
(rdte/runtime-host/build-content.mjs) on the in-repo Signal Frontier
snapshot and produces a pipeline output byte-identical to the
production pin (archive sha256
c06e820ca4dc636284e42e11cb3ba48785cb98504d605f03b141ac9495ba1ddb,
12,334,932 bytes, gate PASS_RUNTIME_UNVERIFIED). The boot/perf job
stages each arm with rdte/browser-runtime/stage-smoke.py and drives
it in headless Chromium 141.0.7390.37 (Playwright 1.56.1) through
bakeoff/perf-test.mjs:

- **Time-to-menu**: Start click → main menu detected on the canvas
  (screenshot analysis: ≥15% non-black sampled pixels and ≥6 distinct
  colour buckets, sustained 3 polls), cold in a fresh context and
  warm in the same context.
- **Scenario**: mode=load boots the pinned native strategic save
  fixture straight into the Geoscape; after it renders, a 20 s
  unpaused idle window is sampled every ~500 ms. Frame proxy =
  canvas frame changes between screenshots (the globe animation);
  memory = JS heap (performance.memory) + Wasm linear memory read
  from the instance the harness host pages capture.
- **Battlescape entry was NOT scripted** — the save fixture is a
  Geoscape save and no Battlescape save fixture exists in the repo;
  the scenario is Geoscape idle only. This is the one planned
  scenario element that remains NOT_RUN, for that stated reason.
- The requestAnimationFrame instrumentation read **zero callbacks
  on every arm including the baseline**: this engine build's main
  loop is not rAF-driven, so rAF statistics are uniformly absent and
  frame comparison rests on the canvas frame-change count (33–34
  changes in every arm's window — no arm differs).

Host pages: non-split arms run under bakeoff/perf-host.html, the
split arm under bakeoff/split-host.html. Both replicate the
production engine-smoke.html staging contract exactly (same
smoke-input.json, options.cfg and callMain arguments); they exist
because the recipe exports only FS, callMain and ENV — Module.HEAPU8
is not exported and reading it aborts the page — so Wasm memory is
observed through a custom instantiateWasm that captures the
instance.

### R2-2 — Initial-memory right-sizing: DONE, win confirmed

The recipe was checked first: the baseline sets
INITIAL_MEMORY=268435456 (256 MiB) and does **not** set
ALLOW_MEMORY_GROWTH — the baseline memory cannot grow. Both arms
enable growth.

- **A5 (128 MiB)**: Brotli unchanged (+0.07%, noise). Peak total
  memory 324.5 MB vs baseline 580.4 MB (**-44.09%**). The Wasm
  memory never grew during the scenario (peak exactly
  134,217,728 bytes).
- **A6**: the brief's 64 MiB step is **infeasible for this engine** —
  run 1's link failed with `wasm-ld: error: initial memory too
  small, 73448496 bytes needed`. The static floor (data + stack +
  statics) is ~70.05 MiB. The arm therefore measured 80 MiB: peak
  345.1 MB (**-40.54%**), and its Wasm memory demonstrably grew
  in-scenario from 80 MiB to 145,031,168 bytes (~138.3 MiB) without
  abort or OOM — the growth path works.
- A5's peak came out slightly below A6's in both measured runs
  (322.5 vs 344.9 MB in run 3; 324.5 vs 345.1 MB in run 4); the
  difference is JS-heap variance, not the reservation. Either step
  captures essentially all of the win; 128 MiB keeps the larger
  no-growth headroom.

### R2-3 — Module split: mechanism PROVEN, keep-list curation NOT proven

Route taken: build-time call-graph split with Binaryen wasm-split
(the Adobe/Acrobat approach), not Emscripten's profile-guided
-sSPLIT_MODULE — the recipe builds through CMake + a link-line
adapter, and wasm-split operates on the finished module, so it is
the route this toolchain actually admits. Classification followed
the brief: demangled-namespace rules for Battlescape-only code
(Battlescape*, TileEngine, BattleUnit/BattleItem, SavedBattleGame,
the BAIState/BState families, battle states, MapScript/MapBlock/
Voxel, ::Tile::/::Map::/::Camera::, …) in place of Adobe's DWARF
file paths, because the recipe does not retain DWARF paths in a
usable form. Keep set = reachability from all exports (candidates
traversable) ∪ reachability from address-taken functions
(candidates pruned) ∪ everything not classified as a candidate.

Results (final run): primary raw 3,113,644 bytes, **Brotli q11
803,035 (-71.09% vs A0)**; secondary raw 18,102,138 bytes, Brotli
2,082,784. Both outputs stripped with the recipe's feature enables;
wasm-validate PASS on the primary. The split boots: time-to-menu
3.0 s cold / 3.2 s warm, Geoscape scenario completes, and the
**guard is clean — zero placeholder (direct-call-to-deferred)
calls during menu boot and the Geoscape window**. The split host
pre-instantiates the secondary before main runs, so indirect calls
resolve through the secondary's table patch; a placeholder call
would have meant a startup-reachable function was deferred through
a direct call, and none occurred in the exercised paths.

The caveat, stated plainly: **the keep list's authority is
partial.** The -g name section carries *demangled* names (e.g.
`(anonymous namespace)::BumpPointerAllocator::allocate(unsigned
long)`). Binaryen's internal naming does not match those
spellings: wasm-split reported **16,744 of the 20,095 keep-list
entries as "does not exist"**, and name-based call-target
resolution in the WAT was likewise lossy (33,086 edges resolved,
149,883 references unresolved; the numeric WAT mode that would
have fixed it, wasm2wat --no-names, is unsupported by the WABT in
this toolchain). The consequence is visible in the outputs: the
primary holds 3,042 defined functions and the secondary 23,558 of
26,600 — far more than the 6,809 classified Battlescape
candidates were deferred. The split that booted is therefore
"the functions Binaryen could match plus structural necessities"
in the primary, not the curated Adobe-style keep set. It is safe
to report because the guard above is the load-bearing check and
it is clean on the exercised paths; it is **not** evidence that a
lazy-loading production host would survive first Battlescape
entry, which remains NOT_RUN (no Battlescape scenario; see R2-1).
A faithful curated split needs keep-list names in Binaryen's own
spelling — the natural next step is driving the list from
wasm-split's --symbolmap output rather than the name section.

### R2-4 — JSPI successor arm: DONE (evidence only)

A7 pairs -fwasm-exceptions (deps, engine, link) with -sJSPI=1 and
removes Asyncify entirely — the combination round 1's A3 proved
necessary (Asyncify × native exceptions aborts Emscripten 4.0.10's
own wasm-opt pass). Results: raw 9,947,097 bytes, **Brotli q11
1,912,839 (-31.14%)** — removing Asyncify's whole-program
instrumentation is where the bytes go. wasm-validate PASS. It
**boots to the menu and runs the Geoscape scenario under JSPI in
Chromium 141.0.7390.37**, and is the fastest arm to the menu
(2,354 ms cold vs baseline 3,070 ms). Peak memory 572.0 MB ≈
baseline (this arm keeps the 256 MiB reservation). JSPI support is
engine-dependent — Chromium required the WebAssemblyJSPI feature
flag in this harness — and the arm changes the engine's suspension
mechanism, so it is evidence for an owner decision, not a proposed
recipe change.

### A4 (SIMD) — round-1 verdict completed

Size-neutral stands (-0.18% Brotli). Runtime: time-to-menu and
time-to-Geoscape indistinguishable from baseline (3,095/3,028 ms
vs 3,070/3,174 ms), canvas frame changes identical (33), peak
memory identical. The Geoscape idle window exercises no
SIMD-sensitive path measurably; a Battlescape or scaler-heavy
workload might, but on the evidence that exists there is **no
runtime case for +SIMD** in this build.

### Harness defects found and fixed during round 2

All four runs are logged in RUN.txt. In order: (1) wasm-split's
list option in Binaryen 123 is --keep-funcs, not --initial-funcs —
the arm failed closed on the misnomer in run 1. (2) The perf
scenario read Module.HEAPU8, which this recipe does not export;
reading it aborts the page (run 1) — replaced by instance capture
in the harness host pages. (3) combine2.py crashed on a null
scenario (run 1). (4) perf-host.html passed the {module, instance}
pair to the glue's successCallback instead of the instance, so no
arm's factory promise resolved in run 2 — destructured. (5)
split-host.html installed placeholder stubs per module rather
than per import field (run 2). (6) split.py's call-graph regexes
assumed folded WAT; wasm2wat emits flat WAT, so run 2's graph had
zero edges (run 3 fixed the regexes; the residual name-matching
loss is the R2-3 caveat above). (7) split-host.html read
.instance.exports off a WebAssembly instance — instantiate on a
compiled module resolves to the instance itself (run 3's page
failure record exposed it; run 3 also added that diagnosability to
perf-test.mjs after run 2's timeouts reported nothing but the
Playwright error). Three stray bakeoff/__pycache__/*.pyc files
were swept into the round-2 push 1 commit by accident; they are
inert (CI runs the .py files directly) and are noted here rather
than rewritten out of history.

### Round-2 verdicts in one place

- **R2-1 harness: DONE** (Battlescape scenario element NOT_RUN —
  no Battlescape save fixture exists to script).
- **R2-2 memory: A5/A6 both LAND-worthy on the numbers** — ~44% /
  ~41% peak-memory reduction, no size or boot cost, growth proven
  in-scenario on A6. Any production adoption is a recipe decision
  for the owner.
- **R2-3 split: mechanism PROVEN, curation NOT proven** — primary
  -71.09% Brotli and a clean boot guard, against a keep list
  Binaryen could only partially match (precise blocker in the
  R2-3 section). NOT_RUN: lazy-load behaviour and Battlescape
  entry.
- **R2-4 JSPI: evidence delivered** — -31.14% Brotli, fastest
  boot, boots and plays the Geoscape scenario under JSPI in
  Chromium 141.0.7390.37. Owner decision; no recipe change made.

## Round-3 results (final: run 53172515975, 2027-01-01)

Round 3 worked the three items left open by round 2, in the owner's
priority order: the combined JSPI + memory arm (R3-1), the split
keep-list fix with a lazy-load measurement (R3-2), and a Battlescape
save fixture with a Battlescape scenario (R3-3). Two runs: run 1
(53168379255) measured everything except the lazy identification;
run 2 (53172515975) added the instrumentation that names the lazy
blocker and re-measured all arms (headline numbers agree within
noise). The final run's combined table (generated by
bakeoff/combine3.py from that run's own artifacts) is reproduced
verbatim, followed by the per-item findings.

| Arm | Status | Brotli q11 (bytes) | Δ Brotli vs A0 | Menu cold | Menu warm | Time-to-Geoscape | Geoscape peak | Time-to-Battlescape | Battlescape peak | wasm-validate | Boot-to-menu | Verdict |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A0 baseline (reference, re-measured) | BUILT | 2,777,477 | +0.00% | 3.5 s | 4.8 s | 3.7 s | 580.7 MB | 12.5 s | 579.1 MB | PASS | PASS | reference |
| A4 +SIMD (Battlescape retest, R3-3) | BUILT | 2,773,139 | -0.16% | 3.6 s | 4.0 s | 3.5 s | 580.9 MB | 12.5 s | 581.0 MB | PASS | PASS | Geoscape idle frame changes 32 vs baseline 32 (rAF instrumentation inert on this engine build); Battlescape idle frame changes 13 vs baseline 20; end-turn cycle completed |
| A9 JSPI + native exceptions + 128 MiB/growth (R3-1: A7 x A5) | BUILT | 1,912,542 | -31.14% | 2.6 s | 2.8 s | 2.5 s | 316.0 MB | 11.6 s | 313.8 MB | PASS | PASS | Brotli -31.14% vs A0; Geoscape peak memory -45.58% vs A0; composition of the A7 size win and the A5 memory win is judged from these two deltas together; JSPI production adoption remains an owner decision |
| A8b module split, symbolmap keep list (R3-2) | BUILT | 2,454,617 | -11.62% | 3.4 s | 3.8 s | 3.4 s | 584.6 MB | NOT_RUN | NOT_RUN | PASS | PASS | primary is the headline size; secondary 3,253,214 raw bytes deferred; wasm-split 'does not exist' warnings: 0 (round 2: 16,744 of 20,095 keep entries; symbolmap used: True, keep entries from symbolmap: 20095); guard clean (eager): no placeholder calls during boot or scenario; lazy: menu cold NOT_RUN, Geoscape NOT_RUN, placeholder calls while unloaded: 1 (first: ['placeholder.19070']; a deferred function is startup-reachable, so a never-pre-loaded secondary cannot boot this curation) |

Precise figures behind the table (final run): time-to-menu cold/warm
in milliseconds — A0 3544/4849, A4 3591/3993, A9 2612/2798, A8b
3397/3777 (run 1 read faster across the board — A0 3.0/3.1 s — CI
runner variance; the ordering A9 < A8b ≈ A4 ≈ A0 is stable).
Time-to-Geoscape: A9 2492 ms, A4 3466, A8b 3370, A0 3702.
Time-to-Battlescape: A9 11,612 ms, A0 12,488, A4 12,545 — this
figure includes the harness's fixed centring protocol (below), so
it compares arms, not absolute load time. Peak totals (JS heap +
Wasm memory, bytes), Geoscape / Battlescape: A0 608,884,457 /
607,228,200; A4 609,121,244 / 609,174,044; A9 331,344,175 /
329,053,228; A8b 613,046,107 / not measured. End-turn cycle:
completed on A0/A4/A9 at 7754/7769/7766 ms — identical within
noise. Battlescape idle frame changes are low and variable on all
arms (0–20 across runs, vs a steady 32–33 in the Geoscape): the
Battlescape at idle is mostly static, so the frame-change proxy
does not discriminate there; the end-turn cycle is the meaningful
Battlescape workload in this harness.

### R3-1 — Combined arm A9 (JSPI + native exceptions + A5 memory): DONE, the wins compose

A9 applies A7's five recipe patches (native exceptions at every
site, Asyncify replaced by JSPI) plus A5's one memory patch
(INITIAL_MEMORY 268435456 → 134217728 with ALLOW_MEMORY_GROWTH=1).
The patch sets touch disjoint substrings of the same injected link
line; this was verified against the pinned recipe before the run
(all anchors matched exactly once). Result, against this run's own
A0: **Brotli 1,912,542 bytes, -31.14%** (A7's round-2 win was
-31.14% — reproduced exactly), **Geoscape peak memory 316.0 MB,
-45.58%** (A5's round-2 win was -44.09% — reproduced, marginally
better), fastest menu (2.6 s cold) and fastest time-to-Geoscape
(2.5 s), Battlescape peak 313.8 MB with the end-turn cycle
completed. The two wins compose fully; nothing about the JSPI
build resisted the smaller initial reservation, and memory grew
from the 128 MiB reservation without an abort in any scenario.
wasm-validate PASS. This remains evidence only: production
adoption of JSPI is a separate owner decision that has not been
made, and no production recipe was changed.

### R3-2 — Split keep-list fix (A8b): curation FIXED and re-based; lazy loading measured — cannot boot this curation

The keep list is now emitted in Binaryen's own spellings, taken
from `wasm-opt --symbolmap` (index → escaped internal name, e.g.
`\28anonymous\20namespace\29::...`). The mechanism was verified
before the run on a hand-built module against Binaryen 123: raw
demangled spellings reproduce the "function ... does not exist"
warning; symbolmap spellings are accepted silently. In the run:
symbolmap covered all 26,904 named functions, all 20,095 keep
entries were emitted from it, and **wasm-split reported 0
missing-name warnings** (round 2: 16,744 of 20,095). The
classification itself is unchanged (6,828 candidates, 6,809
deferred, 19 kept for startup reachability).

With the curation actually applied, the split's honest shape is
different from round 2's headline: **primary 17,771,904 raw /
2,454,617 Brotli (-11.62% vs A0); secondary 3,253,214 raw /
437,837 Brotli deferred**. Round 2's 803,035-byte primary was an
artefact of the bug — most of the intended keep set had silently
failed to match and been deferred, and the boot only stayed safe
because every deferred call was rescued by placeholder forwarding.
Total split download (primary + secondary Brotli 2,892,454)
slightly exceeds the unsplit baseline (2,777,477): the split's
value is initial-load reduction only, and only if the secondary
can genuinely be deferred. Eager configuration (round-2 protocol,
secondary pre-loaded): boots, guard clean (zero placeholder calls
in menu boot and Geoscape scenario), peak 584.6 MB.

**Lazy configuration (secondary never pre-loaded): does not
boot.** The menu boot aborts during engine startup on exactly one
placeholder call, recorded by the split host at 1442.5 ms after
navigation: `placeholder.19070`. The number is the function's
table slot in the split primary (wasm-split names placeholder
imports by the slot they serve; verified by parsing the primary —
slot 19070 holds import 'placeholder.19070', the only route to
that function, and no primary function calls the import directly,
so the call arrives through the function table). Function 19070
was *kept* by split.py's accounting, so the leading explanation
is a name collision: a Battlescape-classified function and a
startup-reachable function share one demangled name (identical
demangled names arise for same-named helpers in different
translation units), the keep list's single entry for that name
matched the classified twin, and the startup-reachable twin was
deferred anyway. (The deferred set's own names are all distinct;
the collision, if that is the mechanism, straddles the keep/defer
boundary and cannot be confirmed from the split report alone.)
What is certain is the operational conclusion: at least one
deferred function is startup-reachable through the table, so a
never-pre-loaded secondary cannot start this engine build with
this curation. The bounded follow-up — not done here, because it
changes the curation being measured — is to make split.py report
duplicated demangled names and keep every copy of any name that
appears on both sides of the classification, then re-run the lazy
pass; the on-demand load timings (fetch/compile/instantiate) stay
NOT_RUN until a lazy boot survives to the Geoscape.

### R3-3 — Battlescape fixture and scenario: DONE

Fixture produced by route (b) of the round-3 brief — driving the
Wasm build itself. The round-2 A0 build was taken through its own
UI in headless Chromium (main menu → New Battle → Mission
Generator defaults: Relay Outpost / STR_SF_RELAY, craft Responder,
Beginner, Quiet Array → briefing OK → inventory OK), and the save
the engine writes at battle generation,
`/runtime/user/signal-frontier/_autobattle_.asav`, was extracted
from the engine filesystem unchanged. It is committed as
`bakeoff/fixtures/native-battle-save.asav` (64,348 bytes, sha256
5824fb441dd17216ab8a8aac8648fe2c3219c84fef938c0c79208d1e07cd49be)
with its descriptor `native-battle-save.json`; the generator is
`bakeoff/gen-battle-fixture.mjs`. The save is a live turn-1
Battlescape: 20x20x1 map, four soldiers deployed in the craft,
`battleGame` section with binTiles, units and items. (Routes (a)
and (c) were not needed.)

The scenario (perf-test.mjs, non-split arms): boot the fixture
via -load in a fresh browser context, measure time until the map
area renders, idle 20 s, then click END TURN and time the full
turn cycle back to a rendered map (faction banners dismissed by
clicking; both banners — the alien "PROBES" phase and the turn-2
player banner — appear and are dismissed; cycle ≈7.7 s on every
arm). Two fixture behaviours are designed into the protocol: a
loaded battle save restores its camera over unlit space, so the
control bar renders while the map is still black — the harness
clicks the canvas centre and presses Tab (unit cycle), which
centres the camera on a soldier and renders the map (either input
alone does not; verified in isolated probes), and
time-to-Battlescape is judged on the map area (top 70% of the
canvas) so the bar cannot fake it.

**A4 (SIMD) retest outcome:** identical to A0 on every Battlescape
metric that discriminates — end-turn cycle 7769 vs 7754 ms, peaks
581.0 vs 579.1 MB, time-to-Battlescape 12.5 vs 12.5 s; the idle
frame proxy does not discriminate in the Battlescape (above).
Combined with round 2's Geoscape evidence (frame changes and
peaks identical, size-neutral), **there is no case for the SIMD
arm on either scene; A4 is closed with Battlescape evidence
now**, not just Geoscape-idle evidence.

### Harness defects found and fixed during round 3

All logged in RUN.txt. (1) The end-turn banner detector's first
threshold (≤5 colour buckets) sat one bucket below the banner's
actual reading (6); calibrated from measured canvas statistics
(banner 6 buckets vs map 21–51 in the top region) to ≤8. (2) The
Battlescape boot must run in a fresh browser context: the harness
server sends immutable cache headers, so a battle page in the
Geoscape context is served the cached smoke-input.json and boots
the Geoscape save instead — the first local pre-flight run
measured exactly that mistake (its "Battlescape" screenshot is a
globe). (3) The loaded-fixture camera quirk above (click+Tab
centring). (4) Run 1's perf-test read the lazy record only on the
success path, losing the placeholder evidence when the lazy boot
aborted; run 2 captures it from failed pages too, which is how
placeholder.19070 is named with its timestamp.

### Round-3 verdicts in one place

- **R3-1 A9: DONE — the wins compose.** -31.14% Brotli and
  -45.58% peak memory simultaneously, fastest boot, Battlescape
  measured. JSPI production adoption remains the owner's separate
  decision; nothing about A5's already-approved adoption changes.
- **R3-2 A8b: keep-list fix DONE** (0 missing-name warnings; the
  classification now takes effect). **Split re-based:** the real
  curated split is -11.62% initial Brotli with 437,837 Brotli
  deferred, not round 2's illusory -71%. **Lazy loading:
  measured, cannot boot this curation** — one startup-reachable
  deferred function (placeholder 19070, table-called during
  startup) blocks it; the duplicate-name keep-all-copies fix is
  the named follow-up. Eager split remains viable but its
  initial-load saving is the -11.62% figure.
- **R3-3 Battlescape: DONE.** Fixture committed and reproducible
  (route (b)); scenario runs on A0/A4/A9 with a completed scripted
  end-turn on each. **A4 SIMD closed:** no measurable effect in
  the Battlescape either.


## Provenance

The arm set and the Brotli-first rule come from the December 2026
multilingual research sweep on Wasm optimization/minimization and
translation-based verification for this engine (ranked technique catalog:
delivery compression and caching, mixed-level + LTO builds, tuned
wasm-opt judged on compressed size, module splitting, native
exceptions). Techniques the sweep rejected for this workload — memory64,
threads, Wasm GC, profile-guided optimization — are deliberately not
arms.
