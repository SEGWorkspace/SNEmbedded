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
