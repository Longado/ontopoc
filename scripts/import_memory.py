"""Peak memory of one big import, in a process of its own (G6 step 4): a pull of invented rows from a streaming stand-in for a database, or an upload of an
invented CSV file, into a fresh workspace, with the limits raised by setting only. Prints one JSON line: what ran, the rows stored, the seconds and the process's
peak resident memory (ru_maxrss) in MB, before and after the import.

    PYTHONPATH=src python scripts/import_memory.py pull --rows 2000000 --columns 20
    PYTHONPATH=src python scripts/import_memory.py pull --rows 2000000 --columns 20 --cap 500000      # refused on the count: seconds and MB of a refusal
    PYTHONPATH=src python scripts/import_memory.py upload --rows 1000000 --columns 20
    PYTHONPATH=src python scripts/import_memory.py pull --rows 2000000 --columns 20 --copy-rows 100000   # the copy in pieces

--data DIR keeps the workspace there (default: a temporary directory, removed after). The limits are set from the size asked for unless --cap says otherwise
(ONTOPOC_PULL_MAX_ROWS, ONTOPOC_PULL_MAX_BYTES, ONTOPOC_UPLOAD_MAX_CELLS, ONTOPOC_UPLOAD_MAX_BYTES). The data is invented: codes, amounts, dates, a few
categories; nothing of anyone's."""
from __future__ import annotations

import argparse
import json
import os
import resource
import sys
import tempfile
import time
from pathlib import Path


def peak_mb() -> float:
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return round(peak / 1024 / 1024 if sys.platform == 'darwin' else peak / 1024, 1)   # bytes on macOS, KB on Linux


def cell(i: int, j: int) -> str:
    kind = j % 5
    if kind == 0:
        return f'K{i:08d}-{j}'
    if kind == 1:
        return f'{(i * 7919 + j) % 100000}.{i % 100:02d}'
    if kind == 2:
        return f'2026-{i % 12 + 1:02d}-{i % 28 + 1:02d}'
    if kind == 3:
        return ('north', 'south', 'east', 'west', 'centre')[(i + j) % 5]
    return f'item {(i * 31 + j) % 50000}'


def pull(data: Path, rows: int, width: int) -> dict:
    from ontology_poc_generator import heavy_work, source_connect, workspace_sources
    from ontology_poc_generator.workspace_store import open_workspace
    columns = [f'c{j:02d}' for j in range(width)]

    class Synth(source_connect.Connection):
        """A table of `rows` invented rows, counted and streamed a batch at a time as a database cursor hands them over."""

        def count(self, table, cap):
            return min(rows, cap + 1)

        def stream(self, table, limit):
            def batches():
                batch = []
                for i in range(min(rows, limit)):
                    batch.append(tuple(cell(i, j) for j in range(width)))
                    if len(batch) == source_connect.FETCH_ROWS:
                        yield batch
                        batch = []
                if batch:
                    yield batch
            return list(columns), batches()

        def close(self):
            pass
    source_connect.OPENERS['postgresql'] = lambda *a, **k: Synth()
    source_connect.DRIVERS['postgresql'] = ('json', 'pg8000')
    conn = open_workspace(data / 'workspace.sqlite')
    try:
        workspace_sources.create_source(conn, {'name': 'synth', 'kind': 'postgresql', 'host': 'localhost', 'port': 15432, 'database': 'd', 'username': 'u',
                                               'password': 'invented'}, 'bench')
        began = time.monotonic()
        run = workspace_sources.refresh_table(conn, workspace_sources._row(conn, 'synth'), 'orders', 'orders', 'overwrite', None, 'bench', 'manual', heavy_work.Serial())
        return {'status': run['status'], 'rows': run['rows'], 'error': run['error'], 'seconds': round(time.monotonic() - began, 2)}
    finally:
        conn.close()


def upload(data: Path, rows: int, width: int) -> dict:
    from ontology_poc_generator import workspace_datasets
    from ontology_poc_generator.workspace_store import open_workspace
    path = data / 'invented.csv'
    with open(path, 'w', encoding='utf-8', newline='') as out:
        out.write(','.join(f'c{j:02d}' for j in range(width)) + '\n')
        for i in range(rows):
            out.write(','.join(cell(i, j) for j in range(width)) + '\n')
    size = path.stat().st_size
    conn = open_workspace(data / 'workspace.sqlite')
    try:
        began = time.monotonic()
        staged = workspace_datasets.stage_file(conn, path.open('rb'), size, 'invented.csv', None)
        path.unlink()
        done = workspace_datasets.upload(conn, [{'staged': staged['staged']}], 'bench', None)
        return {'status': 'success', 'rows': done[0]['rows'], 'bytes': size, 'seconds': round(time.monotonic() - began, 2)}
    except ValueError as exc:
        return {'status': 'failed', 'error': str(exc), 'bytes': size, 'seconds': round(time.monotonic() - began, 2)}
    finally:
        conn.close()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('kind', choices=('pull', 'upload'))
    parser.add_argument('--rows', type=int, required=True)
    parser.add_argument('--columns', type=int, default=20)
    parser.add_argument('--cap', type=int, help='the row cap (pull) or cell cap (upload) set; default: room for the rows asked for')
    parser.add_argument('--copy-rows', type=int, default=0, help='ONTOPOC_IMPORT_COPY_ROWS')
    parser.add_argument('--data', type=Path, help='keep the workspace in this directory')
    parser.add_argument('--old-cells', type=int, help='the old cell cap (company_sources.MAX_CELLS) taken as this, so a small file takes the path of a big one (tests)')
    args = parser.parse_args(argv)
    if args.old_cells:
        from ontology_poc_generator import company_sources
        company_sources.MAX_CELLS = args.old_cells
    cells = args.rows * args.columns
    os.environ.update({'ONTOPOC_PULL_MAX_ROWS': str(args.cap or args.rows), 'ONTOPOC_PULL_MAX_BYTES': str(max(64, args.columns) * 64 * max(args.rows, 1) + 1),
                       'ONTOPOC_UPLOAD_MAX_CELLS': str(args.cap or cells + args.columns), 'ONTOPOC_UPLOAD_MAX_BYTES': str(max(64, args.columns) * 64 * max(args.rows, 1) + 1),
                       'ONTOPOC_IMPORT_COPY_ROWS': str(args.copy_rows)})
    before = peak_mb()
    with tempfile.TemporaryDirectory() as tmp:
        data = args.data or Path(tmp)
        data.mkdir(parents=True, exist_ok=True)
        result = (pull if args.kind == 'pull' else upload)(data, args.rows, args.columns)
    print(json.dumps({'kind': args.kind, 'asked_rows': args.rows, 'columns': args.columns, 'copy_rows': args.copy_rows, **result,
                      'peak_rss_mb_before': before, 'peak_rss_mb': peak_mb()}))
    return 0 if result['status'] == 'success' or args.cap else 1


if __name__ == '__main__':
    sys.exit(main())
