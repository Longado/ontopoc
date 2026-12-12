"""What the reviews of the streaming import (G6 step 4) found, each held: a wide CSV staged below the old caps is stored as base64 stores it, and one above them
is stored or refused in words, never a dropped connection; a copy in pieces leaves no table behind when the upload makes no version; staged files are swept when
one is staged, capped per person and refused at use after their hour; the drain has one deadline; a client cannot hand the server a parsed file; the settings
refuse values past their bound; a small pull needs disk for what it counted, not for the byte cap; the cell setting holds for base64 uploads too."""
import base64
import io
import json
import os
import select
import socket
import sqlite3
import threading
import time
import tracemalloc
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest import mock
from urllib.parse import urlsplit

from ontology_poc_generator import company_sources, heavy_work, import_limits, import_staging, ontology_server, source_connect, workspace_datasets, workspace_store
from ontology_poc_generator.lang import use
from tests.test_access import GateTestCase
from tests.test_import_limits import environment
from tests.test_streaming_pull import MIXED, Fixture, Rows, mixed
from tests.test_streaming_upload import Workspaces, b64


def wide(columns: int, rows: int = 3) -> bytes:
    return (','.join(f'h{j}' for j in range(columns)) + '\n' + ''.join(','.join(f'{i}-{j}' for j in range(columns)) + '\n' for i in range(rows))).encode()


SPARSE = ('a,b\n1,2\n3' + ',' * 2500 + '\n').encode()


class Big:
    """The old caps patched small and the setting above them: what a self-hosted install that raised its limits gets."""

    def big(self, cells='10000000', **more):
        scope = environment(ONTOPOC_UPLOAD_MAX_CELLS=cells, **more)
        return [mock.patch.object(company_sources, 'MAX_CELLS', 100), scope]

    def enter(self, patchers):
        for patcher in patchers:
            patcher.__enter__()
            self.addCleanup(patcher.__exit__, None, None, None)


class WideTests(Workspaces, Big):
    def staged_left(self, conn):
        return sorted(p.name for p in import_staging.directory_of(conn).glob('*') if p.suffix in ('.upload', '.json'))

    def plain(self, conn, parts):
        """(the reply, every stored table's cells): stored() selects two values a column, past SQLite's result limit at this width."""
        said = json.dumps(workspace_datasets.upload(conn, parts, 'ann', None), ensure_ascii=False)
        tables = [conn.execute(f'SELECT * FROM {workspace_store._quote(t)} ORDER BY 1').fetchall() for (t,) in conn.execute('SELECT table_name FROM dataset ORDER BY id')]
        columns = conn.execute('SELECT name, position, inferred_type, distinct_count, missing_count FROM "column" ORDER BY dataset_id, position').fetchall()
        return said, tables, columns

    def test_a_wide_or_sparse_csv_below_the_old_caps_is_stored_as_base64_stores_it(self):
        for label, data in (('1,999 columns', wide(1999)), ('2,500 trailing commas', SPARSE)):
            with self.subTest(label):
                conn, oracle = self.workspace(f'staged-{len(data)}'), self.workspace(f'oracle-{len(data)}')
                staged = self.plain(conn, [{'staged': self.stage(conn, 't.csv', data)}])
                self.assertEqual(staged, self.plain(oracle, [b64('t.csv', data)]))
                self.assertTrue(staged[1][0])
                self.assertEqual(self.staged_left(conn), [])

    def test_above_the_old_caps_trailing_empty_cells_are_stored_and_too_many_columns_are_refused_in_words(self):
        self.enter(self.big())
        conn = self.workspace('big')
        rows = SPARSE + b''.join(f'{i},{i}\n'.encode() for i in range(200))
        said, _ = self.outcome(conn, [{'staged': self.stage(conn, 't.csv', rows)}])
        self.assertEqual(json.loads(said)[0]['rows'], 202, said)
        with mock.patch.object(company_sources, 'MAX_CELLS', 10 ** 9):
            oracle = self.workspace('oracle')
            self.outcome(oracle, [b64('t.csv', rows)])
        self.assertEqual(self.stored(conn), self.stored(oracle))
        for language, words in (('zh', '列'), ('en', 'columns')):
            use(language)
            said, _ = self.outcome(conn, [{'staged': self.stage(conn, 'w.csv', wide(2100, 40))}])
            self.assertEqual(said[0], 'refused', said)
            self.assertIn(words, said[1])
            self.assertIn('2,100' if language == 'en' else '2,100', said[1])
            self.assertEqual(self.staged_left(conn), [])

    def test_the_route_answers_a_wide_file_above_the_old_caps_in_words(self):
        self.enter(self.big())
        conn = self.workspace('route')
        with self.assertRaises(workspace_datasets.UploadRefused):
            workspace_datasets.upload(conn, [{'staged': self.stage(conn, 'w.csv', wide(2100, 40))}], 'ann', None)


