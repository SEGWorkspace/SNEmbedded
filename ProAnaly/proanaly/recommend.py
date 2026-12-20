"""Project hardening plan: safety measures chosen from what the analysis found."""
from __future__ import annotations

from collections import Counter

from .model import ProjectModel

MEASURES = [
    {
        "id": "bounds",
        "rules": ["MEM-01", "MEM-02", "MEM-05"],
        "title": "Make every array access provably in range",
        "why": "Out-of-bounds writes corrupt neighbouring variables silently and are a common root cause of "
               "random field failures.",
        "steps": [
            "Size each array and every loop over it with the same named constant (e.g. SENSOR_COUNT).",
            "Use '<' (never '<=') against the element count in loop tests.",
            "Check externally supplied indexes (CAN signals, diagnostic requests) against the length before use.",
            "Add _Static_assert(sizeof(arr) / sizeof(arr[0]) == ARR_LEN, \"...\") next to shared arrays.",
        ],
    },
    {
        "id": "copies",
        "rules": ["MEM-03", "MEM-04"],
        "title": "Use bounded copy helpers",
        "why": "memcpy/memset with a length larger than the destination overwrite whatever follows it in RAM.",
        "steps": [
            "Wrap copies in a helper that takes the destination size, e.g. SafeCopy(dst, sizeof(dst), src, len).",
            "Use sizeof(destination), not sizeof(source), as the length.",
            "Use memmove whenever source and destination can overlap.",
        ],
    },
    {
        "id": "stack",
        "rules": ["MEM-06", "STR-01", "STR-02"],
        "title": "Bound and monitor the stack",
        "why": "A stack overflow overwrites static data or other task stacks and is usually seen only under load.",
        "steps": [
            "Build with GCC -fstack-usage and feed the .su files back into ProAnaly for exact frame sizes.",
            "Paint the stack with a known pattern at start-up and check the high-water mark at run time.",
            "Place an MPU guard region (or stack limit register on Cortex-M33) below each stack.",
            "Remove recursion and keep large buffers out of local variables.",
        ],
    },
    {
        "id": "init",
        "rules": ["MEM-07"],
        "title": "Initialise every variable at declaration",
        "why": "Uninitialised locals hold stack garbage whose value changes with call history.",
        "steps": [
            "Initialise locals where they are declared.",
            "Turn on -Wuninitialized / -Wmaybe-uninitialized and treat them as errors.",
        ],
    },
    {
        "id": "heap",
        "rules": ["MEM-08"],
        "title": "Remove dynamic memory",
        "why": "ISO 26262-6 Table 6 asks for no dynamic objects; heap failure and fragmentation are hard to test.",
        "steps": [
            "Replace malloc/free with static buffers or fixed-block pools sized at design time.",
            "Link without the heap (set heap size to 0) so any remaining use fails at build time.",
        ],
    },
    {
        "id": "loops",
        "rules": ["LOOP-01", "LOOP-02", "LOOP-03", "LOOP-04", "LOOP-05", "LOOP-06"],
        "title": "Write loops with fixed, visible bounds",
        "why": "Counter overflow, shared counters and wrap-around make loops run forever or index far past arrays.",
        "steps": [
            "Use an integer counter at least as wide as the bound, changed only in the loop header.",
            "Give every nested loop its own counter.",
            "Count down with 'i > 0u' and use 'i - 1u' as the index when the counter is unsigned.",
            "Give every wait loop a timeout counter and a defined error reaction.",
        ],
    },
    {
        "id": "ints",
        "rules": ["INT-01", "INT-02", "INT-03"],
        "title": "Apply the essential type model",
        "why": "Silent truncation, undefined shifts and division by zero produce wrong values without any error.",
        "steps": [
            "Follow MISRA C:2012 chapter 10: no implicit narrowing, explicit casts only where reviewed.",
            "Check divisors and shift counts at function entry (defensive programming).",
            "Build with -Wconversion -Wshift-count-overflow -Wdiv-by-zero.",
        ],
    },
    {
        "id": "isr",
        "rules": ["SHR-01", "SHR-02"],
        "title": "Protect data shared with interrupts",
        "why": "Interrupts can arrive in the middle of a read-modify-write and lose updates (freedom from "
               "interference, ISO 26262-6 Table 1 1i).",
        "steps": [
            "Declare every ISR-shared variable volatile.",
            "Wrap task-side read-modify-write in a short critical section (SuspendAllInterrupts or SchM_Enter_*).",
            "Prefer one writer per variable; pass data with double buffers or message queues.",
            "Keep ISR-shared data in one module with getter and setter functions.",
        ],
    },
    {
        "id": "structure",
        "rules": ["STR-03", "STR-04", "STR-05"],
        "title": "Tighten structure and scope",
        "why": "Smaller scope and simpler functions reduce the effort to test and review each unit.",
        "steps": [
            "Make file-local globals static and never-written data const (moves it to flash).",
            "Add a default clause to every switch and braces to every if/else/loop body.",
            "Split functions above the complexity limit.",
        ],
    },
]

ALWAYS = {
    "id": "toolchain",
    "title": "Keep the compiler and a qualified checker in the loop",
    "why": "ProAnaly finds likely defects but is not a qualified tool under ISO 26262-8.",
    "steps": [
        "Compile with -Wall -Wextra -Wconversion and fix or justify every warning.",
        "Run a qualified MISRA C checker for the release and record deviations with reasons.",
        "Run ProAnaly in CI (proanaly analyze --sarif) and fail the build on new Critical findings.",
    ],
    "rules": [],
}


def build_recommendations(model: ProjectModel, profile) -> list[dict]:
    counts = Counter(f.rule for f in model.findings if not f.suppressed)
    worst = {}
    for f in model.findings:
        if not f.suppressed:
            worst.setdefault(f.rule, f.severity)
    out = []
    for m in MEASURES:
        n = sum(counts.get(r, 0) for r in m["rules"])
        if n == 0:
            continue
        order = min(["Critical", "High", "Medium", "Low", "Info"].index(worst.get(r, "Info"))
                    for r in m["rules"] if r in worst)
        out.append({**m, "findings": n, "priority": ["Critical", "High", "Medium", "Low", "Info"][order]})
    out.sort(key=lambda r: (["Critical", "High", "Medium", "Low", "Info"].index(r["priority"]), -r["findings"]))
    out.append({**ALWAYS, "findings": 0, "priority": "Info"})
    return out
