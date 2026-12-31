#!/usr/bin/env python3
"""Combine per-arm results into the bake-off results table.

Reads every results-*.json in a directory (one per arm, as produced by
measure.py; an arm whose build failed may be represented by a stub with
status BUILD_FAILED). Writes results.json (full data) and results.md
(the table), with Brotli-compressed bytes as the headline size metric
and a structural WAT-diff summary of each arm against the A0 baseline.

Usage: combine.py <results-dir> <out-dir>
"""
import json
import sys
from pathlib import Path

ARM_ORDER = ["A0", "A1", "A2", "A3", "A4"]


def pct(delta, base):
    if not base:
        return "n/a"
    return f"{delta / base * 100:+.2f}%"


def wat_diff(arm_stats, base_stats):
    if not arm_stats or not base_stats:
        return "no stats"
    parts = []
    a_counts, b_counts = arm_stats.get("counts", {}), base_stats.get("counts", {})
    for key in sorted(set(a_counts) | set(b_counts)):
        a, b = a_counts.get(key), b_counts.get(key)
        if a != b:
            parts.append(f"{key}: {b} -> {a}")
    a_secs = {s["name"] + (":" + s["customName"] if s["id"] == 0 else ""): s["sizeBytes"]
              for s in arm_stats.get("sections", [])}
    b_secs = {s["name"] + (":" + s["customName"] if s["id"] == 0 else ""): s["sizeBytes"]
              for s in base_stats.get("sections", [])}
    for key in sorted(set(a_secs) | set(b_secs)):
        a, b = a_secs.get(key), b_secs.get(key)
        if a != b:
            parts.append(f"section {key}: {b} -> {a} bytes")
    if arm_stats.get("hasNameSection") != base_stats.get("hasNameSection"):
        parts.append(f"nameSection: {base_stats.get('hasNameSection')} -> "
                     f"{arm_stats.get('hasNameSection')}")
    return "; ".join(parts) if parts else "structurally identical to baseline"


def main():
    src, out = Path(sys.argv[1]), Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    arms = {}
    for path in sorted(src.glob("results-*.json")):
        data = json.loads(path.read_text())
        arms[data["arm"]] = data
    baseline = arms.get("A0", {})
    base_wasm = baseline.get("wasm") or {}
    base_stats = (baseline.get("verification") or {}).get("stats")

    combined = {"baseline": "A0", "arms": []}
    lines = [
        "# OXCE Wasm bake-off — round 1 results",
        "",
        "Size is judged **Brotli-first** (quality 11): Brotli bytes are the "
        "primary metric; raw and gzip bytes are secondary and never decide "
        "an arm on their own.",
        "",
        "| Arm | Status | Brotli q11 (bytes) | Δ Brotli vs A0 | Raw (bytes) | "
        "Gzip-9 (bytes) | JS glue raw (bytes) | wasm-validate | Functions (Δ vs A0) |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    detail = ["", "## Per-arm detail", ""]
    for arm_id in ARM_ORDER:
        arm = arms.get(arm_id)
        if arm is None:
            lines.append(f"| {arm_id} | MISSING (no results uploaded) | | | | | | | |")
            combined["arms"].append({"arm": arm_id, "status": "MISSING"})
            continue
        combined["arms"].append(arm)
        if arm.get("status") != "BUILT" or not arm.get("wasm"):
            lines.append(f"| {arm_id} | {arm.get('status', 'UNKNOWN')} | | | | | | | |")
            detail.append(f"### {arm_id} — {arm.get('status', 'UNKNOWN')}")
            detail.append("")
            detail.append(f"- error: `{arm.get('error', 'see job log')}`")
            detail.append("")
            continue
        wasm = arm["wasm"]
        shown = arm.get("strippedWasm") or wasm
        shown_note = " (stripped candidate; unstripped measured separately)" if arm.get("strippedWasm") else ""
        brotli = shown["brotliQ11Bytes"]
        delta = brotli - base_wasm["brotliQ11Bytes"] if base_wasm else 0
        ver = arm.get("verification") or {}
        validate = "PASS" if (ver.get("validate") or {}).get("ok") else "FAIL"
        stats = ver.get("stats") or {}
        funcs = stats.get("totalFunctions")
        base_funcs = (base_stats or {}).get("totalFunctions")
        func_delta = (funcs - base_funcs) if (funcs is not None and base_funcs is not None) else None
        lines.append(
            f"| {arm_id} | BUILT | {brotli:,} | {pct(delta, base_wasm.get('brotliQ11Bytes'))} | "
            f"{shown['rawBytes']:,} | {shown['gzip9Bytes']:,} | {arm['jsGlue']['rawBytes']:,} | "
            f"{validate} | {funcs if funcs is not None else 'n/a'}"
            f"{'' if func_delta is None else f' ({func_delta:+d})'} |"
        )
        detail.append(f"### {arm_id}")
        detail.append("")
        build = arm.get("build") or {}
        if build.get("description"):
            detail.append(f"- build: {build['description']}")
        if build.get("form"):
            detail.append(f"- form: {build['form']}")
        for patch in build.get("patches", []):
            detail.append(f"- patch `{patch['file']}`: {patch['change']}")
        detail.append(
            f"- wasm: raw {wasm['rawBytes']:,}, Brotli q11 {wasm['brotliQ11Bytes']:,}, "
            f"gzip-9 {wasm['gzip9Bytes']:,}"
        )
        if arm.get("strippedWasm"):
            s = arm["strippedWasm"]
            detail.append(
                f"- stripped wasm{shown_note}: raw {s['rawBytes']:,}, "
                f"Brotli q11 {s['brotliQ11Bytes']:,}, gzip-9 {s['gzip9Bytes']:,}"
            )
        if arm.get("referenceWasm"):
            r = arm["referenceWasm"]
            detail.append(
                f"- reference (unprocessed A0 input): raw {r['rawBytes']:,}, "
                f"Brotli q11 {r['brotliQ11Bytes']:,}, gzip-9 {r['gzip9Bytes']:,}"
            )
        detail.append(
            f"- JS glue: raw {arm['jsGlue']['rawBytes']:,}, "
            f"Brotli q11 {arm['jsGlue']['brotliQ11Bytes']:,}"
        )
        detail.append(f"- wasm-validate: {validate}")
        detail.append(f"- WAT-diff vs baseline: {wat_diff(stats, base_stats)}")
        for note in arm.get("notes", []):
            detail.append(f"- note: {note}")
        detail.append("")

    (out / "results.json").write_text(json.dumps(combined, indent=2) + "\n")
    (out / "results.md").write_text("\n".join(lines + detail) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