class StrayCopyTests(Workspaces, Big):
    def test_an_unchanged_big_upload_in_pieces_leaves_no_staging_table(self):
        self.enter(self.big(ONTOPOC_IMPORT_COPY_ROWS='50'))
        conn = self.workspace('stray')
        data = ('k,a\n' + ''.join(f'K{i},{i}\n' for i in range(300))).encode()
        for part in ({}, {'target': 't', 'mode': 'overwrite'}, {'target': 't', 'mode': 'overwrite'}):
            done = workspace_datasets.upload(conn, [{'staged': self.stage(conn, 't.csv', data), **part}], 'ann', None)
            self.assertEqual(done[0]['rows'], 300)
            self.assertEqual([n for (n,) in conn.execute("SELECT name FROM sqlite_master WHERE name LIKE 'ontopoc_staged%'")], [])


    def test_a_failed_copy_removes_its_staged_files_at_once_and_a_refused_plan_keeps_them(self):
        """A write that fails after its plan was made (here the copy into the workspace) leaves no staged file for the hourly sweep: every staged file of that
        upload is gone at once, the one written before it too. A plan refused before anything is written (a name taken, no way said) keeps them, to be named again."""
        self.enter(self.big(ONTOPOC_IMPORT_COPY_ROWS='50'))
        conn = self.workspace('failed')
        folder = import_staging.directory_of(conn)
        data = ('k,a\n' + ''.join(f'K{i},{i}\n' for i in range(300))).encode()
        first, second = self.stage(conn, 'a.csv', data), self.stage(conn, 'b.csv', data)
        real = import_staging.Staged.precopy
        calls = []

        def fail_second(staged, c):
            calls.append(1)
            if len(calls) == 2:
                raise sqlite3.OperationalError('disk I/O error')
            return real(staged, c)
        with mock.patch.object(import_staging.Staged, 'precopy', fail_second), self.assertRaises(sqlite3.OperationalError):
            workspace_datasets.upload(conn, [{'staged': first}, {'staged': second}], 'ann', None)
        self.assertEqual(sorted(p.name for p in folder.iterdir() if p.suffix in ('.upload', '.json')), [])
        kept = self.stage(conn, 'a.csv', data)
        with self.assertRaises(ValueError):
            workspace_datasets.upload(conn, [{'staged': kept, 'target': 'a'}], 'ann', None)   # 'a' exists and no way is said: refused before any write
        self.assertTrue((folder / f'{kept}.upload').exists() and (folder / f'{kept}.json').exists())


