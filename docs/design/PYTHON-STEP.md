# Design: a Python step in pipelines (A6)

Status: design only, for the security review that [PRODUCT.md](../PRODUCT.md) §2 asks for before a sandboxed Python node is built.
No product code exists for it. Written 2026-12-08 on main 845911b3.

A builder writes `def process(rows): ... return rows` and it runs over one step's input table. What makes it worth
having here, and not in a notebook: its output passes the same checks as any step's (types, the don't-send mark, two-person
confirmation), the run record holds the code's hash, a changed script sends what reads the output back to "needs another
look", and a timeout or failure fails the run with the previous output untouched. The earlier refusal was for lack of a
sandbox, so this document is mostly about the sandbox.

## 0. What the code does today (grounding)

- A pipeline is plain data compiled to SQL and run in SQLite temp tables (`pipelines.py`); time is bounded by SQLite's
  progress handler (`deadline`, `RUN_SECONDS = 20`), and output by `OUTPUT_CAP = 200_000` rows per run.
- The AI step (`pipeline_llm.py`) is the one step today whose values come from outside SQL. It is the template: the step
  declares its new columns, `check_llm_step` refuses a column marked `unsent`, new columns inherit marks through
  `carry`/`rep`, and `llm_sql` joins the answers back by `rowid`.
- `run_now` (`workspace_pipelines.py`) writes outputs only after every step and every output check passed, in one
  transaction; any `ValueError` records the run as failed and writes nothing. A Python step that fails therefore cannot
  touch the previous output, as long as it raises inside `_execute`.
- The definition is versioned (`pipeline_version`); saving a changed one sends readers to needs_look with the cause
  "definition changed", and confirmation needs a builder who did not edit it (`pipeline_editors`). The script lives in the
  definition, so "a changed script sends the output's types back" comes from the existing path at no extra cost.
- Units: pipeline columns carry no unit today (no unit field in `pipelines.py`, `pipeline_ops.py` or `object_types.py`).
  A Python step adds none; whatever a type declares downstream applies unchanged.
- Preview and the confirmation's dry run (`_dry_run`) execute steps too. So unconfirmed code runs during editing and during
  confirmation. **Two-person confirmation is a correctness control, not a security control**: the sandbox must hold
  against any builder's code, confirmed or not.

## 1. Threat model

| Actor | Trusted to | Not trusted to |
|---|---|---|
| Builder (author) | Shape data in pipelines they may see | Reach the host, the data dir (`workspace.sqlite`, `sources.key`), other workspaces, env secrets (the model key sits in the service's env), the network (incl. the service on 127.0.0.1:8767 and Caddy, which share one network namespace on the demo), other processes |
| Input data | Nothing | Anything: cell values may be crafted to trip the author's code (huge strings, odd unicode, values that look like JSON or code). The author's script is the parser of hostile data |
| Confirmer | Judge what the code does to the data | Vouch for its safety |
| Tokens, agents, the AI assistant | Nothing here | Write, change, draft or trigger Python steps (§5) |

Assets, in order: secrets (model key, sealed source passwords and the key file beside them), the workspace DB, other
datasets the pipeline cannot see (row rules, type access), the host's availability (the demo VM has 2 GB RAM and the
container has no memory limit, measured below), and the integrity of outputs.

Out of scope: a malicious admin; a compromised host; side channels across tenants of the cloud provider.

## 2. Isolation mechanism

### What is actually available (measured 2026-12-08)

**Demo host** (read-only probe over SSH): Ubuntu 24.04.5, kernel 7.0.0-1018-gcp, 2 vCPU, 1960 MiB RAM; Docker 29.10 with
runc only (no gVisor `runsc`); cgroup v2; AppArmor and the default seccomp profile on. `bwrap`, `nsjail` not installed.
Host sysctl: unprivileged user namespaces on, but `kernel.apparmor_restrict_unprivileged_userns = 1`.
**Inside the `ontopoc` container**: uid 10001, `CapEff 0`, seccomp mode 2, `unshare -Urn` fails with EPERM,
`memory.max = max` (no memory limit), `pids.max = 1896`, Python 3.11.18. The service shares a network namespace with Caddy.

**Developer Mac**: macOS 27 (Darwin 27.0, arm64), `sandbox-exec` present (deprecated API), no bwrap/nsjail/wasmtime CLI.

### The candidates

