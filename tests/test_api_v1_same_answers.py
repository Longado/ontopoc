"""/api/v1 answers what the routes it passes through answer, on the same input, for every kind of reader (card object-set-api-sdk, invariant 7).

  - load: every page joined in order equals the explorer table's pages joined (POST /api/workspace/explore/table), and its total the table's;
  - aggregate: the value and the groups of the explorer chart (POST /api/workspace/explore/chart);
  - callFunction: the old call's status, code, table and record (but its id and time);
  - requestAction: the old route's refusal code, for every code a caller can reach without an action defined.

Readers: ann and bob (builders), vera (a viewer), lena (a builder a row rule limits) and lena's read token. A second world holds a many-to-many relation
through a link table and a relation of a type to itself."""
from __future__ import annotations

from tests.api_v1_case import ApiCase
from tests.test_published_functions import FunctionCase
from tests.test_relations_many import ARTICLE, ARTICLES, LINKS, TAG, TAGGED, TAGS, ManyCase, table

READERS = ('ann', 'bob', 'vera', 'lena', 'lena_token')
OVER_50K = {'property': '金额', 'op': 'gt', 'value': '50000'}

# (the v1 object set, the explorer query it stands for): every filter operator, a view, a search, a hop each way, a derived property
SETS = [
    ({'object_type': 'order'}, {'type': 'order'}),
    *(({'object_type': 'order', 'where': [{'property': p, 'op': op, **({'value': v} if v is not None else {})}]},
       {'type': 'order', 'filters': [{'field': p, 'op': op, 'value': v or ''}]})
      for p, op, v in (('状态码', 'eq', '2'), ('状态码', 'ne', '2'), ('订单号', 'contains', '0007'), ('客户编号', 'name_is', 'KH026'), ('金额', 'gt', '50000'),
                       ('金额', 'ge', '2520'), ('金额', 'lt', '3000'), ('金额', 'le', '2520'), ('交付天数', 'empty', None), ('交付天数', 'filled', None))),
    ({'object_type': 'order', 'where': [OVER_50K, {'property': '状态码', 'op': 'eq', 'value': '2'}]},
     {'type': 'order', 'filters': [{'field': '金额', 'op': 'gt', 'value': '50000'}, {'field': '状态码', 'op': 'eq', 'value': '2'}]}),
    ({'object_type': 'order', 'view': '有效订单'}, {'type': 'order', 'view': '有效订单'}),
    ({'object_type': 'order', 'search': 'KH02'}, {'type': 'order', 'search': 'KH02'}),
    ({'object_type': 'customer', 'linked': {'link': 'order_customer', 'object_set': {'object_type': 'order', 'where': [OVER_50K]}}},
     {'type': 'customer', 'pivot': {'relation': 'order_customer', 'side': 'from', 'source': {'type': 'order', 'filters': [{'field': '金额', 'op': 'gt', 'value': '50000'}]}}}),
    ({'linked': {'link': 'order_customer', 'object_set': {'object_type': 'order', 'view': '有效订单'}}},   # the type on the other end, worked out
     {'type': 'customer', 'pivot': {'relation': 'order_customer', 'side': 'from', 'source': {'type': 'order', 'view': '有效订单'}}}),
    ({'object_type': 'order', 'linked': {'link': 'order_customer', 'object_set': {'object_type': 'customer', 'where': [{'property': '客户等级', 'op': 'eq', 'value': 'A'}]}}},
     {'type': 'order', 'pivot': {'relation': 'order_customer', 'side': 'to', 'source': {'type': 'customer', 'filters': [{'field': '客户等级', 'op': 'eq', 'value': 'A'}]}}}),
    ({'object_type': 'customer', 'where': [{'property': 'derived:cancelled_orders', 'op': 'gt', 'value': '0'}]},
     {'type': 'customer', 'filters': [{'field': 'derived:cancelled_orders', 'op': 'gt', 'value': '0'}]}),
    ({'object_type': 'nothing'}, {'type': 'nothing'}),
]

