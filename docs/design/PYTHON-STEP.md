# Design: a Python step in pipelines (A6)

Status: built in v1 after the security review; table mode added in W1 (§9). Written 2026-12-08 on main 845911b3 (design 2ec3dea2) and revised to match
the build after the review's rulings and required changes. Code: `pipeline_python.py` (service side), `python_runner.py`
(child process), `tests/test_pipeline_python.py`.

A builder writes `def process(rows): ... return rows` and it runs over one step's input table. What makes it worth
having here, and not in a notebook: its output passes the same checks as any step's (types, the don't-send mark, two-person
confirmation), the run record holds the step's hash, a changed step or runtime sends the pipeline back to "needs another
look", and a timeout or failure fails the run with the previous output untouched.

## 0. What the code did before (grounding)

- A pipeline is plain data compiled to SQL and run in SQLite temp tables (`pipelines.py`); time is bounded by SQLite's
  progress handler (`deadline`, `RUN_SECONDS = 20`), output by `OUTPUT_CAP = 200_000` rows per run.
- The AI step (`pipeline_llm.py`) was the one step whose values come from outside SQL, and is the template: declared new
  columns, marks inherited through `carry`, answers joined back by `rowid`.
- `run_now` writes outputs only after every step and output check passed, in one transaction; any `ValueError` records the
  run as failed and writes nothing.
- Preview and the confirmation's dry run execute steps too, so unconfirmed code runs while editing. **Two-person
  confirmation is a correctness control, not a security control**: the sandbox must hold against any builder's code.

## 1. Threat model

| Actor | Trusted to | Not trusted to |
|---|---|---|
| Builder (author) | Shape data in pipelines they may see | Reach the host, the data dir (`workspace.sqlite`, `sources.key`), env secrets (the model key), the network (incl. 127.0.0.1:8767 and Caddy, which share a namespace on the demo), other processes |
| Input data | Nothing | Anything: cells may be crafted to trip the author's code. The author's script is the parser of hostile data |
| Guest output | Nothing | Its stdout and stderr are hostile text: parsed under caps, never put into messages, logs or model prompts |
| Confirmer | Judge what the code does to the data | Vouch for its safety |
| Tokens, agents, the AI assistant | Nothing here | Write, change, draft, explain the code of, or run a Python step (§5) |

Out of scope: a malicious admin; a compromised host; side channels across tenants of the cloud provider.

## 2. Isolation

Measured on the demo host (2026-12-08): Docker with runc only, cgroup v2, seccomp and AppArmor on; inside the container
uid 10001, no capabilities, `unshare` fails with EPERM, no memory limit, Python 3.11. Namespaces, bwrap and nsjail are
therefore out; restricted builtins or AST filtering are not a sandbox and are never used.

**Chosen: CPython built for WASI (stdlib only), executed by the `wasmtime` Python package, in a fresh child process per
step run.** Inside the guest no syscall exists except the WASI imports granted:

- stdin: the rows (a file the service wrote in the job dir); stdout: through `stdout_custom`, a callback that counts bytes
  and stops at the output cap; stderr: through `stderr_custom` into a 4 KiB tail. No `inherit_*` call is made, so nothing of
  the runner's environment, argv, stdio or files is passed. `set_wasi_http` is never called.
- Two preopens, both `fs_mutable=False` (and the job files chmod 0400/0500): `/lib` (the pinned stdlib) and `/code`
  (bootstrap, `step.py`, `columns.json`). A symlink placed inside `/code` pointing outside is not followed (tested).
- No environment, no sockets, no threads (`wasm_threads=False`, `shared_memory=False`), clocks and random only.
- Fuel for CPU, an epoch deadline for wall time (a timer thread increments the epoch), `Store.set_limits` for memory
  (256 MiB, one instance, one memory, four tables).

Second layer, the runner process (`python -I python_runner.py`, `env={}`, `close_fds`, `start_new_session`, cwd the job
dir). The runner applies its own limits before it imports wasmtime: `RLIMIT_AS` 1536 MiB (Linux; macOS does not enforce
it and the record says so), `RLIMIT_CPU` = CPU limit + 20 s, `RLIMIT_FSIZE` 0, `RLIMIT_CORE` 0, `RLIMIT_NOFILE` 64, and
`oom_score_adj` 1000 on Linux so the kernel kills the runner before the service. `memory_init_cow` is off because its memfd
conflicts with `RLIMIT_FSIZE = 0`; `memory_reservation` equals the guest cap with no growth reservation and a 64 KiB guard,
which is what lets `RLIMIT_AS` stay at 1.5 GiB (512 and 768 MiB failed, 1024 worked).

