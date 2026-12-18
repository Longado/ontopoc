"""How a pipeline decides that a figure was repeated by a join, and what the mark does after that (the review of tests/test_fan_sum.py).

The mark is decided by structure, not by comparing totals: a column that comes from one side of a join is marked as soon as one row of that side was copied onto
more than one output row, whatever the values are (a total can come out right by accident: 100 twice and -100 twice add up to the same as once each, while
every group and the average are wrong). The mark follows the column through the later steps of the pipeline (cast, calculated column, fill, filter, union) and
into a pipeline that reads it. It comes off by measurement: while the join's hidden row columns are there, the output is measured again, and the mark goes only
when no row of that side is on more than one output row; where a step loses them (an aggregate), only a grouping by exactly that side's join key, measured unique
on that side, with max, min or count distinct takes it off. It is read on the version a number reads: a later clean run is answered again. Every aggregate that repeats
distort is refused (sum, average, median, percentiles, a histogram, a statistics table); a count of objects, a count distinct, a min and a max are not. Only a
person who may open pipelines is told which pipeline; the refusal says nothing of rows or columns the asker may not see."""
import json
import sqlite3
import tempfile
from pathlib import Path
import unittest
from urllib.parse import quote

from tests.test_fan_sum import FAN_NOTE, LINES, ORDERS, PIPELINES, FanSumTests, asks
from tests.test_object_relations import table_csv
from tests.test_workspace_questions import AskModel

P1 = 'P1订单行'


def spec(*middle, last='j', out='line_amounts', left='l', right='o', extra=()):
    """The lines joined to their orders (lines on the left), then `middle`, then an output one row per line."""
    return {'steps': [{'id': 'l', 'type': 'input', 'dataset': 'lines'}, {'id': 'o', 'type': 'input', 'dataset': 'orders'}, *extra,
                      {'id': 'j', 'type': 'join', 'left': left, 'right': right, 'how': 'left', 'on': [{'left': 'order_id', 'right': 'order_id'}]}, *middle,
                      {'id': 'out', 'type': 'output', 'from': last, 'name': out, 'key': {'columns': ['line_id']}}]}


def transform(*ops, source='j'):
    return {'id': 't', 'type': 'transform', 'from': source, 'operators': list(ops)}


def line_type(*columns, dataset='line_amounts', name='订单行', english='order_line'):
    return {'english_name': english, 'name': name, 'dataset': dataset, 'key': ['line_id'], 'properties': [{'column': c} for c in ('line_id', 'order_id', 'customer', *columns)]}


def load_tests(loader, standard, pattern):
    return unittest.TestSuite(MarkingTests(name) for name in vars(MarkingTests) if name.startswith('test_'))


