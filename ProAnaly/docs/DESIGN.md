# ProAnaly design notes

The reviewed plan and design live in the project's design document. This file records the decisions that shape
the code.

## Pipeline

1. **Intake** (`loader.py`): walk the folder, skip build and VCS folders, collect `.c` and `.h`, add every folder
   that holds headers to the include path, read `compile_commands.json` when present, or shallow-clone a Git URL
   (token sent as an HTTP header, never written to `.git/config`).
2. **Parse** (`frontend/clang_frontend.py`): one libclang translation unit per `.c` file, in worker processes,
   with the detailed preprocessing record on. A missing header is fatal in Clang, so ProAnaly retries with an
   empty stand-in and marks the file as having parse errors. Code expanded from system/SDK macros is not reported.
3. **Model** (`model.py`, `project.py`): symbols merged by Clang USR, so an `extern` in a header and its
   definition are one variable. Bodies of header-defined functions are kept once.
4. **Memory** (`memory.py`): section placement from storage class, constness and initialiser; frames from locals
   and spilled parameters plus the profile's overhead; worst-case depth by DFS over the call graph with Tarjan SCC
   for recursion; ISR depth added on top of the deepest task path.
5. **Analyze** (`analysis/`): rules read the model and statement-level events recorded during parsing (subscripts,
   copies, shifts, divisions, conversions, escapes, loops with their counter, bounds and step).
6. **Recommend** (`recommend.py`) and **report** (`report/`): one JSON payload drives both the HTML report and the
   app's views.

## Access classification

| Expression | Recorded as |
|---|---|
| left side of `=` | W |
| `+=`, `++`, `--` | RW |
| `&x`, array passed to a non-const pointer parameter | & (address taken) |
| `*p = …`, `p->f = …`, `p[i] = …` | R of `p` plus an indirect W on `p` |
| first argument of `memcpy`, `memset`, `strcpy`… | W |
| anything else | R |

## Value ranges

Loop counters get a range from the `for` header (start, test, step). An index `i + k` inside the body is checked
against the array length from the subscript's type, so struct-member arrays are covered too. A counter written in
the body lowers the confidence. `if`/`else` (including `else if` chains) count as full coverage when deciding
whether a local is written on every path before a read.

## GUI

PySide6 with a Qt WebEngine view for the charts and graphs, which are the HTML report rendered in embedded mode
(`?embed=1&page=…`). Parsing and analysis run in a worker thread with progress reporting.

## Version 1.1 additions

* **Post-load stages** (`project.post_load`): RTOS task detection (`rtos.py`), ARXML reading (`arxml.py`) and the
  timing model (`timing.py`) run after memory, because they need worst-case stack and the call graph.
* **More parse-time events**: `alloc`, `free`, `deref` (with "tested against NULL so far"), `ptr_assign`,
  `callsite` (per argument: constant value, array length, variable, function reference, string), `rte`,
  `ptr_cast`, `sign_mix` (MISRA essential signedness, before integer promotion), `discarded_return`, `union`,
  `fallthrough`, `elseif_no_else`, `non_bool_cond`, `logical_side_effect`, `stdio`, `stdarg`, and `lock` enter /
  exit with source offsets.
* **Inter-procedural bounds** (MEM-09/10): a call site's constant argument is mapped onto the callee's parameter;
  a parameter used as an index, or as the bound of a loop whose counter indexes an array (local, global, or an
  array passed by the caller), is checked against the array length.