**The compiled module: once per boot** (the security review's rule: load only a file this service wrote at this boot,
after a hash check). On first use, or at start when a workspace has Python steps on (`warm_up`, in the background), the
service has `python.wasm` compiled by `python_runner.py --compile` in a child of its own: `env={}`, its own limits
(`RLIMIT_CPU` 120 s, `RLIMIT_AS` 4 GiB on Linux, `RLIMIT_FSIZE` 512 MiB, no core file, `oom_score_adj` 1000), the wasm's
sha256 checked on the bytes it compiles, one line in the service log. The module goes to `module.cwasm` (0600, created with
`O_EXCL`) in a fresh `boot-<pid>-<start>-<random>` directory made with `mkdtemp` (0700; `<start>` is a hash of when this process started,
as the kernel keeps it) under `~/.cache/ontopoc/python-wasi-compiled`
(`ONTOPOC_PYTHON_COMPILED` to move it). That folder must be the service user's own and 0700, and no folder above it may be
writable by a group or other users, so `/tmp` and other shared places are refused (`shared_place`). A boot removes only
directories whose service is gone: the pid is not alive, or it is alive but started at another time (a reused pid). Another
live service of the same user keeps its directory, and no boot ever uses another's. The service hashes the file once and keeps the sha256, the directory's
device and inode, and its path in memory only. Before each run it checks that the directory is the one it made (same
identity), its own and 0700, and that the file is its own, 0600, a plain file with one link. The runner gets the path in
`limits.json` and the hash on its stdin (the hash is never written to disk), reads the file without following a link, checks the hash, and only then deserializes, before it
imports anything else. A failed compile, a missing file, another directory, loose permissions or another hash fails that run
with outcome `bad_module` and a `module_problem` code (`compile`, `missing`, `not_this_boot`, `permissions`,
`shared_place`, `link`, `hash`, `deserialize`), and starts no runner. Nothing falls back to compiling inside the step's limits.
The module is forgotten (its own directory removed), so the next run compiles again into a new directory. At exit the
directory is removed (`atexit`; a killed process leaves it for a later boot to remove, once that pid is gone or reused). Both modes build the engine with
one `configure()`, so the module always matches the engine that loads it.

**Pinned artefacts** (ruling 2): `brettcannon/cpython-wasi-build` v3.15.2 (`python-3.15.2-wasi_sdk-33.zip`, sha256
`b8a63559…6888`); inside it `python.wasm` `dd076791…f636` and a tree hash of `lib/` `61183b27…b1f1`. They are downloaded
(or copied from a given zip) by `python -m ontology_poc_generator.pipeline_python install` into
`~/.cache/ontopoc/python-wasi` or `$ONTOPOC_PYTHON_RUNTIME`, outside git, extracted only as `python.wasm`, `LICENSE` and
`lib/` (no links, no paths outside), and checked again at every use. `wasmtime==48.0.0` (the 48.x LTS line) is an optional
extra, installed with `pip install --require-hashes -r requirements/python-step.txt` (wheels for macOS arm64, Linux x86_64,
Linux aarch64; no source archive).

**Available only when** the server is not the demo, the installed wasmtime is exactly the pinned version, the runtime files
match their hashes, and a self-test in the real sandbox finds every probe blocked (network, files, env, processes, writes,
ctypes). The self-test runs once per process; the hash checks run on every call. Otherwise every Python step is
**unavailable**: saving works, preview, dry run and run refuse with the reason. There is no weaker mode, no switch to force
it and no plain-subprocess path.

## 3. Data path in and out

```json
{"id": "py", "type": "python", "from": "clean", "mode": "map", "reads": ["order_no", "note"],
 "code": "def process(rows):\n    ...", "columns": [{"name": "model", "type": "text"}, {"name": "qty", "type": "integer"}]}
```

- `map` (ruling 4), and since W1 `table` (§9). In `map` only the columns in `reads` go in; never hidden lineage columns or `rowid`. Types of new columns:
  text, integer, decimal, boolean, date, datetime.
