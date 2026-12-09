"""The workspace audit page through the real service (audit_log): GET /api/workspace/audit, its CSV export and the admin's chain check. Each reader gets the
lines the element pages would show them, under the same per-line rules; hidden means absent. Invented data only."""
import csv
import io
import json
import sqlite3
import unittest
from unittest import mock
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

from ontology_poc_generator import audit_log, downloads
from tests.test_access import Client
from tests.test_object_relations import table_csv
from tests import test_row_rule_leaks_undo as undo
from tests.test_two_person import SigningTestCase

AUDIT = '/api/workspace/audit'
EXPORT = AUDIT + '/export'
VERIFY = AUDIT + '/verify'
THINGS = [{'thing_id': f'T{i}', 'size': str(i)} for i in range(1, 4)]
THING = {'english_name': 'thing', 'name': 'Thing', 'dataset': 'things', 'key': ['thing_id'], 'properties': [{'column': 'thing_id'}, {'column': 'size'}]}


def bearer(token, address=None):
    return {'headers': {'Authorization': f'Bearer {token}', **({'X-Forwarded-For': address} if address else {})}, 'origin': None}


def fetch(client, path, headers=None):
    """A GET as this person, the body as bytes, with the reply's headers."""
    head = dict(headers or {})
    if client.cookie:
        head['Cookie'] = f'{client.cookie_name}={client.cookie}'
    try:
        with urlopen(Request(client.base + path, headers=head), timeout=30) as response:
            return response.status, response.read(), response.headers
    except HTTPError as exc:
        with exc:
            return exc.code, exc.read(), exc.headers


def pages(client, query=None, **more):
    """Every page of the listing for this filter, joined, and how many pages it took."""
    lines, after, count = [], None, 0
    while True:
        status, body = client.get(AUDIT + '?' + urlencode({**(query or {}), **({'after': after} if after else {})}), **more)
        assert status == 200, body
        lines += body['lines']
        count += 1
        after = body['more']
        if not after:
            return lines, count


class AuditCase(SigningTestCase):
    def world(self, base):
        team = self.people(base, 'ann', 'bob', 'vera', roles={'vera': 'viewer'})
        self.assertEqual(team['ann'].post('/api/workspace/datasets/upload', {'files': [table_csv('things.csv', THINGS)]})[0], 200)
        status, body = team['ann'].post('/api/workspace/types', THING)
        self.assertEqual(status, 200, body)
        page = team['bob'].get('/api/workspace/types/thing')[1]
        self.assertEqual(team['bob'].post('/api/workspace/types/confirm', {'id': 'thing', 'version': page['version'], 'seen': page['seen']})[0], 200)
        self.ids = {u['username']: u['id'] for u in team['admin'].get('/api/users')[1]['users']}
        return team


