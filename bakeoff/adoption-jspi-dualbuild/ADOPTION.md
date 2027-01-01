# Adoption — JSPI dual build (JSPI bundle + Asyncify fallback, one package)

**Status: STAGED, NOT LANDED.** Owner-approved (Mark, 2027-01-01: "Adopt
JSPI as a dual build, staged alongside the memory fix"). Unlike the A5
package, this one is not staged because of a blocker: the SemperSupra
token probe on the evening of 2027-01-01 found every route below working
again (see Token probe). It is staged because the owner asked for both
adoptions to land together, on his word. Nothing in this package has been
applied to any SemperSupra repository, and nothing in it deploys anything
to the public Pages surface (see Apply-and-verify, step 3).

## Decision

The production pipeline produces **two** engine bundles of the stock
variant, in **one** engine package:

- the **JSPI bundle** (bake-off arm A9: `-fwasm-exceptions`, `-sJSPI=1`,
  Asyncify removed, plus the A5 memory settings), served to browsers that
  expose the JSPI surface;
- the **fallback bundle** (today's Asyncify recipe plus the A5 memory
  settings — exactly the A5 adoption), served to everyone else.

The host selects at load time by capability detection, never by
user-agent sniffing. The A5 memory settings apply to both bundles.

## Target

- Repository: `SemperSupra/oxce-mod-studio` (same reasoning as the A5
  package: the production `source-build-preview.yml` pipeline and both
  the build recipe and the runtime host live there; the private
  `oxce-mod-studio-private` is the control plane / owning record #79).
- Base: `main` @ `4665b82489b26382317a556cc6203eae4080dadc` (unchanged
  since the A5 package was staged). Per-file blobs at that head:

  | file | blob |
  |---|---|
  | `rdte/browser-runtime/adapt-engine.py` | `7cd225d50edaba9be176f4872ac6e9fc26dc606d` (pristine); `9c7980a01a7d2db276026548c14058eb07112ce8` after the A5 patch — this package's patch is written against the post-A5 file |
  | `rdte/browser-runtime/build-engine.sh` | `e29940e8c1595fcad1df42c983526414fd93373a` |
  | `rdte/browser-runtime/package-engine.py` | `1a02d66c72bdb640adbb4a94bd25c85dfc5bc94d` |
  | `rdte/browser-runtime/engine-smoke.html` | `0aa2f3e271c76fe2367b5910dc1beb3628c6130b` |
  | `rdte/browser-runtime/browser-engine.mjs` | `51bb94cc5a7018ac5c2b5eb2172d2571fb1ee0b9` |
  | `rdte/runtime-host/package-app.mjs` | `8a678678022b8e9f9d8d6fd31435b2eda429091c` |
  | `rdte/runtime-host/app.mjs` | `dd033deeb91dc2555222e25b6b8afeb05879268b` |
  | `scripts/source-build-preview.py` | `e5fb8c97020ab8dabe7af97b288ae3c8f734fc12` |
  | `.github/workflows/source-build-preview.yml` | `1cecd29afc649d35965ee0435b1489f1dc7f72c6` |

- Change set: `PATCH.diff` in this folder (9 files, +126/−28). No new
  files. Summary per file in Design.

## Design

### One package, two bundles (why not a second engine directory)

The pipeline's identity model keys engines by content variant
(`stock`/`modlab`): `package-app.mjs` rejects a duplicate variant,
`runtime-host.mjs` validates a single factory/wasm digest pair per
engine, the app addresses engines by id, and the service worker's
offline packs are keyed by engine id. A second engine directory for the
JSPI build would fight every one of those. So the JSPI build is a second
**bundle inside the stock package**:

- `dist/stock/` keeps `openxcom.mjs` / `openxcom.wasm` — always the
  fallback bundle, byte-for-byte the recipe the A5 package describes —
  and gains `openxcom-jspi.mjs` / `openxcom-jspi.wasm`.
- `package-engine.py` keeps the top-level `factory` / `wasm` /
  `factorySha256` / `wasmSha256` naming the fallback, and adds a
  `bundles` array describing both bundles (`id`, `asyncModel`,
  per-bundle `adapter` string, factory/wasm names and digests, and the
  per-bundle completion semantics — `onExit`/`onAbort` for both; the
  initial `callMain` return is not completion under either model). The
  key is emitted **only** when both JSPI files are present, and a
  half-staged JSPI pair fails packaging outright. A fallback-only
  package therefore produces a manifest byte-identical to today's
  packager (verified, see Verification).

### How the two bundles are produced

- `adapt-engine.py` gains an optional 4th argument, `flavour`
  (`asyncify` default, `jspi`). All upstream blob guards are unchanged
  and flavour-independent; only the injected flag text varies:
  `-fexceptions` → `-fwasm-exceptions` (top-level CMake compile flags,
  engine compile flags, link line) and the link line's
  `-sASYNCIFY=1 -sASYNCIFY_STACK_SIZE=524288` → `-sJSPI=1`. The memory
  segment is the A5 text in both flavours. The adapter receipt gains a
  `flavour` key, and the JSPI pass writes
  `engine-platform-adapter-jspi.json` so a dual build keeps both
  receipts. With no 4th argument the adapter's output is byte-identical
  to the post-A5 adapter (verified against the real pinned engine tree,
  see Verification), so `build-modlab.sh` — which passes no flavour —
  is untouched in behaviour.
- `build-engine.sh` gains the matching `OXCE_ENGINE_FLAVOUR` switch.
  The default path is command-for-command the historical build (same
  directories, same output names, same version string). The `jspi` pass
  reuses the same ABI working directory (the SDL12 compatibility
  library from `build-abi.sh` is flavour-neutral — plain C compiled
  with no exception flags — and is shared, exactly as the bake-off
  shared it), compiles the SDL dependencies with `-fwasm-exceptions`
  into flavour-scoped directories (`deps-jspi`, `objects-jspi`,
  `build-engine-jspi`, `source/engine-jspi`), and stages its binaries
  into `dist/stock/` under the `openxcom-jspi.*` names with version
  string `-wasm-stock-jspi-668880bb`. It does not assemble
  corresponding source and does not package: the shipped
  `corresponding-source.tar.gz` is the Asyncify pass's, whose tree
  differs from the JSPI tree only in the adapter-injected flag strings,
  and the adapter sources that define both flavours are inside it.
  Packaging is deferred (`OXCE_PACKAGE_ENGINE=0`) so that
  `package-engine.py` runs once, after both passes, over the complete
  directory.
- The workflow gains one compile step (the JSPI pass), one packaging
  step, and one replay step (below). `build-modlab.sh`,
  `build-abi.sh`, `verify-preview-promotion.py` and `sw.js` need no
  changes (the offline pack enumerates every packaged engine file, so
  both bundles are included automatically — at the cost of the JSPI
  bundle's bytes in every offline pack).

### How the host selects

- `package-app.mjs` validates each bundle's files against the manifest
  digests (failing the package on any mismatch, like the top-level
  pair today) and exposes the bundles, with fetch references, in
  `engines/stock/engine-entry.json`. The manifest's `bundles` also
  flows into the entry's `identity` unchanged, as all producer fields
  do today.
- `rdte/runtime-host/app.mjs` is the single launch path for both the
  hosted and the local build, and it is where selection plugs in: a
  `selectEngineBundle(engine)` step runs immediately after the engine
  entry is fetched, before `prepareRuntime` consumes it. Detection is
  exactly

  ```js
  typeof WebAssembly.Suspending === 'function' &&
  typeof WebAssembly.promising === 'function'
  ```

  On a match it rewrites, atomically, the entry's factory/wasm
  references **and** the identity's `factorySha256`/`wasmSha256` to the
  JSPI bundle's, and records `identity.bundle = 'jspi'`; otherwise the
  fallback pair stands and `identity.bundle = 'asyncify'`. Because the
  rewrite happens before verification, every existing downstream check
  — `loadEngineFactory`'s digest check, `prepareRuntime`'s identity
  requirements, `createRuntimeSession`'s factory/wasm digest checks —
  runs against the bundle actually launched, unchanged, and the
  session receipt names the bundle that ran. A package without a
  `bundles` list (every current release, and ModLab) is left exactly
  as it was; if the wanted bundle's entry is missing, the fallback
  pair stands untouched. `runtime-host.mjs` itself needs no changes.
- The qualification host gets the same treatment in miniature:
  `engine-smoke.html` accepts `&bundle=jspi` and verifies/selects the
  JSPI pair from the manifest; `browser-engine.mjs` passes
  `ENGINE_BUNDLE` through and, for the JSPI pass only, launches
  Chromium with `--enable-features=WebAssemblyJSPI` (the flag the
  bake-off harness needed under Chromium 141; browsers that ship the
  surface by default need nothing, and detection — not the flag —
  decides what the product serves).
- `scripts/source-build-preview.py` extends the pipeline's own
  verification to both bundles: the build receipt pins each bundle's
  factory/wasm digests from the manifest, and the staged-bytes
  cross-join checks the JSPI wasm in the packaged stage against dist,
  alongside the existing fallback check.

### Scope boundary: ModLab stays single-bundle

The ModLab variant remains Asyncify-only in this adoption. It is a
diagnostics/validation build whose qualification journeys assert
Asyncify lifecycle behaviour and native trace semantics; dual-building
it is a separate qualification exercise, not part of the owner's
decision. Nothing in the patch changes ModLab's build, manifest, or
host paths (the packager emits no `bundles` key for it, and selection
no-ops without one).

## Evidence (bake-off, this repo's `wasm-bakeoff` branch)

- Round 3, final run
  [53172515975](https://github.com/mark-e-deyoung/oxce-mod-studio/actions/runs/53172515975),
  arm A9 (= the JSPI bundle recipe above) vs the same run's A0 baseline:
  - Brotli q11 **1,912,542 bytes (−31.14%)**; the two wins compose —
    this is A7's size result and A5's memory result in one build.
  - Geoscape peak memory **316.0 MB (−45.6%)**; Battlescape peak
    **313.8 MB** on the round-3 Battlescape fixture, scripted end-turn
    completed; memory grew from the 128 MiB reservation with no abort
    in any scenario.
  - Fastest menu (2.6 s cold) and fastest time-to-Geoscape (2.5 s) of
    the round; `wasm-validate` PASS; boots to menu.
- The fallback bundle's evidence is the A5 package's: round-2 final
  run 53122205250, peak memory 580.4 MB → 324.5 MB (−44%), zero Brotli
  cost, `wasm-validate` PASS.
- The flag deltas this patch encodes are exactly the bake-off's A9
  patch set (`bakeoff/patch_adapter.py`): the deps compile anchor (E1)
  is `build-engine.sh`'s `flags=(...)` line; the adapter anchors
  (P1/P2/P3, P_ASYNC, P_MEM) are the strings `adapt-engine.py` injects.

## Limits, stated honestly

- **JSPI is a Chromium-only capability as of this writing.** The
  bake-off evidence was produced in Chromium 141 (with the harness
  feature flag above). Firefox and Safari do not expose
  `WebAssembly.Suspending`/`promising` today and take the fallback
  bundle. That is the design working as intended, not a defect: as
  other engines ship the surface, detection serves them the JSPI
  bundle with no redeploy and no code change — a future support change
  alters the mix, not the mechanism.
- **The fallback bundle's Battlescape memory is still NOT_RUN.** Round
  3 measured the Battlescape on A0, A4 and A9 — the JSPI bundle's
  Battlescape is measured (313.8 MB peak, end-turn completes); the
  Asyncify+A5 fallback was not in that set. The A5 package's reasoning
  carries over: growth is the mitigation, and the fixture now exists
  (`bakeoff/fixtures/native-battle-save.asav`), so closing this is one
  bake-off harness run whenever it is wanted.
- **Build time roughly doubles for the stock engine.** The
  `source-build` job compiles the engine twice and replays the browser
  journey three times; its `timeout-minutes: 100` is **not** changed
  by this patch. If the landing PR's run pressures the timeout, raise
  it as a separate, visible change in the same PR.
- **Selection is capability-only, not availability-based.** If the
  JSPI bundle's files were somehow absent from a deployment, selection
  would still pick them on a JSPI-capable browser and the launch would
  fail its digest/fetch checks rather than silently falling back.
  `package-app.mjs`'s packaging-time validation makes that state
  unreachable from this pipeline; it is named here so nobody mistakes
  the guarantee's source.

## Interaction with the A5 package (read before applying either)

- **Order: A5 first, then this package.** This package's
  `PATCH.diff` is written against the **post-A5** `adapt-engine.py`
  (blob `9c7980a0…`); its other eight files are written against
  pristine `main` (the A5 patch touches none of them). The ordering is
  enforced by the patch itself: applied to a pre-A5 tree it fails on
  `adapt-engine.py` (verified).
- **The A5 patch remains independently appliable and is not
  subsumed.** It is a prerequisite, not a duplicate: the JSPI patch
  restructures `adapt-engine.py`'s flag injection around the A5 memory
  text, which it leaves untouched. If JSPI adoption were abandoned in
  review, the A5 patch still lands alone with its full effect.
- After both patches, the fallback bundle **is** the A5 adoption
  (Asyncify + 128 MiB/growth) and the JSPI bundle is A9 (JSPI + the
  same memory settings). Do not apply this package's patch and then
  re-apply the A5 patch; the sequence is A5 → JSPI, once each.

## Token probe (2027-01-01, evening, oxce-mod-studio routes)

Probed with the ghops org provider, using one harmless read set and two
write probes that create nothing (an invalid-object ref creation and a
comment post with no body — both are rejected by GitHub validation
*after* the permission check, so a 422 proves the write permission and
a 403 would prove its absence):

- `GET` private repo metadata, branches, and issue #79 → **200**
  (this morning: 403).
- `POST /repos/SemperSupra/oxce-mod-studio/git/refs` (zero SHA) →
  **422 "Object does not exist"** (this morning: 403). Contents/write
  permission is present; nothing was created.
- `POST …/oxce-mod-studio-private/issues/79/comments` (no body) →
  **422 "body wasn't supplied"** (this morning: 403). Issues/write
  permission is present, so the #79 receipt route is open; nothing
  was created.

Conclusion: both staged adoptions (A5 and this one) are landable in
one sitting whenever the owner says so.

## Verification performed for this package

- Patch chain, on pristine copies of all nine target files at the
  base head: `git apply --check` + apply of the A5 `PATCH.diff`, then
  of this `PATCH.diff`; the resulting tree is byte-identical to the
  patched tree every check below ran against. This patch also
  refuses a pre-A5 tree, as designed.
- `adapt-engine.py` was **executed** against the real pinned engine
  tree (MeridianOXC/OpenXcom @ 668880bb): the patched adapter in
  `asyncify` flavour produces adapted files byte-identical to the
  post-A5 reference adapter, receipt differing only by the added
  `flavour` key; in `jspi` flavour the only differences are the three
  `-fwasm-exceptions` substitutions, the `-sJSPI=1` segment replacing
  the Asyncify segment, and the per-flavour receipt filename.
- `package-engine.py` was executed on fabricated packages: a
  fallback-only directory yields a manifest byte-identical to the
  pristine packager's; a dual directory yields both bundle
  descriptors with correct digests and the top-level pair still
  naming the fallback; a half-staged JSPI pair aborts packaging.
- The `app.mjs` selection function was extracted and unit-tested:
  no-JSPI-surface → fallback pair with `bundle='asyncify'`;
  JSPI surface → all four fields switched to the JSPI bundle;
  bundle-less package → untouched; missing JSPI entry → fallback
  stands.
- `scripts/source-build-preview.py`'s `engine_receipt` was executed
  against the fabricated dual package: both bundles are pinned in the
  receipt, a tampered JSPI wasm is caught, and a fallback-only
  package produces no `bundles` receipt key.
- Syntax: `py_compile` (both Python files), `bash -n`
  (build-engine.sh, whose default path was also diff-checked
  command-by-command against the pristine script), `node --check`
  (app.mjs, package-app.mjs, browser-engine.mjs, and the
  engine-smoke.html inline module), and a YAML parse of the workflow.
- **Not run**: a production build. As with the A5 package, the
  production verification is the landing PR's own
  `source-build-preview` run — which, with this patch, builds both
  bundles and replays the browser journey against both.

## Apply-and-verify (when the owner says land it)

1. In `SemperSupra/oxce-mod-studio`, branch from `main`. Apply the
   A5 package's `PATCH.diff` first, then this package's `PATCH.diff`
   (application order above). One PR containing both, citing both
   adoption notes and runs 53122205250 and 53172515975. (Two stacked
   PRs in the same order are an acceptable equivalent.)
2. The PR automatically triggers `source-build-preview.yml` (its path
   filters include `rdte/browser-runtime/**`, `rdte/runtime-host/**`
   and `scripts/source-build-preview.py`): the build + replay run
   with `contents: read` and no deploy is the production verification
   for **both** bundles — require it green, including the
   `gameplay-stock-jspi` replay evidence, before merge. Watch the
   100-minute job timeout (see Limits); if it pressures, raise it
   visibly in the same PR.
3. Merge. Do **not** dispatch the workflow with `deploy=true` as part
   of this adoption — public Pages deployment is a separate
   owner-gated step, exactly as for A5.
4. Receipt the landed PR + verification run in
   `SemperSupra/oxce-mod-studio-private` issue #79 (route probed
   open, above), covering both adoptions.
5. First live session on each bundle is the remaining live check:
   the receipt in the app names the bundle that ran
   (`identity.bundle`), so a Chromium session should show `jspi` and
   a Firefox/Safari session `asyncify`; the fallback Battlescape run
   (Limits) closes the last NOT_RUN whenever it is scheduled.
