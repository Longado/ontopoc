"""A table file staged on disk and read a row at a time (G6 step 4): POST /api/workspace/datasets/stage takes the raw file, and an upload or its preview names it
({staged: id}) in place of content_base64. Below the old caps a staged CSV stores and answers exactly what the same file sent as base64 does (the old path is
the oracle): the cells, the columns' descriptions, the version, the reply, every refusal in each language. Above them it is written from the staging file without
the table in Python; an update by key and a preview are refused there in words. The stage route is a builder's, bound to the person, refused past the size setting
with a 413 the client reads, and refused when the disk has no room."""
import base64
import csv
import http.client
import io
import json
import os
import tempfile
import tracemalloc
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock
from urllib.parse import quote, urlsplit

from ontology_poc_generator import company_sources, import_staging, workspace_datasets, workspace_store
from ontology_poc_generator.lang import use
from ontology_poc_generator.upload_preview import moved_by_upload
from ontology_poc_generator.workspace_store import open_workspace
from tests.test_access import Client, GateTestCase
from tests.test_import_limits import environment

STAGE = '/api/workspace/datasets/stage'


def b64(name, data: bytes, **more):
    return {'filename': name, 'content_base64': base64.b64encode(data).decode(), **more}


INPUTS = {   # name -> (file name, bytes): every way a CSV can be written that the reader treats on its own
    'plain': ('orders.csv', '订单号,金额,状态\nA1,10,open\nA2,20.5,closed\nA3,,open\n'.encode()),
    'crlf and a bom': ('o.csv', '﻿订单号,金额\r\nA1,10\r\nA2,20\r\n'.encode()),
    'gb18030': ('o.csv', '订单号,客户\nA1,张三\nA2,李四\n'.encode('gb18030')),
    'a bom then gb18030': ('o.csv', b'\xef\xbb\xbf' + '订单号,客户\nA1,张三\n'.encode('gb18030')),
    'not utf-8 nor gbk': ('o.csv', b'a,b\n\xff\xfe\xfd,1\n'),
    'nul and control characters': ('o.csv', 'a,b\nx\x00y,\x01\x02\nz,\x7f\n'.encode()),
    'cr and lf inside quotes': ('o.csv', 'a,b\n"line\rone","two\nlines"\n"x\r\ny",z\n'.encode()),
    'a bare cr': ('o.csv', b'a,b\r1,2\r3,4\r'),
    'digits that are text': ('o.csv', 'a,b,c\n１２,١٢٣,12\n３,٣,3\n'.encode()),
    'empty strings and quoted commas': ('o.csv', 'a,b,c\n"",x,"1,000"\n"say ""hi""",,""\n'.encode()),
    'title lines and blank rows': ('o.csv', '季度报表,,\n导出于 2026-01-01,,\n\n订单号,金额,备注\n,,\nA1,1,\n\nA2,2,x\n'.encode()),
    'ragged rows': ('o.csv', 'a,b\n1\n2,3,4,5\n6,7\n,,,,,\n8,,,,9\n'.encode()),
    'repeated and row headers': ('o.csv', 'Name,name,rowid,oid,_rowid_,,x\n1,2,3,4,5,6,7\n'.encode()),
    'trimmed headers cells and spellings': ('o.csv', ' 订单号 ,金额 ,k\nA1 ,1,K1\n A1,2,K1 \nA1,3, K1\nB, 4 ,K2\n'.encode()),
    'a cell past the field limit': ('o.csv', ('a,b\n1,' + 'x' * (csv.field_size_limit() + 1) + '\n').encode()),
    'an unclosed quote': ('o.csv', 'a,b\n1,"open\n2,3\n'.encode()),
    'header only': ('o.csv', 'a,b\n'.encode()),
    'blank': ('o.csv', '\n\n,,\n'.encode()),
    'empty': ('o.csv', b''),
    'many values and ties': ('o.csv', ('k,v,w\n' + ''.join(f'{i},{i % 3},{i % 25}\n' for i in range(60))).encode()),
    'types': ('o.csv', 'i,d,m,day,at,flag,code\n1,1.5,2026-01,2026-01-02,2026-01-02 08:00,Y,007\n2,2,2026-02,2026-02-30,2026-01-03,n,008\n'.encode()),
    'excel is read as before': ('o.xlsx', None),
}


