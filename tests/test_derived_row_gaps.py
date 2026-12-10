"""A derived property's values belong to rows by their row number in the dataset table, not by their place among the rows (G6 step 2, the oracle fix).

derived_properties.evaluate keys each value by the row's number in its table. For a person a row rule limits, it worked out the values on a copy of the rows
whose number was in a set of *places* (row_rules.positions counts from 1 in row order); and the readers (the Q&A rows, a view's count, the objects tab, the
explorer, a read with a token) looked the values up by place. The two agree only while the row numbers run 1..n with no gap. Here the first order's row is
taken out of the table (as tests.test_query_sql does to every table): the places then sit one row ahead of the row numbers, and

  - lim, whom a row rule gives the north orders only (O2 and O4 once O1 is gone), got the copy of rows 1 and 3: row 3 is O3, a south order they may not read.
    O4 then read O3's doubled amount (1800), a view counted O4 as kept for O3's amount, and the customer C2 (whose orders are all in the south) read one order;
  - everyone read each order after the gap with the doubled amount of the order before it.

Each reader must give every order its own value, and lim nothing worked out from a row they cannot read. The same mix-up was in two more readers that copy
a row-limited person's rows by place: a relation check (object_relations.check_relation) and the counts of an AI-generated property's values
(ai_properties.values_line, whose values are kept by row number)."""
from __future__ import annotations

import io
import json

import openpyxl

from ontology_poc_generator import notices, query_sql
from ontology_poc_generator.workspace_store import _quote, open_workspace
from tests import test_row_rule_leaks as leaks
from tests.test_ai_property import TICKET, AiPropertyCase
from tests.test_downloads import fetch, sheet_rows
from tests.test_object_relations import table_csv
from tests.test_pipeline_llm import TICKETS, RowModel
from tests.test_relation_depth import PAIRS, TAG_POINTS, DepthCase, number, sql_db

DOUBLED = {'type': 'order', 'english_name': 'doubled', 'name': 'Doubled', 'kind': 'function', 'expression': 'amount * 2'}
BIG = {'name': 'BigOrders', 'type': 'order', 'filters': [], 'derived': [{'property': 'doubled', 'op': 'at_least', 'value': 1000}]}   # O3 only (900 * 2)
# once O1 is gone: O2 (C5, north, 150), O3 (C2, south, 900), O4 (C3, north, 200), O5 (C3, south, 300), O6 (C2, south, 200)
ADMIN_DOUBLED = {'O2': '300', 'O3': '1800', 'O4': '400', 'O5': '600', 'O6': '400'}
LIM_DOUBLED = {'O2': '300', 'O4': '400'}
NONE = ['0', '0', None, None, None]
ADMIN_STATS = {'C1': NONE, 'C2': ['2', '1', '1100', '550', '200'], 'C3': ['2', '1', '500', '250', '300'], 'C4': NONE, 'C5': ['1', '0', '150', '150', '150']}
LIM_STATS = {'C1': NONE, 'C2': NONE, 'C3': ['1', '0', '200', '200', '200'], 'C4': NONE, 'C5': ['1', '0', '150', '150', '150']}