class ListingTests(AuditCase):
    def test_a_viewer_reads_exactly_their_own_lines(self):
        with self.service() as (base, out):
            team = self.world(base)
            vera = team['vera']
            self.assertEqual(vera.post('/api/auth/password', {'current': 'correct horse battery', 'new': 'another good one 9'})[0], 200)
            lines, _ = pages(vera)
            with sqlite3.connect(out / 'workspace.sqlite') as conn:
                own = conn.execute('SELECT COUNT(*) FROM log WHERE user_id = ?', (self.ids['vera'],)).fetchone()[0]
            self.assertGreater(own, 0)
            self.assertEqual(len(lines), own)
            self.assertTrue(all(line['user_id'] == self.ids['vera'] for line in lines))

    def test_an_admin_reads_every_line_and_a_builder_the_elements_they_may_open(self):
        with self.service() as (base, out):
            team = self.world(base)
            with sqlite3.connect(out / 'workspace.sqlite') as conn:
                total = conn.execute('SELECT COUNT(*) FROM log').fetchone()[0]
            lines, _ = pages(team['admin'])
            self.assertEqual(len(lines), total)
            ann = pages(team['ann'])[0]
            self.assertTrue({'objtype:thing', 'dataset:things'} <= {line['element_id'] for line in ann})
            self.assertFalse([line for line in ann if line['element_id'].startswith('user:') and line['user_id'] != self.ids['ann']])   # others' account lines: admin only

    def test_an_unknown_prefix_is_admin_only(self):
        with self.service() as (base, out):
            team = self.world(base)
            with sqlite3.connect(out / 'workspace.sqlite') as conn:
                conn.execute('UPDATE log SET element_id = ?, user_id = ? WHERE rowid = (SELECT MAX(rowid) FROM log WHERE element_id = ?)', ('futurekind:x', self.ids['root'], 'objtype:thing'))   # by root: nobody else's own
            for who in ('ann', 'bob'):
                self.assertNotIn('futurekind:x', {line['element_id'] for line in pages(team[who])[0]}, who)
            self.assertIn('futurekind:x', {line['element_id'] for line in pages(team['admin'])[0]})

    def test_a_hidden_element_filter_answers_like_a_missing_one(self):
        with self.service() as (base, _):
            team = self.world(base)
            self.assertEqual(team['admin'].post('/api/workspace/permissions', {'type': 'thing', 'visible_to': [self.ids['bob']]})[0], 200)
            ann = team['ann']
            hidden = ann.get(AUDIT + '?element=objtype:thing')
            missing = ann.get(AUDIT + '?element=objtype:nothing')
            self.assertEqual(hidden, missing)
            self.assertEqual(hidden, (200, {'lines': [], 'more': None}))
            self.assertFalse([line for line in pages(ann)[0] if line['element_id'] in ('objtype:thing', 'dataset:things')])
            self.assertTrue(pages(team['bob'], {'element': 'objtype:thing'})[0])

    def test_no_rowid_count_or_head_reaches_a_non_admin(self):
        with self.service() as (base, _):
            team = self.world(base)
            for who in ('ann', 'vera'):
                lines = pages(team[who])[0]
                self.assertTrue(lines, who)
                self.assertFalse([line for line in lines if 'n' in line or 'hash' in line], who)
                status, body = team[who].get(AUDIT)
                self.assertEqual(set(body), {'lines', 'more'})
                self.assertEqual(team[who].get(VERIFY)[0], 403, who)
                status, data, headers = fetch(team[who], EXPORT)
                self.assertEqual(status, 200)
                self.assertIsNone(headers.get('X-OntoPoc-Audit-Head'))
                self.assertNotIn('ip', next(csv.reader(io.StringIO(data.decode('utf-8-sig')))))
            admin = pages(team['admin'])[0]
            self.assertTrue(all(isinstance(line['n'], int) for line in admin))

    def test_the_filters_narrow_by_person_token_element_kind_and_time(self):
        with self.service() as (base, _):
            team = self.world(base)
            admin = team['admin']
            made = team['ann'].post('/api/auth/tokens', {'label': 'ann agent', 'scope': 'all'})[1]
            agent = Client(base)
            self.assertEqual(agent.post('/api/workspace/type-groups', {'name': 'Kit', 'types': ['thing']}, **bearer(made['token']))[0], 200)
            by_ann = pages(admin, {'who': self.ids['ann']})[0]
            self.assertTrue(by_ann and all(line['user_id'] == self.ids['ann'] for line in by_ann))
            token_id = next(t['id'] for t in team['ann'].get('/api/auth/tokens')[1]['tokens'])
            by_token = pages(admin, {'token': token_id})[0]
            self.assertTrue(by_token and all(line['token']['id'] == token_id for line in by_token))
            by_element = pages(admin, {'element': 'objtype:thing'})[0]
            self.assertTrue(by_element and all(line['element_id'] == 'objtype:thing' for line in by_element))
            confirmed = pages(admin, {'kind': 'confirmed'})[0]
            self.assertTrue(confirmed and all(line['change'] == 'confirmed' for line in confirmed))
            self.assertEqual(pages(admin, {'to': '2000-01-01'})[0], [])
            self.assertEqual(len(pages(admin, {'from': '2000-01-01'})[0]), len(pages(admin)[0]))
            self.assertEqual(admin.get(AUDIT + '?who=ann')[0], 400)
            self.assertEqual(admin.get(AUDIT + '?from=yesterday')[0], 400)
            self.assertEqual(admin.get(AUDIT + '?after=forged.cursor')[0], 400)

    def test_a_cursor_is_bound_to_its_filter(self):
        with self.service() as (base, _):
            team = self.world(base)
            with mock.patch.object(audit_log, 'PAGE', 2):
                first = team['admin'].get(AUDIT)[1]
                self.assertTrue(first['more'])
                self.assertEqual(team['admin'].get(AUDIT + '?' + urlencode({'kind': 'confirmed', 'after': first['more']}))[0], 400)
                self.assertEqual(team['ann'].get(AUDIT + '?' + urlencode({'after': first['more']}))[0], 400)   # another reader's cursor


