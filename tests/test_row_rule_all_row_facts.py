"""Four facts worked out over every row that reached a person a row rule limits (the review of codex/walk-pairs-leak, reader_probe.ALL_ROW_FACTS). For each,
what the limited person is told must be the same, byte for byte, in a world that differs only in rows kept from them (C1 and C2):

1. A view's latest rule picked the latest row of each key over every row: a later row the person may not read took out the one they may, and the view's
   count and rows dropped (list_views, the explorer).
2. A derived property's new code values (and their rows) were read off the whole version's column profile and shown with its anchors once its trial had a
   problem (list_derived).
3. A pipeline's fan mark was measured over every output row: a person none of whose rows a join repeated still read the mark, and their sum was refused.
4. A chain's create step looked its key up over every row at the submit: two hidden rows holding it refused (409) where one or none passed.

Admin, who reads every row, is told what main tells."""
import base64
import json
import re
import unittest

from ontology_poc_generator.workspace_store import _quote, current_dataset, open_workspace
from tests.test_action_chains import CHAIN, ORDER_ID, PARAMS, ChainTests
from tests.test_derived_new_values import LABELS, PilotFoundation, SAMPLE, part
from tests.test_fan_marking import P1, MarkingTests, line_type, spec
from tests.test_fan_sum import ORDERS as FAN_ORDERS
from tests.test_object_types import LATEST_COMMIT


def load_tests(loader, standard, pattern):
    return unittest.TestSuite(cls(name) for cls in (LatestTests, LatestOrderTests, NewValueTests, FanTests, CreateKeyTests) for name in vars(cls) if name.startswith('test_'))


def text(body) -> str:
    return json.dumps(body, ensure_ascii=False, sort_keys=True)