class StagedFileTests(Workspaces):
    def files(self, conn):
        return sorted(p.name for p in import_staging.directory_of(conn).glob('*.upload'))

    def test_two_uploads_prepared_before_the_upload_lock_can_use_a_file_only_once(self):
        conn = self.workspace('overlap')
        user = {'id': 1, 'role': 'builder', 'username': 'ann'}
        staged = self.stage(conn, 'a.csv', b'k\n1\n', user)
        ready, lock = threading.Barrier(2), heavy_work.Serial()

        def request(name):
            use('en')
            parts = [{'staged': staged, 'name': name}]
            with closing(workspace_store.open_workspace(self.tmp / 'overlap' / 'workspace.sqlite')) as db:
                prepared = workspace_datasets.prepare(db, parts, user)
                try:
                    ready.wait(timeout=10)
                    with lock:
                        return workspace_datasets.upload(db, parts, 'ann', user, prepared=prepared)[0]['name']
                except ValueError as exc:
                    self.assertIn('This staged file is not there', str(exc))
                    return None
                finally:
                    workspace_datasets.release(prepared)

        with ThreadPoolExecutor(max_workers=2) as pool:
            names = [name for name in pool.map(request, ['first', 'second']) if name]
        self.assertEqual(len(names), 1, names)
        self.assertEqual(conn.execute('SELECT name FROM dataset').fetchall(), [(names[0],)])
        self.assertEqual(list(import_staging.directory_of(conn).iterdir()), [])

    def test_a_failed_write_invalidates_other_preparations_but_keeps_unrelated_files(self):
        conn = self.workspace('failed-write')
        shared = self.stage(conn, 'a.csv', b'k\n1\n')
        other = self.stage(conn, 'b.csv', b'k\n2\n')
        parts = [{'staged': other}, {'staged': shared, 'name': 'second'}]
        prepared = workspace_datasets.prepare(conn, parts, None)
        self.addCleanup(workspace_datasets.release, prepared)
        with mock.patch.object(workspace_datasets, 'apply_upload', side_effect=sqlite3.OperationalError('write failed')), self.assertRaises(sqlite3.OperationalError):
            workspace_datasets.upload(conn, [{'staged': shared}], 'ann')
        with self.assertRaises(ValueError):
            workspace_datasets.upload(conn, parts, 'ann', prepared=prepared)
        self.assertEqual(conn.execute('SELECT name FROM dataset').fetchall(), [])
        self.assertEqual(self.files(conn), [f'{other}.upload'])
        self.assertEqual(workspace_datasets.upload(conn, [parts[0]], 'ann')[0]['name'], 'b')

    def test_one_upload_cannot_use_the_same_file_twice_under_different_names(self):
        conn = self.workspace('twice')
        staged = self.stage(conn, 'a.csv', b'k\n1\n')
        with self.assertRaises(ValueError):
            workspace_datasets.upload(conn, [{'staged': staged}, {'staged': staged, 'name': 'b'}], 'ann')
        self.assertEqual(conn.execute('SELECT name FROM dataset').fetchall(), [])
        self.assertEqual(workspace_datasets.upload(conn, [{'staged': staged}], 'ann')[0]['name'], 'a')

    def test_staging_sweeps_files_past_their_hour(self):
        conn = self.workspace('sweep')
        old = self.stage(conn, 'a.csv', b'a\n1\n')
        folder = import_staging.directory_of(conn)
        past = time.time() - import_staging.KEEP_SECONDS - 60
        for suffix in ('.upload', '.json'):
            os.utime(folder / f'{old}{suffix}', (past, past))
        self.stage(conn, 'b.csv', b'a\n1\n')
        self.assertNotIn(f'{old}.upload', self.files(conn))
        self.assertFalse((folder / f'{old}.json').exists())

    def test_a_staged_id_past_its_hour_is_refused_at_use(self):
        conn = self.workspace('age')
        staged = self.stage(conn, 'a.csv', b'a\n1\n')
        meta = import_staging.directory_of(conn) / f'{staged}.json'
        meta.write_text(json.dumps({**json.loads(meta.read_text()), 'at': time.time() - import_staging.KEEP_SECONDS - 1}))
        for language, words in (('zh', '一小时'), ('en', 'an hour')):
            use(language)
            with self.assertRaises(ValueError) as caught:
                workspace_datasets.upload(conn, [{'staged': staged}], 'ann', None)
            self.assertIn(words, str(caught.exception))

    def test_past_a_person_s_quota_a_new_stage_is_refused_in_words_and_nothing_staged_is_removed(self):
        conn = self.workspace('quota')
        ann, bob = {'id': 1, 'role': 'builder', 'username': 'ann'}, {'id': 2, 'role': 'builder', 'username': 'bob'}
        with environment(ONTOPOC_STAGED_FILES='3', ONTOPOC_STAGED_BYTES='1000'):
            ids = [self.stage(conn, 'a.csv', b'a\n' + b'1\n' * 50, ann) for _ in range(3)]
            for language, words in (('zh', '3 个'), ('en', '3 files')):
                use(language)
                with self.assertRaises(workspace_datasets.StageRefused) as caught:
                    self.stage(conn, 'a.csv', b'a\n1\n', ann)
                self.assertEqual(caught.exception.status, 429)
                self.assertIn(words, str(caught.exception))
                self.assertIn('hour' if language == 'en' else '一小时', str(caught.exception))
            self.assertEqual(self.files(conn), sorted(f'{i}.upload' for i in ids))   # never removed to make room
            self.stage(conn, 'b.csv', b'a\n1\n', bob)   # one person's quota is theirs
            self.assertEqual(workspace_datasets.upload(conn, [{'staged': ids[0]}], 'ann', ann)[0]['rows'], 50)   # used: removed, room again
            more = self.stage(conn, 'a.csv', b'a\n' + b'1\n' * 200, ann)   # 402 bytes: 102 + 102 + 402 fit in 1,000
            with self.assertRaises(workspace_datasets.StageRefused) as caught:
                self.stage(conn, 'a.csv', b'a\n' + b'1\n' * 200, ann)
            self.assertEqual(caught.exception.status, 429)
            with self.assertRaises(workspace_datasets.StageRefused) as caught:
                self.stage(conn, 'a.csv', b'a\n' + b'1\n' * 600, ann)   # past the bytes on its own
            self.assertEqual(caught.exception.status, 413)
            self.assertIn(f'{more}.upload', self.files(conn))

    def test_at_the_defaults_eleven_files_are_staged_and_uploaded_together(self):
        conn = self.workspace('eleven')
        with environment():
            self.assertEqual(import_limits.staged_files(), 100)
            self.assertEqual(import_limits.staged_bytes(), 100 * import_limits.upload_max_bytes())
            ids = [self.stage(conn, f'f{i}.csv', f'a\n{i}\n'.encode()) for i in range(11)]
            done = workspace_datasets.upload(conn, [{'staged': i} for i in ids], 'ann', None)
        self.assertEqual(len(done), 11)
        self.assertEqual(self.files(conn), [])

    def test_an_upload_naming_more_staged_files_than_the_quota_is_refused_in_words_and_base64_files_are_not_counted(self):
        conn = self.workspace('many')
        with environment(ONTOPOC_STAGED_FILES='2'):
            one, two = self.stage(conn, 'a.csv', b'a\n1\n'), self.stage(conn, 'b.csv', b'a\n2\n')
            for language, words in (('zh', '2 个'), ('en', '2 files')):
                use(language)
                said, _ = self.outcome(conn, [{'staged': one}, {'staged': two}, {'staged': one, 'name': 'c'}])
                self.assertEqual(said[0], 'refused', said)
                self.assertIn(words, said[1])
            said, _ = self.outcome(conn, [b64(f'f{i}.csv', b'a\n1\n') for i in range(3)])   # as main takes them: no count of base64 files
            self.assertEqual(len(json.loads(said)), 3, said)

    def test_a_staged_file_removed_while_its_upload_reads_it_is_the_gone_refusal(self):
        conn = self.workspace('race')
        staged = self.stage(conn, 'a.csv', b'a\n1\n')
        made = workspace_datasets._Parsed.__init__

        def init(parsed, *args, **kwargs):   # a discard lands between the owner check and the read
            made(parsed, *args, **kwargs)
            if parsed.path is not None:
                parsed.path.unlink()
        with mock.patch.object(workspace_datasets._Parsed, '__init__', init):
            for language, words in (('zh', '找不到这份暂存的文件'), ('en', 'This staged file is not there')):
                use(language)
                with self.assertRaises(ValueError) as caught:
                    workspace_datasets.upload(conn, [{'staged': staged}], 'ann', None)
                self.assertIn(words, str(caught.exception))
                staged = self.stage(conn, 'a.csv', b'a\n1\n')

    def test_staging_above_the_old_caps_keeps_the_disk_reserve_free_whoever_stages(self):
        conn = self.workspace('reserve')
        with environment(ONTOPOC_DISK_RESERVE_BYTES=str(100 * 1024 * 1024), ONTOPOC_UPLOAD_MAX_BYTES=str(10 ** 6)), \
                mock.patch.object(company_sources, 'MAX_BYTES', 50), mock.patch.object(import_staging, 'free_bytes', return_value=100 * 1024 * 1024 + 50):
            for language, words in (('zh', '磁盘空间不够'), ('en', 'Not enough disk space')):
                use(language)
                with self.assertRaises(workspace_datasets.StageRefused) as caught:
                    self.stage(conn, 'a.csv', b'a\n' + b'1\n' * 50)   # 102 bytes, past the old byte cap: it would leave less than the reserve
                self.assertEqual(caught.exception.status, 507)
                self.assertIn(words, str(caught.exception))
            self.stage(conn, 'a.csv', b'a\n1\n')   # within the old cap: no reserve, as main
        with environment():
            self.assertEqual(import_limits.disk_reserve_bytes(), 1024 ** 3)
        self.assertNotIn('ONTOPOC_DISK_RESERVE_BYTES', import_limits.from_environment({'ONTOPOC_DISK_RESERVE_BYTES': str(10 ** 15)}))


    def test_a_person_discards_their_own_staged_files_and_nobody_else_s(self):
        conn = self.workspace('discard')
        ann, bob = {'id': 1, 'role': 'builder'}, {'id': 2, 'role': 'builder'}
        mine, theirs = self.stage(conn, 'a.csv', b'a\n1\n', ann), self.stage(conn, 'b.csv', b'a\n1\n', bob)
        self.assertEqual(workspace_datasets.discard_staged(conn, [mine, theirs, '../workspace', 7], bob), 1)
        self.assertEqual(self.files(conn), [f'{mine}.upload'])
        self.assertEqual(workspace_datasets.discard_staged(conn, [mine], ann), 1)
        self.assertEqual(self.files(conn), [])


