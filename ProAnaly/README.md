# ProAnaly

ProAnaly is a static analyzer for **embedded and automotive C projects**. Point it at a project folder or a Git
repository and it:

1. **Parses every file** with libclang (real preprocessor, real type sizes for your target CPU).
2. **Maps every symbol**: global, file static, local, local static, parameter, read-only (`const`) and volatile
   variables; functions; macros; loops and statements.
3. **Builds the relations**: who reads, writes, takes the address of, or calls each symbol, plus the call graph
   and the shared-data matrix (including interrupt handlers).
4. **Measures memory** per file and per function: `.data`, `.bss`, `.rodata`, each function's stack frame and the
   worst-case stack path from every entry point and ISR.
5. On **Analyze**, runs 84 safety rules (out-of-bounds access within and across functions, copy overflow and
   overlap, NULL / use-after-free / double free, loop counter overflow, ISR and multicore data races, integer
   overflow, timing, AUTOSAR interface mismatches, untrusted bus data, ASIL interference, CAN and register
   mismatches, error handling, HIS metrics, a MISRA C:2012 subset…) and writes a **hardening plan** and a
   **MISRA compliance summary** mapped to MISRA C:2012, CERT C and ISO 26262-6.
6. Shows everything in a **white, grey, red and black** desktop app and a self-contained **HTML report**, with
   PDF, SARIF, CSV, JSON, SQLite, Markdown and patch exports for CI and your own tools.

New in 1.1: exact memory from the linked `.elf` / `.map`, RTOS tasks and cores (FreeRTOS, OSEK `.oil`,
`proanaly_os.json`), timing hints, ARXML checks, baselines and trends, fix previews, CI templates, PDF export and an
optional AI review with Claude.

New in 1.2: untrusted-input tracking (ISO/SAE 21434), ASIL allocation and freedom-from-interference checks with
MPU partitions from the linker script, change impact between two versions, HIS metrics with duplicate and
unreachable code, struct layout and padding, CAN `.dbc` and CMSIS `.svd` checks, error-handling checks, unit test
skeletons with boundary values, a code view with inline findings, a VS Code extension and requirements
traceability. Try it on `samples/demo_gateway`.

New in 1.3: value range analysis across functions (proves an index in or out of bounds and silences false alarms),
worst-case execution time from the compiled `.elf`, a timeline of tasks and interrupts with response times and
preemption hazards, an ISO 26262 safety case export, and `proanaly fix`, which applies the fix previews on a new Git
branch, re-analyzes and commits only if the findings go away.

![Analysis page](docs/screenshots/app_analysis.png)

## Install and run

Requires Python 3.10 or newer. No LLVM install is needed: the `libclang` wheel bundles Clang.

| | Desktop app | Command line |
|---|---|---|
| Windows | double-click `run_windows.bat` | `run_windows.bat analyze C:\path\to\project -o reports` |
| Linux / macOS | `./run.sh` | `./run.sh analyze path/to/project -o reports` |

The first run creates `.venv` and installs `libclang` and `PySide6`.

### Desktop app

1. **Project** page: pick a folder (or drag it onto the window), or paste a Git URL with an optional access token
   and press **Clone**. Choose the target profile and budgets, then **Load project**.
2. **Overview**, **Symbols**, **Relations** and **Memory** fill straight away.
3. Press the red **Analyze** button (F5). Findings appear on the **Analysis** page, grouped by severity; click one
   to see the source line, the explanation and the fix.
4. **Safety measures** lists the hardening plan. **Report** saves HTML, SARIF, CSV, JSON or SQLite.

### Command line and CI

```bash
python -m proanaly analyze path/to/project -p cortex-m -o reports --fail-on critical
python -m proanaly analyze --git https://github.com/org/repo.git --token-env GIT_TOKEN -o reports
python -m proanaly profiles
```

`--fail-on critical` exits with code 2 when unsuppressed Critical findings exist, so a pipeline can block a merge.
Upload `reports/proanaly.sarif` to GitHub code scanning (or GitLab/Jenkins) to see findings inline on pull requests.

Options: `-D NAME=VALUE` and `-I folder` add defines and include paths, `--stack-budget` overrides the budget,
`--su folder` reads GCC `-fstack-usage` `.su` files so frame sizes are exact instead of estimated, `-v` prints every
finding.

