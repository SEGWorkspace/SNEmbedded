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
5. On **Analyze**, runs 54 safety rules (out-of-bounds access within and across functions, copy overflow and
   overlap, NULL / use-after-free / double free, loop counter overflow, ISR and multicore data races, integer
   overflow, timing, AUTOSAR interface mismatches, a MISRA C:2012 subset…) and writes a **hardening plan** and a
   **MISRA compliance summary** mapped to MISRA C:2012, CERT C and ISO 26262-6.
6. Shows everything in a **white, grey, red and black** desktop app and a self-contained **HTML report**, with
   PDF, SARIF, CSV, JSON, SQLite, Markdown and patch exports for CI and your own tools.

New in 1.1: exact memory from the linked `.elf` / `.map`, RTOS tasks and cores (FreeRTOS, OSEK `.oil`,
`proanaly_os.json`), timing hints, ARXML checks, baselines and trends, fix previews, CI templates, PDF export and an
optional AI review with Claude.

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

CI templates for GitHub Actions (SARIF upload, job summary, PR comment, cached baseline), Jenkins and GitLab are in
`ci/`.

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
  context, and blocking calls (`printf`, `malloc`, delays, flash writes) from ISRs. It ranks code; it is not a WCET
  tool.

### AUTOSAR ARXML

Every `*.arxml` in the project is read (software components, P/R ports, sender-receiver interfaces, data types,
runnables). **ARX-01** flags `Rte_Write_/Rte_Read_` calls whose data size differs from the ARXML type, **ARX-02**
writes through R-ports, reads through P-ports and unknown ports, and **ARX-03** runnables whose symbol has no C
function.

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
components), MISRA compliance and the safety measures.

![Tasks and timing](docs/screenshots/report_tasks.png)

## Limits

* ProAnaly finds likely defects; it cannot prove that there are none. Accesses through pointers it cannot resolve
  are counted against the pointer, not the target.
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
  analysis/        rule engine, fix previews and rule packs (mem, interproc, ptr, loops, ints, shared, rtos,
                   timing, structure, arxml, misra)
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
ci/                GitHub Actions, Jenkins and GitLab templates
tests/             pytest suite
docs/DESIGN.md     design notes
```

Run the tests with `pip install -r requirements-dev.txt` and `python -m pytest tests`.