class ClientPartTests(Workspaces):
    def test_a_parsed_key_sent_by_a_client_is_ignored(self):
        conn, plain = self.workspace('sent'), self.workspace('plain')
        data = b'a,b\n1,2\n'
        self.assertEqual(self.outcome(conn, [{**b64('t.csv', data), '_parsed': 'x'}]), self.outcome(plain, [b64('t.csv', data)]))


class CellSettingTests(Workspaces, Big):
    def test_a_base64_upload_is_refused_past_a_lowered_cell_setting(self):
        conn = self.workspace('low')
        with environment(ONTOPOC_UPLOAD_MAX_CELLS='5'):
            said, _ = self.outcome(conn, [b64('t.csv', b'a,b\n1,2\n3,4\n5,6\n')])   # six data cells: the header is not counted
        self.assertEqual(said[0], 'refused')
        self.assertIn('5', said[1])

    def test_the_cell_setting_counts_data_cells_the_header_and_the_lines_above_it_not(self):
        """1,000,000 rows of 20 columns are 20,000,000 cells under a 20,000,000-cell setting, whatever its header and title lines: here 50 rows of 4 under 200."""
        self.enter(self.big('200'))
        body = ''.join(f'K{i},{i % 7},v{i},w\n' for i in range(50))
        for label, head in (('header', 'k,a,b,c\n'), ('title lines and blank lines above it', '季度报表,,,\n\n导出于 2026-01-01,,,\nk,a,b,c\n')):
            for way in ('staged', 'base64'):
                with self.subTest(label, way=way):
                    conn = self.workspace(f'{label}-{way}')
                    data = (head + body).encode()
                    said, _ = self.outcome(conn, [{'staged': self.stage(conn, 't.csv', data)} if way == 'staged' else b64('t.csv', data)])
                    self.assertIsInstance(said, str, said)
                    self.assertEqual(json.loads(said)[0]['rows'], 50, said)
                    said, _ = self.outcome(conn, [{'staged': self.stage(conn, 'u.csv', data + b'x\n')} if way == 'staged' else b64('u.csv', data + b'x\n')])
                    self.assertEqual(said[0], 'refused', said)   # one data cell more
                    self.assertIn('200', said[1])

    def test_a_lowered_setting_counts_data_cells_on_the_whole_file_read_too(self):
        for cells, data in (('4', b'a,b\n1,2\n3,4\n'), ('4', b'title,\n\na,b\n1,2\n3,4\n')):
            with self.subTest(data=data):
                conn = self.workspace(f'low-{len(data)}')
                with environment(ONTOPOC_UPLOAD_MAX_CELLS=cells):
                    said, _ = self.outcome(conn, [b64('t.csv', data)])
                    self.assertIsInstance(said, str, said)
                    self.assertEqual(json.loads(said)[0]['rows'], 2, said)
                    said, _ = self.outcome(conn, [b64('u.csv', data + b'5\n')])
                self.assertEqual(said[0], 'refused', said)
                self.assertIn('4', said[1])

    def test_unset_the_whole_file_read_counts_every_line_as_main_does(self):
        """The old path keeps main's count at the default (company_sources.MAX_CELLS): every line, the header included, so a file under the old caps is read or
        refused exactly as before."""
        with mock.patch.object(company_sources, 'MAX_CELLS', 12), environment():
            conn = self.workspace('main')
            said, _ = self.outcome(conn, [b64('t.csv', ('h,h\n' + 'a,b\n' * 6).encode())])   # 12 data cells, 14 lines' cells
            self.assertEqual(said[0], 'refused', said)
            self.assertIn('12', said[1])

    def test_a_file_read_whole_past_the_old_cap_whose_data_cells_fit_a_lowered_setting_is_told_the_old_cap(self):
        """With the setting below the old cap a file is read whole, held to company_sources.MAX_CELLS on every line, its header included, as main reads it.
        When only the header takes it past that while its data cells fit the setting, the refusal says so, in each language. With no setting, main's words."""
        data = ('h1,h2,h3,h4\n' + 'a,b\n' * 5).encode()   # 10 data cells, 14 cells on every line
        for language, words in (('en', ('12', 'header')), ('zh', ('12', '表头'))):
            with self.subTest(language), mock.patch.object(company_sources, 'MAX_CELLS', 12), environment(ONTOPOC_UPLOAD_MAX_CELLS='11'):
                use(language)
                conn = self.workspace(f'old-cap-{language}')
                for part in ({'staged': self.stage(conn, 't.csv', data)}, b64('t.csv', data)):
                    said, _ = self.outcome(conn, [part])
                    self.assertEqual(said[0], 'refused', said)
                    for word in words:
                        self.assertIn(word, said[1])
        for language in ('en', 'zh'):
            with self.subTest('unset', language=language), mock.patch.object(company_sources, 'MAX_CELLS', 12), environment():
                use(language)
                conn = self.workspace(f'unset-{language}')
                for part in ({'staged': self.stage(conn, 't.csv', data)}, b64('t.csv', data)):
                    said, _ = self.outcome(conn, [part])
                    self.assertEqual(said[:2], ('refused', 't.csv' + company_sources.tr('：', ': ') + company_sources.too_many_cells_text(12)), said)   # main's words
        use('zh')
        with mock.patch.object(company_sources, 'MAX_CELLS', 12), environment(ONTOPOC_UPLOAD_MAX_CELLS='11'):   # data cells past the setting too: the refusal as before
            conn = self.workspace('both')
            said, _ = self.outcome(conn, [b64('t.csv', ('h1,h2,h3,h4\n' + 'a,b\n' * 6).encode())])
            self.assertEqual(said[1].count('表头'), 0, said)

    def test_at_the_defaults_a_file_past_a_million_cells_then_a_field_past_the_limit_is_refused_as_main_refuses_it(self):
        """The correctness delta's repro at ce4cff3e: 'a,b' 500,001 times, then a 140,000-character field; main 3d43dd15 says more than 1,000,000 cells."""
        data = ('a,b\n' * 500_001 + '1,' + 'x' * 140_000 + '\n').encode()
        use('en')
        self.addCleanup(use, 'zh')
        with environment():
            conn = self.workspace('default-repro')
            for part in ({'staged': self.stage(conn, 't.csv', data)}, b64('t.csv', data)):
                said, _ = self.outcome(conn, [part])
                self.assertEqual(said[:2], ('refused', 't.csv: ' + company_sources.too_many_cells_text(1_000_000)), said)

    def test_a_file_past_the_old_cap_that_cannot_be_read_to_its_end_is_refused_in_words(self):
        """Past the whole read's count early, then malformed further on (an unclosed quote past the field limit, a NUL, a line past the limit): the count of its
        data cells cannot be made, and the refusal is the one before it (too many cells), in words and each language; the staged file is gone."""
        import csv
        long = 'x' * (csv.field_size_limit() + 1)
        tails = {'an unclosed long quote': f'"{long}\n', 'a field past the limit': f'1,{long}\n', 'a nul': '1,\x00\n"open\n'}
        for label, tail in tails.items():
            data = ('a,b\n' * 7 + tail).encode()   # 14 cells before the tail, past 12
            for language, words in (('en', 'more than 12 cells'), ('zh', '超过 12 个单元格')):
                with self.subTest(label, language=language), mock.patch.object(company_sources, 'MAX_CELLS', 12), environment():
                    use(language)
                    conn = self.workspace(f'bad-{len(tail)}-{language}')
                    staged = self.stage(conn, 't.csv', data)
                    for part in ({'staged': staged}, b64('t.csv', data)):
                        said, _ = self.outcome(conn, [part])
                        self.assertEqual(said[0], 'refused', said)
                        self.assertIn(words, said[1])
                    folder = import_staging.directory_of(conn)
                    self.assertFalse((folder / f'{staged}.upload').exists() or (folder / f'{staged}.json').exists())
        use('zh')

    def test_a_base64_upload_past_the_old_cap_is_stored_when_the_setting_allows_it(self):
        self.enter(self.big())
        data = ('k,a,b\n' + ''.join(f'K{i},{i % 7},v{i}\n' for i in range(300))).encode()
        conn, staged = self.workspace('b64'), self.workspace('staged')
        said, stored = self.outcome(conn, [b64('t.csv', data)])
        self.assertEqual(json.loads(said)[0]['rows'], 300, said)
        self.assertEqual(stored, self.outcome(staged, [{'staged': self.stage(staged, 't.csv', data)}])[1])