def xlsx() -> bytes:
    import openpyxl
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.append(['订单号', '金额'])
    sheet.append(['A1', 3])
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


class Workspaces(unittest.TestCase):
    def setUp(self):
        super().setUp()
        use('zh')
        self.addCleanup(use, 'zh')
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def temporary_workspace(self, name):
        (self.tmp / name).mkdir()
        return closing(open_workspace(self.tmp / name / 'workspace.sqlite'))

    def workspace(self, name):
        return self.enterContext(self.temporary_workspace(name))

    def stage(self, conn, filename, data: bytes, user=None):
        return workspace_datasets.stage_file(conn, io.BytesIO(data), len(data), filename, user)['staged']

    def outcome(self, conn, parts, user=None):
        """(the reply or the refusal, what is stored): the same for either path."""
        try:
            said = json.dumps(workspace_datasets.upload(conn, parts, 'ann', user), ensure_ascii=False, sort_keys=False)
        except workspace_datasets.UploadRefused as exc:
            said = ('refused', str(exc), exc.files)
        except ValueError as exc:
            said = ('refused', str(exc))
        return said, self.stored(conn)

    def stored(self, conn):
        out = []
        for found in [dict(zip([c[0] for c in cur.description], r)) for cur in [conn.execute('SELECT * FROM dataset ORDER BY id')] for r in cur.fetchall()]:
            table = workspace_store._quote(found['table_name'])
            names = [c[1] for c in conn.execute(f'PRAGMA table_info({table})')]
            cells = conn.execute(f'SELECT {", ".join(f"typeof({workspace_store._quote(n)}), CAST({workspace_store._quote(n)} AS BLOB)" for n in names)} FROM {table} '
                                 f'ORDER BY {workspace_store.table_row(conn, table)}').fetchall()
            columns = conn.execute('SELECT name, position, inferred_type, distinct_count, missing_count, value_counts_json FROM "column" WHERE dataset_id = ? ORDER BY position',
                                   (found['id'],)).fetchall()
            out.append((names, cells, columns, {k: v for k, v in found.items() if k not in ('id', 'imported_at', 'table_name')}))
        return out


class SameAnswersTests(Workspaces):
    def test_a_staged_file_answers_and_stores_what_the_same_file_in_base64_does_in_each_language(self):
        for label, (filename, data) in INPUTS.items():
            data = xlsx() if data is None else data
            for language in ('zh', 'en'):
                with (
                    self.subTest(label, language=language),
                    self.temporary_workspace(f'{label}-{language}-old') as old,
                    self.temporary_workspace(f'{label}-{language}-new') as new,
                ):
                    use(language)
                    self.assertEqual(self.outcome(new, [{'staged': self.stage(new, filename, data)}]), self.outcome(old, [b64(filename, data)]), label)

    def test_a_new_version_by_overwrite_and_by_key_answers_the_same_with_its_diff(self):
        first = 'k,v\n1,a\n2,b\n3,c\n'.encode()
        second = 'k,v\n1,a\n2,B\n4,d\n'.encode()
        for mode in ('overwrite', 'update_by_key'):
            with self.subTest(mode):
                old, new = self.workspace(f'{mode}-old'), self.workspace(f'{mode}-new')
                more = {'target': 't', 'mode': mode, **({'key_columns': ['k']} if mode == 'update_by_key' else {})}
                self.outcome(old, [b64('t.csv', first)])
                self.outcome(new, [{'staged': self.stage(new, 't.csv', first)}])
                self.assertEqual(self.outcome(new, [{'staged': self.stage(new, 't.csv', second), **more}]), self.outcome(old, [b64('t.csv', second, **more)]))

    def test_exactly_the_cell_cap_is_read_and_one_more_is_refused_the_same_way(self):
        with mock.patch.object(company_sources, 'MAX_CELLS', 12), environment():
            for data in ('a,b\n' * 6, 'a,b\n' * 6 + 'c\n'):
                old, new = self.workspace(f'{len(data)}-old'), self.workspace(f'{len(data)}-new')
                self.assertEqual(self.outcome(new, [{'staged': self.stage(new, 'o.csv', data.encode())}]), self.outcome(old, [b64('o.csv', data.encode())]))

    def test_the_cell_setting_is_what_a_staged_csv_is_refused_past(self):
        conn = self.workspace('cells')
        with environment(ONTOPOC_UPLOAD_MAX_CELLS='20'):
            said, _ = self.outcome(conn, [{'staged': self.stage(conn, 'o.csv', ('a,b\n' * 12).encode())}])   # 22 data cells below the header
        self.assertEqual(said[0], 'refused')
        self.assertIn('20', said[1])