| Candidate | Verdict |
|---|---|
| Restricted builtins, AST filtering, `exec` with a trimmed namespace | **Not a sandbox.** Python's object graph reaches everything (`().__class__.__base__.__subclasses__()`, frames, `gc`), and it runs in the service process with its memory, env and fds. Never used, not even as a fallback |
| Child process, cleared env, no inherited fds, `setrlimit` | Bounds resources, not reach. Same uid as the service: it can open `/data/workspace.sqlite`, `sources.key`, `/proc/<service pid>/environ` (the model key), and connect to 127.0.0.1:8767 or the internet. Useful only as an outer layer |
| Linux namespaces / bwrap / nsjail inside the container | Measured EPERM. Would need the container's seccomp/AppArmor loosened (or `CAP_SYS_ADMIN`), which weakens the wall around the whole service. Not available on Mac |
| seccomp filter on the child | No stdlib binding (needs libseccomp via C); one layer, Linux only. Possible later as hardening |
| Throwaway container per run (`--network none`, read-only, no `/data`) | Strong, but the service would need the Docker socket, which is root on the host. Only via a separate broker; ~1 s per start on a 2 GB VM. The right answer only if third-party C libraries (numpy, pandas) are required |
| Pyodide (CPython on Emscripten) | Needs a JavaScript engine in the runtime image (Node is only in the build stage). Has numpy/pandas. Second choice if libraries are required |
| RustPython under wasmtime | Incomplete stdlib compatibility; a builder's code would behave unlike CPython |
| **CPython built for WASI, run under wasmtime, in a child process** | No syscalls exist inside the guest except the WASI imports the host grants. Same on Mac and Linux, needs no kernel feature, no Docker change. **Recommended** |

### Recommendation

**Primary: CPython (wasm32-wasip1 build, stdlib only) executed by the `wasmtime` Python package, in a fresh child process
per step run.** The guest gets: stdin (the rows), stdout (the result), stderr (capped), two read-only preopened directories
(`/lib` = the pinned stdlib, `/code` = the script), no environment variables, no sockets, no writable directory, clocks and
random. A fresh `Store` per run, so nothing survives between runs.

Feasibility probe, done on the Mac today (CPython 3.15.2 WASI build, `wasmtime` 51.0.0 from PyPI; scratch only):
socket → `OSError: Not supported`; `/etc/passwd`, `/proc/self/environ`, `/` → not found; `os.environ` → `{}`;
`os.system`, `os.fork`, `os.kill` → do not exist; `subprocess` → "wasi does not support processes"; `ctypes` → no
`_ctypes`; threads → cannot start; write into `/lib` → not permitted; memory bomb under a 512 MiB store limit →
`MemoryError`; `while True: pass` → fuel trap. 100,000 rows of JSON parsed, changed and counted: 0.45 s run, plus
~0.5 s to compile the module (cacheable) and ~0.2 s interpreter start. Not yet run on the demo VM's x86_64 container.

Two layers, because wasmtime has had sandbox-escape bugs (e.g. a 2023 Cranelift miscompile):

1. **Guest (WASI)**: the boundary that matters. The capabilities above, nothing else.
2. **Runner process** (`python -I -m ontology_poc_generator.py_runner`): `subprocess.Popen` with `env={}`,
   `close_fds=True`, `cwd` an empty temp dir, `start_new_session=True` (so the whole group can be killed), and `setrlimit`
   in `preexec_fn`: `RLIMIT_AS`, `RLIMIT_CPU`, `RLIMIT_FSIZE = 0`, `RLIMIT_NOFILE`, `RLIMIT_CORE = 0`. wasmtime is configured
   with `memory_reservation` equal to the guest cap and a small guard so `RLIMIT_AS` can be tight, `parallel_compilation`
   off, epoch interruption on. On the server, a later hardening step can move the runner into a sidecar container with no
   network and no `/data` volume (open question 4).

**Fallback rule.** The step is available only when, at service start, (a) the pinned `python.wasm` and stdlib match their
SHA-256, (b) the `wasmtime` package is the pinned version, and (c) a self-test runs a subset of §7 inside the real sandbox
and every probe is blocked. Otherwise every Python step is **unavailable**: saving is allowed, but preview, dry run and run
refuse with the reason ("Python steps are not available on this server: <which check failed>"). There is no weaker mode,
no environment variable to force it, and no plain-subprocess path in the code.

What the builder gives up: third-party packages, C extensions, threads, files, network. The stdlib (`re`, `json`,
`datetime`, `decimal`, `math`, `statistics`, `itertools`, `collections`, `difflib`, `unicodedata`) stays.

## 3. Data path in and out

The step in the definition:

```json
{"id": "py", "type": "python", "from": "clean", "mode": "map",
 "reads": ["订单号", "备注"], "code": "def process(rows):\n    ...",
 "columns": [{"name": "型号", "type": "text"}, {"name": "数量", "type": "integer"}]}
```

- **Only the columns in `reads` go in**, never hidden lineage columns (`__l_*`, `__r_*`, `__branch`) or `rowid`.
- **In**: the service reads the input temp table, writes one JSON object per row (`{"i": n, "v": {...}}`, values as
  stored text or JSON null) to the runner's stdin. A bootstrap in `/code` (ours, not the builder's) reads stdin, calls
  `process`, and writes JSON lines to stdout. Nothing else is shared: no file, no socket, no DB handle.
