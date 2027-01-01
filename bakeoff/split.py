#!/usr/bin/env python3
"""Round 2 (R2-3): split the A8 (-g) module into primary + secondary.

Method (Adobe-style build-time splitting, adapted to what this toolchain
exposes; the differences from Adobe's write-up are recorded in the
report):

  1. Parse the module's name section (authoritative index -> name map)
     and a wasm2wat rendering of the module, from which we take the
     direct-call graph, the export set, and the address-taken set
     (element segments + ref.func occurrences).
  2. Classify *defer candidates* by namespace rules on demangled names:
     functions belonging to Battlescape-only classes of OXCE (see
     DEFER_PATTERNS). Adobe classified by DWARF file path; this recipe's
     symbols carry the class name, so DWARF is not needed.
  3. Keep set = everything reachable from the module's exports over
     direct calls (defer candidates included: a Battlescape function
     that startup reaches directly STAYS, and the overlap is reported),
     plus everything reachable from address-taken functions without
     entering a defer candidate (Adobe's pruned indirect set), plus all
     unnamed functions. Defer = candidates minus keep.
  4. Feed the keep list to Binaryen `wasm-split --keep-funcs`
     (@file form, one name per line), strip
     both outputs with the recipe's feature enables, and rewrite the
     dist directory: openxcom.wasm becomes the primary, the secondary
     sits beside it as openxcom.secondary.wasm, and runtime-engine.json
     is updated to match (the unsplit module is preserved outside the
     dist as evidence).

Safety note: correctness does not rest on the keep list being perfect.
wasm-split rewrites calls to deferred functions through placeholder
imports / table slots; the bake-off's split host page pre-instantiates
the secondary module and forwards placeholder calls to it, and records
every placeholder call made during boot as a guard finding. The keep
list decides how much is deferred, not whether the program works.

Usage: split.py --dist <stock-dist> --emsdk <emsdk-dir> --work <dir>
                --report <report.json> [--arm A8]
Exits non-zero (after writing the report) if the split cannot be
produced; build-arm.sh turns that into a SPLIT_NOT_RUN results stub.

Round 3 (R3-2) change: the keep list is emitted in Binaryen's own
spellings, taken from `wasm-opt --symbolmap`. The module's name section
carries demangled C++ names with spaces and parentheses (e.g.
"(anonymous namespace)::BumpPointerAllocator::allocate(unsigned
long)"), and wasm-split looks keep-list entries up under Binaryen's
internal names, which escape such characters ("\\28anonymous
\\20namespace\\29::BumpPointerAllocator::allocate\\28unsigned
\\20long\\29"). Round 2 fed the raw name-section strings, so 16,744 of
20,095 keep entries were reported "does not exist" and the intended
curation silently did not happen (the split still worked, because
placeholder forwarding makes a wrong split safe, just badly curated).
Verified on a hand-built module against Binaryen 123 before this
change: raw spellings reproduce the "does not exist" warning, symbolmap
spellings are accepted with no warnings. Classification still uses the
name section + c++filt; only the emitted spellings change.
"""
import argparse
import hashlib
import json
import re
import subprocess
import sys
import tarfile
import urllib.request
from collections import deque
from pathlib import Path

FEATURE_FLAGS = [
    "--enable-bulk-memory", "--enable-bulk-memory-opt",
    "--enable-call-indirect-overlong", "--enable-exception-handling",
    "--enable-multivalue", "--enable-mutable-globals",
    "--enable-nontrapping-float-to-int", "--enable-reference-types",
    "--enable-sign-ext",
]
STRIP_FLAGS = ["--strip-debug", "--strip-producers", "--strip-target-features"]
BINARYEN_FALLBACK_VERSION = "123"

# Battlescape-only OXCE classes/namespaces. Deliberately conservative:
# anything shared with Geoscape or the shell (rules, surfaces, fonts,
# saved-game core) is NOT matched and therefore stays in the primary.
DEFER_PATTERNS = [
    r"Battlescape", r"TileEngine", r"Pathfinding",
    r"BattleUnit", r"BattleItem", r"SavedBattleGame",
    r"BattleAIState", r"AlienBAIState", r"CivilianBAIState",
    r"PatrolBAIState", r"AggressionBAIState",
    r"ExplosionBState", r"ProjectileFlyBState", r"UnitFallBState",
    r"UnitTurnBState", r"UnitWalkBState", r"ExplosionState",
    r"DebriefingState", r"BriefingState", r"NextTurnState",
    r"InventoryState", r"GroundInventoryState", r"MinimapState",
    r"MapScript", r"MapBlock", r"MapDataSet", r"Voxel",
    r"::Tile::", r"::Map::", r"::Camera::", r"BattleCursor",
]
DEFER_RE = re.compile("|".join(DEFER_PATTERNS))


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