- **In**: one JSON object per row in a stdin file, capped at 64 MiB before the runner starts. Our bootstrap reads it, calls
  `process`, redirects `sys.stdout` to stderr while user code runs, and writes one line per row holding exactly the
  declared columns.
- **Out, parsed by the service line by line** (required change 2): each line at most 1 MiB, read with a bounded
  `readline`; one JSON object of scalars only (a nested value is refused); duplicate keys refused (`object_pairs_hook`);
  integers at most 18 digits (`parse_int`); floats finite only (`parse_float`, so `1e400` is refused, not `inf`);
  `NaN`/`Infinity` refused (`parse_constant`); `RecursionError` and `MemoryError` become a `ValueError`; keys exactly the
  declared columns; each value fits its type; text at most 100,000 characters and encodable as UTF-8 (a JSON-escaped lone
  surrogate is `not text`; a NUL is kept, as every other step keeps it). Any error while writing the rows becomes a fixed
  message and a `bad_output` record, never the exception's words.
- **Output checks**: in a pipeline with a Python step, a repeated output key and keys that become one once stored are
  refused by counts only; the values are not quoted in the run error or the log (other pipelines keep naming them). Rows are inserted in batches of 1,000
  beside the input `rowid`; nothing is held in memory as a whole. A wrong row count fails the run.
- **Marks**: every new column inherits `carry(*reads)`, so `unsent`, `ai` and `rep` follow as for the AI step.

## 4. Limits (measured)

| Limit | Value | Enforced by |
|---|---|---|
| Wall time per step | 10 s (preview the same) | Epoch deadline; the service also kills the process group at 10 s + 20 s grace |
| CPU | 5 s of guest work = 5 × the machine's fuel rate (aarch64 2.3e10, x86_64 2.5e9, other 2.5e9) | Fuel trap; `RLIMIT_CPU` 25 s on the runner |
| Guest memory | 256 MiB | Store limits → `MemoryError` (exit 3) or trap |
| Runner address space | 1536 MiB (Linux) | `RLIMIT_AS`; `oom_score_adj` 1000 |
| Output | 64 MiB, a line ≤ 1 MiB, ≤ 200,000 rows | `stdout_custom` counter; bounded readline |
| Code, steps, reads, columns | 20,000 characters; 5 steps; 50 reads; 20 columns | Definition check |
| Concurrency | one Python step at a time per service | Semaphore |
| Per run | 30 s of Python time in total | Run budget in the context; time spent is given back to the SQLite lease |

Fuel rate: measured 2.3e10 fuel/s on Linux aarch64 (a VM on the Mac), about 2e10/s on the Mac. Interpreter start and
compile: 0.6–0.7 s on the Mac, about 1.9 s in that VM.

x86_64, measured 2026-12-08 on the demo VM (GCE e2-small, 2 vCPUs, `lscpu`: Intel(R) Xeon(R) CPU @ 2.20GHz, family 6
model 79, Broadwell; Ubuntu 24.04) in a throwaway `/tmp` venv beside the demo, with the pinned wheel (sha256 checked against
`requirements/python-step.txt`) and runtime (`pipeline_python install`), the job written by `_write_job` and run by
`python_runner.main` itself. Two measurement-only changes: higher fuel, wall and runner-CPU limits so a 2 s workload is not
stopped, and the module compiled once with the runner's exact `Config` and deserialized per run (so the VM was not loaded
by a compile per run). Guest CPU is the thread CPU time of `_start`; the host's steal ticks over all 20 runs: 1.

| Guest workload (5 runs each, about 1.9 s of guest CPU) | Fuel per CPU second, min / median / max |
|---|---|
| Pure loop (`s += i`, 4M) | 2.55e9 / 2.59e9 / 2.62e9 |
| String work (format, repeat, upper, replace, split, join; 300k) | 2.63e9 / 2.76e9 / 2.77e9 |
| Dict work (get, set, pop over 5,000 string keys; 800k) | 2.73e9 / 2.82e9 / 2.87e9 |
| All three, start-up taken off | 2.55e9 / 2.74e9 / 2.87e9 |
| All three, whole `_start` (start-up included) | 2.51e9 / 2.66e9 / 2.76e9 |

