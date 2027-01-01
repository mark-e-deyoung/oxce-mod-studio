# Adoption — A5 memory fix (128 MiB initial memory + growth)

**Status: STAGED, NOT LANDED.** Owner-approved (Mark, 2027-01-01: "Adopt the
128 MiB memory fix into the production recipe"), but the production write
route is token-blocked (see Blocker). This folder carries the exact patch so
the change lands the moment the SemperSupra token regains Contents/write
access. Nothing in any local workspace copy has been edited as a substitute —
local copies are evidence, not production.

## Target

- Repository: `SemperSupra/oxce-mod-studio` (the production source-build
  workflow `.github/workflows/source-build-preview.yml` lives there and
  consumes `rdte/browser-runtime/` from the same repo; the private
  `oxce-mod-studio-private` is the control plane / owning record #79, not
  the recipe source).
- File: `rdte/browser-runtime/adapt-engine.py`, line 35 (the engine link
  line injected into the pinned engine's CMake).
- Base: `main` @ `4665b82489b26382317a556cc6203eae4080dadc`;
  file blob `7cd225d50edaba9be176f4872ac6e9fc26dc606d` at that head.
- Change (only this): `-sINITIAL_MEMORY=268435456` (256 MiB, no growth) →
  `-sINITIAL_MEMORY=134217728` (128 MiB) plus `-sALLOW_MEMORY_GROWTH=1`.
  No other flags, files, or recipe behaviour change. (`build-abi.sh`'s
  separate 64 MiB setting belongs to the ABI probe artifact, not the
  engine link, and is deliberately untouched.)

## Evidence (bake-off, this repo's `wasm-bakeoff` branch)

- Round-2 final run
  [53122205250](https://github.com/mark-e-deyoung/oxce-mod-studio/actions/runs/53122205250),
  arm A5 (128 MiB + growth) vs A0 baseline:
  - Peak memory **580.4 MB → 324.5 MB (−44%)**.
  - Brotli q11 size cost: zero (2,779,655 vs 2,777,789 baseline, inside
    the ±0.04% build noise band).
  - Wasm memory never needed to grow during the Geoscape scenario.
  - `wasm-validate` PASS; boots to menu; Geoscape scenario completes.
- Known bounds, stated honestly:
  - **Battlescape memory behaviour is NOT_RUN** — no Battlescape save
    fixture exists, so no arm has measured tactical-battle memory. The
    growth flag is precisely the mitigation: if Battlescape needs more
    than 128 MiB, memory grows instead of aborting. First Battlescape
    session on the new flags should still be treated as the live check.
  - 64 MiB initial is infeasible: wasm-ld rejects it (static floor
    ≈ 70.05 MiB). 128 MiB keeps comfortable headroom above the floor;
    the 80 MiB arm (A6) also worked (−40.5% peak) but grew in-scenario,
    so 128 MiB is the adopted setting.

## Blocker (why this is staged, not landed)

The SemperSupra org fine-grained PAT behind the ghops helper currently
returns 403 on every write surface probed, and on private-repo reads:

- `POST /repos/SemperSupra/oxce-mod-studio/git/refs` (branch create,
  attempted 2027-01-01) → 403 "Resource not accessible by personal
  access token". Contents writes (blob/tree/commit/ref via the git
  data API) sit behind the same permission and are blocked with it.
- `GET /repos/SemperSupra/oxce-mod-studio-private/contents/...` → 403.
- `GET /repos/SemperSupra/oxce-mod-studio-private/branches` → 403.
- Receipt comment on `oxce-mod-studio-private` #79: attempted with this
  staging; see the adoption report for its outcome (Issues has been 403
  on this token in other lanes).

## Apply-and-verify (once the token is fixed)

1. In `SemperSupra/oxce-mod-studio`, branch from `main`, apply
   `PATCH.diff` (`git apply` — verified 2027-01-01 to apply cleanly
   against blob `7cd225d` and produce the intended file; if `main` has
   moved, re-check the anchor line still carries
   `-sINITIAL_MEMORY=268435456` exactly once).
2. Open a PR (the repo's convention — all recent recipe changes landed
   as reviewed PRs, e.g. #214–#218) citing this note and run 53122205250.
   The PR automatically triggers `source-build-preview.yml` (its path
   filters include `rdte/browser-runtime/**`): the build + replay run
   with `contents: read` and no deploy is the production verification
   build. Require it green before merge.
3. Merge. Do **not** dispatch the workflow with `deploy=true` as part of
   this adoption — public Pages deployment is a separate owner-gated
   step.
4. Receipt the landed PR + verification run in
   `SemperSupra/oxce-mod-studio-private` issue #79.
5. First Battlescape session on the new build is the live memory check
   (Battlescape bound above); if a Battlescape save fixture is created,
   re-run the bake-off harness scenario against it and record the
   result here.

## Sequencing note (added 2027-01-01, with the JSPI dual-build package)

The JSPI dual-build adoption (`bakeoff/adoption-jspi-dualbuild/`,
owner-approved the same day) stacks on top of this package: **apply
this patch first, then the JSPI package's patch** — the JSPI patch is
written against the post-A5 `adapt-engine.py` (blob `9c7980a0…`) and
refuses a pre-A5 tree. This patch remains independently appliable and
is **not subsumed**: if the JSPI adoption were abandoned in review,
this patch still lands alone with its full effect. After both patches,
this change is exactly the dual build's fallback bundle (Asyncify +
128 MiB/growth); the JSPI bundle carries the same memory settings.
Also superseded since this note was first written: the Battlescape
save fixture whose absence bounded the evidence above now exists
(`bakeoff/fixtures/native-battle-save.asav`, bake-off round 3), and
the SemperSupra token probe on the evening of 2027-01-01 found the
write routes working again — see the JSPI package's Token probe
section. Both adoptions are landable in one sitting on the owner's
word.