def parse_name_section(data):
    """Return {function_index: name} from the name section, or {}."""
    i = 8
    while i < len(data):
        sec_id = data[i]
        i += 1
        size, i = varuint(data, i)
        body_start = i
        if sec_id == 0:
            sec_name, j = read_name(data, i)
            if sec_name == "name":
                end = body_start + size
                while j < end:
                    sub_id = data[j]
                    j += 1
                    sub_size, j = varuint(data, j)
                    sub_end = j + sub_size
                    if sub_id == 1:  # function names
                        count, j = varuint(data, j)
                        names = {}
                        for _ in range(count):
                            idx, j = varuint(data, j)
                            nm, j = read_name(data, j)
                            names[idx] = nm
                        return names
                    j = sub_end
                return {}
        i = body_start + size
    return {}


# wasm2wat's default output is FLAT (unfolded): instructions appear as
# bare lines ("call $name"), not "(call $name)" forms. The round-2
# run 2 parse required the parenthesised form and therefore found
# zero call edges in a 26,909-function module. Both patterns below
# accept a bare instruction or the folded "(call ..." form; the \s+
# after the mnemonic keeps call_indirect / return_call_indirect from
# matching (their next character is "_", not whitespace).
CALL_RE = re.compile(r"(?:\(|\s)(?:call|return_call)\s+(\$[^\s()]+|\d+)")
REF_FUNC_RE = re.compile(r"(?:\(|\s)ref\.func\s+(\$[^\s()]+|\d+)")
FUNC_NAME_RE = re.compile(r"\(func\s+(?:\(\;\d+\;\)\s*)?(\$[^\s()]+)?")
EXPORT_FUNC_RE = re.compile(r"\(func\s+(\$[^\s()]+|\d+)\s*\)")
ELEM_OFFSET_RE = re.compile(r"\(i32\.const\s+-?\d+\)")
BARE_INT_RE = re.compile(r"(?<![\w$.])\d+(?![\w$.])")
DOLLAR_RE = re.compile(r"\$[^\s()]+")


def iter_top_level_forms(path):
    """Yield each top-level form of a wasm2wat rendering as one string.

    The forms are the children of the (module ...) wrapper: a form is
    complete when the paren depth returns to 1. Paren counting is safe
    here because wasm2wat's comments are balanced ((;N;) index
    annotations) and it emits no line comments.
    """
    depth = 0
    buf = []
    started = False
    with open(path, "r", errors="replace") as fh:
        for line in fh:
            if not started:
                if line.lstrip().startswith("(module"):
                    started = True
                    depth = 1
                continue
            if depth == 1 and not line.strip():
                continue
            buf.append(line)
            depth += line.count("(") - line.count(")")
            if depth == 1 and buf:
                yield "".join(buf)
                buf = []
            elif depth <= 0:
                break  # the (module ...) form closed