class DerivedValuesAcrossARowGap(leaks.LeakCase):
    def gapped(self, base, out):
        """The leak world with the per-row formula Doubled and the view Big orders on it (both confirmed), then O1's row taken out of the orders table."""
        team = self.world(base)
        ann, bob = team['ann'], team['bob']
        rules = [{'column': 'region', 'value': 'north', 'user_ids': [self.ids['lim']]}, {'column': '', 'value': '', 'user_ids': [self.ids['ann'], self.ids['bob']]}]
        self.assertEqual(team['admin'].post('/api/workspace/row-rules', {'type': 'order', 'rules': rules})[0], 200)   # Bob reads every order too: he confirms
        self.assertEqual(ann.post('/api/workspace/types/derived', DOUBLED)[0], 200)
        self.assertEqual(self.confirm(bob, DOUBLED)[0], 200)
        status, body = ann.post('/api/workspace/types/views', BIG)
        self.assertEqual(status, 200, body)
        shown = next(v for v in bob.get('/api/workspace/types/order/views')[1]['views'] if v['name'] == BIG['name'])
        status, body = bob.post('/api/workspace/types/views/confirm', {'id': BIG['name'], 'version': shown['version'], 'seen': shown['seen']})
        self.assertEqual(status, 200, body)
        conn = open_workspace(out / 'workspace.sqlite')
        try:
            table = conn.execute("SELECT d.table_name FROM dataset d JOIN current_dataset c ON c.dataset_id = d.id WHERE d.name = 'orders'").fetchone()[0]
            conn.execute('BEGIN IMMEDIATE')
            self.assertEqual(conn.execute(f'DELETE FROM {_quote(table)} WHERE order_id = ?', ('O1',)).rowcount, 1)
            conn.execute('COMMIT')
        finally:
            conn.close()
        query_sql.KEY_CHECKS.clear()   # the table was changed in place, which no import does
        return team

    def table_values(self, client, type_name, key, names):
        shown = self.objects(client, type_name)
        columns = [c['name'] for c in shown['columns']]
        return {row[columns.index(key)]: [row[columns.index(n)] for n in names] for row in shown['rows']}

    def test_the_objects_tab_and_a_download_give_each_row_its_own_value(self):
        with self.service() as (base, out):
            team = self.gapped(base, out)
            for who, doubled, stats in (('admin', ADMIN_DOUBLED, ADMIN_STATS), ('lim', LIM_DOUBLED, LIM_STATS)):
                client = team[who]
                self.assertEqual({k: v[0] for k, v in self.table_values(client, 'order', 'order_id', ['Doubled']).items()}, doubled, who)
                self.assertEqual(self.table_values(client, 'customer', 'customer_id', leaks.NAMES), stats, who)
                status, headers, data = fetch(client, '/api/workspace/types/order/download')
                self.assertEqual(status, 200, data[:200])
                rows = sheet_rows(openpyxl.load_workbook(io.BytesIO(data)))
                head = rows[0]
                self.assertEqual({r[head.index('order_id')]: r[head.index('Doubled')] for r in rows[1:] if r[head.index('order_id')]}, doubled, who)

    def test_the_explorer_gives_each_row_its_own_value(self):
        with self.service() as (base, out):
            team = self.gapped(base, out)
            for who, doubled, stats in (('admin', ADMIN_DOUBLED, ADMIN_STATS), ('lim', LIM_DOUBLED, LIM_STATS)):
                client = team[who]
                status, table = client.post('/api/workspace/explore/table', {'query': {'type': 'order'}})
                self.assertEqual(status, 200, table)
                columns = [c['name'] for c in table['columns']]
                self.assertEqual({r[columns.index('order_id')]: r[columns.index('Doubled')] for r in table['rows']}, doubled, who)
                status, table = client.post('/api/workspace/explore/table', {'query': {'type': 'customer'}})
                self.assertEqual(status, 200, table)
                columns = [c['name'] for c in table['columns']]
                self.assertEqual({r[columns.index('customer_id')]: [r[columns.index(n)] for n in leaks.NAMES] for r in table['rows']}, stats, who)

    def test_query_and_a_view_count_each_row_by_its_own_value(self):
        with self.service(gateway=None) as (base, out):
            team = self.gapped(base, out)
            for who, doubled, stats in (('admin', ADMIN_DOUBLED, ADMIN_STATS), ('lim', LIM_DOUBLED, LIM_STATS)):
                client = team[who]
                status, grouped = client.post('/api/workspace/query', {'text': 'SELECT o.Doubled, count(o) FROM (o:Order) GROUP BY o.Doubled'})
                self.assertEqual(status, 200, grouped)
                expected = {}
                for v in doubled.values():
                    expected[v] = expected.get(v, 0) + 1
                self.assertEqual((grouped['answer']['without_value'], dict(map(tuple, grouped['answer']['groups']))), (0, expected), who)
                status, grouped = client.post('/api/workspace/query', {'text': 'SELECT c.OrderCount, count(c) FROM (c:Customer) GROUP BY c.OrderCount'})
                self.assertEqual(status, 200, grouped)
                counts = {}
                for v in stats.values():
                    counts[v[0]] = counts.get(v[0], 0) + 1
                self.assertEqual(dict(map(tuple, grouped['answer']['groups'])), counts, who)
                kept = sum(int(v) >= 1000 for v in doubled.values())   # admin: O3; lim: none (O3 is not theirs)
                view = next(v for v in client.get('/api/workspace/types/order/views')[1]['views'] if v['name'] == BIG['name'])
                self.assertEqual((view['rows'], view['of']), (kept, len(doubled)), who)
                status, answer = client.post('/api/workspace/query', {'text': f'SELECT count(o) FROM (o:Order) WHERE o IN VIEW {BIG["name"]}'})
                self.assertEqual(status, 200, answer)
                self.assertEqual(answer.get('answer', {}).get('total', 0), kept, (who, answer))

    def test_a_read_with_a_token_gives_each_row_its_own_value(self):
        with self.service() as (base, out):
            team = self.gapped(base, out)
            admin = team['admin']
            for who, doubled, stats in (('lim', LIM_DOUBLED, LIM_STATS), ('ann', ADMIN_DOUBLED, ADMIN_STATS)):
                status, made = admin.post('/api/users/tokens', {'user_id': self.ids[who], 'label': 'reader'})
                self.assertEqual(status, 200, made)
                bearer = {'headers': {'Authorization': f'Bearer {made["token"]}'}, 'origin': None}
                status, body = admin.post('/api/workspace/agent/derived', {'type': 'order', 'name': 'doubled'}, **bearer)
                self.assertEqual(status, 200, body)
                self.assertEqual({o['key']['order_id']: None if o['value'] is None else str(o['value']) for o in body['objects']}, doubled, who)
                status, body = admin.post('/api/workspace/agent/derived', {'type': 'customer', 'name': 'order_count'}, **bearer)
                self.assertEqual(status, 200, body)
                self.assertEqual({o['key']['customer_id']: None if o['value'] is None else str(o['value']) for o in body['objects']}, {c: v[0] for c, v in stats.items()}, who)

    def test_a_relation_check_by_a_row_limited_builder_counts_their_own_rows(self):
        with self.service() as (base, out):
            team = self.gapped(base, out)
            lim = team['lim']
            self.assertEqual(lim.post('/api/workspace/datasets/upload', {'files': [table_csv('guess.csv', [{'guess_id': 'G1', 'value': '900'}])]})[0], 200)   # O3's amount
            status, body = lim.post('/api/workspace/types', {'english_name': 'guess', 'name': 'Guess', 'dataset': 'guess', 'key': ['guess_id'], 'properties': [{'column': 'guess_id'}, {'column': 'value'}]})
            self.assertEqual(status, 200, body)
            status, checked = lim.post('/api/workspace/relations', {'english_name': 'probe', 'name': 'Probe', 'from': 'order', 'to': 'guess', 'cardinality': 'many_to_one',
                                                                     'from_column': 'amount', 'to_column': 'value'})
            self.assertEqual(status, 200, checked)
            self.assertEqual((checked['numbers']['rows'], checked['numbers']['matched']), (2, 0))   # O2 and O4, neither of 900


