#!/usr/bin/env python3
"""Apply one bake-off arm's flag changes to a *copy* of rdte/browser-runtime.

The production adapter in the repository is never modified. Each replacement
is anchored on an exact string from the pinned recipe and the script fails
closed if an anchor is missing or ambiguous, so a recipe change can never
silently turn an arm into a second baseline.

Usage: patch_adapter.py <adapter-dir> <arm>
Prints a JSON report describing exactly what was changed (or, for A0, that
nothing was changed).
"""
import json
import sys
from pathlib import Path

# Exact anchors in build-engine.sh (dependency compile + engine CMake call).
E1 = 'flags=(-O2 -fexceptions -I"$deps/include/SDL" -include "$deps/sdl12-prefix.h")'
E2 = "-DCMAKE_C_FLAGS_RELEASE='-O2 -DNDEBUG' -DCMAKE_CXX_FLAGS_RELEASE='-O2 -DNDEBUG'"

# Exact anchors in adapt-engine.py (flags the adapter injects into the
# engine's own CMake files: compile flags and the final link line).
P1 = 'set(CMAKE_C_FLAGS "${CMAKE_C_FLAGS} -include ${OXCE_DEPS}/sdl12-prefix.h -fexceptions")'
P2 = 'set(CMAKE_CXX_FLAGS "${CMAKE_CXX_FLAGS} -include ${OXCE_DEPS}/sdl12-prefix.h -fexceptions")'
P3 = ' -O2 -fexceptions -sUSE_SDL=2'

# Round-2 anchors: substrings of the same injected link line in
# adapt-engine.py (the full line is
# " -O2 -fexceptions -sUSE_SDL=2 ... -sASYNCIFY=1 -sASYNCIFY_STACK_SIZE=524288
#   -sINITIAL_MEMORY=268435456 -sSTACK_SIZE=5242880 ...").
P_ASYNC = '-sASYNCIFY=1 -sASYNCIFY_STACK_SIZE=524288'
P_MEM = '-sINITIAL_MEMORY=268435456'

BASELINE_EXCEPTIONS = (
    "Emscripten JS-emulated exceptions: -fexceptions at dependency compile, "
    "engine compile (injected by adapt-engine.py) and engine link"
)

