#!/usr/bin/env python3
"""Combine round-3 bake-off results into the results table.

Reads results-<arm>.json files (measure.py output, or stubs with status
BUILD_FAILED / SPLIT_NOT_RUN) from one directory and perf-<arm>.json
files (perf-test.mjs output) from another (searched recursively), and
writes results-r3.json + results-r3.md.

Round-3 arms:
  A0  baseline, re-measured as this run's reference.
  A4  +SIMD, re-measured for the Battlescape retest (R3-3): its
      round-2 closure rested on Geoscape-idle evidence only.
  A9  JSPI + native exceptions + 128 MiB/growth memory (R3-1): the
      A7 recipe and the A5 memory settings combined.
  A8b module split with the symbolmap keep list (R3-2), plus the lazy
      secondary-load measurement.

Prose verdicts live in bakeoff/README.md; the verdicts here are kept
factual and are derived only from the recorded numbers.

Usage: combine3.py <results-dir> <perf-dir> <out-dir>
"""
import json
import sys
from pathlib import Path

ARM_ORDER = ["A0", "A4", "A9", "A8b"]
ARM_TITLES = {
    "A0": "baseline (reference, re-measured)",
    "A4": "+SIMD (Battlescape retest, R3-3)",
    "A9": "JSPI + native exceptions + 128 MiB/growth (R3-1: A7 x A5)",
    "A8b": "module split, symbolmap keep list (R3-2)",
}


def pct(delta, base):
    if not base:
        return "n/a"
    return f"{delta / base * 100:+.2f}%"


def secs(ms):
    if ms is None:
        return "NOT_RUN"
    return f"{ms / 1000:.1f} s"


def mb(n):
    if n is None:
        return "NOT_RUN"
    return f"{n / 1048576:.1f} MB"


def load_jsons(directory, pattern):
    out = {}
    if not directory:
        return out
    for path in sorted(Path(directory).rglob(pattern)):
        try:
            data = json.loads(path.read_text())
        except Exception:  # noqa: BLE001 - a bad file must not sink the table
            continue
        out[data.get("arm")] = data
    return out


def battle_of(perf):
    return (perf or {}).get("battle") or {}


def battle_cell(perf):
    b = battle_of(perf)
    if not b:
        return "NOT_RUN"
    if b.get("status") == "NOT_RUN":
        return f"NOT_RUN ({b.get('reason', 'see detail')})"
    return secs(b.get("timeToBattlescapeMs"))


def battle_peak(perf):
    idle = battle_of(perf).get("idle") or {}
    return mb(idle.get("peakTotalBytes"))