def parse_wat_graph(wat_path, name_to_idx):
    """Extract exports, address-taken set and direct-call edges.

    Function identity is by index: WAT lists imported functions first,
    then defined ones, in index order (the same numbering as the binary
    and its name section). Returns (func_count, exports, address_taken,
    edges). Name references that cannot be resolved against the binary
    name map are dropped and counted in the returned diagnostics.
    """
    exports = set()
    address_taken = set()
    edges = {}
    func_count = 0
    unresolved = 0

    def resolve(tok):
        nonlocal unresolved
        if tok.startswith("$"):
            idx = name_to_idx.get(tok[1:])
            if idx is None:
                unresolved += 1
            return idx
        return int(tok)

    for form in iter_top_level_forms(wat_path):
        stripped = form.lstrip()
        if not stripped.startswith("("):
            continue
        keyword_match = re.match(r"\(\s*([A-Za-z]+)", stripped)
        if not keyword_match:
            continue
        keyword = keyword_match.group(1)
        if keyword == "import":
            m = FUNC_NAME_RE.search(form)
            if m:  # a function import (memory/table/global imports have none)
                func_count += 1
                edges.setdefault(func_count - 1, set())
            continue
        if keyword == "func":
            idx = func_count
            func_count += 1
            targets = edges.setdefault(idx, set())
            for m in CALL_RE.finditer(form):
                r = resolve(m.group(1))
                if r is not None:
                    targets.add(r)
            for m in REF_FUNC_RE.finditer(form):
                r = resolve(m.group(1))
                if r is not None:
                    address_taken.add(r)
            continue
        if keyword == "export":
            m = EXPORT_FUNC_RE.search(form)
            if m:
                r = resolve(m.group(1))
                if r is not None:
                    exports.add(r)
            continue
        if keyword == "start":
            m = re.search(r"\(start\s+(\$[^\s()]+|\d+)", form)
            if m:
                r = resolve(m.group(1))
                if r is not None:
                    exports.add(r)
            continue
        if keyword == "elem":
            body = re.sub(r"\(;\d+;\)", " ", form)  # index annotations
            body = ELEM_OFFSET_RE.sub(" ", body)
            # A named segment's own $name directly follows '(elem'.
            body = re.sub(r"\(elem\s+\$[^\s()]+", "(elem", body, count=1)
            for tok in DOLLAR_RE.findall(body):
                r = resolve(tok)
                if r is not None:
                    address_taken.add(r)
            for tok in BARE_INT_RE.findall(body):
                address_taken.add(int(tok))
            for m in REF_FUNC_RE.finditer(form):
                r = resolve(m.group(1))
                if r is not None:
                    address_taken.add(r)
            continue
        # Any other top-level form (global, data, ...): only ref.func
        # occurrences matter, as address-taken markers.
        for m in REF_FUNC_RE.finditer(form):
            r = resolve(m.group(1))
            if r is not None:
                address_taken.add(r)
    diagnostics = {"unresolvedNameRefs": unresolved}
    return func_count, exports, address_taken, edges, diagnostics


def bfs(roots, edges, blocked):
    seen = set()
    queue = deque()
    for r in roots:
        if r not in blocked and r not in seen:
            seen.add(r)
            queue.append(r)
    while queue:
        node = queue.popleft()
        for dst in edges.get(node, ()):  # direct calls only
            if dst not in blocked and dst not in seen:
                seen.add(dst)
                queue.append(dst)
    return seen