class AiValuesAcrossARowGap(AiPropertyCase):
    def test_the_ai_property_card_counts_the_values_of_the_readers_own_rows(self):
        state = TICKETS[0]['处理状态']
        mine = [i for i, r in enumerate(TICKETS, 1) if r['处理状态'] == state]   # lim's row numbers; row 1, one of them, is taken out below
        texts = {TICKETS[i - 1]['问题描述'] for i in mine}
        # a ticket lim does not read whose row number is the place, once row 1 is gone, of one lim does: counted by place, its failure would show to lim
        hidden = next(TICKETS[p - 1]['问题描述'] for p in range(2, len(TICKETS)) if p + 1 in mine and p not in mine and TICKETS[p - 1]['问题描述'] not in texts)
        shown = {}
        for fail in ((hidden,), ()):
            model = RowModel()
            with self.service(gateway=model) as (base, out):
                team = self.team(base, 'lim')
                self.create(team['ann'])
                self.assertTrue(self.review(team['ann'])['passed'])
                model.fail = set(fail)
                self.assertEqual(self.act(team['ann'], 'recompute')[0], 200)
                admin = team['admin']
                ids = {u['username']: u['id'] for u in admin.get('/api/users')[1]['users']}
                self.assertEqual(admin.post('/api/workspace/row-rules', {'type': 'ticket', 'rules': [{'column': '处理状态', 'value': state, 'user_ids': [ids['lim']]}]})[0], 200)
                conn = open_workspace(out / 'workspace.sqlite')
                try:
                    table = conn.execute('SELECT d.table_name FROM dataset d JOIN current_dataset c ON c.dataset_id = d.id WHERE d.name = ?', (TICKET['dataset'],)).fetchone()[0]
                    conn.execute('BEGIN IMMEDIATE')
                    self.assertEqual(conn.execute(f'DELETE FROM {_quote(table)} WHERE rowid = 1').rowcount, 1)
                    conn.execute('COMMIT')
                finally:
                    conn.close()
                drop = lambda v: {k: x for k, x in v.items() if k != 'at'}
                shown[fail] = drop(self.line(team['lim'])['ai']['values'])
        self.assertEqual(shown[()]['counts'], {'answered': len(mine) - 1})
        self.assertEqual(shown[(hidden,)], shown[()])


