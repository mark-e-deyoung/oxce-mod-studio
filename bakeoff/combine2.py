#!/usr/bin/env python3
"""Combine round-2 bake-off results into the results table.

Reads results-<arm>.json files (measure.py output, or stubs with status
BUILD_FAILED / SPLIT_NOT_RUN) from one directory and perf-<arm>.json
files (perf-test.mjs output) from another (searched recursively), and
writes results-r2.json + results-r2.md with the round-2 columns:
Brotli size (primary), time-to-menu cold/warm, scenario timing, peak
memory, wasm-validate, boot-to-menu, and a short mechanical verdict.
Prose verdicts live in bakeoff/README.md; the verdicts here are kept
factual and are derived only from the recorded numbers.

Usage: combine2.py <results-dir> <perf-dir> <out-dir>
"""
import json
import sys
from pathlib import Path

ARM_ORDER = ["A0", "A4", "A5", "A6", "A7", "A8"]
ARM_TITLES = {
    "A0": "baseline (round-1 recipe)",
    "A4": "+SIMD (round-1 arm, perf measured now)",
    "A5": "initial memory 128 MiB + growth (R2-2)",
    "A6": "initial memory 80 MiB + growth (R2-2; 64 MiB is below the link floor)",
    "A7": "native exceptions + JSPI, no Asyncify (R2-4)",
    "A8": "module split, primary module (R2-3)",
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


def verdict(arm_id, arm, perf, base_perf):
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
    if arm_id in ("A5", "A6"):
        peak = scen.get("peakTotalBytes")
        base_peak = ((base_perf or {}).get("scenario") or {}).get("peakTotalBytes")
        if scen.get("status") == "NOT_RUN" or peak is None:
            notes.append("scenario NOT_RUN, peak memory unmeasured")
        elif base_peak:
            notes.append(f"peak memory {mb(peak)} vs baseline {mb(base_peak)} "
                         f"({pct(peak - base_peak, base_peak)}); scenario completed")
        else:
            notes.append(f"peak memory {mb(peak)}; scenario completed")
    if arm_id == "A4":
        raf = scen.get("rafMeanMs")
        base_raf = ((base_perf or {}).get("scenario") or {}).get("rafMeanMs")
        if raf and base_raf:
            notes.append(f"scenario rAF mean {raf:.2f} ms vs baseline {base_raf:.2f} ms "
                         f"({pct(raf - base_raf, base_raf)})")
        elif scen.get("framesChanged") is not None:
            # The engine's main loop is not requestAnimationFrame-driven
            # in this build (rAF counters read zero on every arm,
            # baseline included), so the frame evidence is the canvas
            # frame-change count over the idle window.
            base_frames = ((base_perf or {}).get("scenario") or {}).get("framesChanged")
            notes.append(f"canvas frame changes {scen.get('framesChanged')} "
                         f"vs baseline {base_frames} over the idle window "
                         f"(rAF instrumentation inert on this engine build); "
                         f"size-neutral, no runtime case established")
        else:
            notes.append("scenario frame proxy NOT_RUN")
    if arm_id == "A7":
        notes.append(f"boots to the menu under JSPI in Chromium "
                     f"{perf.get('chromiumVersion')} (evidence only; "
                     "suspension-mechanism change is an owner decision)")
    if arm_id == "A8":
        split = (arm.get("build") or {}).get("split") or {}
        sizes = split.get("sizes") or {}
        stubs = (menu.get("cold") or {}).get("stubCalls", 0)
        scen_stubs = scen.get("stubCalls", 0)
        if sizes:
            notes.append(f"primary is the headline size; secondary "
                         f"{sizes.get('secondaryRawBytes', 0):,} raw bytes deferred")
        if stubs or scen_stubs:
            notes.append(f"GUARD FINDING: {stubs} placeholder calls during "
                         f"menu boot, {scen_stubs} during the scenario — "
                         "startup-reachable functions were deferred (they "
                         "were forwarded to the secondary and the boot "
                         "still passed)")
        else:
            notes.append("guard clean: no placeholder calls during boot or scenario")
    return "; ".join(notes) if notes else "built and boot-measured"


def main():
    results_dir, perf_dir, out = sys.argv[1], sys.argv[2], Path(sys.argv[3])
    out.mkdir(parents=True, exist_ok=True)
    arms = load_jsons(results_dir, "results-*.json")
    perfs = load_jsons(perf_dir, "perf-*.json")
    baseline = arms.get("A0", {})
    base_wasm = baseline.get("wasm") or {}
    base_perf = perfs.get("A0")

    combined = {"round": 2, "baseline": "A0", "arms": []}
    lines = [
        "# OXCE Wasm bake-off — round 2 results",
        "",
        "Size is judged **Brotli-first** (quality 11). Time-to-menu is "
        "Start-click -> rendered main menu in headless Chromium with the "
        "Signal Frontier content staged (cold = fresh context, warm = "
        "same context again). The scenario boots the pinned Geoscape "
        "save fixture and idles it unpaused; peak memory is JS heap + "
        "Wasm linear memory at the highest sample.",
        "",
        "| Arm | Status | Brotli q11 (bytes) | Δ Brotli vs A0 | Menu cold | Menu warm | "
        "Time-to-Geoscape | Scenario (frames changed / rAF mean) | Peak memory | "
        "wasm-validate | Boot-to-menu | Verdict |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    detail = ["", "## Per-arm detail", ""]
    for arm_id in ARM_ORDER:
        arm = arms.get(arm_id)
        perf = perfs.get(arm_id)
        combined["arms"].append({"arm": arm_id, "build": arm, "perf": perf})
        title = ARM_TITLES[arm_id]
        if arm is None or arm.get("status") != "BUILT" or not arm.get("wasm"):
            status = (arm or {}).get("status", "MISSING")
            lines.append(f"| {arm_id} {title} | {status} | | | | | | | | | | "
                         f"{verdict(arm_id, arm, perf, base_perf)} |")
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
        scen_cell = "NOT_RUN"
        if scen and scen.get("status") != "NOT_RUN" and scen.get("framesChanged") is not None:
            raf = scen.get("rafMeanMs")
            scen_cell = (f"{scen['framesChanged']} frames / "
                         f"{raf:.2f} ms" if raf else f"{scen['framesChanged']} frames")
        lines.append(
            f"| {arm_id} {title} | BUILT | {brotli:,} | "
            f"{pct(delta, base_wasm.get('brotliQ11Bytes'))} | "
            f"{secs(menu.get('coldMs'))} | {secs(menu.get('warmMs'))} | "
            f"{secs(scen.get('timeToGeoscapeMs'))} | {scen_cell} | "
            f"{mb(scen.get('peakTotalBytes'))} | {validate} | {boot} | "
            f"{verdict(arm_id, arm, perf, base_perf)} |"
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
            detail.append(f"- split: {json.dumps(split)[:1200]}")
        detail.append(f"- wasm-validate: {validate}")
        if perf:
            detail.append(f"- chromium: {perf.get('chromiumVersion')}; "
                          f"menu staging cold {secs((menu.get('cold') or {}).get('stagingMs'))}")
            if scen.get("status") == "NOT_RUN":
                detail.append(f"- scenario: NOT_RUN — {scen.get('reason')}")
            for phase in ("cold", "warm"):
                entry = menu.get(phase) or {}
                if entry.get("failure"):
                    detail.append(f"- menu {phase} failure: {entry['failure']}")
        else:
            detail.append("- boot/perf: NOT_RUN (no perf result for this arm)")
        for note in arm.get("notes", []):
            detail.append(f"- note: {note}")
        detail.append("")

    (out / "results-r2.json").write_text(json.dumps(combined, indent=2) + "\n")
    (out / "results-r2.md").write_text("\n".join(lines + detail) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