class MarkingTests(FanSumTests):
    def world(self, base, pipeline_spec, t, orders=ORDERS, lines=LINES, people=('ann', 'bob'), roles=None, name=P1):
        team = self.people(base, *people, roles=roles)
        self.assertEqual(team['ann'].post('/api/workspace/datasets/upload', {'files': [table_csv('orders.csv', orders), table_csv('lines.csv', lines)]})[0], 200)
        self.pipeline(team, name, pipeline_spec)
        self.typed(team, t)
        return team

    def query(self, client, text, **more):
        return client.post('/api/workspace/query', {'text': text}, **more)

    def refused(self, client, text, pipeline=P1, **more):
        status, body = self.query(client, text, **more)
        self.assertEqual(status, 400, (text, body))
        if pipeline:
            self.assertIn(pipeline, body['error'], text)
        return body['error']

    def answered(self, client, text, value):
        status, body = self.query(client, text)
        self.assertEqual((status, body.get('status'), (body.get('answer') or {}).get('measure', {}).get('value')), (200, 'answered', value), (text, body))

    def marks(self, client, dataset='line_amounts'):
        return {c['name']: c.get('fan') for c in client.get(f'/api/workspace/datasets/{dataset}')[1]['columns']}

    def test_a_copied_row_marks_its_side_even_when_the_totals_come_out_right(self):
        # 100 on two lines and -100 on two lines: every line together adds up to 30, the right total, while C1 gives 200 (true 100), C2 -200 (true -100), and the average 6 (true 10)
        orders = [{'order_id': 'O1', 'customer': 'C1', 'amount': '100'}, {'order_id': 'O2', 'customer': 'C2', 'amount': '-100'}, {'order_id': 'O3', 'customer': 'C3', 'amount': '30'}]
        lines = [{'line_id': 'L1', 'order_id': 'O1', 'product': 'P1'}, {'line_id': 'L2', 'order_id': 'O1', 'product': 'P2'}, {'line_id': 'L3', 'order_id': 'O2', 'product': 'P1'},
                 {'line_id': 'L4', 'order_id': 'O2', 'product': 'P2'}, {'line_id': 'L5', 'order_id': 'O3', 'product': 'P3'}]
        with self.service(gateway=AskModel(asks('order_line', 'amount'))) as (base, out):
            ann = self.world(base, spec(), line_type('amount'), orders, lines)['ann']
            self.assertEqual(self.marks(ann)['amount'], FAN_NOTE)
            self.refused(ann, 'SELECT l.customer, sum(l.amount) AS s FROM (l:订单行) GROUP BY l.customer')
            self.refused(ann, 'SELECT avg(l.amount) FROM (l:订单行)')
            self.refused(ann, 'SELECT sum(l.amount) FROM (l:订单行)')
            status, body = self.chart(ann, 'order_line', {'kind': 'number', 'measure': 'amount', 'fn': 'max'})
            self.assertEqual((status, body.get('value')), (200, 100), body)
        # an order of 0 on two lines: the average over the lines is 20, over the orders 26.67
        zero = [{**ORDERS[0], 'amount': '0'}, *ORDERS[1:]]
        with self.service() as (base, out):
            ann = self.world(base, spec(), line_type('amount'), zero)['ann']
            self.refused(ann, 'SELECT avg(l.amount) FROM (l:订单行)')

    def test_the_mark_follows_the_column_through_later_steps_and_comes_off_only_at_a_step_that_goes_back_to_one_row_per_order(self):
        carried = transform({'op': 'cast', 'column': 'amount', 'to': 'decimal'}, {'op': 'fill_null', 'columns': ['amount'], 'with': {'constant': 0}},
                            {'op': 'calc', 'name': 'gross', 'expression': 'amount * 1.13'}, {'op': 'filter', 'where': {'column': 'product', 'cmp': 'ne', 'value': 'P9'}})
        with self.service() as (base, out):
            ann = self.world(base, spec(carried, last='t'), line_type('amount', 'gross'))['ann']
            self.assertEqual({k: v for k, v in self.marks(ann).items() if v}, {'amount': FAN_NOTE, 'gross': FAN_NOTE})
            self.refused(ann, 'SELECT sum(l.gross) FROM (l:订单行)')   # was 316.4: 280 x 1.13
            self.refused(ann, 'SELECT sum(l.amount) FROM (l:订单行)')
        # through a union with rows of another branch
        union = spec({'id': 'j2', 'type': 'join', 'left': 'l', 'right': 'o', 'how': 'left', 'on': [{'left': 'order_id', 'right': 'order_id'}]},
                     transform({'op': 'filter', 'where': {'column': 'product', 'cmp': 'eq', 'value': 'NONE'}}, source='j2'), {'id': 'u', 'type': 'union', 'inputs': ['j', 't']}, last='u')
        with self.service() as (base, out):
            ann = self.world(base, union, line_type('amount'))['ann']
            self.refused(ann, 'SELECT sum(l.amount) FROM (l:订单行)')
        # a dedupe on the order key, or an aggregate grouped by it with max, goes back to one row per order: no mark, and 180 is answered
        with self.service() as (base, out):
            ann = self.world(base, spec(transform({'op': 'dedupe', 'keys': ['order_id'], 'order_by': 'line_id'}), last='t'), line_type('amount'))['ann']
            self.assertEqual(self.marks(ann)['amount'], None)
            self.answered(ann, 'SELECT sum(l.amount) FROM (l:订单行)', 180)
        per_order = {'steps': [*spec()['steps'][:3], transform({'op': 'aggregate', 'group_by': ['order_id'], 'aggregations': [{'fn': 'max', 'column': 'amount', 'as': 'amount'},
                                                                                                                             {'fn': 'sum', 'column': 'amount', 'as': 'summed'}]}),
                               {'id': 'out', 'type': 'output', 'from': 't', 'name': 'per_order', 'key': {'columns': ['order_id']}}]}
        with self.service() as (base, out):
            ann = self.world(base, per_order, {'english_name': 'per_order', 'name': '每单', 'dataset': 'per_order', 'key': ['order_id'],
                                               'properties': [{'column': 'order_id'}, {'column': 'amount'}, {'column': 'summed'}]})['ann']
            self.assertEqual(self.marks(ann, 'per_order'), {'order_id': None, 'amount': None, 'summed': FAN_NOTE})   # the max is one order's amount; the sum per order adds the copies
            self.answered(ann, 'SELECT sum(p.amount) FROM (p:每单)', 180)
            self.refused(ann, 'SELECT sum(p.summed) FROM (p:每单)')
        # the mark comes off by measurement: a filter that leaves every order on one line leaves no copy, and the true 180 is answered
        with self.service() as (base, out):
            ann = self.world(base, spec(transform({'op': 'filter', 'where': {'column': 'line_id', 'cmp': 'ne', 'value': 'L2'}}), last='t'), line_type('amount'))['ann']
            self.assertEqual(self.marks(ann)['amount'], None)
            self.answered(ann, 'SELECT sum(l.amount) FROM (l:订单行)', 180)

    def test_a_pipeline_that_reads_a_marked_column_keeps_the_mark_and_the_refusal_names_the_pipeline_whose_join_repeated_it(self):
        copy = {'steps': [{'id': 'i', 'type': 'input', 'dataset': 'line_amounts'}, {'id': 'out', 'type': 'output', 'from': 'i', 'name': 'line_copy', 'key': {'columns': ['line_id']}}]}
        with self.service() as (base, out):
            team = self.world(base, spec(), line_type('amount'))
            self.pipeline(team, 'P2副本', copy)
            self.typed(team, line_type('amount', dataset='line_copy', name='订单行副本', english='order_line2'))
            said = self.refused(team['ann'], 'SELECT sum(l.amount) FROM (l:订单行副本)')
            self.assertNotIn('P2副本', said)

    def test_the_mark_is_read_on_the_current_version_so_a_clean_rerun_and_a_pipeline_reading_it_answer_again(self):
        one_each = [l for l in LINES if l['line_id'] != 'L2']
        copy = {'steps': [{'id': 'i', 'type': 'input', 'dataset': 'line_amounts'}, {'id': 'out', 'type': 'output', 'from': 'i', 'name': 'line_copy', 'key': {'columns': ['line_id']}}]}
        with self.service() as (base, out):
            team = self.world(base, spec(), line_type('amount'))
            ann, bob = team['ann'], team['bob']
            self.refused(ann, 'SELECT sum(l.amount) FROM (l:订单行)')
            # the data is put right: every order on one line; P1 runs again and its new version carries no mark
            self.assertEqual(ann.post('/api/workspace/datasets/upload', {'files': [table_csv('lines.csv', one_each, target='lines', mode='overwrite')]})[0], 200)
            self.confirm_pipeline(bob, P1)
            self.assertEqual(ann.post(f'{PIPELINES}/run', {'id': P1})[1]['status'], 'success')
            shown = bob.get('/api/workspace/types/order_line')[1]
            self.assertEqual(bob.post('/api/workspace/types/confirm', {'id': 'order_line', 'version': shown['version'], 'seen': shown['seen']})[0], 200)
            self.answered(ann, 'SELECT sum(l.amount) FROM (l:订单行)', 180)
            # a pipeline that copies it now reads the clean version: no mark from the old one
            self.pipeline(team, 'P2副本', copy)
            self.assertEqual(self.marks(ann, 'line_copy')['amount'], None)
            self.typed(team, line_type('amount', dataset='line_copy', name='订单行副本', english='order_line2'))
            self.answered(ann, 'SELECT sum(l.amount) FROM (l:订单行副本)', 180)

    def test_every_aggregate_that_repeats_distort_is_refused_and_count_count_distinct_min_and_max_are_not(self):
        with self.service() as (base, out):
            team = self.world(base, spec(), line_type('amount'))
            ann = team['ann']
            for chart in ({'kind': 'number', 'measure': 'amount', 'fn': fn} for fn in ('sum', 'avg', 'median', 'p25', 'p75')):
                status, body = self.chart(ann, 'order_line', chart)
                self.assertEqual(status, 400, (chart, body))
                self.assertIn(P1, body['error'])
            for chart in ({'kind': 'histogram', 'measure': 'amount'}, {'kind': 'table', 'measure': 'amount'}, {'kind': 'bar', 'group': 'customer', 'measure': 'amount', 'fn': 'median'}):
                self.assertEqual(self.chart(ann, 'order_line', chart)[0], 400, chart)
            for fn, value in (('count', len(LINES)), ('count_distinct', 3), ('min', 30), ('max', 100)):
                status, body = self.chart(ann, 'order_line', {'kind': 'number', 'measure': 'amount', 'fn': fn})
                self.assertEqual((status, body.get('value')), (200, value), (fn, body))
            # a derived statistic: a median of the copies per customer is refused, a max is not
            self.typed(team, {'english_name': 'customer', 'name': '客户', 'dataset': 'orders', 'key': ['order_id'], 'properties': [{'column': 'order_id'}, {'column': 'customer'}]})
            self.relation(team, {'english_name': 'line_order', 'name': '订单行属于订单', 'from': 'order_line', 'to': 'customer', 'cardinality': 'many_to_one',
                                 'from_column': 'order_id', 'to_column': 'order_id'})
            stat = {'type': 'customer', 'english_name': 'line_median', 'name': '行金额中位数', 'kind': 'statistic', 'path': ['line_order'], 'measure': {'column': 'amount'}, 'fn': 'median'}
            status, body = ann.post('/api/workspace/types/derived', stat)
            self.assertEqual(status, 409, body)
            self.assertIn(P1, body['error'])
            self.assertEqual(ann.post('/api/workspace/types/derived', {**stat, 'english_name': 'line_max', 'name': '行金额最大', 'fn': 'max'})[0], 200)

    def test_only_a_person_who_may_open_pipelines_is_told_which_and_nothing_is_said_of_hidden_columns_or_rows(self):
        model = AskModel(asks('order_line', 'amount'))
        with self.service(gateway=model) as (base, out):
            team = self.world(base, spec(), line_type('amount'), people=('ann', 'bob', 'vera', 'rita'), roles={'vera': 'viewer', 'rita': 'viewer'})
            ann, vera, rita, admin = team['ann'], team['vera'], team['rita'], team['admin']
            text = 'SELECT sum(l.amount) FROM (l:订单行)'
            builder = self.refused(ann, text)
            viewer = self.refused(vera, text, pipeline=None)
            self.assertNotIn(P1, viewer)
            self.assertEqual(viewer, builder.replace(f'管道“{P1}”', '一个管道'))
            model.item = asks('order_line', 'amount')
            asked = vera.post('/api/workspace/ask', {'question': '订单金额合计？'})[1]
            self.assertEqual((asked['status'], asked['reason']), ('query_limit', viewer))
            # a viewer limited to some rows, two of which the join repeated (C1's O1 is on L1 and L2), is refused with the very same sentence: it says nothing
            # about the rows they cannot see. Limited to C2's one line, nothing of theirs was repeated: they may add it up (the mark is over their rows)
            ids = {u['username']: u['id'] for u in admin.get('/api/users')[1]['users']}
            self.assertEqual(admin.post('/api/workspace/row-rules', {'type': 'order_line', 'rules': [{'column': 'customer', 'value': 'C1', 'user_ids': [ids['rita']]}]})[0], 200)
            self.assertEqual(self.refused(rita, text, pipeline=None), viewer)
            self.assertEqual(admin.post('/api/workspace/row-rules', {'type': 'order_line', 'rules': [{'column': 'customer', 'value': 'C2', 'user_ids': [ids['rita']]}]})[0], 200)
            self.answered(rita, text, 30)
            # a column kept from a person is not there for them, in the same words as one that does not exist: no word of the pipeline or of a repeat
            self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'order_line', 'column': 'amount', 'visible_to': [ids['ann']]})[0], 200)
            status, hidden = self.query(vera, text)
            status_none, missing = self.query(vera, 'SELECT sum(l.nothing_here) FROM (l:订单行)')
            self.assertEqual((status, hidden['error']), (status_none, missing['error'].replace('nothing_here', 'amount')))
            self.assertNotIn(P1, json.dumps(hidden, ensure_ascii=False))

    def test_the_english_refusal_is_english_even_when_a_type_is_called_order(self):
        with self.service() as (base, out):
            team = self.world(base, spec(), line_type('amount'))
            self.typed(team, {'english_name': 'order', 'name': '订单', 'dataset': 'orders', 'key': ['order_id'], 'properties': [{'column': 'order_id'}, {'column': 'amount'}]})
            said = self.refused(team['ann'], 'SELECT sum(l.amount) FROM (l:订单行)', headers={'Accept-Language': 'en'})
            self.assertIn('one row per order', said)
            self.assertNotIn('订单', said.replace(P1, ''))

    def test_a_dedupe_or_grouping_on_more_than_the_join_key_keeps_the_mark(self):
        # one row per (order, line) or per (order, product) is not one row per order: O1 is still on two rows, and the sum would be 280
        for keys in (['order_id', 'line_id'], ['order_id', 'product']):
            with self.service() as (base, out):
                ann = self.world(base, spec(transform({'op': 'dedupe', 'keys': keys, 'order_by': 'line_id'}), last='t'), line_type('amount'))['ann']
                self.assertEqual(self.marks(ann)['amount'], FAN_NOTE, keys)
                self.refused(ann, 'SELECT sum(l.amount) FROM (l:订单行)')
                status, body = self.chart(ann, 'order_line', {'kind': 'number', 'measure': 'amount', 'fn': 'avg'})
                self.assertEqual(status, 400, body)
        wider = {'steps': [*spec()['steps'][:3], transform({'op': 'aggregate', 'group_by': ['order_id', 'product'], 'aggregations': [{'fn': 'max', 'column': 'amount', 'as': 'amount'}]}),
                           {'id': 'out', 'type': 'output', 'from': 't', 'name': 'per_pair', 'key': {'columns': ['order_id', 'product'], 'as': 'pair'}}]}
        with self.service() as (base, out):
            ann = self.world(base, wider, {'english_name': 'pair', 'name': '订单产品', 'dataset': 'per_pair', 'key': ['pair'], 'properties': [{'column': 'pair'}, {'column': 'amount'}]})['ann']
            self.assertEqual(self.marks(ann, 'per_pair')['amount'], FAN_NOTE)
            self.refused(ann, 'SELECT sum(p.amount) FROM (p:订单产品)')
        # grouped by exactly the order key with max, but the order key is not unique among the orders: proved nothing, the mark stays
        twice = [*ORDERS, {'order_id': 'O1', 'customer': 'C1', 'amount': '100'}]
        per_order = {'steps': [*spec()['steps'][:3], transform({'op': 'aggregate', 'group_by': ['order_id'], 'aggregations': [{'fn': 'max', 'column': 'amount', 'as': 'amount'}]}),
                               {'id': 'out', 'type': 'output', 'from': 't', 'name': 'per_order', 'key': {'columns': ['order_id']}}]}
        with self.service() as (base, out):
            ann = self.world(base, per_order, {'english_name': 'per_order', 'name': '每单', 'dataset': 'per_order', 'key': ['order_id'],
                                               'properties': [{'column': 'order_id'}, {'column': 'amount'}]}, orders=twice)['ann']
            self.assertEqual(self.marks(ann, 'per_order')['amount'], FAN_NOTE)

    def test_a_copied_amount_stored_as_text_is_marked_and_refused_while_names_and_codes_show_no_note(self):
        texts = [{**ORDERS[0], 'amount': '1,000'}, *ORDERS[1:]]   # read as text: 1,000 + 50 + 30 = 1,080; once per line 2,080
        model = AskModel(asks('order_line', 'amount'))
        with self.service(gateway=model) as (base, out):
            team = self.world(base, spec(), line_type('amount'), texts)
            ann = team['ann']
            self.refused(ann, 'SELECT sum(l.amount) FROM (l:订单行)')
            self.refused(ann, 'SELECT avg(l.amount) FROM (l:订单行)')
            asked = ann.post('/api/workspace/ask', {'question': '订单金额合计？'})[1]
            self.assertEqual(asked['status'], 'query_limit', asked)
            self.assertIn(P1, asked['reason'])
            # the note on the page stays with columns a person adds up: the copied customer (a name) carries the mark but no note
            self.assertEqual(self.marks(ann)['customer'], None)
            conn = sqlite3.connect(out / 'workspace.sqlite')
            marked = {c for (c,) in conn.execute("SELECT f.column_name FROM column_fan f JOIN dataset d ON d.id = f.dataset_id WHERE d.name = 'line_amounts'")}
            conn.close()
            self.assertEqual(marked, {'customer', 'amount'})   # the orders' side; the lines' own columns (line_id, order_id, product) are not copied

    def test_an_ai_column_written_from_a_copied_column_carries_its_mark(self):
        from ontology_poc_generator.pipeline_llm import check_llm_step
        step = {'id': 'm', 'type': 'llm', 'from': 'j', 'model': 'test-model', 'name': '估计', 'template': 'empty', 'prompt': '估一个数：$amount', 'output': 'text'}
        columns = [{'name': 'line_id', 'type': 'text', 'rep': ['__l_j']}, {'name': 'amount', 'type': 'integer', 'rep': ['__r_j']}]
        added = check_llm_step(step, 'm', columns)[-2:]
        self.assertEqual([c.get('rep') for c in added], [['__r_j'], ['__r_j']])

    def test_a_workspace_written_before_marking_refuses_aggregates_until_its_pipeline_runs_again(self):
        lines = [{**l, 'qty': str(q)} for l, q in zip(LINES, (2, 1, 5, 3))]   # a figure of the line itself: 11, which nothing copies
        model = AskModel(asks('order_line', 'amount'))
        with self.service(gateway=model) as (base, out):
            team = self.world(base, spec(), line_type('amount', 'qty'), lines=lines, people=('ann', 'bob', 'vera'), roles={'vera': 'viewer'})
            ann, bob, vera = team['ann'], team['bob'], team['vera']
            # a pipeline without a join, over an upload: untouched by what follows
            self.pipeline(team, 'P0副本', {'steps': [{'id': 'i', 'type': 'input', 'dataset': 'orders'}, {'id': 'out', 'type': 'output', 'from': 'i', 'name': 'order_copy', 'key': {'columns': ['order_id']}}]})
            self.typed(team, {'english_name': 'order_copy', 'name': '订单副本', 'dataset': 'order_copy', 'key': ['order_id'], 'properties': [{'column': 'order_id'}, {'column': 'amount'}]})
            db = out / 'workspace.sqlite'

            def as_main_left_it(forget_measured):
                conn = sqlite3.connect(db)
                conn.execute('DELETE FROM column_fan')   # main measured no copies here: 280 was its answer
                if forget_measured:
                    conn.execute('DELETE FROM column_fan_measured')
                conn.commit()
                conn.close()
            as_main_left_it(False)
            self.answered(ann, 'SELECT sum(l.amount) FROM (l:订单行)', 280)   # what main answered
            spec_board = {'components': [{'id': 'amount', 'title': '订单金额', 'query': {'type': 'order_line'}, 'chart': {'kind': 'number', 'measure': 'amount', 'fn': 'sum'}},
                                         {'id': 'card', 'title': '金额（查询）', 'text': 'SELECT sum(l.amount) FROM (l:订单行)', 'chart': {'kind': 'query'}}], 'filters': []}
            board = ann.post('/api/workspace/dashboards', {'name': '看板', 'spec': spec_board, 'scope': 'everyone'})[1]['id']
            for component in ('amount', 'card'):
                self.assertEqual(bob.post('/api/workspace/checked', {'board': board, 'component': component, 'note': '报表'})[1]['status'], 'same')
            question = '订单金额合计是多少？'
            self.assertEqual(ann.post('/api/workspace/needed', {'question': question, 'expect': {'kind': 'number', 'value': 280}})[0], 200)
            found = next(q for q in bob.get('/api/workspace/needed')[1]['questions'] if q['question'] == question)
            self.assertEqual(bob.post('/api/workspace/needed/confirm', {'id': found['id'], 'version': found['version']})[0], 200)
            self.assertEqual(self.needed(bob, question)['outcome'], 'passes')
            # the file as an upgrade from main finds it: no record that the version was measured
            as_main_left_it(True)
            said = self.refused(ann, 'SELECT sum(l.amount) FROM (l:订单行)')
            self.assertIn('重新运行一次', said)
            self.refused(ann, 'SELECT sum(l.qty) FROM (l:订单行)')   # any column of that version: it was never measured
            self.assertIn('run again once', self.refused(ann, 'SELECT avg(l.qty) FROM (l:订单行)', headers={'Accept-Language': 'en'}))
            viewer = self.refused(vera, 'SELECT sum(l.qty) FROM (l:订单行)', pipeline=None)
            self.assertNotIn(P1, viewer)
            self.assertNotIn('line_amounts', viewer)   # a person who may not open pipelines is not told what is behind the type, and is not told to run it themselves
            self.assertIn('请建设者', viewer)
            self.assertEqual(self.query(ann, 'SELECT count(l) FROM (l:订单行)')[1]['answer']['total'], len(LINES))   # a count still answers
            status, body = self.chart(ann, 'order_line', {'kind': 'number', 'measure': 'qty', 'fn': 'max'})
            self.assertEqual((status, body.get('value')), (200, 5))
            self.assertEqual(self.chart(ann, 'order_line', {'kind': 'number', 'measure': 'qty', 'fn': 'sum'})[0], 400)
            self.answered(ann, 'SELECT sum(c.amount) FROM (c:订单副本)', 180)   # the pipeline without a join is not touched
            shown = {c['id']: c for c in ann.post('/api/workspace/dashboards/data', {'id': board})[1]['components']}
            for component in ('amount', 'card'):
                self.assertEqual((shown[component]['status'], shown[component]['check']['status']), ('unavailable', 'refused'), shown[component])
                self.assertIn('重新运行一次', shown[component]['message'])
            result = self.needed(bob, question)
            self.assertEqual(result['outcome'], 'needs_look', result)
            # once the pipeline runs again, the version is measured: the amount is refused as repeated, the line's own quantity answers
            self.assertEqual(ann.post(f'{PIPELINES}/run', {'id': P1})[1]['status'], 'success')
            self.assertNotIn('重新运行一次', self.refused(ann, 'SELECT sum(l.amount) FROM (l:订单行)'))
            self.answered(ann, 'SELECT sum(l.qty) FROM (l:订单行)', 11)

    def test_an_aggregate_over_rows_no_longer_copied_is_not_marked_and_a_union_that_stacks_a_row_twice_is(self):
        # deduped on the order key first: the sum per customer reads each order once, 150 and 30, and is answered
        once = {'steps': [*spec()['steps'][:3], transform({'op': 'dedupe', 'keys': ['order_id'], 'order_by': 'line_id'},
                                                          {'op': 'aggregate', 'group_by': ['customer'], 'aggregations': [{'fn': 'sum', 'column': 'amount', 'as': 'total'}]}),
                          {'id': 'out', 'type': 'output', 'from': 't', 'name': 'per_customer', 'key': {'columns': ['customer']}}]}
        with self.service() as (base, out):
            ann = self.world(base, once, {'english_name': 'per_customer', 'name': '每客户', 'dataset': 'per_customer', 'key': ['customer'],
                                          'properties': [{'column': 'customer'}, {'column': 'total'}]})['ann']
            self.assertEqual(self.marks(ann, 'per_customer')['total'], None)
            self.answered(ann, 'SELECT sum(c.total) FROM (c:每客户)', 180)
        # every order on one line, but the union stacks the P1 lines a second time: O1 and O2 are on two rows (330, not 180)
        one_each = [l for l in LINES if l['line_id'] != 'L2']
        stacked = spec(transform({'op': 'filter', 'where': {'column': 'product', 'cmp': 'eq', 'value': 'P1'}}), {'id': 'u', 'type': 'union', 'inputs': ['j', 't'], 'source_column': 'src'},
                       last='u')
        stacked['steps'][-1]['key'] = {'columns': ['line_id', 'src'], 'as': 'row_key'}
        with self.service() as (base, out):
            ann = self.world(base, stacked, {'english_name': 'order_line', 'name': '订单行', 'dataset': 'line_amounts', 'key': ['row_key'],
                                             'properties': [{'column': 'row_key'}, {'column': 'amount'}]}, lines=one_each)['ann']
            self.refused(ann, 'SELECT sum(l.amount) FROM (l:订单行)')

    def test_a_pipeline_sent_back_by_a_description_edit_and_run_again_by_hand_is_measured_and_marked_as_before(self):
        """With the rule that a changed pipeline (its description too) goes back for a look: Cat edits the description, the pipeline waits, Ann runs it by hand.
        Its output is measured again and the amount stays marked; a version from before marking is measured by that run; the pipeline is named to builders only."""
        with self.service() as (base, out):
            team = self.world(base, spec(), line_type('amount'), people=('ann', 'bob', 'cat', 'vera'), roles={'vera': 'viewer'})
            ann, cat, vera = team['ann'], team['cat'], team['vera']
            conn = sqlite3.connect(out / 'workspace.sqlite')
            conn.execute('DELETE FROM column_fan_measured')   # as a file from before marking: the version is not measured
            conn.commit()
            conn.close()
            self.assertIn('重新运行一次', self.refused(ann, 'SELECT sum(l.amount) FROM (l:订单行)'))
            shown = cat.get(f'{PIPELINES}/{quote(P1)}')[1]
            status, body = cat.post(f'{PIPELINES}/update', {'id': P1, 'version': shown['version'], 'description': '订单行和它们订单的金额'})
            self.assertEqual(status, 200, body)
            self.assertNotEqual(cat.get(f'{PIPELINES}/{quote(P1)}')[1]['state'], 'confirmed')   # sent back by the description edit
            run = ann.post(f'{PIPELINES}/run', {'id': P1})[1]
            self.assertEqual(run['status'], 'success', run)
            conn = sqlite3.connect(out / 'workspace.sqlite')
            current = conn.execute("SELECT dataset_id FROM current_dataset WHERE name = 'line_amounts'").fetchone()[0]
            self.assertEqual((conn.execute('SELECT COUNT(*) FROM column_fan_measured WHERE dataset_id = ?', (current,)).fetchone()[0],
                              {c for (c,) in conn.execute('SELECT column_name FROM column_fan WHERE dataset_id = ?', (current,))}), (1, {'amount', 'customer'}))
            conn.close()
            status, waiting = self.query(ann, 'SELECT sum(l.amount) FROM (l:订单行)')
            self.assertEqual((status, waiting.get('status'), waiting['refusal']['kind']), (200, 'refused', 'unsettled'), waiting)   # the type waits first: no number either way
            bob = team['bob']
            self.confirm_pipeline(bob, P1)
            shown = bob.get('/api/workspace/types/order_line')[1]
            self.assertEqual(bob.post('/api/workspace/types/confirm', {'id': 'order_line', 'version': shown['version'], 'seen': shown['seen']})[0], 200)
            said = self.refused(ann, 'SELECT sum(l.amount) FROM (l:订单行)')
            self.assertNotIn('重新运行一次', said)   # measured by that run: refused as repeated now, not as unmeasured
            self.assertEqual(self.marks(ann)['amount'], FAN_NOTE)
            viewer = self.refused(vera, 'SELECT sum(l.amount) FROM (l:订单行)', pipeline=None)
            self.assertNotIn(P1, viewer)

    def test_a_file_in_the_shape_of_main_before_or_after_the_changed_since_rule_or_of_this_branch_before_it_opens_and_only_refuses_more(self):
        """Files as main a9d6a76 (no changed_json, no column_fan.origin, no column_fan_measured), main 9b94d2c (changed_json, neither of these) and this branch
        before the merge (these, no changed_json) left them, made by taking those parts out of a file this code wrote: each opens, gains what it lacks in either
        order, twice without harm, and a pipeline output with a join that no record says was measured refuses its sum until the pipeline runs again."""
        from ontology_poc_generator.workspace_store import open_workspace
        shapes = {'main a9d6a76': ('changed_json', 'origin', 'measured'), 'main 9b94d2c': ('origin', 'measured'), 'fan-sum before the merge': ('changed_json',)}
        with self.service() as (base, out):
            self.world(base, spec(), line_type('amount'))
            conn = sqlite3.connect(out / 'workspace.sqlite')
            conn.backup(made := sqlite3.connect(':memory:'))
            conn.close()
        for shape, lacks in shapes.items():
            with self.subTest(shape):
                with tempfile.TemporaryDirectory() as tmp:
                    path = Path(tmp) / 'workspace.sqlite'
                    old = sqlite3.connect(path)
                    made.backup(old)
                    if 'changed_json' in lacks:
                        old.execute('ALTER TABLE element_state DROP COLUMN changed_json')
                        old.execute('ALTER TABLE needed_question DROP COLUMN changed_json')
                    if 'origin' in lacks:
                        old.execute('DELETE FROM column_fan')   # main measured no copies
                        old.execute('ALTER TABLE column_fan DROP COLUMN origin')
                    if 'measured' in lacks:
                        old.execute('DROP TABLE column_fan_measured')
                    old.execute('PRAGMA user_version = 0')   # as a file main wrote: no version yet, so opening it runs the old steps
                    old.commit()
                    old.close()
                    for _ in range(2):
                        conn = open_workspace(path)
                        columns = lambda t: {r[1] for r in conn.execute(f'PRAGMA table_info({t})')}
                        self.assertTrue({'origin'} <= columns('column_fan') and {'dataset_id'} <= columns('column_fan_measured')
                                        and 'changed_json' in columns('element_state') and 'changed_json' in columns('needed_question'), shape)
                        from ontology_poc_generator.workspace_store import current_dataset, not_measured
                        unmeasured = not_measured(conn, current_dataset(conn, 'line_amounts')['id'])
                        conn.close()
                        self.assertEqual(unmeasured, P1 if 'measured' in lacks else None, shape)

    def needed(self, bob, question):
        body = self.run_needed(bob)
        return next(q for q in body['questions'] if q['question'] == question)['result']


if __name__ == '__main__':
    unittest.main()
