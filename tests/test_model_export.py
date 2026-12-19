"""The record of model calls as a download (model_export, GET /api/workspace/model/calls?from=&to=&format=csv|json): an admin's, never a token's; one read
transaction, a heavy-work slot, at most downloads.MAX_ROWS rows; no prompt, reply or value, only the columns of the record, the set it sent (dataset ids and
column names) and the answer it was tied to; every text cell guarded for a spreadsheet and free of format characters; each export one chained line. Invented data."""
import csv
import io
import json
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from unittest import mock
from urllib.parse import urlencode

from ontology_poc_generator import access, downloads, model_export
from ontology_poc_generator.workspace_store import open_workspace
from tests.test_audit_page import bearer, fetch
from tests.test_two_person import SigningTestCase

CALLS = '/api/workspace/model/calls'
EN = {'Accept-Language': 'en'}
ZH = {'Accept-Language': 'zh'}
ADMIN = {'id': 1, 'username': 'root', 'display_name': 'Root', 'role': 'admin'}


def day(offset=0):
    return (datetime.now(timezone.utc) + timedelta(days=offset)).strftime('%Y-%m-%d')


def put(path, n=3, label='Ann', surface='question_writer', columns=('region', 'amount'), answer=True):
    """n rows in the record, as the ledger writes them (now), the first sent `columns` of dataset 7 and tied to answer 41."""
    now = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    with closing(sqlite3.connect(path)) as conn:
        conn.execute('INSERT OR IGNORE INTO model_sent(hash, json) VALUES (?, ?)', ('h' + str(columns), json.dumps([{'dataset': 7, 'columns': list(columns)}])))
        sent = conn.execute('SELECT id FROM model_sent WHERE hash = ?', ('h' + str(columns),)).fetchone()[0]
        for i in range(n):
            conn.execute('INSERT INTO model_call(at, month, actor_kind, user_id, actor_label, surface, job_kind, job_id, model, prompt_version, sent_id, kinds_json, tokens_in, '
                         'tokens_out, outcome, ms) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                         (now, now[:7], 'person', 2, label, surface, 'answer', f'job{i}', 'm1', 'v1', sent, '["names"]', 10 + i, 5, 'ok', 20 + i))
        if answer and n:
            conn.execute('INSERT INTO model_call_answer(job_id, answer_id, at) VALUES (?, ?, ?)', ('job0', 41, now))
        conn.commit()


def rows_csv(data):
    return list(csv.reader(io.StringIO(data.decode('utf-8-sig'))))


class Export(SigningTestCase):
    def test_an_admin_gets_the_record_as_csv_and_as_json_with_the_set_sent_and_the_answer(self):
        with self.service() as (base, out):
            team = self.people(base, 'ann', 'vera', roles={'vera': 'viewer'})
            put(out / 'workspace.sqlite', 3)
            status, data, headers = fetch(team['admin'], CALLS + '?format=csv')
            self.assertEqual(status, 200, data)
            self.assertIn('text/csv', headers['Content-Type'])
            table = rows_csv(data)
            head = table[0]
            self.assertEqual(len(table), 4)
            for column in ('id', 'at', 'actor_kind', 'actor_label', 'surface', 'job_id', 'sent', 'tokens_in', 'tokens_out', 'cost', 'outcome', 'error_code', 'ms', 'answer_id'):
                self.assertIn(column, head)
            first = dict(zip(head, table[1]))
            self.assertEqual((first['surface'], first['answer_id'], first['job_id']), ('question_writer', '41', 'job0'))
            self.assertEqual(json.loads(first['sent']), [{'dataset': 7, 'columns': ['region', 'amount']}])
            self.assertEqual(dict(zip(head, table[2]))['answer_id'], '')   # a call with no saved answer
            status, data, headers = fetch(team['admin'], CALLS + '?format=json')
            self.assertEqual(status, 200, data)
            body = json.loads(data)
            self.assertEqual(len(body['calls']), 3)
            self.assertEqual((body['calls'][0]['answer_id'], body['calls'][0]['sent']), (41, [{'dataset': 7, 'columns': ['region', 'amount']}]))
            for name in ('prompt', 'reply', 'values', 'question'):
                self.assertNotIn(name, body['calls'][0])

    def test_a_builder_a_viewer_a_guest_and_an_admins_token_are_refused(self):
        with self.service() as (base, out):
            team = self.people(base, 'ann', 'vera', roles={'vera': 'viewer'})
            put(out / 'workspace.sqlite', 2)
            for who in ('ann', 'vera'):
                self.assertEqual(fetch(team[who], CALLS)[0], 403, who)
            from tests.test_access import Client
            self.assertEqual(fetch(Client(base), CALLS)[0], 401)
            token = team['admin'].post('/api/auth/tokens', {'label': 'agent', 'scope': 'all'})[1]['token']
            status, data, _ = fetch(Client(base), CALLS, bearer(token)['headers'])
            self.assertEqual(status, 403, data)
            self.assertNotIn(b'job0', data)
            with closing(sqlite3.connect(out / 'workspace.sqlite')) as conn:   # a refusal writes no line
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM log WHERE change = 'model_calls_exported'").fetchone()[0], 0)

    def test_the_route_is_in_the_access_table_and_in_the_list_of_pages_a_token_is_refused(self):
        self.assertEqual(access.required_role('GET', CALLS), 'admin')
        self.assertIn(CALLS, access.TOKEN_REFUSED_GETS)
        self.assertIn('/api/workspace/model', access.TOKEN_REFUSED_GETS)

    def test_the_range_keeps_the_days_asked_for_and_a_bad_range_is_400_in_both_languages(self):
        with self.service() as (base, out):
            admin = self.people(base)['admin']
            put(out / 'workspace.sqlite', 3)
            ask = lambda **q: fetch(admin, CALLS + '?' + urlencode({**q, 'format': 'json'}))
            self.assertEqual(len(json.loads(ask(**{'from': day(), 'to': day()})[1])['calls']), 3)
            self.assertEqual(len(json.loads(ask(**{'from': day(-5), 'to': day(5)})[1])['calls']), 3)
            self.assertEqual(len(json.loads(ask(**{'from': day(1)})[1])['calls']), 0)
            self.assertEqual(len(json.loads(ask(**{'to': day(-1)})[1])['calls']), 0)
            for bad in ({'from': 'yesterday'}, {'to': '2026-13-40'}, {'from': day(2), 'to': day(1)}, {'from': '2026-12-01T10:00:00'}):
                for headers, word in ((EN, 'date'), (ZH, '日期')):
                    status, data, _ = fetch(admin, CALLS + '?' + urlencode({**bad, 'format': 'json'}), headers)
                    self.assertEqual(status, 400, bad)
                    self.assertIn(word, json.loads(data)['error'], (bad, headers))
            self.assertEqual(fetch(admin, CALLS + '?format=xml')[0], 400)

    def test_past_the_download_limit_the_answer_is_413_before_a_row_is_written(self):
        with self.service() as (base, out):
            admin = self.people(base)['admin']
            put(out / 'workspace.sqlite', 4)
            with mock.patch.object(downloads, 'MAX_ROWS', 3):
                status, data, _ = fetch(admin, CALLS)
                self.assertEqual(status, 413, data)
                with closing(sqlite3.connect(out / 'workspace.sqlite')) as conn:
                    self.assertEqual(conn.execute("SELECT COUNT(*) FROM log WHERE change = 'model_calls_exported'").fetchone()[0], 0)   # nothing was handed over
                self.assertEqual(fetch(admin, CALLS + '?' + urlencode({'from': day(1)}))[0], 200)   # a range that holds fewer rows is fine

    def test_each_export_writes_one_chained_line_with_who_the_range_and_the_rows(self):
        with self.service() as (base, out):
            admin = self.people(base)['admin']
            put(out / 'workspace.sqlite', 3)
            self.assertEqual(fetch(admin, CALLS + '?' + urlencode({'from': day(-1), 'to': day(1), 'format': 'csv'}))[0], 200)
            self.assertEqual(fetch(admin, CALLS + '?format=json')[0], 200)
            with closing(sqlite3.connect(out / 'workspace.sqlite')) as conn:
                lines = conn.execute("SELECT who, element_id, after_json, hash FROM log WHERE change = 'model_calls_exported' ORDER BY rowid").fetchall()
                self.assertEqual(len(lines), 2)
                first = json.loads(lines[0][2])
                self.assertEqual((lines[0][0], lines[0][1]), ('root', 'model:calls'))
                self.assertEqual((first['from'], first['to'], first['rows'], first['format']), (day(-1), day(1), 3, 'csv'))
                self.assertEqual(json.loads(lines[1][2])['rows'], 3)
                self.assertTrue(all(h for *_, h in lines))
            self.assertTrue(admin.get('/api/workspace/audit/verify')[1]['first_break'] is None)


class Cells(SigningTestCase):
    def test_a_column_named_like_a_formula_a_label_with_an_override_and_a_leading_newline_are_made_safe(self):
        with self.service() as (base, out):
            admin = self.people(base)['admin']
            put(out / 'workspace.sqlite', 1, label='\u202eAnn\u2066 Lee', surface='\n=HYPERLINK("x")', columns=('=cmd', '+1+1', '\u202esum'))
            status, data, _ = fetch(admin, CALLS + '?format=csv')
            self.assertEqual(status, 200, data)
            text = data.decode('utf-8-sig')
            table = rows_csv(data)
            row = dict(zip(table[0], table[1]))
            self.assertNotIn('\u202e', text)
            self.assertNotIn('\u2066', text)
            self.assertEqual(row['actor_label'], 'Ann Lee')
            self.assertEqual(row['surface'], "'=HYPERLINK(\"x\")")   # the newline went, then the formula guard
            self.assertNotIn('"=cmd"', text)
            self.assertIn("'=cmd", row['sent'])
            self.assertIn("'+1+1", row['sent'])
            self.assertTrue(all(not cell.startswith(('=', '+', '-', '@', '\t', '\r', '\n')) for cell in row.values() if not cell.lstrip('-').replace('.', '').isdigit()))
            body = json.loads(fetch(admin, CALLS + '?format=json')[1])['calls'][0]
            self.assertEqual((body['actor_label'], body['surface']), ('Ann Lee', '=HYPERLINK("x")'))   # JSON is data, not a sheet: cleaned, not quoted
            self.assertEqual(body['sent'][0]['columns'], ['=cmd', '+1+1', 'sum'])


class OneTransaction(SigningTestCase):
    def test_the_rows_are_read_in_one_transaction_that_is_rolled_back_and_the_line_is_written_after_it(self):
        with self.service() as (base, out):
            self.people(base)
            put(out / 'workspace.sqlite', 5)
            conn = open_workspace(out / 'workspace.sqlite')
            seen = []
            conn.set_trace_callback(seen.append)
            try:
                data, name, kind = model_export.export(conn, ADMIN, {'format': ['csv']})
            finally:
                conn.set_trace_callback(None)
                conn.close()
            self.assertEqual(len(rows_csv(data)), 6)
            self.assertTrue(name.endswith('.csv') and 'csv' in kind)
            begins = [i for i, s in enumerate(seen) if s.strip().upper().startswith('BEGIN')]
            self.assertEqual(len(begins), 2, seen)   # the read, then the write of the line
            self.assertTrue(seen[begins[0]].strip().upper() == 'BEGIN')
            self.assertTrue(seen[begins[1]].strip().upper().startswith('BEGIN IMMEDIATE'))
            reads = [i for i, s in enumerate(seen) if 'FROM model_call' in s and s.lstrip().upper().startswith('SELECT') and 'COUNT' not in s.upper()]
            self.assertTrue(reads and all(begins[0] < i < begins[1] for i in reads))
            self.assertTrue(any(s.strip().upper() == 'ROLLBACK' for s in seen[begins[0]:begins[1]]))
            self.assertEqual(sum(1 for s in seen[begins[0]:begins[1]] if 'FROM model_call ' in s and 'COUNT' not in s.upper() and 'JOIN' in s.upper()), 1)   # the rows: one select