ARMS = {
    "A0": {
        "description": "Baseline: today's recipe, unchanged.",
        "engine": [],
        "adapt": [],
        "form": "pristine copy of rdte/browser-runtime",
    },
    "A1": {
        "description": (
            "Mixed-level: -flto at compile and link, link at -Os, "
            "stripped binary produced alongside. (--closure 1 was part of "
            "the original arm definition and was REMOVED after round-1 "
            "run 1: the link failed in the Closure compiler with "
            "JSC_UNDEFINED_VARIABLE errors for `allocate` and "
            "`ALLOC_NORMAL` referenced by the generated glue at "
            "openxcom.jso1.js:9239 — the recipe's JS is not closure-clean "
            "under Emscripten 4.0.10, and fixing that is a code change, "
            "not a flag change.)"
        ),
        "engine": [
            (E1, 'flags=(-O2 -flto -fexceptions -I"$deps/include/SDL" -include "$deps/sdl12-prefix.h")',
             "dependency compile: add -flto"),
            (E2, "-DCMAKE_C_FLAGS_RELEASE='-O2 -DNDEBUG -flto' -DCMAKE_CXX_FLAGS_RELEASE='-O2 -DNDEBUG -flto'",
             "engine compile: add -flto"),
        ],
        "adapt": [
            (P1, 'set(CMAKE_C_FLAGS "${CMAKE_C_FLAGS} -include ${OXCE_DEPS}/sdl12-prefix.h -fexceptions -flto")',
             "engine C compile flags: add -flto"),
            (P2, 'set(CMAKE_CXX_FLAGS "${CMAKE_CXX_FLAGS} -include ${OXCE_DEPS}/sdl12-prefix.h -fexceptions -flto")',
             "engine C++ compile flags: add -flto"),
            (P3, ' -Os -flto -fexceptions -sUSE_SDL=2',
             "engine link: -O2 -> -Os, add -flto (--closure 1 removed; see arm description)"),
        ],
        "form": (
            "link-level form: per-file hot/cold optimization levels are NOT "
            "applied, because the engine builds as one CMake target set and "
            "per-file flags would require rewriting src/CMakeLists.txt; "
            "LTO + link -Os is the feasible form without a build rewrite"
        ),
    },
    "A3": {
        "description": (
            "Native WebAssembly exceptions: -fwasm-exceptions replaces "
            "-fexceptions at dependency compile, engine compile and link."
        ),
        "engine": [
            (E1, 'flags=(-O2 -fwasm-exceptions -I"$deps/include/SDL" -include "$deps/sdl12-prefix.h")',
             "dependency compile: -fexceptions -> -fwasm-exceptions"),
        ],
        "adapt": [
            (P1, 'set(CMAKE_C_FLAGS "${CMAKE_C_FLAGS} -include ${OXCE_DEPS}/sdl12-prefix.h -fwasm-exceptions")',
             "engine C compile flags: -fexceptions -> -fwasm-exceptions"),
            (P2, 'set(CMAKE_CXX_FLAGS "${CMAKE_CXX_FLAGS} -include ${OXCE_DEPS}/sdl12-prefix.h -fwasm-exceptions")',
             "engine C++ compile flags: -fexceptions -> -fwasm-exceptions"),
            (P3, ' -O2 -fwasm-exceptions -sUSE_SDL=2',
             "engine link: -fexceptions -> -fwasm-exceptions"),
        ],
        "form": "flag substitution at all three recipe sites",
    },
    "A4": {
        "description": "Baseline + -msimd128 at dependency compile, engine compile and link.",
        "engine": [
            (E1, 'flags=(-O2 -fexceptions -msimd128 -I"$deps/include/SDL" -include "$deps/sdl12-prefix.h")',
             "dependency compile: add -msimd128"),
            (E2, "-DCMAKE_C_FLAGS_RELEASE='-O2 -DNDEBUG -msimd128' -DCMAKE_CXX_FLAGS_RELEASE='-O2 -DNDEBUG -msimd128'",
             "engine compile: add -msimd128"),
        ],
        "adapt": [
            (P1, 'set(CMAKE_C_FLAGS "${CMAKE_C_FLAGS} -include ${OXCE_DEPS}/sdl12-prefix.h -fexceptions -msimd128")',
             "engine C compile flags: add -msimd128"),
            (P2, 'set(CMAKE_CXX_FLAGS "${CMAKE_CXX_FLAGS} -include ${OXCE_DEPS}/sdl12-prefix.h -fexceptions -msimd128")',
             "engine C++ compile flags: add -msimd128"),
            (P3, ' -O2 -fexceptions -msimd128 -sUSE_SDL=2',
             "engine link: add -msimd128"),
        ],
        "form": "flag addition at all recipe sites",
    },
    "A5": {
        "description": (
            "Round 2 (R2-2): initial-memory right-sizing, 128 MiB. The "
            "baseline link line reserves -sINITIAL_MEMORY=268435456 "
            "(256 MiB) and does NOT set ALLOW_MEMORY_GROWTH (the recipe "
            "was checked: the setting is absent, so the baseline memory "
            "cannot grow). This arm halves the initial reservation and "
            "enables growth so the smaller reservation cannot become a "
            "hard ceiling."
        ),
        "engine": [],
        "adapt": [
            (P_MEM, '-sINITIAL_MEMORY=134217728 -sALLOW_MEMORY_GROWTH=1',
             "engine link: INITIAL_MEMORY 256 MiB -> 128 MiB, add ALLOW_MEMORY_GROWTH=1"),
        ],
        "form": "single link-line substitution in adapt-engine.py",
    },
    "A6": {
        "description": (
            "Round 2 (R2-2): initial-memory right-sizing, lower step. "
            "The brief's 64 MiB step is infeasible for this engine and "
            "that is a measured finding, not a defect: round-2 run 1's "
            "link failed with 'wasm-ld: error: initial memory too "
            "small, 73448496 bytes needed' — the static floor (data + "
            "stack + statics) is ~70.05 MiB, above the 64 MiB "
            "reservation. The arm therefore tests 80 MiB, the nearest "
            "round step above the floor, with the same growth setting "
            "as A5."
        ),
        "engine": [],
        "adapt": [
            (P_MEM, '-sINITIAL_MEMORY=83886080 -sALLOW_MEMORY_GROWTH=1',
             "engine link: INITIAL_MEMORY 256 MiB -> 80 MiB (64 MiB is below the 73448496-byte wasm-ld static floor), add ALLOW_MEMORY_GROWTH=1"),
        ],
        "form": "single link-line substitution in adapt-engine.py",
    },
    "A7": {
        "description": (
            "Round 2 (R2-4): JSPI successor to the failed A3 arm. A3 "
            "(-fwasm-exceptions with ASYNCIFY kept) cannot link under "
            "Emscripten 4.0.10: Binaryen's Asyncify pass aborts on a "
            "native-exceptions module. This arm therefore pairs "
            "-fwasm-exceptions (dependency compile, engine compile, "
            "link) with -sJSPI=1 and removes ASYNCIFY entirely. "
            "Experimental and evidence-only: JSPI changes the engine's "
            "suspension mechanism, and Chromium support is "
            "engine-dependent (the boot harness records the Chromium "
            "version). This arm does not propose a production change."
        ),
        "engine": [
            (E1, 'flags=(-O2 -fwasm-exceptions -I"$deps/include/SDL" -include "$deps/sdl12-prefix.h")',
             "dependency compile: -fexceptions -> -fwasm-exceptions"),
        ],
        "adapt": [
            (P1, 'set(CMAKE_C_FLAGS "${CMAKE_C_FLAGS} -include ${OXCE_DEPS}/sdl12-prefix.h -fwasm-exceptions")',
             "engine C compile flags: -fexceptions -> -fwasm-exceptions"),
            (P2, 'set(CMAKE_CXX_FLAGS "${CMAKE_CXX_FLAGS} -include ${OXCE_DEPS}/sdl12-prefix.h -fwasm-exceptions")',
             "engine C++ compile flags: -fexceptions -> -fwasm-exceptions"),
            (P3, ' -O2 -fwasm-exceptions -sUSE_SDL=2',
             "engine link: -fexceptions -> -fwasm-exceptions"),
            (P_ASYNC, '-sJSPI=1',
             "engine link: ASYNCIFY=1 + ASYNCIFY_STACK_SIZE removed, JSPI=1 added"),
        ],
        "form": "flag substitution at all recipe sites (A3's set plus the suspension-mechanism swap)",
    },
    "A8": {
        "description": (
            "Round 2 (R2-3): module-split source build. Identical to "
            "the baseline except -g is added at engine compile and link "
            "so the module carries a name section: bakeoff/split.py "
            "needs function names to compute the Adobe-style keep list "
            "(call-graph reachability + namespace rules) and to drive "
            "Binaryen wasm-split. The -g module itself is never a "
            "candidate; split.py strips the split outputs before they "
            "are measured, and the unsplit module is kept only as "
            "split evidence."
        ),
        "engine": [
            (E2, "-DCMAKE_C_FLAGS_RELEASE='-O2 -DNDEBUG -g' -DCMAKE_CXX_FLAGS_RELEASE='-O2 -DNDEBUG -g'",
             "engine compile: add -g (name section for wasm-split)"),
        ],
        "adapt": [
            (P1, 'set(CMAKE_C_FLAGS "${CMAKE_C_FLAGS} -include ${OXCE_DEPS}/sdl12-prefix.h -fexceptions -g")',
             "engine C compile flags: add -g"),
            (P2, 'set(CMAKE_CXX_FLAGS "${CMAKE_CXX_FLAGS} -include ${OXCE_DEPS}/sdl12-prefix.h -fexceptions -g")',
             "engine C++ compile flags: add -g"),
            (P3, ' -O2 -g -fexceptions -sUSE_SDL=2',
             "engine link: add -g"),
        ],
        "form": "baseline + -g at engine compile/link; splitting happens in bakeoff/split.py after the build",
    },
    "A9": {
        "description": (
            "Round 3 (R3-1): the combined arm. A7's recipe (JSPI + "
            "native Wasm exceptions, Asyncify removed) plus A5's "
            "memory settings (128 MiB initial memory with growth). "
            "The two patch sets touch disjoint substrings of the same "
            "injected link line, so they compose without overlap. The "
            "hypothesis under test: A7's -31.14% Brotli win and A5's "
            "-44% peak-memory win hold at the same time. "
            "Evidence-only like A7: production adoption of JSPI is a "
            "separate owner decision that has not been made."
        ),
        "engine": [
            (E1, 'flags=(-O2 -fwasm-exceptions -I"$deps/include/SDL" -include "$deps/sdl12-prefix.h")',
             "dependency compile: -fexceptions -> -fwasm-exceptions"),
        ],
        "adapt": [
            (P1, 'set(CMAKE_C_FLAGS "${CMAKE_C_FLAGS} -include ${OXCE_DEPS}/sdl12-prefix.h -fwasm-exceptions")',
             "engine C compile flags: -fexceptions -> -fwasm-exceptions"),
            (P2, 'set(CMAKE_CXX_FLAGS "${CMAKE_CXX_FLAGS} -include ${OXCE_DEPS}/sdl12-prefix.h -fwasm-exceptions")',
             "engine C++ compile flags: -fexceptions -> -fwasm-exceptions"),
            (P3, ' -O2 -fwasm-exceptions -sUSE_SDL=2',
             "engine link: -fexceptions -> -fwasm-exceptions"),
            (P_ASYNC, '-sJSPI=1',
             "engine link: ASYNCIFY=1 + ASYNCIFY_STACK_SIZE removed, JSPI=1 added"),
            (P_MEM, '-sINITIAL_MEMORY=134217728 -sALLOW_MEMORY_GROWTH=1',
             "engine link: INITIAL_MEMORY 256 MiB -> 128 MiB, add ALLOW_MEMORY_GROWTH=1 (the A5 setting)"),
        ],
        "form": "A7's flag substitutions plus A5's single link-line memory substitution",
    },
    "A8b": {
        "description": (
            "Round 3 (R3-2): the A8 split build, recipe unchanged "
            "(baseline + -g). The round-3 change is not in the build "
            "flags but in bakeoff/split.py: the wasm-split keep list "
            "is now driven by `wasm-opt --symbolmap` spellings "
            "(Binaryen's escaped internal names, e.g. "
            "'\\28anonymous\\20namespace\\29::...') instead of the raw "
            "demangled name-section strings, which wasm-split could "
            "not find in the module (round 2: 16,744 of 20,095 keep "
            "entries reported 'does not exist', so most of the "
            "intended curation silently did not happen)."
        ),
        "engine": [
            (E2, "-DCMAKE_C_FLAGS_RELEASE='-O2 -DNDEBUG -g' -DCMAKE_CXX_FLAGS_RELEASE='-O2 -DNDEBUG -g'",
             "engine compile: add -g (name section for wasm-split)"),
        ],
        "adapt": [
            (P1, 'set(CMAKE_C_FLAGS "${CMAKE_C_FLAGS} -include ${OXCE_DEPS}/sdl12-prefix.h -fexceptions -g")',
             "engine C compile flags: add -g"),
            (P2, 'set(CMAKE_CXX_FLAGS "${CMAKE_CXX_FLAGS} -include ${OXCE_DEPS}/sdl12-prefix.h -fexceptions -g")',
             "engine C++ compile flags: add -g"),
            (P3, ' -O2 -g -fexceptions -sUSE_SDL=2',
             "engine link: add -g"),
        ],
        "form": "identical patches to A8; the fix is in split.py's keep-list generation",
    },
}