class AddressTests(AuditCase):
    def test_an_address_reaches_only_an_admin_and_its_owner(self):
        with self.service(trusted_proxies=['127.0.0.1']) as (base, _):
            team = self.world(base)
            made = team['ann'].post('/api/auth/tokens', {'label': 'ann agent', 'scope': 'all'})[1]
            agent = Client(base)
            self.assertEqual(agent.post('/api/workspace/type-groups', {'name': 'Kit', 'types': ['thing']}, **bearer(made['token'], '198.51.100.23'))[0], 200)
            seen = lambda who: {line.get('ip') for line in pages(team[who])[0] if line['token'] is not None}
            self.assertIn('198.51.100.23', seen('admin'))
            self.assertIn('198.51.100.23', seen('ann'))   # her own token's line
            self.assertEqual(seen('bob'), {None})   # the group line of a type he may open, without the address
            token_view = pages(agent, **bearer(made['token'], '198.51.100.23'))[0]
            self.assertTrue(token_view)
            self.assertFalse([line for line in token_view if line.get('ip')])   # a token never reads an address
            status, data, _ = fetch(team['admin'], EXPORT)
            self.assertIn('198.51.100.23', data.decode('utf-8-sig'))
            status, data, _ = fetch(team['bob'], EXPORT)
            self.assertNotIn('198.51.100.23', data.decode('utf-8-sig'))

    def test_a_tokens_reads_write_nothing_and_its_write_keeps_the_address(self):
        with self.service(trusted_proxies=['127.0.0.1']) as (base, out):
            team = self.world(base)
            made = team['ann'].post('/api/auth/tokens', {'label': 'ann agent', 'scope': 'all'})[1]
            agent = Client(base)
            count = lambda: sqlite3.connect(out / 'workspace.sqlite').execute('SELECT COUNT(*) FROM log').fetchone()[0]
            before = count()
            for address in ('198.51.100.23', '198.51.100.24'):
                self.assertEqual(agent.get('/api/workspace/types', **bearer(made['token'], address))[0], 200)
            self.assertEqual(count(), before)   # a read writes nothing, whatever the address
            status, body = agent.post('/api/workspace/type-groups', {'name': 'Agent group', 'types': ['thing']}, **bearer(made['token'], '198.51.100.25'))
            self.assertEqual(status, 200, body)
            with sqlite3.connect(out / 'workspace.sqlite') as conn:
                self.assertEqual(conn.execute('SELECT DISTINCT ip FROM log WHERE rowid > ? AND token_id IS NOT NULL', (before,)).fetchall(), [('198.51.100.25',)])
            self.assertIsNone(team['admin'].get(VERIFY)[1]['first_break'])

    def test_a_filter_that_is_no_number_or_date_is_a_400_never_a_dropped_connection(self):
        import random
        with self.service() as (base, _):
            team = self.world(base)
            admin = team['admin']
            odd = ['²', '١٢', '1e3', '-1', ' 7', '9' * 40, '2026-02-30', '2026-12-01T25:00', '\x00', '%', "'", '😀', 'x' * 400, '']
            rnd = random.Random(20261209)
            odd += [''.join(rnd.choice('0123456789-T:+Z ²٣abc\'"%') for _ in range(rnd.randint(1, 30))) for _ in range(40)]
            for key in ('who', 'token', 'element', 'kind', 'from', 'to'):
                for value in odd:
                    for path in (AUDIT, EXPORT):
                        with self.subTest(key=key, value=value, path=path):
                            status = fetch(admin, path + '?' + urlencode({key: value}))[0]
                            self.assertIn(status, (200, 400))
            self.assertEqual(admin.get(AUDIT + '?' + urlencode({'who': '²'}))[0], 400)