class DoubledFlagAndNoticeAcrossARowGap(DepthCase):
    """The doubled-sum flag (the explorer's chart, over all its rows and per group) and a notice condition's aggregate read the statistic Tag points by row
    number. A1's row is taken out of the articles table and written again at its end, and A1 and A2 (which both reach T1) are given one title: A1 is then
    row 6 at place 5, A2 row 2 at place 1. Read by place, the chart's sum loses its flag, the group of A1 and A2 does too, and the notice reads A5's value."""

    def gapped(self, base, out):
        team = self.world(base)
        self.derive(team, TAG_POINTS)
        conn = open_workspace(out / 'workspace.sqlite')
        try:
            table = _quote(conn.execute("SELECT d.table_name FROM dataset d JOIN current_dataset c ON c.dataset_id = d.id WHERE d.name = 'articles'").fetchone()[0])
            conn.execute('BEGIN IMMEDIATE')
            a1 = conn.execute(f"SELECT id, title, words FROM {table} WHERE id = 'A1'").fetchone()
            conn.execute(f"DELETE FROM {table} WHERE id = 'A1'")
            conn.execute(f'INSERT INTO {table} (id, title, words) VALUES (?, ?, ?)', ('A1', 'shared title', a1[2]))
            conn.execute(f"UPDATE {table} SET title = 'shared title' WHERE id = 'A2'")
            conn.execute('COMMIT')
            self.assertEqual(conn.execute(f"SELECT _rowid_ FROM {table} WHERE id IN ('A1', 'A2') ORDER BY id").fetchall(), [(6,), (2,)])
        finally:
            conn.close()
        query_sql.KEY_CHECKS.clear()   # the table was changed in place, which no import does
        return team

    def test_the_doubled_flag_follows_the_rows_a_chart_adds_up_by_their_row_numbers(self):
        with self.service(gateway=None) as (base, out):
            bob = self.gapped(base, out)['bob']
            summed = self.ok(bob.post('/api/workspace/explore/chart', {'query': {'type': 'article'}, 'chart': {'kind': 'number', 'measure': 'derived:tag_points', 'fn': 'sum'}}))
            self.assertEqual(summed['doubled'], {'relations': ['Article has tag'], 'shared': 1, 'repeated': 0})   # T1, reached by A1 and A2
            grouped = self.ok(bob.post('/api/workspace/explore/chart', {'query': {'type': 'article'}, 'chart': {'kind': 'bar', 'group': 'title', 'measure': 'derived:tag_points', 'fn': 'sum'}}))
            flagged = {json.dumps(g, ensure_ascii=False) for g in grouped['groups'] if g.get('doubled')}
            self.assertEqual(len(flagged), 1, grouped['groups'])
            self.assertIn('shared title', flagged.pop())

    def test_a_notice_conditions_aggregate_is_the_objects_own_value(self):
        with self.service(gateway=None) as (base, out):
            self.gapped(base, out)
            total = sql_db().execute(f"SELECT SUM(CAST(t.score AS INTEGER)) FROM ({PAIRS}) p JOIN tags t ON t.tag = p.tag WHERE p.article = 'A1'").fetchone()[0]
            conn = open_workspace(out / 'workspace.sqlite')
            try:
                value, problem, doubled = notices._aggregate(conn, 'article', {'relation': 'article_tag', 'fn': 'sum', 'column': 'score'}, {'id': 'A1'})
            finally:
                conn.close()
            self.assertEqual((number(value), problem, doubled), (total, None, None))


if __name__ == '__main__':
    import unittest
    unittest.main()