| Option | What it does |
|---|---|
| `--elf image.elf` / `--map image.map` | exact section, variable and code sizes from the linker, shown next to the estimate |
| `--save-baseline b.json` | freeze today's findings and memory |
| `--baseline b.json --fail-on-new high` | mark findings new / existing / fixed and fail only on **new** ones |
| `--history h.json --label <commit>` | append the run to a history file; the report draws the trend |
| `--markdown s.md` | short summary for a pull request comment or CI job summary |
| `--patch fixes.patch` | fix previews as a unified diff for review and `git apply` (sources are never changed) |
| `--pdf report.pdf` | every report page in one PDF (uses Qt WebEngine) |
| `--ai-review 20` | ask Claude to review the 20 most severe findings (see below) |
| `--impact-base HEAD~1` | change impact against a Git revision or a folder with the old version |
| `--asil a.json` / `--ld app.ld` | ASIL allocation and linker script (default: `proanaly_asil.json`, first `*.ld`) |
| `--dbc net.dbc` / `--svd chip.svd` | CAN database and register file (default: every `*.dbc`, first `*.svd`) |
| `--requirements reqs.csv` / `--trace-csv t.csv` | requirement list, and the traceability matrix as CSV |
| `--tests DIR --test-framework unity\|gtest` | unit test skeletons with boundary values |
| `--elf image.elf` (with Capstone installed) | also worst-case execution time per function from the machine code |
| `--safety-case sc.html\|sc.pdf --asil-target ASIL-B --prepared-by NAME` | ISO 26262 software verification report |

CI templates for GitHub Actions (SARIF upload, job summary, PR comment, cached baseline), Jenkins and GitLab are in
`ci/`.

### Auto-fix branches

```bash
python -m proanaly fix path/to/project --dry-run                     # show the diff, change nothing
python -m proanaly fix path/to/project --rules MEM-02,MEM-07          # new local branch with a verified commit
python -m proanaly fix path/to/project --min-severity high --pr org/repo --token-env GITHUB_TOKEN
```

`fix` writes the fix previews into the sources on a new branch (`proanaly/fixes-<time>`, or `--branch`), parses and
analyzes the edited tree again and commits only if at least one finding went away, no new Critical/High finding
appeared and nothing stopped compiling. Otherwise it restores the files and deletes the branch. Your current branch
is never changed. `--push` pushes the branch, `--pr owner/repo` also opens a GitHub pull request (or a GitLab merge
request with `--gitlab-url`) whose description lists every change and the verification result. Files with
uncommitted changes are refused. The desktop app has the same action on the Report page (local commit only).

### Exact memory

Pass the linked image (`--elf`, any ELF32/ELF64 from GCC, Clang, TASKING, GHS or the Renesas toolchain) and/or the
GNU ld `.map` file. ProAnaly reads the ELF section headers and symbol table itself (no binutils needed) and shows
`.text`, `.data`, `.bss` and `.rodata` from the linker, per-variable sizes next to the estimate, code size per
function, and per-file sizes from the map.

### RTOS, multicore and timing

Tasks are found in a `proanaly_os.json` (`{"tasks": [{"name", "entry", "priority", "core", "stack_bytes"}],
"isrs": [...]}`), in OSEK/AUTOSAR `.oil` files, or from FreeRTOS `xTaskCreate*` calls. ProAnaly works out which code
each task reaches and checks:

* **SHR-03** data written by tasks on different cores without a spinlock, or by tasks of different priority
  without a resource / critical section. Lock regions are tracked between the enter and exit calls
  (`GetSpinlock`/`ReleaseSpinlock`, `GetResource`, `xSemaphoreTake`/`Give`, … set in the profile).
* **STR-06** a task's deepest stack path (plus an interrupt frame) larger than its configured stack.
* **TIM-01..03** a statement-count cost model (statements × loop iterations, callees added, `cpu_mhz` and
  `cycles_per_statement` from the profile): interrupts over `isr_budget_us`, loops without a bound in interrupt
  context, and blocking calls (`printf`, `malloc`, delays, flash writes) from ISRs. It ranks code; for real
  worst-case times give the `.elf` (below).

### Worst-case execution time and the schedule timeline

With `--elf` and `pip install capstone`, ProAnaly disassembles every function (ARM Thumb-2, AArch64, x86-64), builds
its control flow graph, finds the loops and takes their bounds from the matching source loops (also for static
functions the compiler inlined). The longest path, with loops multiplied out and callees added, gives worst-case
cycles from a Cortex-M4 cycle table plus `flash_wait_states` from the profile. A loop without a known bound,
an indirect call or recursion is counted once and noted, so those results are lower bounds. TIM-01 then uses the
machine-code time instead of the statement estimate. Caches, pipelines and bus contention are not modelled: add a
margin or measure on target for the final numbers.