class AboveTheOldCapsTests(Workspaces):
    """The old caps patched small, the settings above them: what a self-hosted install that raised its limits gets."""

    def setUp(self):
        super().setUp()
        for patcher in (mock.patch.object(company_sources, 'MAX_CELLS', 100), environment(ONTOPOC_UPLOAD_MAX_CELLS='10000000')):
            patcher.__enter__()
            self.addCleanup(patcher.__exit__, None, None, None)

    def rows(self, n, width=4):
        return (','.join(f'c{j}' for j in range(width)) + '\n' + ''.join(','.join(f'v{i}-{j % 3}' if j else f'K{i}' for j in range(width)) + '\n' for i in range(n))).encode()

    def test_a_new_dataset_and_an_overwrite_are_written_and_stored_as_the_list_path_stores_them(self):
        conn = self.workspace('big')
        said, stored = self.outcome(conn, [{'staged': self.stage(conn, 't.csv', self.rows(300))}])
        self.assertEqual(json.loads(said)[0]['rows'], 300)
        with mock.patch.object(company_sources, 'MAX_CELLS', 10 ** 9):   # the same file below the cap: the old path
            oracle = self.workspace('oracle')
            self.outcome(oracle, [b64('t.csv', self.rows(300))])
            self.assertEqual(stored, self.stored(oracle))
        said, _ = self.outcome(conn, [{'staged': self.stage(conn, 't.csv', self.rows(310)), 'target': 't', 'mode': 'overwrite'}])
        self.assertEqual(json.loads(said)[0]['rows'], 310)
        self.assertNotIn('diff', json.loads(said)[0])   # a row-by-row diff reads both versions whole: not above the old caps

    def test_an_update_by_key_is_refused_in_each_language(self):
        conn = self.workspace('key')
        self.outcome(conn, [{'staged': self.stage(conn, 't.csv', self.rows(10))}])
        for language, words in (('zh', '按主键更新'), ('en', 'update by key')):
            use(language)
            said, _ = self.outcome(conn, [{'staged': self.stage(conn, 't.csv', self.rows(300)), 'target': 't', 'mode': 'update_by_key', 'key_columns': ['c0']}])
            self.assertEqual(said[0], 'refused')
            self.assertIn(words, said[1])

    def test_a_preview_says_plainly_it_is_not_available_at_this_size(self):
        conn = self.workspace('preview')
        self.outcome(conn, [{'staged': self.stage(conn, 't.csv', self.rows(10))}])
        staged = self.stage(conn, 't.csv', self.rows(300))
        for language, words in (('zh', '预览'), ('en', 'preview')):
            use(language)
            with self.assertRaises(ValueError) as caught:
                moved_by_upload(self.tmp / 'preview' / 'workspace.sqlite', [{'staged': staged, 'target': 't', 'mode': 'overwrite'}], 'ann', None)
            self.assertIn(words, str(caught.exception).lower())

    def test_the_rows_are_never_held_in_python_whole(self):
        conn = self.workspace('bounded')
        data = self.rows(40_000, width=10)
        size = len(data)
        staged = self.stage(conn, 't.csv', data)
        del data
        tracemalloc.start()
        try:
            done = workspace_datasets.upload(conn, [{'staged': staged}], 'ann', None)
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        self.assertEqual(done[0]['rows'], 40_000)
        # the rows as Python dicts are about 50 MB; a file within the old byte cap is first tried whole on the old path (its bytes and their text, refused at the
        # old cell cap after a hundred cells), so its size counts three times
        self.assertLess(peak, 16 * 1024 * 1024 + 3 * size, f'{peak / 1024 / 1024:.1f} MB')

    def test_staging_is_removed_after_the_upload(self):
        conn = self.workspace('clean')
        self.outcome(conn, [{'staged': self.stage(conn, 't.csv', self.rows(300))}])
        self.assertEqual(list((self.tmp / 'clean' / 'staged').iterdir()), [])