* **Pointer flow** (PTR-01..04) is intra-procedural and ordered by source offset; an event only counts when the
  earlier one is on every path to it (its condition path is a prefix of the later one's), so a `free` in one branch
  does not flag a use in the other.
* **Lock regions** (SHR-03): an access is protected when its offset lies between a lock enter call and the next exit
  call in the same function. Across cores only spinlock-type locks count; disabling interrupts does not.
* **Exact memory** (`binfile.py`): a struct-based ELF reader (32/64-bit, either endianness) sums `SHF_ALLOC`
  sections by kind and reads `.symtab` (`name.N` static locals are mapped back to `name`).
* **Baselines** (`baseline.py`): findings are matched by a fingerprint of rule, file, function, symbol and the
  whitespace-normalised source line, so unrelated edits that move lines do not create "new" findings.
* **Fix previews** (`analysis/fixes.py`, `patches.py`): only edits that are unambiguous on one line (plus matching
  header `extern` lines) are offered; the diff is built bottom-up and a patch is skipped if the line changed.
* **AI review** (`ai_review.py`): opt-in; 5 findings per request with ±15 source lines each, structured output
  (`messages.parse` with a Pydantic schema), verdicts stored on `Finding.ai`.
* **PDF** (`report/pdf.py`): the HTML report with `?print=1` renders every page expanded; Qt WebEngine prints it
  when `document.body.dataset.ready` is set.

## Version 1.2 additions

* **New parse-time events**: `flow` (assignment or initialisation: left variable, variables read on the right, the
  called function and its return type), `return_error`, `void_discard`, `unreachable` (a statement after
  `return`/`break`/`continue`/`goto` in the same block) and `reg_access` (constant-address accesses with width,
  read/write and `volatile`). Subscript and copy events record which index / size variables were range-checked
  before (`_range_checks` ignores `== 0` / `!= NULL` tests). Struct layouts (field offsets, sizes, alignment,
  bit-fields, packed) are recorded per translation unit and merged once.
* **Taint** (`taint.py`) is a flow-insensitive may-analysis to a fixed point over `flow` events and call-site
  arguments (argument variables → callee parameters). Range checks are judged at the sink, by the rules.
* **ASIL** (`asil.py`): precedence is function marker > file marker > `proanaly_asil.json` modules > default. Static
  data takes the ASIL of its file. Without an ELF, the region of a variable is the first `SECTIONS` input rule
  whose file pattern matches `<stem>.o` and whose section pattern matches the variable's section.
* **Change impact** (`impact.py`): function identity is the libclang USR, so a function keeps its id across
  versions; bodies are compared as comment- and whitespace-free text. A Git base is extracted with
  `git archive <rev> <project prefix>` into a temporary folder and analyzed with the same profile.
* **Metrics** (`metrics.py`): duplicates are windows of 5 normalised non-brace lines hashed per function; layouts
  propose the order sorted by alignment (stable), which is minimal for power-of-two alignments.
* **Test generator** (`testgen.py`) includes the `.c` under test (so `static` functions are reachable) and builds
  pointer arguments from zeroed objects of the pointee type.
* **SARIF fixes**: each fix preview becomes a `fixes[].artifactChanges[].replacements[]` entry replacing a whole
  line; the VS Code extension turns them into quick fixes.

## Version 1.3 additions

* **`assign` event**: every assignment, initialisation and `++`/`--`/compound assignment to a directly named
  variable is recorded with its operator, the clang-evaluated constant (if any) and the right-hand text. Value
  ranges are built from these, so constant writes that the `flow` event skips are seen too.
* **Value ranges** (`ranges.py`): a recursive-descent evaluator over the expression text gives intervals (`%` and
  `&` with a constant, casts wrap to the type, comparisons give 0..1, calls and members are unknown). Candidates
  are integer variables that are not address-taken, volatile, arrays or pointers and have no untracked writes.
  Parameters take the union of all call-site arguments, file-scope statics start at 0. The fixpoint widens a
  variable after 5 rounds (it becomes unknown). A verdict is safe if the whole interval fits, unsafe if the
  interval is exact (not from type limits) and exceeds the length and the index is not range-checked.
* **WCET** (`wcet.py`): an own ELF reader gives function symbols; Capstone disassembles each one. Basic blocks
  come from branch targets; back edges define loops; the longest path through the acyclic graph uses block costs
  plus loop weights `(n - 1) × body` innermost first. Loops are matched to source loops in address order, with the
  loops of inlined static callees spliced in at their call sites. Callee WCET is added at each call.
* **Schedule** (`schedule.py`): ISRs get priority + 10000 so they always preempt tasks. Response time
  `R = C + Σ ceil(R / Tj) · Cj` over higher-priority entities on the same core, iterated to a fixed point (∞ past
  100 × the deadline; equal priorities count as interfering). The simulation is event-driven between releases, at most 4000 segments, horizon =
  min(hyperperiod, 100 ms, 20 × max period). A preemption is a hazard if the preempter writes a static variable the
  preempted entity reads or writes anywhere in the code it reaches.
* **Safety case** (`safety_case.py`): one self-contained HTML; PDF via the same Qt WebEngine printer as the report
  (`html_to_pdf`). Chromium's sandbox is disabled only when running as root (CI containers).
* **Auto-fix** (`autofix.py`): `patches.patched_files` applies the previews bottom-up, one per line. Verification
  re-parses the edited tree, compares finding fingerprints and parse errors, and the branch is deleted on failure.