Give periods in `proanaly_os.json` to get the timeline (entries merge with tasks found in the code):

```json
{"tasks": [{"name": "Com", "period_ms": 1, "deadline_us": 500, "wcet_us": 120}],
 "isrs":  [{"name": "ADC_IRQHandler", "period_us": 250, "priority": 1}]}
```

Execution time comes from `wcet_us`, else the machine-code WCET, else the estimate. ProAnaly computes the worst
response time of every task and ISR per core (fixed-priority preemptive response-time analysis), simulates the
schedule over the hyperperiod and reports:

* **TIM-04** a deadline that can be missed, **TIM-05** a core loaded over 100 %,
* **SHR-04** a preemption in which the interrupting task or ISR writes static data the interrupted one is using.

The **Timeline & WCET** report page draws the schedule per core (zoom and scroll), the preemptions (red where they
can corrupt data), the missed deadlines, the response-time tables and the WCET table next to the estimate.

### Value range analysis

Every integer variable gets an interval from its assignments: constants, macros, masks (`& 31u`), modulo, casts,
loop bounds and, for parameters, the arguments of every caller. Each array access is then proven safe, proven out
of bounds (**RNG-01**, Critical) or left undecided. A proven-safe access suppresses heuristic MEM-02/MEM-10/SEC-01
alarms on that line, with the proof as the reason. The ranges and verdicts are on the Metrics page.

### Safety case

`--safety-case sc.html` (or `.pdf`, or **Save safety case…** in the app) writes an ISO 26262 software verification
report from the run: document control with the tool version, configuration hash and Git revision; the clauses of
ISO 26262-6/-8 and ISO/SAE 21434 each check group supports and its result; ASIL allocation, freedom from
interference and memory partitions; traceability; results per check group; open Critical/High findings in full;
reviewed deviations; MISRA compliance; memory, stack, WCET and schedulability; value range proofs; change impact;
tool confidence (TCL per ISO 26262-8 clause 11, not qualified) and a sign-off table, plus SHA-256 hashes of every
analyzed file.

### AUTOSAR ARXML

Every `*.arxml` in the project is read (software components, P/R ports, sender-receiver interfaces, data types,
runnables). **ARX-01** flags `Rte_Write_/Rte_Read_` calls whose data size differs from the ARXML type, **ARX-02**
writes through R-ports, reads through P-ports and unknown ports, and **ARX-03** runnables whose symbol has no C
function.

### Safety architecture: ASIL, interference and untrusted input

* **ASIL allocation** comes from `proanaly_asil.json` (`{"default": "QM", "modules": {"src/brake/*": "D"},
  "partitions": {"D": "RAM_ASIL_D"}, "allowed_calls": ["Det_ReportError"]}`) or from `@asil D` comments (above a
  function, or at the top of a file). **FFI-01** flags lower-ASIL code that writes higher-ASIL data, **FFI-02**
  higher-ASIL code that calls lower-ASIL code, **FFI-03** the address of higher-ASIL data handed to lower-ASIL code,
  and **FFI-04** data the linker places outside its ASIL's MPU region (from the ELF address, or from the
  `SECTIONS` rules of the linker script when there is no ELF).
* **Untrusted input**: parameters of receive callbacks (`*_RxIndication`, `Dcm_*Request*`, profile
  `taint_entries`) and outputs of receive calls (`Com_ReceiveSignal`, `recv`…, profile `taint_sources`) are
  tracked through assignments and calls. **SEC-01/02/03** flag such data used as an array index, a copy length
  or a loop bound without a range check.
* **CAN and registers**: `Com_ReceiveSignal/SendSignal` calls are matched to `.dbc` signals by name or by the
  `ComConf_ComSignal_<Name>` handle (**CAN-01** variable too small, **CAN-02** sign mismatch); register accesses
  through constant addresses are matched to the `.svd` file (**SVD-01..05**: write to read-only, read of
  write-only, no register at that address, missing `volatile`, wrong width).
* **Traceability**: requirement ids in comments (`@req SWR-GW-001`, profile `req_pattern`) are linked to
  functions; with `requirements.csv` (id, title, asil) ProAnaly also reports requirements without code
  (**TRC-02**), ASIL functions without a requirement (**TRC-01**) and requirements implemented below their ASIL
  (**TRC-03**). The **ASIL & trace** page shows the allocation, calls across ASIL levels, partitions, untrusted
  data, the traceability matrix and the CAN database.