CHARTS = [   # (the v1 aggregate, the explorer chart)
    ({'fn': 'count'}, {'kind': 'number'}),
    ({'fn': 'sum', 'measure': '金额'}, {'kind': 'number', 'measure': '金额', 'fn': 'sum'}),
    ({'fn': 'count', 'group_by': '状态码'}, {'kind': 'bar', 'group': '状态码', 'fn': 'count'}),
    ({'fn': 'sum', 'measure': '金额', 'group_by': '客户编号', 'top': 5, 'order': 'desc'}, {'kind': 'bar', 'group': '客户编号', 'measure': '金额', 'fn': 'sum', 'top': 5, 'order': 'desc'}),
    ({'fn': 'count', 'group_by': {'link': 'order_customer', 'property': '客户等级'}}, {'kind': 'bar', 'group': 'via:order_customer:客户等级', 'fn': 'count'}),
    ({'measure': '交付天数', 'group_by': '状态码', 'stats': True}, {'kind': 'table', 'measure': '交付天数', 'group': '状态码'}),
]
CHART_KEYS = ('rows', 'value', 'groups', 'groups_hidden', 'rows_hidden', 'hidden_groups', 'columns', 'table', 'unplaced', 'unplaced_groups', 'unplaced_rows')


class SameAnswerCase(ApiCase):
    def explorer_rows(self, client, query) -> tuple[int, list, int | None, list]:
        """(status, every row over every page, total, columns) of the explorer table."""
        rows, page, columns = [], 1, None
        while True:
            status, body = client.post('/api/workspace/explore/table', {'query': query, 'page': page})
            if status != 200:
                return status, rows, None, columns
            rows += body['rows']
            columns = body['columns']
            if page >= body['pages']:
                return status, rows, body['total'], columns
            page += 1

    def same_load(self, client, v1_set, query, who):
        old_status, old_rows, old_total, columns = self.explorer_rows(client, query)
        status, rows, total, bodies = self.load_all(client, v1_set, page_size=40)
        self.assertEqual(status, old_status, (who, v1_set, bodies[-1]))
        if status == 200:
            self.assertEqual((rows, total), (old_rows, old_total), (who, v1_set))
            self.assertEqual(bodies[0]['data']['columns'], columns, (who, v1_set))
        return status


class LoadAndAggregateTests(SameAnswerCase):
    def test_every_page_joined_and_every_aggregate_equal_the_explorer_for_every_reader(self):
        with self.service() as (base, out):
            team = self.api_world(base)
            answered = 0
            for who in READERS:
                for v1_set, query in SETS:
                    answered += self.same_load(team[who], v1_set, query, who) == 200
                order = {'object_type': 'order', 'view': '有效订单'}
                for aggregate, chart in CHARTS:
                    old_status, old = team[who].post('/api/workspace/explore/chart', {'query': {'type': 'order', 'view': '有效订单'}, 'chart': chart})
                    status, body = self.v1(team[who], 'POST', '/objects/aggregate', {'object_set': order, **aggregate})
                    self.assertEqual(status, old_status, (who, aggregate, body))
                    if status == 200:
                        self.assertEqual({k: body['data'].get(k) for k in CHART_KEYS}, {k: old.get(k) for k in CHART_KEYS}, (who, aggregate))
                        self.assertEqual(body['rows_limited'], old['rows_limited'])
            self.assertGreaterEqual(answered, (len(SETS) - 2) * len(READERS))   # a viewer reads the same sets; only the missing type is refused to all

    def test_where_must_be_an_array_even_when_empty(self):
        with self.service() as (base, out):
            client = self.api_world(base)['bob']
            for path in ('/objects/load', '/objects/aggregate'):
                for where in (False, None, '', {}, 0):
                    with self.subTest(path=path, where=where):
                        _, body = self.v1(client, 'POST', path, {'object_set': {'object_type': 'order', 'where': where}}, expect=400)
                        self.assertEqual(body['error']['code'], 'bad_request')
                self.v1(client, 'POST', path, {'object_set': {'object_type': 'order', 'where': []}}, expect=200)

    def test_a_row_limited_reader_reads_their_rows_and_a_count_of_them_only(self):
        with self.service() as (base, out):
            team = self.api_world(base)
            for who in ('lena', 'lena_token'):
                status, rows, total, bodies = self.load_all(team[who], {'object_type': 'order'}, page_size=3)
                self.assertEqual(status, 200)
                self.assertEqual({r[[c['column'] for c in bodies[0]['data']['columns']].index('客户编号')] for r in rows}, {'KH026'})
                self.assertEqual((total, bodies[0]['rows_limited']), (len(rows), True))