def verdict(arm_id, arm, perf, base_perf, base_arm):
    if arm is None:
        return "no results uploaded"
    status = arm.get("status")
    if status == "BUILD_FAILED":
        return "build failed — see the arm's job log"
    if status == "SPLIT_NOT_RUN":
        return f"not run — {arm.get('error', 'see split report')}"
    if status != "BUILT":
        return f"status {status}"
    if arm_id == "A0":
        return "reference"
    if perf is None:
        return "built; boot/perf NOT_RUN (no perf result)"
    menu = perf.get("menu") or {}
    scen = perf.get("scenario") or {}
    if not menu.get("reachedCold"):
        reason = (menu.get("cold") or {}).get("failure") or "menu not reached"
        return f"does not reach the menu in the harness: {reason}"
    notes = []
    base_scen = (base_perf or {}).get("scenario") or {}
    if arm_id == "A9":
        brotli = (arm.get("wasm") or {}).get("brotliQ11Bytes")
        base_brotli = ((base_arm or {}).get("wasm") or {}).get("brotliQ11Bytes")
        peak = scen.get("peakTotalBytes")
        base_peak = base_scen.get("peakTotalBytes")
        if brotli and base_brotli:
            notes.append(f"Brotli {pct(brotli - base_brotli, base_brotli)} vs A0")
        if peak and base_peak:
            notes.append(f"Geoscape peak memory {pct(peak - base_peak, base_peak)} vs A0")
        notes.append("composition of the A7 size win and the A5 memory "
                     "win is judged from these two deltas together; "
                     "JSPI production adoption remains an owner decision")
    if arm_id == "A4":
        frames = scen.get("framesChanged")
        base_frames = base_scen.get("framesChanged")
        if frames is not None and base_frames is not None:
            notes.append(f"Geoscape idle frame changes {frames} vs baseline "
                         f"{base_frames} (rAF instrumentation inert on "
                         "this engine build)")
        b = battle_of(perf)
        base_b = battle_of(base_perf)
        if b.get("status") == "NOT_RUN":
            notes.append(f"Battlescape retest NOT_RUN — {b.get('reason')}")
        elif b:
            bf = (b.get("idle") or {}).get("framesChanged")
            base_bf = (base_b.get("idle") or {}).get("framesChanged")
            notes.append(f"Battlescape idle frame changes {bf} vs baseline "
                         f"{base_bf}; end-turn cycle "
                         f"{(b.get('endTurn') or {}).get('outcome')}")
    if arm_id == "A8b":
        split = (arm.get("build") or {}).get("split") or {}
        sizes = split.get("sizes") or {}
        missing = (split.get("wasmSplitMissingNameWarnings") or {}).get("count")
        sym = split.get("symbolmap") or {}
        if sizes:
            notes.append(f"primary is the headline size; secondary "
                         f"{sizes.get('secondaryRawBytes', 0):,} raw bytes deferred")
        if missing is not None:
            notes.append(f"wasm-split 'does not exist' warnings: {missing} "
                         f"(round 2: 16,744 of 20,095 keep entries; "
                         f"symbolmap used: {sym.get('used')}, keep entries "
                         f"from symbolmap: {sym.get('keepEntriesFromSymbolmap')})")
        stubs = (menu.get("cold") or {}).get("stubCalls", 0)
        scen_stubs = scen.get("stubCalls", 0)
        if stubs or scen_stubs:
            notes.append(f"GUARD FINDING (eager): {stubs} placeholder calls "
                         f"during menu boot, {scen_stubs} during the "
                         "scenario (forwarded to the secondary; boot passed)")
        else:
            notes.append("guard clean (eager): no placeholder calls during "
                         "boot or scenario")
        lazy = perf.get("lazy") or {}
        if lazy:
            unloaded = ((lazy.get("splitLazy") or {})
                        .get("stubCallsWhileUnloaded") or [])
            od = lazy.get("onDemandLoad") or {}
            note = (f"lazy: menu cold {secs(lazy.get('menuColdMs'))}, "
                    f"Geoscape {secs(lazy.get('timeToGeoscapeMs'))}, "
                    f"placeholder calls while unloaded: {len(unloaded)}")
            if unloaded:
                note += (f" (first: {[u.get('name') for u in unloaded[:3]]}; "
                         "a deferred function is startup-reachable, so a "
                         "never-pre-loaded secondary cannot boot this "
                         "curation)")
            if lazy.get("scenarioReached"):
                note += (f", on-demand load "
                         f"{'ok' if od.get('ok') else 'FAILED'} "
                         f"(fetch {od.get('fetchMs')}, fetch+compile "
                         f"{od.get('fetchAndCompileMs')}, +instantiate "
                         f"{od.get('instantiateMs')} ms)")
            notes.append(note)
    return "; ".join(notes) if notes else "built and boot-measured"