class SettingBoundTests(unittest.TestCase):
    def test_a_value_past_a_setting_s_bound_is_not_used_and_the_log_says_so(self):
        for name, raw in (('ONTOPOC_STATEMENT_SECONDS', '1' + '0' * 20), ('ONTOPOC_UPLOAD_MAX_BYTES', str(2 ** 63)), ('ONTOPOC_PULL_MAX_ROWS', '9' * 30)):
            with self.subTest(name), self.assertLogs(import_limits.LOG, 'WARNING'):
                self.assertNotIn(name, import_limits.from_environment({name: raw}))

    def test_the_new_settings_have_defaults(self):
        with environment():
            self.assertGreater(import_limits.staged_files(), 0)
            self.assertGreaterEqual(import_limits.staged_bytes(), import_limits.upload_max_bytes())


class PullDiskTests(Fixture):
    def test_a_small_pull_needs_room_for_what_it_counted_and_a_big_one_is_still_refused(self):
        with environment(ONTOPOC_DISK_RESERVE_BYTES='0'), mock.patch.object(import_staging, 'free_bytes', return_value=50 * 1024 * 1024):
            self.assertEqual(self.pull(Rows(MIXED, list(mixed(30))))['status'], 'success')
        with environment(ONTOPOC_DISK_RESERVE_BYTES='0'), mock.patch.object(import_staging, 'free_bytes', return_value=1024 * 1024):
            run = self.pull(Rows(MIXED, list(mixed(30_000))))
        self.assertEqual(run['status'], 'failed', run)
        self.assertEqual(self.staging_left(), [])


