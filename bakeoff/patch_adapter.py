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