### Change impact, metrics and tests

* **Change impact** (`--impact-base HEAD~1` or a folder): changed, added and removed functions and data, every
  caller up the call graph, readers of changed data, the tasks and ISRs to re-test and the findings that are new
  or fixed in the changed code.
* **Metrics**: HIS metrics per function (STCYC, CALLING, CALLS, PARAM, STMT, LEVEL, RETURN, GOTO, limits in the
  profile field `his_limits`) with a radar chart, comment density per file, duplicate code and struct layouts
  with their padding and the field order that removes it.
* **Unit tests**: one Unity or GoogleTest file per source file with boundary values per parameter (type limits,
  last valid and first invalid index, largest untrusted value, NULL). Each test ends with a placeholder for the
  expected result from the requirement.

### VS Code

`vscode/` holds a small extension: **ProAnaly: Analyze workspace** runs the analyzer, shows every finding as a
diagnostic and offers the fix previews as quick fixes. Copy the folder to `~/.vscode/extensions/proanaly` (or
package it with `vsce package`) and set `proanaly.python` / `proanaly.toolPath` in the settings.

### Optional AI review with Claude

Off unless you turn it on (`--ai-review N` or the checkbox on the Project page). ProAnaly then sends each of the N
most severe findings with about 30 lines of code around it (never the whole project) to the Anthropic API and
shows Claude's verdict (confirmed, likely false positive, undecided), a short explanation and a suggested fix on the
finding. Install `pip install -r requirements-ai.txt` and sign in with `ant auth login` or set `ANTHROPIC_API_KEY`.
The default model is `claude-opus-5-5` (profile field `ai_model`). Do not enable it for code that must not leave
your network.

## Target profiles

| Profile | Target | Notes |
|---|---|---|
| `cortex-m` | ARM Cortex-M, `thumbv7em-none-eabi` | 8-byte frame overhead, 32-byte exception frame |
| `tricore` | Infineon AURIX TriCore | 32-bit layout; CSA call frames, so no frame overhead |
| `rh850` | Renesas RH850 | 32-bit layout |
| `x86_64` | Host builds and unit tests | 64-bit pointers |

Profiles are JSON files in `profiles/`; copy one to set your own budgets, defines, include paths, ISR name patterns
(e.g. `*_IRQHandler`, `*_Isr`), entry points and critical-section functions (e.g. `SuspendAllInterrupts`,
`SchM_Enter_*`). If the project has `compile_commands.json`, its include paths and defines are used automatically.
Every folder that holds headers is added to the include path, and AUTOSAR `Std_Types.h`, `Platform_Types.h` and
`Compiler.h` plus the C standard headers have built-in stand-ins, so a project parses even without its toolchain.

## Safety rules