def main():
    results_dir, perf_dir, out = sys.argv[1], sys.argv[2], Path(sys.argv[3])
    out.mkdir(parents=True, exist_ok=True)
    arms = load_jsons(results_dir, "results-*.json")
    perfs = load_jsons(perf_dir, "perf-*.json")
    baseline = arms.get("A0", {})
    base_wasm = baseline.get("wasm") or {}
    base_perf = perfs.get("A0")

    combined = {"round": 3, "baseline": "A0", "arms": []}
    lines = [
        "# OXCE Wasm bake-off — round 3 results",
        "",
        "Size is judged **Brotli-first** (quality 11). Time-to-menu is "
        "Start-click -> rendered main menu in headless Chromium with the "
        "Signal Frontier content staged (cold = fresh context, warm = "
        "same context again). The Geoscape scenario boots the pinned "
        "strategic save fixture and idles it unpaused; the Battlescape "
        "scenario boots the round-3 battle save fixture "
        "(bakeoff/fixtures/native-battle-save.asav) and idles in the "
        "Battlescape, then times one scripted end-turn cycle. Peak "
        "memory is JS heap + Wasm linear memory at the highest sample.",
        "",
        "| Arm | Status | Brotli q11 (bytes) | Δ Brotli vs A0 | Menu cold | Menu warm | "
        "Time-to-Geoscape | Geoscape peak | Time-to-Battlescape | Battlescape peak | "
        "wasm-validate | Boot-to-menu | Verdict |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    detail = ["", "## Per-arm detail", ""]
    for arm_id in ARM_ORDER:
        arm = arms.get(arm_id)
        perf = perfs.get(arm_id)
        combined["arms"].append({"arm": arm_id, "build": arm, "perf": perf})
        title = ARM_TITLES[arm_id]
        if arm is None or arm.get("status") != "BUILT" or not arm.get("wasm"):
            status = (arm or {}).get("status", "MISSING")
            lines.append(f"| {arm_id} {title} | {status} | | | | | | | | | | | "
                         f"{verdict(arm_id, arm, perf, base_perf, baseline)} |")
            detail.append(f"### {arm_id} — {title}: {status}")
            detail.append("")
            detail.append(f"- {(arm or {}).get('error', 'no results uploaded')}")
            detail.append("")
            continue
        wasm = arm["wasm"]
        brotli = wasm["brotliQ11Bytes"]
        delta = brotli - base_wasm["brotliQ11Bytes"] if base_wasm else 0
        ver = arm.get("verification") or {}
        validate = "PASS" if (ver.get("validate") or {}).get("ok") else "FAIL"
        menu = (perf or {}).get("menu") or {}
        scen = (perf or {}).get("scenario") or {}
        boot = "NOT_RUN" if perf is None else ("PASS" if menu.get("reachedCold") else "FAIL")
        lines.append(
            f"| {arm_id} {title} | BUILT | {brotli:,} | "
            f"{pct(delta, base_wasm.get('brotliQ11Bytes'))} | "
            f"{secs(menu.get('coldMs'))} | {secs(menu.get('warmMs'))} | "
            f"{secs(scen.get('timeToGeoscapeMs'))} | "
            f"{mb(scen.get('peakTotalBytes'))} | "
            f"{battle_cell(perf)} | {battle_peak(perf)} | "
            f"{validate} | {boot} | "
            f"{verdict(arm_id, arm, perf, base_perf, baseline)} |"
        )
        detail.append(f"### {arm_id} — {title}")
        detail.append("")
        build = arm.get("build") or {}
        if build.get("description"):
            detail.append(f"- build: {build['description']}")
        if build.get("form"):
            detail.append(f"- form: {build['form']}")
        for patch in build.get("patches", []):
            detail.append(f"- patch `{patch['file']}`: {patch['change']}")
        detail.append(
            f"- wasm: raw {wasm['rawBytes']:,}, Brotli q11 {brotli:,}, "
            f"gzip-9 {wasm['gzip9Bytes']:,}; JS glue raw {arm['jsGlue']['rawBytes']:,}")
        split = build.get("split") or {}
        if split:
            detail.append(f"- split: {json.dumps(split)[:1600]}")
        detail.append(f"- wasm-validate: {validate}")
        if perf:
            detail.append(f"- chromium: {perf.get('chromiumVersion')}; "
                          f"menu staging cold {secs((menu.get('cold') or {}).get('stagingMs'))}")
            if scen.get("status") == "NOT_RUN":
                detail.append(f"- Geoscape scenario: NOT_RUN — {scen.get('reason')}")
            b = battle_of(perf)
            if b.get("status") == "NOT_RUN":
                detail.append(f"- Battlescape scenario: NOT_RUN — {b.get('reason')}")
            elif b:
                idle = b.get("idle") or {}
                turn = b.get("endTurn") or {}
                detail.append(
                    f"- Battlescape: time-to-Battlescape "
                    f"{secs(b.get('timeToBattlescapeMs'))} (click+Tab "
                    f"centring used: {b.get('centerKeyUsed')}), idle frames "
                    f"changed {idle.get('framesChanged')}, idle peak "
                    f"{mb(idle.get('peakTotalBytes'))}, end-turn cycle "
                    f"{turn.get('outcome')} in {secs(turn.get('cycleMs'))} "
                    f"({turn.get('bannersDismissed')} banners dismissed)")
            lazy = perf.get("lazy")
            if lazy:
                detail.append(f"- lazy pass: {json.dumps(lazy)[:1200]}")
                unloaded = ((lazy.get("splitLazy") or {})
                            .get("stubCallsWhileUnloaded") or [])
                deferred_map = split.get("deferredFunctions") or {}
                for u in unloaded[:5]:
                    nm = (u.get("name") or "").rsplit(".", 1)[-1]
                    if nm in deferred_map:
                        detail.append(
                            f"- lazy blocker identified: placeholder "
                            f"{u.get('name')} is deferred function "
                            f"{deferred_map[nm]}")
            for phase in ("cold", "warm"):
                entry = menu.get(phase) or {}
                if entry.get("failure"):
                    detail.append(f"- menu {phase} failure: {entry['failure']}")
        else:
            detail.append("- boot/perf: NOT_RUN (no perf result for this arm)")
        for note in arm.get("notes", []):
            detail.append(f"- note: {note}")
        detail.append("")

    (out / "results-r3.json").write_text(json.dumps(combined, indent=2) + "\n")
    (out / "results-r3.md").write_text("\n".join(lines + detail) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
