#!/usr/bin/env python3
"""Structural verification of one bake-off arm's .wasm.

Byte-equality is never used: this engine's Wasm output hashes differ
between functionally identical builds. Verification is therefore

  1. wasm-validate (WABT) must accept the module, and
  2. structural statistics (section sizes, function/import/export counts)
     are recorded so the combine step can diff them against the baseline.

Usage: verify.py --wasm openxcom.wasm --out verify.json
"""
import argparse
import json
import struct
import subprocess
import sys
from pathlib import Path

SECTION_NAMES = {
    0: "custom", 1: "type", 2: "import", 3: "function", 4: "table",
    5: "memory", 6: "global", 7: "export", 8: "start", 9: "element",
    10: "code", 11: "data", 12: "datacount",
}
COUNTED = {1, 2, 3, 4, 5, 6, 7, 9, 10, 11}


def varuint(data, i):
    result = 0
    shift = 0
    while True:
        byte = data[i]
        i += 1
        result |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return result, i
        shift += 7


def read_name(data, i):
    length, i = varuint(data, i)
    return data[i:i + length].decode("utf-8", "replace"), i + length


def parse_stats(data):
    if data[:4] != b"\x00asm":
        raise ValueError("not a wasm binary")
    version = struct.unpack("<I", data[4:8])[0]
    sections = []
    counts = {}
    i = 8
    while i < len(data):
        sec_id = data[i]
        i += 1
        size, i = varuint(data, i)
        body_start = i
        name = SECTION_NAMES.get(sec_id, f"unknown-{sec_id}")
        entry = {"id": sec_id, "name": name, "sizeBytes": size}
        if sec_id == 0:
            custom_name, _ = read_name(data, i)
            entry["customName"] = custom_name
        if sec_id in COUNTED:
            count, _ = varuint(data, i)
            counts[name] = count
            entry["count"] = count
        if sec_id == 2:
            # Walk imports to count imported functions specifically.
            n, j = varuint(data, i)
            funcs = 0
            for _ in range(n):
                _, j = read_name(data, j)
                _, j = read_name(data, j)
                kind = data[j]
                j += 1
                if kind == 0:
                    funcs += 1
                    _, j = varuint(data, j)
                elif kind == 1:
                    flags = data[j]; j += 1
                    _, j = varuint(data, j)
                    if flags & 0x01:
                        _, j = varuint(data, j)
                elif kind == 2:
                    flags = data[j]; j += 1
                    _, j = varuint(data, j)
                    if flags & 0x01:
                        _, j = varuint(data, j)
                elif kind == 3:
                    j += 2
            counts["importedFunctions"] = funcs
        sections.append(entry)
        i = body_start + size
    defined = counts.get("function", 0)
    return {
        "version": version,
        "totalBytes": len(data),
        "sections": sections,
        "counts": counts,
        "definedFunctions": defined,
        "totalFunctions": defined + counts.get("importedFunctions", 0),
        "hasNameSection": any(
            s["id"] == 0 and s.get("customName") == "name" for s in sections
        ),
    }


def run_validate(path):
    attempts = [
        ["wasm-validate", path],
        ["wasm-validate", "--enable-all", path],
        ["wasm-validate", "--enable-exceptions", "--enable-bulk-memory",
         "--enable-sign-ext", "--enable-mutable-globals",
         "--enable-saturating-float-to-int", "--enable-multi-value",
         "--enable-threads", "--enable-tail-call", path],
    ]
    log = []
    for cmd in attempts:
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
        except FileNotFoundError:
            return {"ok": False, "tool": "wasm-validate NOT FOUND", "attempts": []}
        log.append({"command": " ".join(cmd[1:-1]) or "(plain)",
                    "exitCode": proc.returncode,
                    "stderrTail": proc.stderr.strip()[-500:]})
        if proc.returncode == 0:
            return {"ok": True, "tool": "wasm-validate (WABT)", "attempts": log}
    return {"ok": False, "tool": "wasm-validate (WABT)", "attempts": log}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--wasm", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    data = Path(args.wasm).read_bytes()
    result = {"validate": run_validate(args.wasm), "stats": parse_stats(data)}
    Path(args.out).write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result["validate"], indent=2))
    if not result["validate"]["ok"]:
        print("wasm-validate FAILED", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