class ExportTests(AuditCase):
    def test_the_export_equals_the_pages_joined(self):
        with self.service() as (base, out):
            team = self.world(base)
            total = lambda: sqlite3.connect(out / 'workspace.sqlite').execute('SELECT COUNT(*) FROM log').fetchone()[0]
            i = 0
            while total() < 250:   # through the one append, so the chain holds
                self.assertEqual(team['ann'].post('/api/workspace/type-groups', {'name': f'G{i}', 'types': ['thing']})[0], 200)
                i += 1
            have = total()
            for who in ('admin', 'ann'):
                with self.subTest(who=who):
                    lines, count = pages(team[who])
                    if who == 'admin':
                        self.assertEqual((len(lines), count), (have, -(-have // 100)))
                        self.assertGreaterEqual(count, 3)
                    status, data, _ = fetch(team[who], EXPORT)
                    rows = list(csv.reader(io.StringIO(data.decode('utf-8-sig'))))
                    self.assertEqual(status, 200)
                    self.assertEqual(rows[1:], [audit_log.csv_row(line, who == 'admin') for line in lines])

    def test_export_cells_are_escaped(self):
        with self.service() as (base, out):
            team = self.world(base)
            with sqlite3.connect(out / 'workspace.sqlite') as conn:   # a cell that starts with = (the chain breaks there; the export is still written)
                conn.execute('UPDATE log SET who = ? WHERE rowid = (SELECT MAX(rowid) FROM log)', ('=HYPERLINK("http://x")',))
            status, data, _ = fetch(team['admin'], EXPORT)
            text = data.decode('utf-8-sig')
            self.assertNotIn(',=HYPERLINK', text)
            self.assertIn("'=HYPERLINK", text)

    def test_export_past_100000_is_413(self):
        with self.service() as (base, _):
            team = self.world(base)
            with mock.patch.object(downloads, 'MAX_ROWS', 3):
                status, data, _ = fetch(team['admin'], EXPORT)
            self.assertEqual(status, 413, data)

    def test_the_admins_export_names_the_head(self):
        with self.service() as (base, _):
            team = self.world(base)
            status, _, headers = fetch(team['admin'], EXPORT)
            check = team['admin'].get(VERIFY)[1]
            self.assertEqual(headers['X-OntoPoc-Audit-Head'], f'{check["lines"]}:{check["head"][:12]}')


class ChainCheckTests(AuditCase):
    def test_a_raw_edit_is_named_by_the_check(self):
        with self.service() as (base, out):
            team = self.world(base)
            admin = team['admin']
            self.assertEqual(admin.get(VERIFY)[1]['first_break'], None)
            with sqlite3.connect(out / 'workspace.sqlite') as conn:
                target = conn.execute("SELECT rowid FROM log WHERE change = 'confirmed' ORDER BY rowid LIMIT 1").fetchone()[0]
                conn.execute("UPDATE log SET who = 'Mallory' WHERE rowid = ?", (target,))
            got = admin.get(VERIFY)[1]
            self.assertEqual((got['first_break'], got['breaks']), (target, 1))

    def test_dataset_delete_and_recreate_still_verifies(self):
        with self.service() as (base, out):
            team = self.world(base)
            ann, admin = team['ann'], team['admin']
            self.assertEqual(ann.post('/api/workspace/datasets/upload', {'files': [table_csv('spare.csv', THINGS)]})[0], 200)
            self.assertEqual(ann.post('/api/workspace/datasets/delete', {'name': 'spare'})[0], 200)
            self.assertEqual(ann.post('/api/workspace/datasets/upload', {'files': [table_csv('spare.csv', THINGS)]})[0], 200)
            self.assertEqual(admin.get(VERIFY)[1]['first_break'], None)
            with sqlite3.connect(out / 'workspace.sqlite') as conn:
                deleted = conn.execute("SELECT element_id, after_json FROM log WHERE change = 'deleted'").fetchone()
                renamed = [r for (r,) in conn.execute("SELECT rowid FROM log WHERE element_id = ? AND change <> 'deleted' ORDER BY rowid", (deleted[0],))]
                self.assertTrue(renamed)
                self.assertEqual(json.loads(deleted[1]), {'renamed_from': 'dataset:spare', 'lines': len(renamed), 'first': renamed[0], 'last': renamed[-1]})
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM log WHERE element_id = 'dataset:spare'").fetchone()[0], 1)   # the new one starts clean

    def test_a_line_renamed_to_another_datasets_deleted_id_breaks(self):
        with self.service() as (base, out):
            team = self.world(base)
            ann = team['ann']
            self.assertEqual(ann.post('/api/workspace/datasets/upload', {'files': [table_csv('spare.csv', THINGS)]})[0], 200)
            self.assertEqual(ann.post('/api/workspace/datasets/delete', {'name': 'spare'})[0], 200)
            with sqlite3.connect(out / 'workspace.sqlite') as conn:
                gone = conn.execute("SELECT element_id FROM log WHERE change = 'deleted'").fetchone()[0]
                target = conn.execute("SELECT rowid FROM log WHERE element_id = 'dataset:things' ORDER BY rowid LIMIT 1").fetchone()[0]
                conn.execute('UPDATE log SET element_id = ? WHERE rowid = ?', (gone, target))
            self.assertEqual(team['admin'].get(VERIFY)[1]['first_break'], target)


    def deleted_and_made_again(self, team, out):
        ann = team['ann']
        self.assertEqual(ann.post('/api/workspace/datasets/upload', {'files': [table_csv('spare.csv', THINGS)]})[0], 200)
        self.assertEqual(ann.post('/api/workspace/datasets/delete', {'name': 'spare'})[0], 200)
        self.assertEqual(ann.post('/api/workspace/datasets/upload', {'files': [table_csv('spare.csv', THINGS)]})[0], 200)
        self.assertEqual(team['admin'].get(VERIFY)[1]['first_break'], None)
        conn = sqlite3.connect(out / 'workspace.sqlite')
        self.addCleanup(conn.close)
        return conn, conn.execute("SELECT element_id FROM log WHERE change = 'deleted'").fetchone()[0]

    def test_a_renamed_line_put_back_under_its_old_id_breaks(self):
        with self.service() as (base, out):
            team = self.world(base)
            conn, gone = self.deleted_and_made_again(team, out)
            target = conn.execute("SELECT rowid FROM log WHERE element_id = ? AND change <> 'deleted' ORDER BY rowid LIMIT 1", (gone,)).fetchone()[0]
            with conn:
                conn.execute("UPDATE log SET element_id = 'dataset:spare' WHERE rowid = ?", (target,))
            self.assertEqual(team['admin'].get(VERIFY)[1]['first_break'], target)

    def test_a_line_written_after_the_removal_renamed_into_it_breaks(self):
        with self.service() as (base, out):
            team = self.world(base)
            conn, gone = self.deleted_and_made_again(team, out)
            target = conn.execute("SELECT rowid FROM log WHERE element_id = 'dataset:spare'").fetchone()[0]
            with conn:
                conn.execute('UPDATE log SET element_id = ? WHERE rowid = ?', (gone, target))
            self.assertEqual(team['admin'].get(VERIFY)[1]['first_break'], target)

    def test_a_renamed_line_removed_with_the_chain_relinked_is_still_found(self):
        with self.service() as (base, out):
            team = self.world(base)
            conn, gone = self.deleted_and_made_again(team, out)
            deleted = conn.execute("SELECT rowid FROM log WHERE change = 'deleted'").fetchone()[0]
            with conn:   # the last renamed line taken out, and every later hash worked out again: only the removal's count and range can tell
                last = conn.execute("SELECT MAX(rowid) FROM log WHERE element_id = ? AND change <> 'deleted'", (gone,)).fetchone()[0]
                conn.execute('DELETE FROM log WHERE rowid = ?', (last,))
                renamed = json.loads(conn.execute("SELECT after_json FROM log WHERE change = 'deleted'").fetchone()[0])
                previous = conn.execute('SELECT hash FROM log WHERE rowid < ? ORDER BY rowid DESC LIMIT 1', (last,)).fetchone()[0]
                for row in conn.execute(f'SELECT rowid, {", ".join(audit_log.BODY)} FROM log WHERE rowid > ? ORDER BY rowid', (last,)).fetchall():
                    values = list(row[1:])
                    if values[2] == gone and values[3] != 'deleted':
                        values[2] = renamed['renamed_from']
                    previous = audit_log.link(previous, values)
                    conn.execute('UPDATE log SET hash = ? WHERE rowid = ?', (previous, row[0]))
            self.assertEqual(team['admin'].get(VERIFY)[1]['first_break'], deleted)


class RemovalTests(unittest.TestCase):
    def test_removals_of_one_name_in_one_second_still_verify(self):
        from ontology_poc_generator import workspace_datasets
        from ontology_poc_generator.workspace_store import import_records, open_workspace
        conn = open_workspace(':memory:')
        self.addCleanup(conn.close)
        with mock.patch.object(workspace_datasets, '_now_text', return_value='2026-12-09T10:00:00+00:00'):
            for i in range(3):
                import_records(conn, 'spare', [{'id': str(i)}], 'upload', f'{i:064d}', who='Ann')
                workspace_datasets.delete_dataset(conn, 'spare', 'Ann', [])
        self.assertEqual(conn.execute("SELECT COUNT(DISTINCT element_id) FROM log WHERE change = 'deleted'").fetchone()[0], 1)   # one id, three removals
        got = audit_log.verify(conn)
        self.assertEqual((got['first_break'], got['breaks']), (None, 0))


class ScanTests(unittest.TestCase):
    """The listing as the module answers it, on a log most of which a builder may not read: what SQL hands to Python, the order of the pages, the slot."""
    ANN = {'id': 2, 'role': 'builder', 'display_name': 'Ann'}
    TIME = '2026-12-01T10:00:00+00:00'

    def setUp(self):
        from ontology_poc_generator.workspace_store import open_workspace
        self.conn = open_workspace(':memory:')
        self.addCleanup(self.conn.close)
        for i in range(400):   # the admins' lines (an element no page opens, not hers), and hers
            audit_log.log_chain.append(self.conn, self.TIME, 'Root', f'setting:s{i}', 'setting_changed', None, None, 1, via_token=None, token=None, ip=None)
        self.mine = [audit_log.log_chain.append(self.conn, self.TIME, 'Ann', f'note:{i}', 'noted', None, None, 2, via_token=None, token=None, ip=None) for i in range(150)]

    def joined(self, user, between=None):
        lines, after = [], None
        while True:
            body = audit_log.listing(self.conn, user, {'after': [after]} if after else {})
            lines += body['lines']
            after = body['more']
            if between:
                between()
                between = None
            if not after:
                return lines

    def test_sql_hands_python_only_the_lines_a_builder_may_read(self):
        with mock.patch.object(audit_log, '_line', wraps=audit_log._line) as seen:
            lines = self.joined(self.ANN)
        self.assertEqual(len(lines), 150)
        self.assertLessEqual(seen.call_count, 150 + 2)

    def test_pages_follow_a_stable_key_when_lines_of_the_same_second_arrive_between_them(self):
        def more():
            for i in range(5):
                audit_log.log_chain.append(self.conn, self.TIME, 'Ann', f'note:late{i}', 'noted', None, None, 2, via_token=None, token=None, ip=None)
        lines = self.joined(self.ANN, between=more)
        named = [line['element_id'] for line in lines]
        self.assertEqual(len(named), len(set(named)))
        self.assertEqual(set(named), {f'note:{i}' for i in range(150)})

    def test_a_long_scan_and_an_export_take_a_heavy_work_slot(self):
        with mock.patch.object(audit_log.heavy_work, 'need') as need:
            audit_log.listing(self.conn, None, {})
            self.assertEqual(need.call_count, 0)
            with mock.patch.object(audit_log, 'SCAN_BOUND', 50):
                audit_log.listing(self.conn, None, {})
            self.assertEqual(need.call_count, 1)
            audit_log.export(self.conn, self.ANN, {})
            self.assertEqual(need.call_count, 2)


class RendererTests(AuditCase):
    def test_type_page_log_is_unchanged_and_the_audit_line_renders_it_the_same(self):
        with self.service() as (base, _):
            team = self.world(base)
            for who in ('admin', 'ann'):
                page = team[who].get('/api/workspace/types/thing/log')[1]['log']
                ours = [line['view'] for line in pages(team[who])[0] if line['element_id'] in ('objtype:thing', 'dataset:things')]
                self.assertEqual(ours, page, who)


class LimitedBuilderTests(undo.UndoTests):   # its world and helpers; only the test below runs here (load_tests)
    def test_a_limited_builder_never_sees_an_action_line_about_a_hidden_row(self):
        SET_AMOUNT = undo.SET_AMOUNT
        with self.service() as (base, _):
            team = self.ready(base)
            self.approved(team, 'admin', {'action': SET_AMOUNT['name'], 'key': {'order_id': 'O3'}, 'params': {'amount': '901'}})   # south: hidden from lim
            self.approved(team, 'admin', {'action': SET_AMOUNT['name'], 'key': {'order_id': 'O1'}, 'params': {'amount': '101'}})   # north
            lims = [line for line in pages(team['lim'])[0] if line['change'].startswith('action_')]
            admins = [line for line in pages(team['admin'])[0] if line['change'].startswith('action_')]
            self.assertTrue(lims)
            self.assertLess(len(lims), len(admins))
            self.assertNotIn('O3', json.dumps(lims, ensure_ascii=False))
            self.assertNotIn('901', json.dumps(lims, ensure_ascii=False))
            self.assertIn('O3', json.dumps(admins, ensure_ascii=False))
            page = team['lim'].get('/api/workspace/actions/' + quote(SET_AMOUNT['name']))[1]['log']
            self.assertEqual([line['view'] for line in pages(team['lim'])[0] if line['element_id'] == 'objaction:' + SET_AMOUNT['name']], page)


def load_tests(loader, standard, pattern):
    own = (ListingTests, AddressTests, ExportTests, ChainCheckTests, RemovalTests, ScanTests, RendererTests)
    suite = unittest.TestSuite(loader.loadTestsFromTestCase(cls) for cls in own)
    suite.addTest(LimitedBuilderTests('test_a_limited_builder_never_sees_an_action_line_about_a_hidden_row'))
    return suite