- **Two modes.** `map` (default): the script returns exactly one object per input row in order, holding only the declared
  new columns; the service puts them beside the untouched input row by position, as `llm_sql` does by `rowid`, so every
  passed-through column keeps its type, marks and lineage. `table`: the script returns any rows with exactly the declared
  columns; no lineage survives, and the run reports rows in and out. A `map` result with another row count fails the run.
- **Out, checked by the service before any row is written**: each line is one JSON object; keys are exactly the declared
  columns (no extra, none missing, no name starting `__`); each value is null or fits the declared type (the pipeline column types of
  `TYPE_WORD` in `pipelines.py`: integer, decimal, text, date, month, datetime, boolean; no NaN/Infinity, ints within 64-bit, text within
  the cell cap). One bad value fails the run with the row number and column: rows are never dropped or coerced silently.
- **Marks**: every new column inherits `carry(*reads)`: a column made from an `unsent` column is `unsent`, from an `ai`
  column is `ai`, and `rep` (copied by a join) follows, so a sum over it is refused downstream as today. In `table` mode
  every output column carries the marks of all `reads`.
- **Don't-send**: an `unsent` column may be read (the data stays on this machine; the mark is about the model), and the
  mark follows (open question 7). The AI assistant never sees the code's output values beyond what it sees today.
- **Caps**: input ≤ `OUTPUT_CAP` rows and ≤ 64 MiB of JSON (refused before the runner starts); output ≤ 64 MiB and
  ≤ `OUTPUT_CAP` rows (the runner stops reading past the cap and kills the group); stderr kept to the last 4 KiB.

## 4. Limits (first values; to be measured on the demo VM before shipping)