def apply(path, replacements, label):
    text = path.read_text()
    applied = []
    for old, new, what in replacements:
        count = text.count(old)
        if count != 1:
            raise SystemExit(
                f"{label}: anchor for '{what}' found {count} times (expected 1) in {path.name}; "
                "refusing to guess — the recipe has changed and this arm must be re-based"
            )
        text = text.replace(old, new, 1)
        applied.append(what)
    path.write_text(text)
    return applied


def main():
    adapter = Path(sys.argv[1])
    arm = sys.argv[2]
    if arm not in ARMS:
        raise SystemExit(f"unknown arm {arm!r}; patch_adapter handles {sorted(ARMS)} "
                         "(A2 is a post-processing arm and never patches the adapter)")
    spec = ARMS[arm]
    report = {
        "arm": arm,
        "description": spec["description"],
        "form": spec["form"],
        "baselineExceptions": BASELINE_EXCEPTIONS,
        "patches": [],
    }
    if spec["engine"]:
        report["patches"] += [
            {"file": "build-engine.sh", "change": w}
            for w in apply(adapter / "build-engine.sh", spec["engine"], arm)
        ]
    if spec["adapt"]:
        report["patches"] += [
            {"file": "adapt-engine.py", "change": w}
            for w in apply(adapter / "adapt-engine.py", spec["adapt"], arm)
        ]
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