| Rule | Check | Default severity |
|---|---|---|
| MEM-01 | Array index out of bounds (constant index) | Critical |
| MEM-02 | Loop drives index past array end | Critical |
| MEM-03 | Copy or fill larger than destination (`memcpy`, `memset`, `strncpy`…) | Critical |
| MEM-04 | Overlapping source and destination | High |
| MEM-05 | Pointer arithmetic leaves the object | High |
| MEM-06 | Address of a local escapes (returned or stored) | Critical |
| MEM-07 | Local read before it is written | High |
| MEM-08 | Dynamic memory used | Medium |
| LOOP-01 | Counter type too small for its bound (`uint8_t i < 300`) | Critical |
| LOOP-02 | Counter changed inside the loop body | High |
| LOOP-03 | Nested loops share a counter | High |
| LOOP-04 | Unsigned counter can never fail its test (`u >= 0u`) | Critical |
| LOOP-05 | Loop with no provable bound | Medium |
| LOOP-06 | Floating-point loop counter | Medium |
| INT-01 | Overflow or value lost in conversion | High |
| INT-02 | Shift by negative or by type width or more | High |
| INT-03 | Division or modulo by zero | High |
| SHR-01 | Data shared by ISR and task without protection | Critical |
| SHR-02 | Variable written from several modules | Medium |
| STR-01 | Recursion | High |
| STR-02 | Stack or RAM over budget | Critical |
| STR-03 | Function too complex | Medium |
| STR-04 | `goto`, `switch` without `default`, missing braces | Low |
| STR-05 | Scope and constness can be tighter, unused symbols | Low |
| STR-06 | Task stack larger than its configured size | Critical |
| MEM-09 | Caller passes an index or length that overruns an array in the callee | Critical |
| MEM-10 | Index from a caller used without range check | Medium / High |
| PTR-01 | Allocation result used without NULL check | High |
| PTR-02 | Pointer parameter dereferenced without NULL check | Low |
| PTR-03 | Pointer used after `free` | Critical |
| PTR-04 | Memory freed twice | Critical |
| SHR-03 | Data shared between tasks or cores without protection | High / Medium |
| TIM-01 | Estimated run time over budget (ISR or task) | High |
| TIM-02 | Loop without a known bound in interrupt context | High |
| TIM-03 | Slow or blocking call in interrupt context | Medium |
| ARX-01..03 | RTE data size, port direction, missing runnable (ARXML) | High |
| SEC-01 | Untrusted value used as array index without a range check | Critical |
| SEC-02 | Untrusted length used for a copy without a check | Critical |
| SEC-03 | Loop count taken from untrusted data | High |
| FFI-01 | Lower-ASIL code writes higher-ASIL data | Critical |
| FFI-02 | Higher-ASIL code calls lower-ASIL code | High |
| FFI-03 | Address of higher-ASIL data passed to lower-ASIL code | High |
| FFI-04 | Data placed outside its ASIL memory partition | High |
| CAN-01 | Variable too small for the CAN signal (DBC) | Critical / High |
| CAN-02 | Signal sign does not match the variable | Medium |
| SVD-01..05 | Register write to read-only, read of write-only, unknown address, no `volatile`, wrong width | High / Medium / Low |
| ERR-01 | Error status (`Std_ReturnType`…) thrown away | Medium / Low |
| ERR-02 | Error status stored but never checked | Medium |
| ERR-03 | `E_NOT_OK` returned without a DET / DEM report | Low |
| STR-07 | Unreachable code | Medium |
| STR-09 | Struct wastes memory on padding | Low / Medium |
| STR-10 | Struct copied to or from a byte buffer (padding, byte order) | Low |
| HIS-01 / HIS-02 | Function outside the HIS limits / too few comments | Low / Info |
| DUP-01 | Duplicate code | Low |
| TRC-01..03 | ASIL function without requirement, requirement without code, requirement below its ASIL | Low / Medium / High |
| RNG-01 | Value range analysis proves an out-of-bounds index | Critical |
| TIM-04 | Deadline can be missed (response-time analysis) | High |
| TIM-05 | Core overloaded (utilization over 100 %) | Critical |
| SHR-04 | Preemption can corrupt shared data (schedule simulation) | High |
| MSR-* | MISRA C:2012 Rules 2.7, 10.4, 11.3, 11.4, 11.5, 11.8, 13.5, 14.4, 15.5, 15.7, 16.3, 17.1, 17.7, 19.2, 21.6 and Directive 4.9 | Low / Medium |

The **Compliance** page lists every MISRA C:2012 guideline ProAnaly checks with its category (Mandatory, Required,
Advisory), violations, recorded deviations (suppressions with their reasons) and status. Mandatory guidelines
cannot be deviated.

**Fix previews**: for mechanical fixes (`<=` to `<` in an overrunning loop, `volatile` on ISR-shared data including
the header `extern`, initialising a local, `const` / `static` on a declaration, `(void)` on an ignored result,
`p = NULL` after `free`) the finding shows the changed line. Export them all as one patch from the Report page or
with `--patch`.

Each finding has a severity, a confidence (High, Medium, Low), the source line, an explanation and a fix. Results in
files with parse errors are marked less certain. To accept a finding after review, add its key with a reason to
`.proanaly-suppress.json` in the project root (`{"RULE|file|line|symbol": "reason"}`); it stays in the report,
marked suppressed.

## Report

![Report overview](docs/screenshots/report_overview.png)

The HTML report has the same views as the app: overview with a findings heatmap, baseline comparison and trend,
findings with code, fix previews and AI verdicts, memory (per-file bars, estimated vs. linker sizes, object treemap,
budget bars, worst-case stack path), relations (variable access graph, function graph, shared-data matrix, call
graph with ISRs in red), symbol tables, tasks and timing (tasks, cores, stacks, run-time estimate, AUTOSAR
components), ASIL & trace (allocation, cross-ASIL calls, partitions, untrusted data, traceability, CAN database),
metrics (HIS radar, duplicates, struct layouts, value range proofs), change impact, timeline & WCET (schedule per
core, response times, preemption hazards, machine-code WCET), a code view with inline findings and links from
names to the relation graph, MISRA compliance and the safety measures.