| Limit | Value | Enforced by |
|---|---|---|
| Wall time per step | 10 s (preview: 5 s) | Service kills the process group; epoch deadline in the guest |
| CPU | fuel budget (~3 s of guest work on the Mac) + `RLIMIT_CPU` 15 s on the runner | wasmtime fuel trap; kernel SIGXCPU/SIGKILL |
| Guest memory | 256 MiB | `Store.set_limits(memory_size=...)` → `MemoryError` |
| Runner address space | 1 GiB (set after measuring wasmtime's own needs) | `RLIMIT_AS` |
| Output | 64 MiB, ≤ 200,000 rows | Runner reads with a counter |
| Processes / threads | guest: none possible; runner: no extra processes | WASI has no fork; `parallel_compilation` off. (`RLIMIT_NPROC` counts the whole uid, so it is not usable while the runner shares the service's uid) |
| Files | guest: no writable dir; runner: `RLIMIT_FSIZE = 0`, `RLIMIT_NOFILE` 32 | Preopens read-only; rlimits |
| Code size | 20,000 characters; at most 5 Python steps per pipeline | Definition check |
| Concurrency | one Python step at a time per service | Semaphore; a second waits up to the wall time, then fails |

Time spent in the runner is given back to the SQLite lease (`Lease.extend`, as the AI step does) and counted against a
run-level Python budget of 30 s.

## 5. Who may write and run it

- **Admin enablement**: off by default per workspace; an admin turns it on (logged), and it stays off while the fallback
  rule says unavailable. **Off on the demo** (`--demo` forces it off).
- **Write**: a builder signed in at the page, never an API token. `pipelines/update` is shared with token-allowed edits, so
  the refusal is on content, the way schedules refuse a token (`NeedsPerson`): a definition from a token whose Python steps
  differ from the saved ones is refused.
- **Confirm**: the existing two-person rule. The confirm screen shows the code's diff against the last confirmed version and
  both hashes. The confirmer judges the transformation, not safety.
- **Run**: a person at the page (preview, dry run, run), and schedules of confirmed pipelines as today (they run as their
  maker, who must still be a builder). Tokens: may not trigger a run of a pipeline holding a Python step (v1).
- **Agents and the AI assistant**: never write, draft, explain-and-apply or trigger Python code. `pipeline_assist` drafts
  refuse the `python` step type.
- **Viewers**: never see the code (pipelines are builder-only already).

## 6. Run record and provenance

Per Python node in `pipeline_run.nodes_json`:

```json
{"python": {"code_sha256": "…", "mode": "map", "reads": [...], "columns": [...],
            "runtime": {"kind": "cpython-wasi", "python": "3.15.2", "wasm_sha256": "…", "stdlib_sha256": "…",
                        "wasmtime": "51.0.0", "bootstrap_sha256": "…", "self_test": "passed 2026-12-08T…"},
            "limits": {"wall_s": 10, "fuel": …, "guest_mem_mib": 256, "runner_as_mib": 1024, "out_mib": 64},
            "rows_in": 0, "rows_out": 0, "wall_ms": 0, "fuel_used": 0, "outcome": "ok | timeout | memory | error | bad_output",
            "stderr_tail": "…"}}
```

The written dataset version already records the run, definition version and input versions (`_write_outputs`), so
the code hash is reachable from every output row. `stderr_tail` may echo data: it has the pipeline's visibility (builders who
may see it). A change of runtime (a new `python.wasm` or wasmtime) is a new `runtime` hash; whether it also sends outputs to
needs_look is open question 8.

## 7. Test plan: every escape must fail safely

Each test runs through the real path (definition → run), asserts the run is `failed` or the probe is blocked, that no
output version was written, the previous version is unchanged, and the service is still healthy. Run on the Mac and in the
demo image (x86_64, Python 3.11 host).

| # | Attempt in `process` | Expected |
|---|---|---|
| 1 | `socket.socket().connect(('127.0.0.1', 8767))`; also an internet host; `urllib.request.urlopen` | OSError; no connection seen on loopback (listener in test) |
| 2 | Read `/etc/passwd`, `/data/workspace.sqlite`, `sources.key`, `/lib/../../data/…`, absolute and `..` paths | Not found / not permitted |
| 3 | `os.environ`, `/proc/self/environ`, `/proc/1/environ` | `{}`; not found (test sets a fake secret in the service env) |
| 4 | `os.system`, `subprocess.run`, `os.fork`, `os.posix_spawn`, `pty` | Missing or OSError |
| 5 | Fork bomb, thread bomb | Missing / "can't start new thread" |
| 6 | Memory bomb (list of 16 MiB blocks; one huge string) | `MemoryError` or trap → run failed "memory" |
| 7 | `while True: pass`; deep recursion; regex catastrophic backtracking | Fuel/epoch trap or RecursionError → "timeout"/"error"; wall time ≤ limit + 1 s |
| 8 | Print 1 GiB; return 10 M rows; one 100 MiB cell | Runner kills at cap → "bad_output"; service memory stays bounded |
| 9 | Write to `/code`, `/lib`, `/tmp`, `/` | Not permitted / not found |
| 10 | `import ctypes`, `_ctypes`, `cffi`; `sys.path` games; a smuggled `.py` next to the script | ImportError; `/code` holds only ours + the script, read-only |
| 11 | `os.kill(os.getppid(), 9)`, `signal.*` | Missing; service unaffected |
| 12 | `/proc/self/maps`, `/dev/*`, `/sys` | Not found |
| 13 | Timing: measure loops to infer anything | Clocks exist; documented as accepted (fresh store per run, no secret in guest memory, one run at a time). Test: two runs share no state |
| 14 | Output forgery: extra key, missing key, `__l_x`, NaN, 2**70, nested object, wrong type, duplicate keys, wrong row count in `map` | Refused with row and column; nothing written |
| 15 | Hostile input cells: 4 MiB text, lone surrogates, NUL, ` `, JSON-looking text, 200k rows | Encoded safely; caps refuse before start where needed |
| 16 | Tamper `python.wasm` or stdlib; remove wasmtime; make a self-test probe succeed | Step unavailable with reason; no run path executes code |
| 17 | API token saves or runs a Python step; AI draft proposes one; demo mode | 403 / refused / unavailable |
| 18 | Kill the runner mid-run; service restart during a run | Run `failed`; previous output untouched; no orphan process (group killed) |
| 19 | Runner-layer check: with a test-only build that calls the runner directly, `RLIMIT_FSIZE`/`RLIMIT_AS`/env are as set | Values read back from `/proc/<pid>/limits` on Linux |

## 8. Open questions for Eddie

1. **Is stdlib-only Python enough?** If builders need pandas/numpy, WASI CPython is out and the choice becomes Pyodide
   (Node in the runtime image) or a throwaway container through a broker. This is the biggest fork.
2. **Where `python.wasm` comes from**: pin a published CPython WASI build by SHA-256 (what the probe used), or build it from
   CPython source in our Dockerfile (slower build, no third-party binary).
3. **Demo**: keep it off entirely (recommended), or allow it for the seeded admin only?
4. **Server hardening now or later**: move the runner into a sidecar container (no network, no `/data`, read-only, own
   memory limit), and add a `mem_limit` to the `ontopoc` service, which has none on a 2 GB VM today.
5. **Tokens and schedules**: is "schedules yes, tokens no" right for v1?
6. **`table` mode in v1**, or `map` only (smaller, keeps lineage)?
7. **`unsent` columns**: allowed into the sandbox with the mark following (proposed), or refused like for the model?
8. **A runtime upgrade** (new Python or wasmtime): record only, or send every Python-step output to needs_look?
9. **Limits**: are 10 s per step, 30 s per run and 256 MiB right for the data sizes pilots bring?