Interpreter start-up: 1.113e9 fuel (range 1.1126e9–1.1136e9, the same on the Mac) and 0.47 s of CPU. So x86_64 here is
about 8× below the aarch64 rate: with one rate of 2.3e10 the 5 s limit would have been about 42 s of CPU on this host. The
rate is chosen per `platform.machine()` (`FUEL_RATES`): x86_64 takes 2.5e9, below every x86_64 run; an architecture not
measured takes the lowest rate. A faster x86_64 CPU gets a CPU limit shorter than 5 s, never longer. The same harness on
the Mac (while other work ran) gave 1.4e10–1.7e10.

Compile on this host, before the cache: 14.5 s of wall time and, run by the runner itself on every run, 28–33 s of process
CPU per run (parallel compilation on 2 vCPUs), more than `RLIMIT_CPU` 25 s. From those numbers, not tried with the real
limits: every run on an e2-small would have been stopped while compiling. That burst of compiles also used up the shared
core (one 1.2 s dict run took 5.5 s right after them). Hence the once-per-boot module above.

Compiler settings, compared on the same host (python.wasm compiled in a child; then 2 runs each of a 3M loop and a 250k
string workload; fuel per CPU second with start-up taken off):

| Setting | Compile wall / CPU | Module | Start-up CPU | Loop, string fuel/s |
|---|---|---|---|---|
| Cranelift `speed`, parallel (the default) | 14.1 s / 27.2 s | 25.0 MB | 0.48 s | 3.05e9, 2.73e9 |
| Cranelift `none`, parallel | 11.4 s / 21.9 s | 27.2 MB | 0.51 s | 2.85e9, 2.59e9 |
| **Cranelift `speed`, one thread (chosen)** | 17.5 s / 17.6 s | 25.0 MB, the same bytes | 0.48 s | 3.07e9, 2.72e9 |
| Winch (only through the C API; `Config.strategy` in wasmtime-py 48 has no name for it) | 2.5 s / 4.7 s | 40.9 MB | 0.82 s | 1.70e9, 1.57e9 |

On the Mac: `speed` parallel 0.66 s / 5.3 s, one thread 3.5 s / 3.5 s, `none` 0.51 s / 4.1 s, Winch 0.15 s / 0.9 s
(running 3.3× slower). With the module compiled once per boot, compile time is paid once and guest speed is paid on every
run. So the chosen setting is Cranelift `speed`, the code the fuel rates were measured on. It compiles on one thread
(`COMPILER` in `python_runner.py`): the same bytes for 35% less CPU, and the other vCPU stays free for the service during
the compile. `none` saves a fifth of the compile but runs 6% slower. Winch compiles 6× faster but runs at about half the
speed, would need its own fuel rates (it also counts start-up fuel differently: 1.082e9 against 1.112e9), and is not
offered by the pinned Python API.

The real flow on the same host, 2026-12-08 (`availability()`, then `_sandbox_run` under the real limits; the only change
for the measurement was letting the compiled folder sit in the `/tmp` work directory): the first `availability()` took
19.5 s (compile 17.9 s wall, 17.5 s CPU, under the 120 s limit; then the self-test). Warm steps over 100 rows: a trivial
step 0.82 s wall and 0.81 s runner CPU (3 runs, 0.816–0.818 s), against 10 s wall and 25 s `RLIMIT_CPU`. A 2M loop took
1.62 s. `while True` stopped at the fuel limit (`cpu`, 1.25e10 fuel) after 4.2 s of runner wall: a tight loop burns fuel
faster than the measured workloads, so it stops before 5 s, never after.
The demo container gets `mem_limit: 1500m` as defence in depth (ruling 3); store limits stay the primary cap.

## 5. Who may write and run it

- **Switch**: off by default; an admin at the page turns it on in Settings (`python_steps` in `/api/settings`, logged as
  `setting:python_steps`). A token cannot switch it. **The demo never runs it** (`set_server_off` at start).
- **Write**: a builder at the page. The token rule compares the whole Python step (`id`, `from`, `mode`, `reads`,
  `columns`, `code`) before and after: a token or agent that creates, changes or removes one is refused with 403. AI
  drafts (`pipeline_assist`) never propose one.