class PerRowFormulaTests(SameAnswerCase):
    def test_a_per_row_formula_loads_as_the_explorer_shows_it_for_every_reader(self):
        """A confirmed per-row formula of order (金额 * 2, worked out in the statement that reads the rows since slice D): load's pages joined equal the
        explorer table's, its values included, for every reader, on its own and under a filter on it; and a value is there to compare."""
        with self.service() as (base, out):
            team = self.api_world(base)
            payload = {'type': 'order', 'english_name': 'twice', 'name': 'Twice', 'kind': 'function', 'expression': '金额 * 2'}
            self.assertEqual(team['ann'].post('/api/workspace/types/derived', payload)[0], 200)
            line = next(d for d in team['bob'].get('/api/workspace/types/order/derived')[1]['derived'] if d['id'] == 'twice')
            self.assertEqual(team['bob'].post('/api/workspace/types/derived/confirm', {'type': 'order', 'english_name': 'twice', 'version': line['version'], 'seen': line['seen']})[0], 200)
            sets = [({'object_type': 'order'}, {'type': 'order'}),
                    ({'object_type': 'order', 'where': [{'property': 'derived:twice', 'op': 'gt', 'value': '100000'}]},
                     {'type': 'order', 'filters': [{'field': 'derived:twice', 'op': 'gt', 'value': '100000'}]})]
            for who in READERS:
                for v1_set, query in sets:
                    self.assertEqual(self.same_load(team[who], v1_set, query, who), 200, (who, v1_set))
                status, rows, total, bodies = self.load_all(team[who], {'object_type': 'order'}, page_size=40)
                at = [c['column'] for c in bodies[0]['data']['columns']].index('derived:twice')
                self.assertTrue(rows and all(r[at] not in (None, '') for r in rows), who)


class LinkTableWorldTests(ManyCase, SameAnswerCase):
    def test_a_hop_through_a_link_table_and_along_a_relation_of_a_type_to_itself_equal_the_explorer(self):
        with self.service(gateway=None) as (base, out):
            parents = {'A1': '', 'A2': 'A1', 'A3': 'A1', 'A4': 'A2', 'A5': 'A9'}
            articles = [{**a, 'parent': parents[a['id']]} for a in ARTICLES]
            article = {**ARTICLE, 'properties': [*ARTICLE['properties'], {'column': 'parent'}]}
            team = self.team(base, [table('articles', articles), table('tags', TAGS), table('article_tags', LINKS)], [article, TAG])
            self.propose(team, TAGGED)
            self.confirm(team, 'article_tag')
            self.propose(team, {'english_name': 'article_parent', 'name': 'Article under', 'from': 'article', 'to': 'article', 'cardinality': 'many_to_one',
                                'from_column': 'parent', 'to_column': 'id'})
            self.confirm(team, 'article_parent')
            long = {'object_type': 'article', 'where': [{'property': 'words', 'op': 'gt', 'value': '150'}]}
            long_q = {'type': 'article', 'filters': [{'field': 'words', 'op': 'gt', 'value': '150'}]}
            cases = [
                ({'linked': {'link': 'article_tag', 'object_set': long}}, {'type': 'tag', 'pivot': {'relation': 'article_tag', 'side': 'from', 'source': long_q}}),
                ({'object_type': 'article', 'linked': {'link': 'article_tag', 'object_set': {'object_type': 'tag'}}},
                 {'type': 'article', 'pivot': {'relation': 'article_tag', 'side': 'to', 'source': {'type': 'tag'}}}),
                ({'object_type': 'article', 'linked': {'link': 'article_parent', 'side': 'from', 'object_set': long}},
                 {'type': 'article', 'pivot': {'relation': 'article_parent', 'side': 'from', 'source': long_q}}),
                ({'object_type': 'article', 'linked': {'link': 'article_parent', 'side': 'to', 'object_set': {'object_type': 'article', 'where': [{'property': 'id', 'op': 'eq', 'value': 'A1'}]}}},
                 {'type': 'article', 'pivot': {'relation': 'article_parent', 'side': 'to', 'source': {'type': 'article', 'filters': [{'field': 'id', 'op': 'eq', 'value': 'A1'}]}}}),
            ]
            for who in ('ann', 'bob'):
                for v1_set, query in cases:
                    self.assertEqual(self.same_load(team[who], v1_set, query, who), 200, v1_set)
            # a link of a type to itself needs the side: which end the set it starts from is on
            status, body = self.v1(team['bob'], 'POST', '/objects/load', {'object_set': {'object_type': 'article', 'linked': {'link': 'article_parent', 'object_set': long}}})
            self.assertEqual((status, body['error']['code']), (400, 'bad_request'))
            status, body = self.v1(team['bob'], 'POST', '/objects/load', {'object_set': {'object_type': 'tag', 'linked': {'link': 'article_tag', 'object_set': {
                'object_type': 'article', 'linked': {'link': 'article_tag', 'object_set': {'object_type': 'tag'}}}}}})
            self.assertEqual((status, body['error']['code']), (400, 'bad_request'))   # one hop


