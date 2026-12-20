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
5. On **Analyze**, runs 24 safety rules (out-of-bounds access, copy overflow and overlap, loop counter overflow and
   overlap, ISR data races, integer overflow, recursion, stack budget…) and writes a **hardening plan** mapped to
   MISRA C:2012, CERT C and ISO 26262-6.
6. Shows everything in a **white, grey, red and black** desktop app and a self-contained **HTML report**, with
   SARIF, CSV, JSON and SQLite exports for CI and your own tools.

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

Each finding has a severity, a confidence (High, Medium, Low), the source line, an explanation and a fix. Results in
files with parse errors are marked less certain. To accept a finding after review, add its key with a reason to
`.proanaly-suppress.json` in the project root (`{"RULE|file|line|symbol": "reason"}`); it stays in the report,
marked suppressed.

## Report

![Report overview](docs/screenshots/report_overview.png)

The HTML report has the same six views as the app: overview with a findings heatmap, findings with code, memory
(per-file bars, object treemap, budget bars, worst-case stack path), relations (variable access graph, function
graph, shared-data matrix, call graph with ISRs in red), symbol tables and the safety measures.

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
  memory.py        sections, stack frames, worst-case stack, .su and .map import
  analysis/        rule engine and rule packs (mem, loops, ints, shared, structure)
  recommend.py     hardening plan
  report/          HTML report, SARIF, CSV
  gui/             PySide6 app and theme
profiles/          target profiles
samples/demo_ecu/  small ECU project with planted defects
tests/             pytest suite
docs/DESIGN.md     design notes
```

Run the tests with `pip install -r requirements-dev.txt` and `python -m pytest tests`.