- **Run**: a person at the page (preview, dry run, run) and schedules (which run as their maker). A token never runs one,
  not even one a builder wrote, and a run with no user at all is refused: the gate fails closed before anything starts.
- **Explain**: `explain_steps` sends the step's settings (that it is Python, what it reads and writes) and never its code.
- **Confirm**: the existing two-person rule; the confirm screen shows the code line by line.

## 6. Run record, provenance, drift

One `step_sha256` (required change 5) over the code, the bootstrap, `python.wasm`, the stdlib tree, the wasmtime version,
the limits, `mode`, `reads` and `columns`. Confirmation anchors it per step; at service start and before every run and
scheduled run `python_drift` compares the anchors with the current hashes and sends a drifted confirmed pipeline to
"needs another look" (cause: definition). So a new Python, wasmtime or limit sends outputs back without an edit.

Per Python node in `nodes_json` (also for failed runs, where it is the one node kept):
`step_sha256`, `code_sha256`, `mode`, `reads` (a table step: `inputs` and `table_limits`), `columns`, `runtime` (kind, python, wasm and stdlib hashes, wasmtime,
bootstrap hash), `limits`, `outcome` (ok, error, memory, cpu, timeout, output, bad_output, bad_runtime, bad_module with its `module_problem`, killed, input),
`exit`, `fuel_used`, `wall_ms`, `stdout_bytes`, `limits_applied`, `rows_in`, `rows_out` (a table step also `rows_in_by_input`), `stderr_tail`.

**Guest text stays in the record** (required change 3): the run's error, `log_line`, server logs and anything sent to a
model hold only fixed messages chosen by outcome; `stderr_tail` (4 KiB) is kept in the record and in a failed preview's
409 body, and the page shows it as React text in a `<pre>` (no HTML is interpreted).

## 7. Tests (`tests/test_pipeline_python.py`)

The sandbox tests run where the pinned wasmtime and runtime are installed and skip with the reason otherwise; parsing,
hashes, the token rule, the explainer and "unavailable" always run. Run on the Mac and in a Linux container.

| Area | Covered |
|---|---|
| Escapes | network (socket, urllib), files (`/etc/passwd`, the data dir, `..` paths, a symlink in `/code` to outside), env, processes (system, subprocess, fork, spawn), threads, ctypes, writes to `/code`, `/lib`, `/`, signals |
| Resources | memory bomb, `while True`, regex backtracking, wall timeout, deep recursion, output flood, an over-long line, wrong row counts |
| Parsing | duplicate keys, nested values, extra or missing keys, `__` keys, NaN, `1e400`, a 23-digit integer, wrong type, a forged line written past the bootstrap |
| Input | hostile cells (100k text, lone surrogate, NUL, U+2028, JSON-looking and SQL-looking text) come back unchanged; two runs share no state |
| Runner | `RLIMIT_AS`, `RLIMIT_FSIZE`, `RLIMIT_CORE`, `oom_score_adj` read back on Linux; `fs_mutable=False` |
| Compiled module | compiled once into a 0700 directory made this boot, file 0600, hash in memory only; a previous boot's directory removed, never used; a second live service on the same folder keeps working (a real second process); a directory whose pid is gone or was reused removed; a directory put in its place, a missing file, loose modes, a second link, another owner, a shared folder above it refused with their codes and no runner started; the runner refuses another hash, a missing file and a link before loading; a changed module fails the run and the next run compiles again; the compile's own CPU limit |
| Service | tokens creating, changing (incl. only `reads`) or removing a step; tokens running one; admin-only switch; unavailable with the reason; demo off; the explainer never sends code; a guest marker never reaches the error, log, server output or model; a failing step keeps the previous output; a changed runtime sends a confirmed pipeline back |

## 8. Decisions taken and what is left

Rulings: stdlib only; pinned published build; demo memory limit as defence in depth; `map` only in v1 (table mode added in W1, §9). Unsent columns may go
in and the mark follows. A runtime change sends outputs back (through `step_sha256`).

Left for later: moving the runner into
a sidecar container (no network, no `/data`) as a further layer; whether pilots need more than 10 s or 256 MiB.

## 9. Table mode (W1, 2026-12-08)

```json
{"id": "py", "type": "python", "mode": "table", "inputs": ["orders", "rates"],
 "code": "def process(tables):\n    ...", "columns": [{"name": "order_no", "type": "text"}, {"name": "total", "type": "decimal"}]}
```