class FunctionAndActionTests(FunctionCase, ApiCase):
    def test_a_function_call_answers_what_the_old_call_answers(self):
        with self.service() as (base, out):
            team = self.world(base)
            ann, bob, admin = team['ann'], team['bob'], team['admin']
            self.propose(ann)
            self.publish(bob)
            self.granting(team)
            token = self.token(team, base, 'bob', scope='all')
            for client, body in ((bob, {'function': 'order_amounts'}), (token, {'function': 'order_amounts'}), (token, {'function': 'order_amounts', 'profile': 'fn_desk'}),
                                 (bob, {'function': 'nothing'}), (team['vera'], {'function': 'order_amounts'})):
                old_status, old = client.post('/api/workspace/functions/call', body)
                status, new = self.v1(client, 'POST', '/functions/call', body)
                self.assertEqual(status, old_status, (body, new))
                if status == 200:
                    def untimed(value):   # a run's own times (and its trace's) are the machine's speed
                        if isinstance(value, dict):
                            return {k: untimed(v) for k, v in value.items() if k not in ('id', 'at', 'ms')}
                        return [untimed(v) for v in value] if isinstance(value, list) else value
                    strip = untimed
                    self.assertEqual((new['data'].get('table'), strip(new['data']['record'])), (old.get('table'), strip(old['record'])))
                    old_run = client.get(f'/api/workspace/functions/runs/{old["record"]["id"]}')
                    new_run = self.v1(client, 'GET', f'/functions/runs/{old["record"]["id"]}')
                    self.assertEqual((new_run[0], new_run[1]['data']), old_run)
                else:
                    self.assertEqual(new['error']['code'], old.get('code') or new['error']['code'], body)
                    self.assertEqual(new['error']['message'], old['error'])
            self.assertEqual(self.v1(bob, 'GET', '/functions/runs/999')[1]['error']['code'], bob.get('/api/workspace/functions/runs/999')[1]['code'])

    def test_an_action_request_is_refused_with_the_old_routes_code(self):
        with self.service() as (base, out):
            team = self.world(base)
            vera_token = self.token(team, base, 'vera', scope='all')
            bob_token = self.token(team, base, 'bob', scope='all')
            bob_read = self.token(team, base, 'bob', scope='read')
            asked = [(team['bob'], {'action': 'quarantine', 'key': {'订单号': 'x'}}, 'token_required'),
                     (bob_token, {'action': 'quarantine', 'key': {'订单号': 'x'}, 'link': 'abc'}, 'link'),
                     (bob_read, {'action': 'quarantine', 'key': {'订单号': 'x'}}, 'token_scope'),
                     (vera_token, {'action': 'quarantine', 'key': {'订单号': 'x'}}, 'role'),
                     (bob_token, {'action': 'quarantine', 'key': {'订单号': 'x'}, 'profile': 'no_such_profile'}, 'profile'),
                     (bob_token, {'action': 'quarantine', 'key': {'订单号': 'x'}}, 'no_action')]
            for client, body, code in asked:
                old_status, old = client.post('/api/workspace/agent-requests', body)
                status, new = self.v1(client, 'POST', '/actions/request', body)
                self.assertEqual((old_status, old['code']), (status, code), (body, old))
                self.assertEqual(new['error']['code'], code, new)
                self.assertEqual(new['error']['message'], old['error'])
                self.assertIsInstance(new['error']['request'], int)   # the call is kept either way
            old = bob_token.get('/api/workspace/agent-requests')
            new = self.v1(bob_token, 'GET', '/actions/requests')
            self.assertEqual(new[0], old[0])
            self.assertEqual(len(new[1]['data']['requests']), len(old[1]['requests']))
            self.assertEqual(self.v1(bob_token, 'GET', '/actions/requests/999')[1]['error']['code'], 'no_request')