def post_raw(base, path, data: bytes, headers):
    where = urlsplit(base)
    conn = http.client.HTTPConnection(where.hostname, where.port, timeout=30)
    try:
        conn.request('POST', path, body=data, headers={'Origin': base, 'Content-Length': str(len(data)), **headers})
        response = conn.getresponse()
        return response.status, json.loads(response.read())
    finally:
        conn.close()


class StageRouteTests(GateTestCase):
    def signed_in(self, base, team, who):
        client = team[who]
        return client, {'Cookie': f'{client.cookie_name}={client.cookie}'}

    def stage(self, base, cookie, data=b'a,b\n1,2\n', name='订单.csv', **more):
        return post_raw(base, STAGE, data, {**cookie, 'Content-Type': 'application/octet-stream', 'X-Filename': quote(name), **more})

    def test_a_builder_stages_a_file_and_uploads_it_by_its_id_and_nobody_else_can(self):
        with self.service() as (base, out):
            team = self.team(base)
            builder, cookie = self.signed_in(base, team, 'builder')
            status, body = self.stage(base, cookie)
            self.assertEqual(status, 200, body)
            self.assertEqual((body['filename'], body['bytes']), ('订单.csv', 8))
            admin = team['admin']
            status, refused = admin.post('/api/workspace/datasets/upload', {'files': [{'staged': body['staged']}]})
            self.assertEqual(status, 400, refused)   # bound to the person who staged it
            for bad in ('../workspace', 'x' * 32, ''):
                self.assertEqual(builder.post('/api/workspace/datasets/upload', {'files': [{'staged': bad}]})[0], 400)
            status, done = builder.post('/api/workspace/datasets/upload', {'files': [{'staged': body['staged']}]})
            self.assertEqual(status, 200, done)
            self.assertEqual(done['results'][0]['name'], '订单')
            self.assertEqual(builder.post('/api/workspace/datasets/upload', {'files': [{'staged': body['staged']}]})[0], 400)   # used once
            _, viewer = self.signed_in(base, team, 'viewer')
            self.assertEqual(self.stage(base, viewer)[0], 403)

    def test_past_the_size_setting_the_client_reads_a_413_in_each_language(self):
        with environment(ONTOPOC_UPLOAD_MAX_BYTES='1000'), self.service() as (base, out):
            _, cookie = self.signed_in(base, self.team(base), 'builder')
            for language, words in (('en', 'too large'), ('zh-CN', '太大')):
                status, body = self.stage(base, cookie, data=b'x' * 200_000, **{'Accept-Language': language})
                self.assertEqual(status, 413, body)
                self.assertIn(words, body['error'])
            self.assertEqual(list((out / 'staged').glob('*')) if (out / 'staged').exists() else [], [])

    def test_only_a_raw_file_of_a_table_type_is_taken(self):
        with self.service() as (base, out):
            _, cookie = self.signed_in(base, self.team(base), 'builder')
            self.assertEqual(self.stage(base, cookie, **{'Content-Type': 'application/json'})[0], 415)
            self.assertEqual(self.stage(base, cookie, name='notes.txt')[0], 400)

    def test_a_disk_without_room_is_a_refusal_in_words(self):
        with self.service() as (base, out):
            _, cookie = self.signed_in(base, self.team(base), 'builder')
            with mock.patch.object(import_staging, 'free_bytes', return_value=10):
                status, body = self.stage(base, cookie, **{'Accept-Language': 'en'})
            self.assertEqual(status, 507, body)
            self.assertIn('disk', body['error'])


if __name__ == '__main__':
    unittest.main()