![ASIL and traceability](docs/screenshots/report_asil.png)

![Code view](docs/screenshots/report_code.png)

![Tasks and timing](docs/screenshots/report_tasks.png)

![Timeline and WCET](docs/screenshots/report_timeline.png)

![WCET from the machine code](docs/screenshots/report_wcet.png)

## Large projects

Folders are searched recursively, so any depth of subfolders works; every folder that holds a header becomes an
include path. Source files are parsed in parallel (up to 8 processes). Measured on a generated project with 1,000
`.c` and 1,000 `.h` files in 1,000 nested folders (144,000 lines, 12,000 functions, 4 CPU cores): parsing 11 s,
analysis 6 s, HTML report 1 s, about 560 MB of memory, every report page opens in under 5 s. Try your own scale with
`python tools/gen_large_project.py /tmp/p1000 1000`.

* Give a `compile_commands.json` (in the project root or `build/`) when two headers share a name in different
  folders or files need their own defines; without it every file sees every header folder in path order.
* Folders named `build`, `out`, `dist`, `.git`, `node_modules` and similar are skipped as build output.
* Only `.c` and `.h` files are read (C, not C++).

## Limits

* ProAnaly finds likely defects; it cannot prove that there are none. Accesses through pointers it cannot resolve
  are counted against the pointer, not the target.
* When a function is defined in several files (variants, stubs), every copy is analyzed. A call goes to the copy
  whose folder is closest to the caller, or to each of them when they are equally close.
* Stack sizes are estimates unless `.su` files are given; calls through function pointers and recursion are
  flagged as unknown depth.
* It is not a qualified tool under ISO 26262-8. Use it for reviews and CI alongside a qualified MISRA checker.
* Rule numbers from MISRA C:2012 and CERT C are cited for reference only; their text is not reproduced.

## Project layout

```
proanaly/
  loader.py        folder / Git intake, compile_commands.json
  frontend/        libclang parser, fallback headers
  model.py         entities and relations, JSON and SQLite output
  project.py       parallel parse + merge pipeline
  memory.py        sections, stack frames, worst-case stack, .su import
  binfile.py       ELF symbol table and GNU ld .map reader (exact memory)
  rtos.py          tasks, cores and ISRs from proanaly_os.json, .oil files and FreeRTOS calls
  timing.py        statement-count cost model
  arxml.py         AUTOSAR ARXML reader
  taint.py         untrusted-input tracking
  asil.py          ASIL allocation, linker script MEMORY / SECTIONS reader
  busdb.py         CAN .dbc and CMSIS .svd readers
  metrics.py       HIS metrics, duplicate code, struct layout
  trace.py         requirement tags, requirement list, traceability matrix
  impact.py        change impact against a folder or Git revision
  ranges.py        interval value analysis and array access proofs
  wcet.py          ELF disassembly (Capstone), control flow graph, worst-case cycles
  schedule.py      response-time analysis and schedule simulation per core
  safety_case.py   ISO 26262 safety case document
  autofix.py       fix branches: apply, verify, commit, push, pull request
  testgen.py       Unity / GoogleTest skeletons with boundary values
  analysis/        rule engine, fix previews and rule packs (mem, interproc, ptr, loops, ints, shared, rtos,
                   timing, structure, arxml, misra, security, ffi, bus, errors, quality, trace)
  compliance.py    MISRA C:2012 compliance summary
  baseline.py      baselines, new / fixed findings, history
  patches.py       fix previews as a unified diff
  ai_review.py     optional review of findings with Claude
  recommend.py     hardening plan
  report/          HTML report, PDF, SARIF, CSV, Markdown
  gui/             PySide6 app and theme
profiles/          target profiles
samples/demo_ecu/  small ECU project with planted defects (plus an AUTOSAR component and its ARXML)
samples/demo_multicore/  two-core FreeRTOS-style project: races, task stack, ISR timing
samples/demo_gateway/    CAN gateway with ASIL D / B / QM parts, linker script, DBC, SVD and requirements
vscode/            VS Code extension (diagnostics and quick fixes from SARIF)
ci/                GitHub Actions, Jenkins and GitLab templates
tests/             pytest suite
docs/DESIGN.md     design notes
```

Run the tests with `pip install -r requirements-dev.txt` and `python -m pytest tests`.
