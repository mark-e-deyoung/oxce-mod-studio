#!/usr/bin/env python3
"""Measure one bake-off arm's outputs and emit its results JSON.

Size is judged Brotli-first: brotliQ11Bytes is the primary size metric,
rawBytes and gzip9Bytes are secondary. (Measured cases exist where a
pipeline shrank the raw .wasm while increasing the Brotli download.)

Usage:
  measure.py --arm A0 --wasm openxcom.wasm --js openxcom.mjs --out results-A0.json
             [--stripped openxcom.stripped.wasm] [--reference-wasm other.wasm]
             [--meta-json patch-report.json] [--verify-json verify.json]
             [--note TEXT]...
"""
import argparse
import gzip
import json
import subprocess
import sys
from pathlib import Path


def brotli_q11(data):
    try:
        import brotli  # type: ignore

        return len(brotli.compress(data, quality=11))
    except ImportError:
        proc = subprocess.run(
            ["brotli", "-q", "11", "-c"], input=data, capture_output=True
        )
        if proc.returncode != 0:
            raise SystemExit("brotli module missing and brotli CLI failed")
        return len(proc.stdout)


def sizes(path):
    data = Path(path).read_bytes()
    return {
        "file": Path(path).name,
        "rawBytes": len(data),
        "brotliQ11Bytes": brotli_q11(data),
        "gzip9Bytes": len(gzip.compress(data, compresslevel=9, mtime=0)),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--arm", required=True)
    ap.add_argument("--wasm", required=True)
    ap.add_argument("--js", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--stripped")
    ap.add_argument("--reference-wasm")
    ap.add_argument("--meta-json")
    ap.add_argument("--verify-json")
    ap.add_argument("--note", action="append", default=[])
    args = ap.parse_args()

    result = {
        "arm": args.arm,
        "status": "BUILT",
        "wasm": sizes(args.wasm),
        "jsGlue": sizes(args.js),
        "strippedWasm": sizes(args.stripped) if args.stripped else None,
        "referenceWasm": sizes(args.reference_wasm) if args.reference_wasm else None,
        "notes": list(args.note),
    }
    if args.meta_json:
        result["build"] = json.loads(Path(args.meta_json).read_text())
    if args.verify_json:
        result["verification"] = json.loads(Path(args.verify_json).read_text())
    Path(args.out).write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    sys.exit(main())