class DrainDeadlineTests(GateTestCase):
    def test_a_body_sent_a_byte_at_a_time_is_drained_for_one_deadline_in_all(self):
        with mock.patch.object(ontology_server, 'DRAIN_SECONDS', 1), self.service() as (base, _):
            where = urlsplit(base)
            sock = socket.create_connection((where.hostname, where.port), timeout=5)
            try:
                sock.sendall(f'POST /api/workspace/datasets/upload HTTP/1.1\r\nHost: x\r\nOrigin: {base}\r\nContent-Type: application/json\r\n'
                             f'Content-Length: 1000000\r\n\r\n'.encode())
                started, closed = time.monotonic(), None
                while time.monotonic() - started < 6:
                    try:
                        sock.send(b'x')
                    except OSError:
                        closed = time.monotonic() - started
                        break
                    ready, _, _ = select.select([sock], [], [], 0.3)
                    if ready:
                        try:
                            got = sock.recv(65536)
                        except OSError:
                            got = b''
                        if not got:
                            closed = time.monotonic() - started
                            break
            finally:
                sock.close()
        self.assertIsNotNone(closed, 'the server held the connection for 6 s')
        self.assertLess(closed, 3)



class BigPreviewRouteTests(GateTestCase, Big):
    """The page asks for a preview before an overwrite. Above the old caps the answer says, in a field the page reads, that a preview is not available at this
    size, so the page can say so and still let the person go on; an update by key is refused in words there, as the upload would refuse it."""

    def test_a_big_overwrite_preview_is_marked_unavailable_and_an_update_by_key_is_refused_in_words(self):
        from urllib.parse import quote
        from tests.test_streaming_upload import STAGE, post_raw
        self.enter(self.big())
        data = ('k,a\n' + ''.join(f'K{i},{i}\n' for i in range(300))).encode()
        with self.service() as (base, _):
            builder = self.team(base)['builder']
            cookie = {'Cookie': f'{builder.cookie_name}={builder.cookie}'}

            def staged():
                status, body = post_raw(base, STAGE, data, {**cookie, 'Content-Type': 'application/octet-stream', 'X-Filename': quote('t.csv')})
                self.assertEqual(status, 200, body)
                return body['staged']
            self.assertEqual(builder.post('/api/workspace/datasets/upload', {'files': [{'staged': staged()}]})[0], 200)
            for language, words, key_words in (('en', 'Preview is not available', 'update by key'), ('zh-CN', '不能预览', '按主键更新')):
                headers = {'Accept-Language': language}
                status, body = builder.post('/api/workspace/datasets/upload/preview', {'files': [{'staged': staged(), 'target': 't', 'mode': 'overwrite'}]}, headers=headers)
                self.assertEqual((status, body.get('preview_unavailable')), (400, True), body)
                self.assertIn(words, body['error'])
                status, body = builder.post('/api/workspace/datasets/upload/preview',
                                            {'files': [{'staged': staged(), 'target': 't', 'mode': 'update_by_key', 'key_columns': ['k']}]}, headers=headers)
                self.assertEqual(status, 400, body)
                self.assertNotIn('preview_unavailable', body)
                self.assertIn(key_words, body['error'])


class DiscardRouteTests(GateTestCase):
    def test_the_page_discards_what_it_staged_and_only_the_person_who_staged_it_can(self):
        from urllib.parse import quote
        from tests.test_streaming_upload import STAGE, post_raw
        with self.service() as (base, out):
            team = self.team(base)
            builder = team['builder']
            cookie = {'Cookie': f'{builder.cookie_name}={builder.cookie}'}
            status, body = post_raw(base, STAGE, b'a\n1\n', {**cookie, 'Content-Type': 'application/octet-stream', 'X-Filename': quote('t.csv')})
            self.assertEqual(status, 200, body)
            self.assertEqual(team['admin'].post('/api/workspace/datasets/stage/discard', {'staged': [body['staged']]}), (200, {'discarded': 0}))
            self.assertTrue((out / 'staged' / f'{body["staged"]}.upload').exists())
            self.assertEqual(team['viewer'].post('/api/workspace/datasets/stage/discard', {'staged': [body['staged']]})[0], 403)
            self.assertEqual(builder.post('/api/workspace/datasets/stage/discard', {'staged': 'x'})[0], 400)
            self.assertEqual(builder.post('/api/workspace/datasets/stage/discard', {'staged': [body['staged']]}), (200, {'discarded': 1}))
            self.assertFalse((out / 'staged' / f'{body["staged"]}.upload').exists())


class PullReasonTests(Fixture):
    """A pull refused for the disk or for its width says why, to an admin and to anyone else, not that the source could not be reached."""

    def test_no_room_and_too_many_columns_are_said_to_each_reader(self):
        from ontology_poc_generator import workspace_sources
        admin, builder = {'id': 1, 'role': 'admin', 'username': 'root'}, {'id': 2, 'role': 'builder', 'username': 'bob'}
        with mock.patch.object(import_staging, 'free_bytes', return_value=1024 * 1024):
            room = self.pull(Rows(MIXED, list(mixed(10))))
        wide_run = self.pull(Rows([f'c{i}' for i in range(2100)], [tuple(str(i) for i in range(2100))]))
        with mock.patch.object(import_staging, 'free_bytes', return_value=512 * 1024 ** 2), mock.patch.object(source_connect, 'MAX_PULL_ROWS', 5), \
                environment(ONTOPOC_PULL_MAX_ROWS='1000'):   # above the old row cap: room for the rows, not for the reserve too
            reserve = self.pull(Rows(MIXED, list(mixed(10))))
        for run, words in ((room, '磁盘空间不够'), (reserve, '磁盘空间不够'), (wide_run, '“t”有 2,100 列')):
            self.assertEqual(run['status'], 'failed', run)
            for user in (admin, builder):
                said = workspace_sources.visible_run(self.conn, run, user)
                self.assertIn(words, said['error'], (user['role'], said['error']))


