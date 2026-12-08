"""The child process that runs one Python step (pipeline_python), started as a script with `python -I <this file> <runtime dir> <job dir>`, an empty
environment, no inherited file descriptors and a session of its own. It imports nothing of OntoPoc: only the standard library and the pinned `wasmtime`.

Its own limits come first, before wasmtime is imported (Linux: address space, CPU seconds, no file writes, few open files, no core file, first in line for the
OOM killer). Then the pinned CPython build for WASI is read, its SHA-256 checked on the bytes that are compiled (the file is not opened twice), and run with:
argv, stdin from the job's input file, stdout and stderr through callbacks (stdout to this process's stdout up to a cap, stderr kept as a short tail), two
read-only preopened directories (/lib: the standard library, /code: the bootstrap and the step's code), no environment variables, no sockets, no threads, no
shared memory; fuel for CPU, an epoch deadline for wall time, a store limit for memory. Nothing is inherited from this process (no inherit_* call).

What it says comes out on its stderr as one JSON line at the end: the outcome (ok, error, memory, cpu, timeout, output, bad_runtime), the guest's exit code,
the fuel used, the wall time and the tail of what the guest wrote on stderr. That tail is the builder's code talking: the service keeps it in the run record only.
"""
import errno
import hashlib
import json
import os
import sys
import threading
import time

TAIL = 4096


def _limit(resource_name: str, value: int, applied: dict) -> None:
    import resource
    which = getattr(resource, resource_name, None)
    if which is None:
        return
    try:
        resource.setrlimit(which, (value, value))
        applied[resource_name] = value
    except (ValueError, OSError):
        applied[resource_name] = None   # this system does not take it (macOS does not enforce RLIMIT_AS): said in the record, not hidden


def main(runtime: str, job: str) -> int:
    started = time.monotonic()
    with open(os.path.join(job, 'limits.json'), encoding='utf-8') as fh:
        limits = json.load(fh)
    applied: dict = {}
    if sys.platform.startswith('linux'):
        _limit('RLIMIT_AS', limits['runner_as_bytes'], applied)
        try:
            with open('/proc/self/oom_score_adj', 'w') as fh:
                fh.write('1000')
            applied['oom_score_adj'] = 1000
        except OSError:
            applied['oom_score_adj'] = None
    _limit('RLIMIT_CPU', limits['runner_cpu_seconds'], applied)
    _limit('RLIMIT_FSIZE', 0, applied)
    _limit('RLIMIT_CORE', 0, applied)
    _limit('RLIMIT_NOFILE', 64, applied)
    status = {'outcome': 'error', 'exit': None, 'fuel_used': None, 'stdout_bytes': 0, 'stderr_tail': '', 'limits_applied': applied}
    tail = bytearray()
    out = {'bytes': 0, 'over': False}
    sink = sys.stdout.buffer

    def to_stdout(data: bytes):
        if out['over'] or out['bytes'] + len(data) > limits['output_bytes']:
            out['over'] = True
            return -errno.EFBIG   # refused, not raised: a raise here would be printed onto the stream the service reads
        out['bytes'] += len(data)
        try:
            sink.write(data)
        except OSError:
            return -errno.EIO
        return len(data)

    def to_tail(data: bytes):
        tail.extend(data)
        if len(tail) > TAIL:
            del tail[:len(tail) - TAIL]
        return len(data)

    try:
        import wasmtime
        with open(os.path.join(runtime, 'python.wasm'), 'rb') as fh:
            wasm = fh.read()
        if hashlib.sha256(wasm).hexdigest() != limits['wasm_sha256']:
            status['outcome'] = 'bad_runtime'
            return _done(status, started, tail)
        config = wasmtime.Config()
        config.consume_fuel = True
        config.epoch_interruption = True
        config.wasm_threads = False
        config.shared_memory = False
        config.memory_reservation = limits['guest_memory_bytes']
        config.memory_reservation_for_growth = 0
        config.memory_guard_size = 65536
        config.memory_init_cow = False   # copy-on-write images use a memfd, which RLIMIT_FSIZE = 0 refuses
        engine = wasmtime.Engine(config)
        module = wasmtime.Module(engine, wasm)
        del wasm
        store = wasmtime.Store(engine)
        store.set_limits(memory_size=limits['guest_memory_bytes'], instances=1, tables=4, memories=1)
        store.set_fuel(limits['fuel'])
        store.set_epoch_deadline(1)
        wasi = wasmtime.WasiConfig()
        wasi.argv = ['python', '-I', '-S', '-B', '/code/bootstrap.py']
        wasi.stdin_file = os.path.join(job, 'in.jsonl')
        wasi.stdout_custom = to_stdout
        wasi.stderr_custom = to_tail
        wasi.preopen_dir(os.path.join(runtime, 'lib'), '/lib', fs_mutable=False)
        wasi.preopen_dir(os.path.join(job, 'code'), '/code', fs_mutable=False)
        store.set_wasi(wasi)
        linker = wasmtime.Linker(engine)
        linker.define_wasi()
        instance = linker.instantiate(store, module)
        timer = threading.Timer(limits['wall_seconds'], engine.increment_epoch)
        timer.daemon = True
        timer.start()
        try:
            instance.exports(store)['_start'](store)
            status['outcome'], status['exit'] = 'ok', 0
        except wasmtime.ExitTrap as exc:
            status['exit'] = exc.code
            status['outcome'] = 'ok' if exc.code == 0 else 'memory' if exc.code == 3 else 'error'
        except wasmtime.Trap as exc:
            text = str(exc)
            status['outcome'] = 'cpu' if 'fuel' in text else 'timeout' if 'interrupt' in text else 'error'
        finally:
            timer.cancel()
        status['fuel_used'] = limits['fuel'] - store.get_fuel()
    except MemoryError:
        status['outcome'] = 'memory'
    except Exception as exc:   # the runner's own failure
        status['runner_error'] = type(exc).__name__   # the kind only: no text that could carry a path or a value (wasmtime missing, a module it cannot compile): no guest text in it
        status['outcome'] = 'bad_runtime' if type(exc).__name__ in ('ImportError', 'ModuleNotFoundError', 'WasmtimeError') else 'error'
    if out['over']:
        status['outcome'] = 'output'
    status['stdout_bytes'] = out['bytes']
    try:
        sink.flush()
    except OSError:
        pass
    return _done(status, started, tail)


def _done(status: dict, started: float, tail: bytearray) -> int:
    status['wall_ms'] = round((time.monotonic() - started) * 1000)
    status['stderr_tail'] = bytes(tail).decode('utf-8', 'replace')
    sys.stderr.write('\n' + json.dumps(status, ensure_ascii=True) + '\n')
    sys.stderr.flush()
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1], sys.argv[2]))