def timeless(body) -> str:
    """text, without the times of day two services were built at."""
    return re.sub(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?\+00:00', 'T', text(body))


def ids_of(admin) -> dict:
    return {u['username']: u['id'] for u in admin.get('/api/users')[1]['users']}


def add_rows(out, dataset: str, rows: list[dict]) -> None:
    """Rows put into the current version of a dataset in place (no new version, no recheck): what a later import would hold, without the team's state moving."""
    conn = open_workspace(out / 'workspace.sqlite')
    try:
        table = _quote(current_dataset(conn, dataset)['table_name'])
        cols = [c[1] for c in conn.execute(f'PRAGMA table_info({table})')]
        first = dict(zip(cols, conn.execute(f'SELECT * FROM {table} LIMIT 1').fetchone()))
        conn.execute('BEGIN IMMEDIATE')
        for row in rows:
            r = {**first, **row}
            conn.execute(f'INSERT INTO {table} ({", ".join(map(_quote, cols))}) VALUES ({", ".join("?" * len(cols))})', [r[c] for c in cols])
        conn.execute('COMMIT')
    finally:
        conn.close()


class LatestTests(ChainTests):
    """Ann reads only the commitments of quantity 6; 最新承诺 keeps the latest commitment version of each order."""

    def test_a_later_row_kept_from_the_reader_does_not_take_out_the_latest_one_they_read(self):
        with self.service() as (base, out):
            team = self.ready(base)
            ann, bob, admin = team['ann'], team['bob'], team['admin']
            self.assertEqual(ann.post('/api/workspace/types/views', LATEST_COMMIT)[0], 200)
            view = next(v for v in bob.get('/api/workspace/types/commit/views')[1]['views'] if v['name'] == LATEST_COMMIT['name'])
            self.assertEqual(bob.post('/api/workspace/types/views/confirm', {'id': LATEST_COMMIT['name'], 'version': view['version'], 'seen': view['seen']})[0], 200)
            self.assertEqual(admin.post('/api/workspace/row-rules', {'type': 'commit', 'rules': [{'column': '承诺数量', 'value': '6', 'user_ids': [ids_of(admin)['ann']]}]})[0], 200)
            add_rows(out, '订单承诺', [{'订单号': ORDER_ID, '承诺版本': '20', '承诺数量': '6'}])   # a later version Ann reads

            def seen(client):
                line = next(v for v in client.get('/api/workspace/types/commit/views')[1]['views'] if v['name'] == LATEST_COMMIT['name'])
                tables = [client.post('/api/workspace/explore/table', {'query': {'type': 'commit', 'view': LATEST_COMMIT['name'], 'filters': filters}, 'page': 1})
                          for filters in ([], [{'field': '订单号', 'op': 'eq', 'value': ORDER_ID}])]
                self.assertEqual([s for s, _ in tables], [200, 200], tables)
                return text(line), text([t for _, t in tables])

            c2, admin_before = seen(ann), seen(admin)
            add_rows(out, '订单承诺', [{'订单号': ORDER_ID, '承诺版本': '21', '承诺数量': '99'}])   # a still later one, kept from Ann
            c1 = seen(ann)
            self.assertEqual(c1, c2)
            self.assertEqual((json.loads(c1[0])['rows'], json.loads(c1[0])['of']), (6, 6))   # each of her rows is the latest of its order among them (20 for this one), as if 21 were not there
            # admin reads every row: version 21 is the order's latest now, in place of 20 (the count stays, the row moves)
            admin_after = seen(admin)
            self.assertEqual(json.loads(admin_after[0])['rows'], json.loads(admin_before[0])['rows'])
            kept = lambda body: (lambda t: {r[[c['column'] for c in t['columns']].index('承诺版本')] for r in t['rows']})(json.loads(body)[1])
            self.assertEqual((kept(admin_before[1]), kept(admin_after[1])), ({'20'}, {'21'}))


class LatestOrderTests(ChainTests):
    """The security review of f9ab59c6: whether the latest rule's column can be put in order was read off the type the whole version's column profile gives
    it. A hidden commitment version written v21 made it text, and Ann, who reads only the commitments of quantity 6 (all numbers), was told the view cannot
    be read (and refused in the explorer); written 21, she was not."""

    def world(self, base, hidden_version: str) -> dict:
        team = self.ready(base)
        ann, bob, admin = team['ann'], team['bob'], team['admin']
        self.assertEqual(ann.post('/api/workspace/types/views', LATEST_COMMIT)[0], 200)
        view = next(v for v in bob.get('/api/workspace/types/commit/views')[1]['views'] if v['name'] == LATEST_COMMIT['name'])
        self.assertEqual(bob.post('/api/workspace/types/views/confirm', {'id': LATEST_COMMIT['name'], 'version': view['version'], 'seen': view['seen']})[0], 200)
        self.assertEqual(admin.post('/api/workspace/row-rules', {'type': 'commit', 'rules': [{'column': '承诺数量', 'value': '6', 'user_ids': [ids_of(admin)['ann']]}]})[0], 200)
        added = f'订单号,承诺版本,承诺数量,承诺交付日期\n{ORDER_ID},{hidden_version},99,2026-06-29\n'   # a commitment kept from Ann
        status, body = admin.post('/api/workspace/datasets/upload', {'files': [{'filename': '订单承诺.csv', 'content_base64': base64.b64encode(added.encode('utf-8')).decode(),
                                                                                'target': '订单承诺', 'mode': 'update_by_key', 'key_columns': ['订单号', '承诺版本']}]})
        self.assertEqual(status, 200, body)
        return team

    def seen(self, client) -> tuple:
        line = next(v for v in client.get('/api/workspace/types/commit/views')[1]['views'] if v['name'] == LATEST_COMMIT['name'])
        table = client.post('/api/workspace/explore/table', {'query': {'type': 'commit', 'view': LATEST_COMMIT['name'], 'filters': []}, 'page': 1})
        state = re.compile(r'^\S+：原因里|还没有确认$|已确认$')   # what is said of the team's state: why it waits (its cause word) and what it waits on, declassified as above
        queued = [[l for l in i['lines'] if not state.search(l['text'])] for i in client.get('/api/workspace/queue')[1]['items'] if i.get('view') == LATEST_COMMIT['name']]
        status, body = table   # the standing of the definitions it reads is the team's state (D-2's declassified 'state': the v21 version sends the type to needs another look)
        return text({'problems': line['problems'], 'rows': line.get('rows'), 'of': line.get('of')}), text([status, {k: v for k, v in body.items() if k != 'standing'}]), text(queued)

    def test_whether_the_order_column_can_be_put_in_order_is_decided_over_the_readers_rows(self):
        self.maxDiff = None
        said = {}
        for hidden in ('21', 'v21'):
            with self.service() as (base, out):
                team = self.world(base, hidden)
                said[hidden] = self.seen(team['ann'])
                if hidden == 'v21':   # the team's data: admin reads every row, and is told the column cannot be put in order, as on main
                    admin_line = json.loads(self.seen(team['admin'])[0])
        self.assertEqual(said['v21'], said['21'])
        line = json.loads(said['21'][0])
        self.assertEqual((line['problems'], line['rows'], line['of']), ([], 5, 5))   # each of her five commitments is the latest of its order among them
        self.assertTrue(any('排不出先后' in p for p in admin_line['problems']), admin_line)


    def test_a_reader_with_no_rows_or_no_value_in_the_order_column_reads_the_latest_view_as_on_main(self):
        """Correctness review of 769b26de: the rule names only Ann, so Bob reads no commitment; then it names Bob too, for the one commitment with no version.
        Neither time has he a value the order column could fail to be put in order by: no problem, and the explorer answers (on main: 0 of 0 and a 200)."""
        said = {}
        for hidden in ('21', 'v21'):
            with self.service() as (base, out):
                team = self.world(base, hidden)
                admin, bob = team['admin'], team['bob']
                none = self.seen(bob)
                rules = [{'column': '承诺数量', 'value': '6', 'user_ids': [ids_of(admin)['ann']]}, {'column': '承诺数量', 'value': '77', 'user_ids': [ids_of(admin)['bob']]}]
                self.assertEqual(admin.post('/api/workspace/row-rules', {'type': 'commit', 'rules': rules})[0], 200)
                add_rows(out, '订单承诺', [{'订单号': ORDER_ID, '承诺版本': None, '承诺数量': '77'}])   # his one commitment, with no version
                said[hidden] = (none, self.seen(bob))
        self.assertEqual(said['v21'], said['21'])
        for seen in said['21']:
            line = json.loads(seen[0])
            self.assertEqual(line['problems'], [], seen)
            self.assertEqual(json.loads(seen[1])[0], 200, seen[1])
        self.assertEqual((json.loads(said['21'][0][0])['rows'], json.loads(said['21'][0][0])['of']), (0, 0))

    def test_saving_a_latest_view_still_checks_the_order_column_over_every_row(self):
        """Pinned as it is (reader_probe OPEN: object_views.check_definition): the save-time type check reads the whole version's profile, so a hidden v21
        refuses Ann's latest view (400) where 21 lets it be saved. The fix is a design choice, on its own card."""
        said = {}
        for hidden in ('21', 'v21'):
            with self.service() as (base, out):
                team = self.world(base, hidden)
                said[hidden] = team['ann'].post('/api/workspace/types/views', {**LATEST_COMMIT, 'name': '最新承诺二'})[0]
        self.assertEqual(said, {'21': 200, 'v21': 400})

class NewValueTests(PilotFoundation):
    """The pilot sample: 有效订单金额 leaves out 新建, 已取消 and 已退款; rita reads only C001's orders. The update brings an order of C024 (kept from rita) with a
    status no order had (6) in C1, and with a status orders already had (3) in C2; in both, an order of C001 with another new status (7). Then the meanings are written again without 已退款, so the trial has a problem."""

    def people(self, base, *names, roles=None):
        return super().people(base, *names, 'rita', roles=roles)

    def world(self, base, status: str) -> dict:
        team = self.foundation(base)
        update = (SAMPLE / 'orders_update.csv').read_text(encoding='utf-8').replace(',855,6', f',855,{status}').rstrip('\n') + '\nO0999,C001,2026-07-06,10,7\n'   # and one of rita's with a new status: the property waits on the data in both
        status_, body = team['ann'].post('/api/workspace/datasets/upload', {'files': [part('orders_update.csv', update, target='orders', mode='update_by_key', key_columns=['order_id'])]})
        self.assertEqual(status_, 200, body)
        relabelled = [{'value': v, 'label': ('退款完成' if label == '已退款' else label)} for v, label in LABELS.items()]   # no meaning for 6: C2 has no such value
        said = team['ann'].post('/api/workspace/types/meanings', {'id': 'order', 'column': 'status_code', 'values': relabelled})
        self.assertEqual(said[0], 200, said)
        admin = team['admin']
        self.assertEqual(admin.post('/api/workspace/row-rules', {'type': 'order', 'rules': [{'column': 'customer_id', 'value': 'C001', 'user_ids': [ids_of(admin)['rita']]}]})[0], 200)
        return team

    def test_a_new_value_only_rows_kept_from_the_reader_hold_is_not_named_to_them_nor_counted(self):
        lines = {}
        for status in ('6', '3'):
            with self.service() as (base, out):
                team = self.world(base, status)
                lines[status] = {who: self.line(team[who]) for who in ('rita', 'bob', 'admin')}   # the rule names only rita: bob reads no order
        self.assertEqual(timeless(lines['6']['rita']), timeless(lines['3']['rita']))
        self.assertEqual(timeless(lines['6']['bob']), timeless(lines['3']['bob']))
        self.assertEqual((lines['6']['bob']['new_values'], lines['6']['bob']['anchored']), ([], None))
        self.assertEqual((lines['6']['rita']['new_values'], lines['6']['rita']['anchored']), ([], None))
        # admin reads every order: the new value, its row and the anchors, as on main
        self.assertEqual(lines['6']['admin']['new_values'], [{'column': 'status_code', 'value': '6', 'label': '', 'rows': 1}, {'column': 'status_code', 'value': '7', 'label': '', 'rows': 1}])
        self.assertIsNotNone(lines['6']['admin']['anchored'])


class FanTests(MarkingTests):
    """The lines joined to their orders; rita reads customer C2's lines only (O3, one line). In C1 a line of C1's order O1 is repeated by the join (O1 has two
    lines); in C2 that second line names an order there is not, so nothing is repeated."""

    def seen(self, lines) -> dict:
        with self.service() as (base, out):
            team = self.world(base, spec(), line_type('amount'), FAN_ORDERS, lines, people=('ann', 'bob', 'rita'))
            admin, rita = team['admin'], team['rita']
            self.assertEqual(admin.post('/api/workspace/row-rules', {'type': 'order_line', 'rules': [{'column': 'customer', 'value': 'C2', 'user_ids': [ids_of(admin)['rita']]}]})[0], 200)
            said = {'type': rita.get('/api/workspace/types/order_line'), 'explore': rita.get('/api/workspace/explore/order_line'),
                    'sum': rita.post('/api/workspace/query', {'text': 'SELECT sum(l.amount) FROM (l:订单行)'})}
            said['admin'] = {'type': admin.get('/api/workspace/types/order_line')[1], 'sum': admin.post('/api/workspace/query', {'text': 'SELECT sum(l.amount) FROM (l:订单行)'})}
            bob = team['bob']   # the rule names only rita: bob reads no line, so none a join repeated
            said['bob'] = {'type': bob.get('/api/workspace/types/order_line'), 'explore': bob.get('/api/workspace/explore/order_line'),
                           'sum': bob.post('/api/workspace/query', {'text': 'SELECT sum(l.amount) FROM (l:订单行)'})}
            return said

    def test_a_reader_none_of_whose_rows_a_join_repeated_reads_no_mark_and_may_add_them_up(self):
        repeated = [{'line_id': 'L1', 'order_id': 'O1', 'product': 'P1'}, {'line_id': 'L2', 'order_id': 'O1', 'product': 'P2'}, {'line_id': 'L3', 'order_id': 'O3', 'product': 'P3'}]
        single = [repeated[0], {**repeated[1], 'order_id': 'O9'}, repeated[2]]
        c1, c2 = self.seen(repeated), self.seen(single)
        for what in ('type', 'explore', 'sum'):
            self.assertEqual(timeless(c1[what]), timeless(c2[what]), what)
        self.assertEqual(c1['sum'][0], 200, c1['sum'])
        self.assertEqual(timeless(c1['bob']), timeless(c2['bob']))   # a reader with no rows: as if no other row were there
        self.assertEqual(([p.get('fan') for p in c1['bob']['type'][1]['properties'] if p['column'] == 'amount'], c1['bob']['sum'][0]), ([None], 200), c1['bob'])
        # admin reads every line: O1's amount is on two of them, so the mark stays and the sum is refused, as on main
        self.assertEqual([p.get('fan') for p in c1['admin']['type']['properties'] if p['column'] == 'amount'], ['含重复计算：关联后一行变多行'])
        self.assertEqual(c1['admin']['sum'][0], 400)
        self.assertIn(P1, c1['admin']['sum'][1]['error'])


class CreateKeyTests(ChainTests):
    """Ann reads only the commitments of quantity 6. The chain's last step creates a commitment of the order with the version she gives: 7 is held by two rows
    kept from her (7 and 7.0), 8 by one, 9 by none."""

    def test_a_create_key_rows_kept_from_the_runner_hold_reads_as_a_free_one_and_the_approval_stops_it(self):
        with self.service() as (base, out):
            team = self.ready(base)
            ann, admin = team['ann'], team['admin']
            self.assertEqual(admin.post('/api/workspace/row-rules', {'type': 'commit', 'rules': [{'column': '承诺数量', 'value': '6', 'user_ids': [ids_of(admin)['ann']]}]})[0], 200)
            add_rows(out, '订单承诺', [{'订单号': ORDER_ID, '承诺版本': v, '承诺数量': '99'} for v in ('7', '7.0', '8')])
            said = {v: ann.post('/api/workspace/actions/submit', {'action': CHAIN['name'], 'key': {'订单号': ORDER_ID}, 'params': {**PARAMS, '3:承诺版本': v, '3:承诺数量': '6'}, 'reason': 'x'})
                    for v in ('7', '8', '9')}
            self.assertEqual([said[v][0] for v in ('7', '8', '9')], [200, 200, 200], said)
            plain = lambda v: re.sub(r'"record": \d+', '"record": 0', text(said[v][1])).replace(f'+ {v}', '+ V').replace(f'"{v}"', '"V"')
            self.assertEqual(plain('7'), plain('9'))
            self.assertEqual(plain('8'), plain('9'))
            # the approval reads every row: the key two rows hold stops it, and nothing is written (O5)
            decided = admin.post('/api/workspace/actions/decide', {'id': said['7'][1]['record'], 'decision': 'approve'})
            self.assertEqual(decided[0], 409, decided)
            # admin's own submit reads every row, as on main: the key two rows hold is refused
            mine = admin.post('/api/workspace/actions/submit', {'action': CHAIN['name'], 'key': {'订单号': ORDER_ID}, 'params': {**PARAMS, '3:承诺版本': '7', '3:承诺数量': '6'}, 'reason': 'x'})
            self.assertEqual(mine[0], 409, mine)
            # the rule names only Ann: Bob reads no commitment, so whatever key he gives, the object he would create is not one he may read (403, as on main)
            bobs = {v: team['bob'].post('/api/workspace/actions/submit', {'action': CHAIN['name'], 'key': {'订单号': ORDER_ID}, 'params': {**PARAMS, '3:承诺版本': v, '3:承诺数量': '6'}, 'reason': 'x'})
                    for v in ('7', '8', '9')}
            self.assertEqual({v: s for v, (s, _) in bobs.items()}, {'7': 403, '8': 403, '9': 403}, bobs)
            self.assertEqual(text(bobs['7'][1]), text(bobs['9'][1]))
            self.assertEqual(text(bobs['8'][1]), text(bobs['9'][1]))


if __name__ == '__main__':
    unittest.main()