class ExcelPreviewTests(Workspaces, Big):
    def test_an_excel_file_past_its_cap_is_refused_on_preview_not_offered_a_way_on(self):
        self.enter([mock.patch.object(company_sources, 'MAX_BYTES', 1000), environment(ONTOPOC_UPLOAD_MAX_BYTES=str(10 ** 6))])
        conn = self.workspace('xlsx')
        staged = self.stage(conn, 'b.xlsx', b'x' * 2000)
        from ontology_poc_generator.upload_preview import moved_by_upload
        with self.assertRaises(ValueError) as caught:
            moved_by_upload(self.tmp / 'xlsx' / 'workspace.sqlite', [{'staged': staged}], 'ann', None)
        self.assertNotIsInstance(caught.exception, workspace_datasets.PreviewTooLarge)
        self.assertIn('太大', str(caught.exception))


class ReserveAboveTheOldCapsTests(Fixture, Big):
    """The reserve holds only for imports above the old caps (streamed and staged copies). At or below them every import does what main did on a disk with
    900 MB free: a small page-staged file, a small pull and a small base64 upload are stored; big ones are refused in words."""

    FREE = 900 * 1024 * 1024

    def workspace_upload(self, parts):
        return workspace_datasets.upload(self.conn, parts, 'ann', None)

    def test_small_imports_are_stored_and_big_ones_refused_in_words_with_900_mb_free(self):
        with mock.patch.object(import_staging, 'free_bytes', return_value=self.FREE), environment():
            staged = workspace_datasets.stage_file(self.conn, io.BytesIO(b'a,b\n1,2\n'), 8, 'small.csv', None)['staged']
            self.assertEqual(self.workspace_upload([{'staged': staged}])[0]['rows'], 1)
            self.assertEqual(self.pull(Rows(MIXED, list(mixed(10))))['status'], 'success')
            self.assertEqual(self.workspace_upload([b64('b64.csv', b'a,b\n1,2\n')])[0]['rows'], 1)
        big_rows = ('k,a\n' + ''.join(f'K{i},{i}\n' for i in range(300))).encode()
        with mock.patch.object(import_staging, 'free_bytes', return_value=self.FREE), mock.patch.object(company_sources, 'MAX_BYTES', 1000), \
                mock.patch.object(company_sources, 'MAX_CELLS', 100), mock.patch.object(source_connect, 'MAX_PULL_ROWS', 100), \
                environment(ONTOPOC_UPLOAD_MAX_BYTES=str(10 ** 6), ONTOPOC_UPLOAD_MAX_CELLS='10000000', ONTOPOC_PULL_MAX_ROWS='100000'):
            with self.assertRaises(workspace_datasets.StageRefused) as caught:   # past the old byte cap
                workspace_datasets.stage_file(self.conn, io.BytesIO(big_rows), len(big_rows), 'big.csv', None)
            self.assertEqual(caught.exception.status, 507)
            self.assertIn('磁盘空间不够', str(caught.exception))
            run = self.pull(Rows(MIXED, list(mixed(500))))   # past the old row cap
            self.assertEqual(run['status'], 'failed', run)
            self.assertIn('磁盘空间不够', run['error'])
            with self.assertRaises(workspace_datasets.UploadRefused) as caught:   # a base64 CSV past the old cell cap, streamed
                self.workspace_upload([b64('big.csv', big_rows[:900])])
            self.assertIn('磁盘空间不够', str(caught.exception))
        self.assertEqual(self.staging_left(), [])