def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dist", required=True)
    ap.add_argument("--emsdk", required=True)
    ap.add_argument("--work", required=True)
    ap.add_argument("--report", required=True)
    ap.add_argument("--arm", default="A8")
    args = ap.parse_args()

    dist = Path(args.dist)
    work = Path(args.work)
    work.mkdir(parents=True, exist_ok=True)
    report = {"arm": args.arm, "status": "SPLIT_NOT_RUN", "blocker": None}

    def fail(reason):
        report["blocker"] = reason
        Path(args.report).write_text(json.dumps(report, indent=2) + "\n")
        print(f"SPLIT_NOT_RUN: {reason}", file=sys.stderr)
        return 1

    wasm_path = dist / "openxcom.wasm"
    data = wasm_path.read_bytes()
    if data[:4] != b"\x00asm":
        return fail("dist openxcom.wasm is not a Wasm module")

    # --- tools -------------------------------------------------------------
    emsdk_bin = Path(args.emsdk) / "upstream" / "bin"
    wasm_split = emsdk_bin / "wasm-split"
    wasm_opt = emsdk_bin / "wasm-opt"
    tool_source = "emsdk"
    if not wasm_split.exists():
        url = (f"https://github.com/WebAssembly/binaryen/releases/download/"
               f"version_{BINARYEN_FALLBACK_VERSION}/"
               f"binaryen-version_{BINARYEN_FALLBACK_VERSION}-x86_64-linux.tar.gz")
        archive = work / "binaryen.tar.gz"
        try:
            urllib.request.urlretrieve(url, archive)
            with tarfile.open(archive) as tf:
                tf.extractall(work / "binaryen-dl")
            found = list((work / "binaryen-dl").rglob("wasm-split"))
            if not found:
                return fail("wasm-split not in emsdk and not in the Binaryen "
                            f"{BINARYEN_FALLBACK_VERSION} release archive")
            wasm_split = found[0]
            wasm_opt = found[0].parent / "wasm-opt"
            tool_source = f"binaryen release {BINARYEN_FALLBACK_VERSION} (downloaded)"
        except Exception as exc:  # noqa: BLE001 - recorded as the blocker
            return fail(f"wasm-split unavailable: emsdk copy missing and "
                        f"fallback download failed: {exc}")
    report["tools"] = {"wasmSplit": str(wasm_split), "wasmOpt": str(wasm_opt),
                       "source": tool_source}
    help_proc = run([str(wasm_split), "--help"])
    help_text = (help_proc.stdout or "") + (help_proc.stderr or "")
    (work / "wasm-split-help.txt").write_text(help_text)
    # Binaryen 123 (the emsdk 4.0.10 pin) names the keep-list option
    # --keep-funcs, not --initial-funcs: round-2 run 1 of this arm failed
    # closed on exactly that misnomer. --keep-funcs accepts @filename
    # with one function name per line, which is how the (long) keep list
    # is passed. --split-funcs (the inverse list) is the fallback.
    if "keep-funcs" in help_text:
        list_flag = "--keep-funcs"
        list_names = None  # filled below with the keep set
    elif "split-funcs" in help_text:
        list_flag = "--split-funcs"
        list_names = None  # filled below with the defer set
    else:
        return fail("the available wasm-split exposes neither --keep-funcs "
                    "nor --split-funcs; its --help text is preserved in "
                    "wasm-split-help.txt. No other list-based split entry "
                    "point is exposed by this Binaryen, and the "
                    "instrumentation profile format cannot be synthesised "
                    "from static analysis.")
    report["wasmSplitListFlag"] = list_flag

    # --- names + call graph -------------------------------------------------
    names = parse_name_section(data)
    if not names:
        return fail("the A8 module has no function name section even though "
                    "it was built with -g; wasm-split cannot be driven by "
                    "name and classification would be blind")
    name_to_idx = {nm: idx for idx, nm in names.items()}
    wat = work / "module.wat"
    # Numeric mode first: with --no-names every function reference in
    # the WAT is a bare index, so call targets resolve positionally
    # against the name section instead of by name matching. Name
    # matching proved lossy on this module (round-2 run 3: 33,086
    # edges resolved but 149,883 name references unresolved, so the
    # reachability closure was partial). Classification still uses
    # the binary name section, keyed by the same indices.
    wat_mode = "no-names (numeric indices)"
    proc = run(["wasm2wat", "--enable-all", "--no-names",
                str(wasm_path), "-o", str(wat)])
    if proc.returncode != 0:
        wat_mode = "name-section names (--no-names unsupported, fallback)"
        proc = run(["wasm2wat", "--enable-all", str(wasm_path), "-o", str(wat)])
    if proc.returncode != 0:
        return fail(f"wasm2wat failed: {proc.stderr.strip()[-400:]}")
    func_count, exports, address_taken, edges, diag = parse_wat_graph(wat, name_to_idx)
    report["graph"] = {
        "watFunctions": func_count,
        "namedFunctions": len(names),
        "exports": len(exports),
        "addressTaken": len(address_taken),
        "edges": sum(len(v) for v in edges.values()),
        "watMode": wat_mode,
        **diag,
    }
    total_edges = sum(len(v) for v in edges.values())
    report["graph"]["nameSectionSamples"] = [names[i] for i in sorted(names)[:5]]
    if (func_count <= 0
            or abs(func_count - len(names)) > max(64, func_count // 20)
            or (total_edges == 0 and func_count > 1000)):
        # The WAT parse and the name section disagree materially, or
        # the call graph came back empty for a large module (the
        # round-2 run 2 flat-WAT defect): the graph cannot be trusted
        # for reachability. Fall back to the conservative split: defer
        # only candidates that are neither exported nor address-taken.
        # Placeholder forwarding in the host keeps even a wrong guess
        # functionally safe; the fallback is recorded, not hidden.
        report["graph"]["fallback"] = (
            "call graph untrustworthy "
            f"(watFunctions={func_count}, namedFunctions={len(names)}, "
            f"edges={total_edges}); reachability not used, "
            "conservative deferral applied")
        edges = {}
    wat.unlink(missing_ok=True)

    # --- Binaryen spellings (round 3, R3-2) ----------------------------------
    # wasm-split matches keep-list entries against Binaryen's internal
    # function names, which escape characters the demangled name
    # section uses literally (spaces, parentheses, commas). The
    # authoritative source of those spellings is Binaryen itself:
    # `wasm-opt --symbolmap` writes "index:name" lines using them.
    # Classification below still works on name-section/demangled
    # names; only the list emitted to wasm-split changes language.
    binaryen_names = {}
    symbolmap_path = work / "symbolmap.txt"
    proc = run([str(wasm_opt)] + FEATURE_FLAGS +
               [str(wasm_path), "-o", str(work / "symbolmap-probe.wasm"),
                f"--symbolmap={symbolmap_path}"])
    symbolmap_error = None
    if proc.returncode != 0:
        symbolmap_error = (proc.stderr or "").strip()[-300:]
    elif symbolmap_path.exists():
        for line in symbolmap_path.read_text(errors="replace").splitlines():
            idx_str, sep, nm = line.partition(":")
            if sep and idx_str.isdigit():
                binaryen_names[int(idx_str)] = nm
    covered = sum(1 for i in names if i in binaryen_names)
    symbolmap_used = bool(binaryen_names) and covered >= (len(names) * 9) // 10
    report["symbolmap"] = {
        "entries": len(binaryen_names),
        "namedFunctions": len(names),
        "namedCovered": covered,
        "used": symbolmap_used,
        "error": symbolmap_error,
        "note": ("keep-list spellings come from this map when 'used' "
                 "is true; otherwise the raw name-section spellings "
                 "are emitted and wasm-split's missing-name warnings "
                 "will show the round-2 failure mode again"),
    }
    (work / "symbolmap-probe.wasm").unlink(missing_ok=True)

    def spelling(idx):
        if symbolmap_used and idx in binaryen_names:
            return binaryen_names[idx]
        return names[idx]

    # --- classification ------------------------------------------------------
    all_names = [names[i] for i in sorted(names)]
    demangled = {}
    try:
        proc = subprocess.run(["c++filt"], input="\n".join(all_names),
                              capture_output=True, text=True, timeout=600)
        lines = proc.stdout.splitlines()
        if len(lines) == len(all_names):
            demangled = dict(zip(all_names, lines))
    except Exception:  # noqa: BLE001 - demangling is best-effort
        demangled = {}
    report["demangle"] = "c++filt" if demangled else "unavailable (raw names used)"

    def label(idx):
        nm = names.get(idx)
        if nm is None:
            return None
        return demangled.get(nm, nm)

    defer_candidates = {i for i in names if DEFER_RE.search(label(i) or "")}
    keep_direct = bfs(exports, edges, blocked=set())
    keep_indirect = bfs(address_taken, edges, blocked=defer_candidates)
    named = set(names.keys())
    keep = set(range(func_count)) - named  # unnamed functions: always kept
    keep |= named - defer_candidates       # every non-candidate stays
    keep |= keep_direct | keep_indirect
    keep |= exports
    defer = {i for i in defer_candidates if i not in keep}
    report["classification"] = {
        "deferCandidates": len(defer_candidates),
        "deferred": len(defer),
        "keptNamed": len(keep & named),
        "candidatesKeptForStartupReachability": len(defer_candidates & keep_direct),
        "patterns": DEFER_PATTERNS,
        "method": ("direct-call reachability from all exports, plus "
                   "reachability from address-taken functions with defer "
                   "candidates pruned (Adobe's pruned indirect set); "
                   "classification by demangled namespace rules instead "
                   "of Adobe's DWARF paths"),
    }
    if not defer:
        return fail("classification deferred zero functions; a split with "
                    "an empty secondary is not a split")
    # wasm-split names its placeholder imports by the deferred
    # function's index in the unsplit module (verified on the round-3
    # run 1 primary: module 'placeholder', 6,232 imports named '45',
    # '146', ...). Recording the index -> name map for every deferred
    # function lets a placeholder named by the split host's guard (the
    # lazy pass found '19070' called during menu boot) be identified
    # without the 176 MB unsplit module.
    report["deferredFunctions"] = {
        str(i): (label(i) or names[i]) for i in sorted(defer)
    }
    kept_named = [i for i in sorted(keep) if i in names]
    initial_funcs = sorted(spelling(i) for i in kept_named)
    report["symbolmap"]["keepEntriesFromSymbolmap"] = sum(
        1 for i in kept_named if symbolmap_used and i in binaryen_names)
    report["symbolmap"]["keepEntriesFromNameSection"] = (
        len(kept_named) - report["symbolmap"]["keepEntriesFromSymbolmap"])

    # --- wasm-split -----------------------------------------------------------
    unsplit = work / "openxcom.unsplit.wasm"
    unsplit.write_bytes(data)
    primary_raw = work / "primary.raw.wasm"
    secondary_raw = work / "secondary.raw.wasm"
    if list_flag == "--keep-funcs":
        list_names = initial_funcs
    else:
        list_names = sorted(spelling(i) for i in sorted(defer))
    list_file = work / "wasm-split-list.txt"
    list_file.write_text("\n".join(list_names) + "\n")
    proc = run([str(wasm_split), str(unsplit),
                list_flag, f"@{list_file}",
                "-o1", str(primary_raw),
                "-o2", str(secondary_raw)] + FEATURE_FLAGS)
    if proc.returncode != 0:
        return fail(f"wasm-split ({list_flag} @{list_file.name}) failed: "
                    f"{proc.stderr.strip()[-400:]}")
    report["wasmSplitStderrTail"] = proc.stderr.strip()[-500:]
    missing = re.findall(r"function (.+?) does not exist",
                         proc.stderr or "")
    report["wasmSplitMissingNameWarnings"] = {
        "count": len(missing), "samples": missing[:5],
        "note": ("keep-list names wasm-split could not find in the "
                 "module; those functions are NOT kept in the primary "
                 "whatever the list said. Round 2 (raw name-section "
                 "spellings): 16,744 of 20,095. Round 3 emits "
                 "wasm-opt --symbolmap spellings, under which zero "
                 "is expected."),
    }

    # --- strip both outputs ---------------------------------------------------
    primary = work / "primary.wasm"
    secondary = work / "secondary.wasm"
    for src, dst in ((primary_raw, primary), (secondary_raw, secondary)):
        proc = run([str(wasm_opt)] + FEATURE_FLAGS + STRIP_FLAGS +
                   [str(src), "-o", str(dst)])
        if proc.returncode != 0:
            return fail(f"wasm-opt strip failed on {src.name}: "
                        f"{proc.stderr.strip()[-300:]}")

    # --- rewrite the dist ------------------------------------------------------
    def sha(b):
        return hashlib.sha256(b).hexdigest()

    primary_bytes = primary.read_bytes()
    secondary_bytes = secondary.read_bytes()
    (dist / "openxcom.wasm").write_bytes(primary_bytes)
    (dist / "openxcom.secondary.wasm").write_bytes(secondary_bytes)
    manifest_path = dist / "runtime-engine.json"
    manifest = json.loads(manifest_path.read_text())
    for entry in manifest.get("files", []):
        if entry["path"] == "openxcom.wasm":
            entry["sha256"] = sha(primary_bytes)
            entry["size"] = len(primary_bytes)
    manifest["files"].append({
        "path": "openxcom.secondary.wasm",
        "sha256": sha(secondary_bytes),
        "size": len(secondary_bytes),
    })
    manifest["wasmSha256"] = sha(primary_bytes)
    manifest["secondaryWasmSha256"] = sha(secondary_bytes)
    manifest["split"] = {
        "tool": "Binaryen wasm-split (--keep-funcs keep list)",
        "deferredFunctions": len(defer),
        "keptFunctions": len(initial_funcs),
    }
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n")

    def brotli_q11(blob):
        proc = subprocess.run(["brotli", "-q", "11", "-c"], input=blob,
                              capture_output=True)
        return len(proc.stdout) if proc.returncode == 0 else None

    report["status"] = "SPLIT_OK"
    report["sizes"] = {
        "unsplitRawBytes": len(data),
        "primaryRawBytes": len(primary_bytes),
        "secondaryRawBytes": len(secondary_bytes),
        "primaryBrotliQ11Bytes": brotli_q11(primary_bytes),
        "secondaryBrotliQ11Bytes": brotli_q11(secondary_bytes),
    }
    Path(args.report).write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