`process(tables)` gets up to 3 whole tables, `{step id: [{column: value}, ...]}`, every column a person sees of each input (never a
hidden lineage column or the `rowid`), each in `rowid` order, and returns one list of rows of any length. Like a union, the step names
its inputs by step id; a dataset is read through an input step, so it is read under the run's access (row rules, hidden datasets) like
every other input. The page's picker takes a step or a dataset, and for a dataset adds that input step in front of the Python step. A
4th input, `from` or `reads` on a table step, or an input written after it is refused at save. Everything in §2 to §6 holds unchanged:
the same runner, preopens, limits, compiled module, gate, token rule, explainer, guest-text rule and run budget. What differs:

- **Framing.** stdin holds one JSON array `[input index, row]` per line, written by the service with `json.dumps`, the inputs one after
  another. A cell is inside a JSON string, so a line break, a `\r`, U+2028 or text shaped like a frame or a header is escaped and cannot
  start a line; the names and row counts are in `/code/inputs.json` (read-only), not on stdin. The table bootstrap reads stdin as bytes,
  split on `\n` only, and stops with an error when the frames are out of order or do not add up to the counts. Tested with such cells
  through the real sandbox, and on the written file.
- **Input caps.** At most 200,000 rows and 64 MiB over all inputs together (`TABLE_LIMITS`), counted while the file is written; past
  either, the step fails with outcome `input` and no runner starts. A value JSON cannot hold, or text that is not UTF-8, fails the same way.
- **Output.** The declared columns are the output table, nothing else. The table bootstrap writes each row as the guest gave it (ASCII
  only; `NaN` kept; a value JSON cannot hold goes out as a list), so the service, not the guest, judges it: the same parser as §3, keys
  exactly the declared columns, each value its declared type. An undeclared, missing or mistyped column, a nested value, `NaN` or a lone
  surrogate is `bad_output`. At most 200,000 rows out; the 200,001st line stops the runner as `bad_output`. Rows are inserted in batches
  of 1,000 into the step's own temporary table.
- **Marks.** Every output column carries `carry()` of every visible column of every input: the rows are new, so any value may come from
  any input. A join side whose hidden column is not in the new table counts as copied (`_facts`), which is the safe reading.
- **Hash.** `step_sha256` adds the input names (in order), the table bootstrap's hash and `TABLE_LIMITS` to the body, for table steps
  only; a map step's body is unchanged key for key, so a confirmed v1 pipeline does not drift. `step_fields` includes `inputs`, so a token
  that changes only a table step's inputs is refused.
- **Record.** `rows_in` (all inputs), `rows_in_by_input` (`{step id: rows}`) and `rows_out`; the node's `rows_in` is one count per input,
  as for a union. The page shows `3 in → 5 out (+2)` and the rows of each input.
- **Failure.** A failure or timeout fails the run before any output is written (`run_now`), so the previous output version stays byte
  for byte; tested for an error and a timeout.
- **`run_table(conn, user, tables, code, columns, limits=None)`.** The same gate (`gate()`: switch, availability, a person, never a token
  or nobody), the same one-at-a-time lock, sandbox, caps and parsing, for tables held in memory (`{name: [{column: scalar}]}`, 1 to 3).
  It holds every row it returns in memory (about 277 MiB for a 48 MiB output), so its own `rows_out` is 20,000, not 200,000; `limits` may
  only lower `rows_in`, `input_mib` and `rows_out`, and a caller needing more must stream the rows. It writes nothing and returns `{'rows', 'record'}`. Nothing calls it yet
  (W2, Q&A attachments, will).

Tests (`TableStepCheckTests`, `TableFramingTests`, `RunTableTests`, `TableSandboxTests`, `TableServiceTests`): each escape probe of §7
through `process(tables)`; memory, CPU, a catastrophic pattern, wall time, recursion, fork and thread bombs, a signal; an output flood,
the row cap and an over-long line; undeclared, missing and mistyped columns and forged lines; framing spoofs; hostile cells unchanged;
input caps before any runner; the gate and argument checks of `run_table`; a 4th input at save; tokens on a table step; repeated keys by
count; the explainer; and a previous output kept byte for byte after an error and a timeout.