class ExistingRowsTests(Workspaces):
    """The overwrite warning tells the person who uploads about the rows of the version they write over that they may read (their row rule in SQL, through
    reader_rows.where), and reads them a row at a time: never the whole version in Python."""

    LIM = {'id': 9, 'role': 'builder', 'username': 'lim', 'display_name': 'lim'}

    def ruled(self, name, records):
        """A dataset `name` read by a confirmed type, with a row rule that gives lim only the rows whose team is west."""
        conn = self.workspace(name)
        workspace_store.import_records(conn, 'things', records, 'test', 'sha')
        conn.execute("INSERT INTO user(id, username, display_name, role, created_at) VALUES (9, 'lim', 'lim', 'builder', '2026-01-01')")
        conn.execute("INSERT INTO element_state(element_id, state, version, content_json) VALUES ('objtype:thing', 'confirmed', 1, ?)",
                     (json.dumps({'english_name': 'thing', 'dataset': 'things', 'key': ['id'], 'properties': []}),))
        conn.execute("INSERT INTO row_rule(type_id, column_name, value, user_ids_json) VALUES ('objtype:thing', 'team', 'west', '[9]')")
        return conn, workspace_store.current_dataset(conn, 'things')

    def test_the_rows_written_over_are_the_uploader_s_own(self):
        from ontology_poc_generator import object_actions
        records = [{'id': f't{i}', 'team': ('west', 'east')[i % 2], 'v': str(i)} for i in range(10)]
        conn, current = self.ruled('ruled', records)
        self.assertEqual(list(object_actions.existing_rows(conn, current, self.LIM)), [r for r in records if r['team'] == 'west'])
        self.assertEqual(list(object_actions.existing_rows(conn, current, None)), records)   # nobody a rule limits: every row
        self.assertFalse(conn.in_transaction)
        told = []
        made = workspace_datasets.overwritten_by_upload

        def overwritten(*args, **kwargs):
            told.append(kwargs.get('user'))
            return made(*args, **kwargs)
        with mock.patch.object(workspace_datasets, 'overwritten_by_upload', overwritten):
            workspace_datasets.upload(conn, [{**b64('things.csv', b'id,team,v\nt0,west,9\n'), 'target': 'things', 'mode': 'overwrite'}], 'lim', self.LIM)
        self.assertEqual(told, [self.LIM])

    def test_a_column_kept_from_the_uploader_is_never_read_nor_named(self):
        """lim may not see `secret`: it is in none of the rows read for the warning, and the warning never names it, though an approved action wrote it and
        the upload changes it back. Someone it is not kept from is told about both columns."""
        from ontology_poc_generator import object_actions
        conn, current = self.ruled('hidden', [{'id': f't{i}', 'team': 'west', 'v': str(i), 'secret': f's{i}'} for i in range(4)])
        conn.execute("INSERT INTO column_access(type_id, column_name, user_ids_json) VALUES ('objtype:thing', 'secret', '[1]')")
        conn.execute("INSERT INTO element_state(element_id, state, version, content_json) VALUES ('action:fix', 'confirmed', 1, ?)", (json.dumps({'name': 'fix'}),))
        conn.execute("INSERT INTO action_record(action_id, action_version, type_id, dataset, dataset_version, key_json, before_json, after_json, state, submitted_at,"
                     " decided_by) VALUES ('action:fix', 1, 'objtype:thing', 'things', 1, ?, ?, ?, 'approved', '2026-01-01', 'ann')",
                     (json.dumps({'id': 't0'}), json.dumps({'v': 'old', 'secret': 'old'}), json.dumps({'v': '0', 'secret': 's0'})))
        rows = list(object_actions.existing_rows(conn, current, self.LIM))
        self.assertEqual(len(rows), 4)
        self.assertFalse([r for r in rows if 'secret' in r])
        self.assertFalse(any('s0' in r.values() for r in rows))
        incoming = [{'id': 't0', 'team': 'west', 'v': 'back', 'secret': 'back'}]
        told = object_actions.overwritten_by_upload(conn, 'things', current, incoming, user=self.LIM)
        self.assertEqual([w['columns'] for w in told], [['v']])
        self.assertNotIn('secret', json.dumps(told))
        self.assertEqual([w['columns'] for w in object_actions.overwritten_by_upload(conn, 'things', current, incoming, user=None)], [['v', 'secret']])

    def test_a_column_kept_from_the_uploader_is_not_named_when_the_action_wrote_it_empty_and_the_row_is_dropped(self):
        from ontology_poc_generator import object_actions
        conn, current = self.ruled('hidden_empty', [{'id': f't{i}', 'team': 'west', 'v': str(i), 'secret': f's{i}'} for i in range(4)])
        conn.execute("INSERT INTO column_access(type_id, column_name, user_ids_json) VALUES ('objtype:thing', 'secret', '[1]')")
        conn.execute("INSERT INTO element_state(element_id, state, version, content_json) VALUES ('action:fix', 'confirmed', 1, ?)", (json.dumps({'name': 'fix'}),))
        conn.execute("INSERT INTO action_record(action_id, action_version, type_id, dataset, dataset_version, key_json, before_json, after_json, state, submitted_at,"
                     " decided_by) VALUES ('action:fix', 1, 'objtype:thing', 'things', 1, ?, ?, ?, 'approved', '2026-01-01', 'ann')",
                     (json.dumps({'id': 't0'}), json.dumps({'v': 'old', 'secret': 'old'}), json.dumps({'v': '0', 'secret': None})))
        told = object_actions.overwritten_by_upload(conn, 'things', current, [], user=self.LIM)   # the upload drops every row
        self.assertEqual([w['columns'] for w in told], [['v']])
        self.assertNotIn('secret', json.dumps(told))

    def test_a_dropped_row_names_no_action_that_wrote_only_columns_kept_from_the_uploader(self):
        from ontology_poc_generator import object_actions
        conn, current = self.ruled('hidden_only', [{'id': f't{i}', 'team': 'west', 'v': str(i), 'secret': f's{i}'} for i in range(4)])
        conn.execute("INSERT INTO column_access(type_id, column_name, user_ids_json) VALUES ('objtype:thing', 'secret', '[1]')")
        conn.execute("INSERT INTO element_state(element_id, state, version, content_json) VALUES ('action:fix', 'confirmed', 1, ?)", (json.dumps({'name': 'fix'}),))
        conn.execute("INSERT INTO action_record(action_id, action_version, type_id, dataset, dataset_version, key_json, before_json, after_json, state, submitted_at,"
                     " decided_by) VALUES ('action:fix', 1, 'objtype:thing', 'things', 1, ?, ?, ?, 'approved', '2026-01-01', 'ann')",
                     (json.dumps({'id': 't0'}), json.dumps({'secret': 'old'}), json.dumps({'secret': 's0'})))
        self.assertEqual(object_actions.overwritten_by_upload(conn, 'things', current, [], user=self.LIM), [])
        self.assertEqual([w['columns'] for w in object_actions.overwritten_by_upload(conn, 'things', current, [], user=None)], [['secret']])

    def test_they_are_read_a_row_at_a_time(self):
        from ontology_poc_generator import object_actions
        conn, current = self.ruled('bounded', [{'id': f't{i}', 'team': 'west', **{f'c{j}': f'value {i}-{j}' for j in range(8)}} for i in range(40_000)])
        for user in (self.LIM, None):
            tracemalloc.start()
            try:
                seen = sum(1 for _ in object_actions.existing_rows(conn, current, user))
                peak = tracemalloc.get_traced_memory()[1]
            finally:
                tracemalloc.stop()
            self.assertEqual(seen, 40_000)
            self.assertLess(peak, 4 * 1024 * 1024, f'{peak / 1024 / 1024:.1f} MB')   # the version as Python dicts is about 60 MB


if __name__ == '__main__':
    unittest.main()
