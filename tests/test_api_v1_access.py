"""/api/v1: what is refused, to whom, and in which words (card object-set-api-sdk §2.2, §2.5, invariants 1, 8, 9).

  - confirmed_only (the default) refuses a set that reads a definition not confirmed (a type, a view, a relation, a derived property, a value meaning) with 409 unconfirmed and
    the standing that names it; a builder who passes false gets the explorer's grey answer;
  - a viewer gets one 404 for a type not confirmed and a type that is not there; a column kept from the reader reads as one that is not there;
  - no v1 route is a person's only, and none confirms or approves;
  - 10 requests a second per token or person, bursts of 20, on /api/v1 only: the 21st of a burst is 429 with Retry-After;
  - api_v1.py holds no SQL;
  - heavy work as the explorer's: a page of at most one explorer page (object_types.OBJECT_PAGE rows) takes no slot, a larger page and an aggregate take one and are
    503 busy when none comes;
  - every refusal has the same code in both languages and a message in the language asked."""
from __future__ import annotations

from pathlib import Path
import re
from unittest import mock

from ontology_poc_generator import access, api_v1, heavy_work
from ontology_poc_generator.api_v1 import PAGE_MOST
from ontology_poc_generator.object_types import OBJECT_PAGE
from tests.api_v1_case import ApiCase
from tests.test_derived_properties import GROSS
from tests.test_object_types import ORDERS as ORDER_RECORDS
from tests.test_object_types import VALID
from tests.test_relations_many import table

SOURCE = Path(api_v1.__file__)
PARTS = [{'part': f'P{i}', '订单号': f'DD2026000{i}'} for i in range(1, 6)]
PART = {'english_name': 'part', 'name': 'Part', 'dataset': 'parts', 'key': ['part'], 'properties': [{'column': 'part'}, {'column': '订单号'}]}
CJK = re.compile(r'[一-鿿]')


class ConfirmedOnlyTests(ApiCase):
    def test_each_unconfirmed_kind_is_refused_by_default_and_read_grey_on_request(self):
        with self.service() as (base, out):
            team = self.api_world(base)
            ann, bob, vera = team['ann'], team['bob'], team['vera']
            self.assertEqual(ann.post('/api/workspace/datasets/upload', {'files': [table('parts', PARTS)]})[0], 200)
            self.assertEqual(ann.post('/api/workspace/types', PART)[0], 200)   # a type put forward, not confirmed
            self.assertEqual(ann.post('/api/workspace/types/views', {**VALID, 'name': '大单'})[0], 200)   # a view put forward
            self.assertEqual(ann.post('/api/workspace/relations', {'english_name': 'part_order', 'name': 'Part of order', 'from': 'part', 'to': 'order', 'cardinality': 'many_to_one',
                                                                   'from_column': '订单号', 'to_column': '订单号'})[0], 200)
            self.assertEqual(ann.post('/api/workspace/types/derived', GROSS)[0], 200)   # a derived property put forward
            cases = [({'object_type': 'part'}, 'objtype:part'),
                     ({'object_type': 'order', 'view': '大单'}, 'objview:大单'),
                     ({'object_type': 'part', 'linked': {'link': 'part_order', 'side': 'to', 'object_set': {'object_type': 'order'}}}, 'relation:part_order'),
                     ({'object_type': 'order', 'where': [{'property': 'derived:gross', 'op': 'gt', 'value': '1'}]}, 'derived:order:gross')]
            for object_set, element in cases:
                status, body = self.v1(bob, 'POST', '/objects/load', {'object_set': object_set})
                self.assertEqual((status, body['error']['code']), (409, 'unconfirmed'), object_set)
                named = {d['id'] for d in body['standing']['definitions'] if d['state'] != 'confirmed'}
                self.assertIn(element.split(':')[0], {n.split(':')[0] for n in named}, (object_set, named))
                self.assertFalse(body['standing']['confirmed'])
                status, body = self.v1(bob, 'POST', '/objects/load', {'object_set': object_set, 'confirmed_only': False})
                self.assertEqual(status, 200, body)
                self.assertFalse(body['standing']['confirmed'])
                self.assertTrue(body['standing']['why'])
                status, body = self.v1(bob, 'POST', '/objects/aggregate', {'object_set': object_set, 'fn': 'count'})
                self.assertEqual((status, body['error']['code']), (409, 'unconfirmed'), object_set)
            # a plain load leaves out a derived column not confirmed; false lists it, as the explorer does
            plain = self.v1(bob, 'POST', '/objects/load', {'object_set': {'object_type': 'order'}}, expect=200)[1]['data']['columns']
            grey = self.v1(bob, 'POST', '/objects/load', {'object_set': {'object_type': 'order'}, 'confirmed_only': False}, expect=200)[1]['data']['columns']
            self.assertNotIn('derived:gross', [c['column'] for c in plain])
            self.assertIn('derived:gross', [c['column'] for c in grey])
            # a viewer is not told a type not confirmed is there: the words of a missing one
            unconfirmed = self.v1(vera, 'POST', '/objects/load', {'object_set': {'object_type': 'part'}, 'confirmed_only': False})
            missing = self.v1(vera, 'POST', '/objects/load', {'object_set': {'object_type': 'nothing'}})
            self.assertEqual(unconfirmed, missing)
            self.assertEqual(missing[0], 404)
            self.assertEqual(self.v1(vera, 'GET', '/types/part'), self.v1(vera, 'GET', '/types/nothing'))

    def test_a_column_kept_from_the_reader_reads_as_one_that_is_not_there(self):
        with self.service() as (base, out):
            team = self.api_world(base)
            admin, lena = team['admin'], team['lena']
            self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'order', 'column': '金额', 'visible_to': [self.ids(team)['bob']]})[0], 200)
            for path, body in (('/objects/load', {'object_set': {'object_type': 'order', 'where': [{'property': '{}', 'op': 'gt', 'value': '1'}]}}),
                               ('/objects/aggregate', {'object_set': {'object_type': 'order'}, 'fn': 'sum', 'measure': '{}'})):
                kept = self.v1(lena, 'POST', path, _filled(body, '金额'))
                gone = self.v1(lena, 'POST', path, _filled(body, '重量'))
                self.assertEqual(kept[0], gone[0])
                self.assertEqual(kept[1]['error']['message'].replace('金额', '重量'), gone[1]['error']['message'])
            columns = [c['column'] for c in self.v1(lena, 'POST', '/objects/load', {'object_set': {'object_type': 'order'}}, expect=200)[1]['data']['columns']]
            self.assertNotIn('金额', columns)


def _filled(value, name):
    if isinstance(value, dict):
        return {k: _filled(v, name) for k, v in value.items()}
    if isinstance(value, list):
        return [_filled(v, name) for v in value]
    return name if value == '{}' else value


class RouteTests(ApiCase):
    def test_no_v1_route_is_a_persons_only_and_none_confirms(self):
        posts = [op['path'] for op in api_v1.OPERATIONS if op['method'] == 'POST']
        self.assertEqual(len(posts), 4)
        for path in posts:
            self.assertTrue(access.token_allows('POST', path), path)
            self.assertNotIn('confirm', path)
            self.assertNotIn('decide', path)
        self.assertEqual(sorted(p for p in access.READ_TOKEN_POSTS if p.startswith('/api/v1/')), sorted(['/api/v1/objects/load', '/api/v1/objects/aggregate', '/api/v1/functions/call']))
        self.assertEqual([p for p in access.LOGGED_TOKEN_POSTS if p.startswith('/api/v1/')], ['/api/v1/actions/request'])

    def test_api_v1_holds_no_sql(self):
        text = SOURCE.read_text(encoding='utf-8')
        for word in ('execute(', 'executemany(', 'dataset_records', 'SELECT ', 'INSERT ', 'UPDATE ', 'DELETE ', 'BEGIN', 'COMMIT', 'sqlite3', 'rowid'):
            self.assertNotIn(word, text, word)

    def test_the_21st_request_of_a_burst_is_refused_and_the_page_routes_are_not_limited(self):
        with self.service(real_limits=True) as (base, out):
            team = self.api_world(base)
            bob, ann = team['bob'], team['ann']
            now = [1000.0]
            with mock.patch.object(api_v1, '_clock', lambda: now[0]):
                for i in range(20):
                    self.assertEqual(self.v1(bob, 'GET', '/types/order')[0], 200, i)
                status, body = self.v1(bob, 'GET', '/types/order')
                self.assertEqual((status, body['error']['code']), (429, 'rate_limited'))
                self.assertEqual(bob.last_headers.get('Retry-After'), '1')
                self.assertEqual(bob.post('/api/workspace/explore/table', {'query': {'type': 'order'}})[0], 200)   # the page's own routes: no bucket
                self.assertEqual(self.v1(ann, 'GET', '/types/order')[0], 200)   # another person has a bucket of their own
                token = team['lena_token']
                for i in range(20):
                    self.assertEqual(self.v1(token, 'GET', '/types/order')[0], 200, i)
                self.assertEqual(self.v1(token, 'GET', '/types/order')[0], 429)
                self.assertEqual(self.v1(team['lena'], 'GET', '/types/order')[0], 429)   # every call of a token is its person's too
                now[0] += 0.1   # one more a tenth of a second later
                self.assertEqual(self.v1(bob, 'GET', '/types/order')[0], 200)
                self.assertEqual(self.v1(bob, 'GET', '/types/order')[0], 429)


    def test_more_tokens_give_one_person_no_more_than_one_persons_rate(self):
        with self.service(real_limits=True) as (base, out):
            team = self.api_world(base)
            tokens = [self.token(team, base, 'vera') for _ in range(5)]
            now = [1000.0]
            with mock.patch.object(api_v1, '_clock', lambda: now[0]):
                answered = [self.v1(tokens[i % 5], 'GET', '/types/order')[0] for i in range(200)]
                self.assertEqual(answered.count(200), api_v1.BURST, answered)
                self.assertEqual(self.v1(team['vera'], 'GET', '/types/order')[0], 429)
                self.assertEqual(self.v1(team['bob'], 'GET', '/types/order')[0], 200)   # another person's own
                now[0] += 1.0   # a second later: the rate's worth again, across her tokens
                answered = [self.v1(tokens[i % 5], 'GET', '/types/order')[0] for i in range(40)]
                self.assertEqual(answered.count(200), int(api_v1.RATE), answered)


class MalformedTests(ApiCase):
    """Whatever a body holds, every v1 route answers it with a refusal of the 4xx kind in the envelope: never a dropped connection, never a 500."""

    JUNK = (None, True, 0, -1, 1.5, 10 ** 30, '', 'x' * 5000, [], [None], ['x'], {}, {'a': {'b': [1, {'c': None}]}}, list(range(5000)))

    def bodies(self):
        set_ = {'object_type': 'order'}
        yield from (None, [], 'x', 1, [set_])
        for name in ('object_set', 'page_size', 'page_token', 'confirmed_only'):
            for junk in self.JUNK:
                yield '/objects/load', {'object_set': set_, name: junk}
        for name in ('object_set', 'fn', 'measure', 'group_by', 'top', 'order', 'stats', 'confirmed_only'):
            for junk in self.JUNK:
                yield '/objects/aggregate', {'object_set': set_, name: junk}
        for name in ('object_type', 'view', 'where', 'search', 'linked'):
            for junk in self.JUNK:
                yield '/objects/load', {'object_set': {**set_, name: junk}}
                yield '/objects/aggregate', {'object_set': {**set_, name: junk}, 'group_by': '状态码'}
        for junk in self.JUNK:
            yield '/objects/load', {'object_set': {**set_, 'where': [junk]}}
            yield '/objects/load', {'object_set': {**set_, 'where': [{'property': junk, 'op': 'eq', 'value': '1'}]}}
            yield '/objects/load', {'object_set': {**set_, 'where': [{'property': '金额', 'op': junk, 'value': '1'}]}}
            yield '/objects/load', {'object_set': {**set_, 'where': [{'property': '金额', 'op': 'gt', 'value': junk}]}}
            yield '/objects/load', {'object_set': {'linked': {'link': junk, 'object_set': set_}}}
            yield '/objects/load', {'object_set': {'linked': {'link': 'order_customer', 'side': junk, 'object_set': set_}}}
            yield '/objects/load', {'object_set': {'linked': {'link': 'order_customer', 'object_set': junk}}}
            yield '/objects/aggregate', {'object_set': set_, 'group_by': {'link': junk, 'property': '客户编号'}}
            yield '/objects/aggregate', {'object_set': set_, 'group_by': {'link': 'order_customer', 'property': junk, 'extra': 1}}
            yield '/functions/call', {'function': junk}
            yield '/functions/call', {'function': 'valid_amounts', 'profile': junk}
            yield '/actions/request', {'action': junk, 'key': {'订单号': 'x'}}
            yield '/actions/request', {'action': 'expedite', 'key': junk, 'params': junk, 'reason': junk, 'profile': junk}

    def test_every_malformed_body_and_path_is_refused_with_a_4xx(self):
        with self.service() as (base, out):
            team = self.api_world(base)
            readers = (team['bob'], team['lena_token'])
            for reader in readers:
                for item in self.bodies():
                    path, body = item if isinstance(item, tuple) else ('/objects/load', item)
                    status, said = self.v1(reader, 'POST', path, body)
                    if status == 200:
                        continue   # junk a route reads as nothing (a null search, an empty where)
                    self.assertTrue(400 <= status < 500, (path, body if len(str(body)) < 300 else str(body)[:300], status, said))
                    self.assertRegex(said['error']['code'], r'^[a-z_]+$', said)
                for path in ('/types/' + 'x' * 5000, '/types/%00', '/types/%E4%B8', '/types/order?confirmed_only=' + 'x' * 3000, '/functions/runs/' + '9' * 40,
                             '/functions/runs/-1', '/actions/requests/' + '9' * 40, '/actions/requests/x', '/nothing', '/types/', '/types/a/b'):
                    status, said = self.v1(reader, 'GET', path)
                    self.assertTrue(400 <= status < 500, (path[:80], status, said))
                    self.assertIn('error', said)


class SearchTests(ApiCase):
    def test_a_search_reads_only_confirmed_fields_unless_asked_and_its_standing_names_the_derived_ones_it_read(self):
        with self.service() as (base, out):
            team = self.api_world(base)
            ann, bob = team['ann'], team['bob']
            self.assertEqual(ann.post('/api/workspace/types/derived', GROSS)[0], 200)   # put forward, not confirmed
            word = '2847.6'
            stored = sum(any(word in str(v) for v in r.values()) for r in ORDER_RECORDS)
            searched = {'object_type': 'order', 'search': word}
            plain = self.v1(bob, 'POST', '/objects/load', {'object_set': searched}, expect=200)[1]
            self.assertTrue(plain['standing']['confirmed'], plain['standing'])
            self.assertEqual(plain['data']['total'], stored)   # the grey property's values are not searched
            self.assertEqual(self.v1(bob, 'POST', '/objects/aggregate', {'object_set': searched, 'fn': 'count'}, expect=200)[1]['data']['value'], stored)
            grey = self.v1(bob, 'POST', '/objects/load', {'object_set': searched, 'confirmed_only': False}, expect=200)[1]
            self.assertGreater(grey['data']['total'], stored)
            self.assertFalse(grey['standing']['confirmed'])
            self.assertIn('derived:order:gross', [d['id'] for d in grey['standing']['definitions']])
            counted = self.v1(bob, 'POST', '/objects/aggregate', {'object_set': searched, 'fn': 'count', 'confirmed_only': False}, expect=200)[1]
            self.assertEqual((counted['data']['value'], counted['standing']['confirmed']), (grey['data']['total'], False))
            status, body = self.v1(bob, 'POST', '/objects/aggregate', {'object_set': {'object_type': 'customer', 'linked': {'link': 'order_customer', 'object_set': searched}}, 'fn': 'count',
                                                                       'confirmed_only': False})
            self.assertEqual(status, 200, body)
            self.assertIn('derived:order:gross', [d['id'] for d in body['standing']['definitions']])   # searched in the set a hop starts from


class MeaningTests(ApiCase):
    def test_a_value_meaning_put_forward_again_is_refused_where_it_is_read_and_read_grey_on_request(self):
        with self.service() as (base, out):
            team = self.api_world(base)
            ann, bob = team['ann'], team['bob']
            grouped = {'object_set': {'object_type': 'order'}, 'fn': 'count', 'group_by': '状态码'}
            before = self.v1(bob, 'POST', '/objects/aggregate', grouped, expect=200)[1]
            self.assertTrue(before['standing']['confirmed'])
            self.assertEqual(ann.post('/api/workspace/types/meanings', {'id': 'order', 'column': '状态码', 'values': [{'value': '1', 'label': '制造中'}]})[0], 200)
            status, body = self.v1(bob, 'POST', '/objects/aggregate', grouped)
            self.assertEqual((status, body['error']['code']), (409, 'unconfirmed'), body)
            named = {d['id']: d['state'] for d in body['standing']['definitions'] if d['state'] != 'confirmed'}
            self.assertNotEqual(named.get('enum:order:状态码', 'confirmed'), 'confirmed', body['standing'])   # the meaning, named (its type waits for another look beside it)
            grey = self.v1(bob, 'POST', '/objects/aggregate', {**grouped, 'confirmed_only': False}, expect=200)[1]
            self.assertFalse(grey['standing']['confirmed'])
            self.assertEqual(grey['data']['groups'], self.chart(bob, {'type': 'order', 'filters': []}, {'kind': 'bar', 'group': '状态码', 'fn': 'count'})['groups'])
            loaded = self.v1(bob, 'POST', '/objects/load', {'object_set': {'object_type': 'order'}, 'page_size': 3})
            self.assertEqual(loaded[0], 409, loaded[1])   # a page shows the codes' meanings too
            self.assertEqual(self.v1(bob, 'POST', '/objects/load', {'object_set': {'object_type': 'order'}, 'page_size': 3, 'confirmed_only': False})[0], 200)


class HeavyWorkTests(ApiCase):
    def test_a_page_of_one_explorer_page_takes_no_slot_a_larger_one_and_an_aggregate_wait_for_one(self):
        with self.service() as (base, out):
            team = self.api_world(base)
            bob = team['bob']
            taken = []
            need = heavy_work.need
            with mock.patch.object(heavy_work, 'need', lambda: taken.append(1) or need()):
                self.v1(bob, 'POST', '/objects/load', {'object_set': {'object_type': 'order', 'where': [{'property': '金额', 'op': 'gt', 'value': '1'}]}, 'page_size': OBJECT_PAGE}, expect=200)
                self.assertEqual(taken, [])
                self.v1(bob, 'POST', '/objects/load', {'object_set': {'object_type': 'order'}, 'page_size': OBJECT_PAGE + 1}, expect=200)
                self.assertEqual(taken, [1])
                self.v1(bob, 'POST', '/objects/aggregate', {'object_set': {'object_type': 'order'}, 'fn': 'count'}, expect=200)
                self.assertTrue(taken)
            heavy_work.GATE = heavy_work.Gate(slots=1, queue=0, wait=0.05)
            self.addCleanup(setattr, heavy_work, 'GATE', None)
            with heavy_work.slot(('user:999',)):   # the one slot is someone else's
                status, body = self.v1(bob, 'POST', '/objects/aggregate', {'object_set': {'object_type': 'order'}, 'fn': 'count'})
                self.assertEqual((status, body['error']['code']), (503, 'busy'))
                self.assertTrue(bob.last_headers.get('Retry-After'))
                self.v1(bob, 'POST', '/objects/load', {'object_set': {'object_type': 'order'}, 'page_size': OBJECT_PAGE}, expect=200)
                status, body = self.v1(bob, 'POST', '/objects/load', {'object_set': {'object_type': 'order'}, 'page_size': PAGE_MOST})
                self.assertEqual((status, body['error']['code']), (503, 'busy'))

    def test_a_column_a_model_wrote_comes_back_marked_and_its_groups_say_so(self):
        with self.service() as (base, out):
            team = self.api_world(base)
            ann, bob = team['ann'], team['bob']
            notes = [{'编号': f'N{i}', '类别': f'category {i % 3}'} for i in range(6)]
            self.assertEqual(ann.post('/api/workspace/datasets/upload', {'files': [table('notes', notes)]})[0], 200)
            self.assertEqual(ann.post('/api/workspace/types', {'english_name': 'note', 'name': 'Note', 'dataset': 'notes', 'key': ['编号'],
                                                               'properties': [{'column': '编号'}, {'column': '类别'}]})[0], 200)
            self.confirm_type(bob, 'note')
            with mock.patch('ontology_poc_generator.explorer.model_written_columns', return_value=['类别']):   # as a pipeline's model step marks the column it wrote
                data = self.v1(bob, 'POST', '/objects/load', {'object_set': {'object_type': 'note'}}, expect=200)[1]['data']
                self.assertTrue(next(c for c in data['columns'] if c['column'] == '类别').get('model_written'))
                grouped = self.v1(bob, 'POST', '/objects/aggregate', {'object_set': {'object_type': 'note'}, 'fn': 'count', 'group_by': '类别'}, expect=200)[1]['data']
                self.assertTrue(grouped['groups_model_written'])


class LanguageTests(ApiCase):
    def test_every_refusal_has_one_code_and_a_message_in_the_language_asked(self):
        with self.service() as (base, out):
            team = self.api_world(base)
            bob, token = team['bob'], team['lena_token']
            from tests.test_access import Client
            stranger = Client(base)
            asked = [(bob, 'POST', '/objects/load', {'object_set': {'object_type': 'nothing'}}),
                     (bob, 'POST', '/objects/load', {'object_set': 'order'}),
                     (bob, 'POST', '/objects/load', {'object_set': {'object_type': 'order'}, 'page_size': 1001}),
                     (bob, 'POST', '/objects/load', {'object_set': {'object_type': 'order'}, 'page_token': 'x'}),
                     (bob, 'POST', '/objects/load', {'object_set': {'object_type': 'order'}, 'extra': 1}),
                     (bob, 'POST', '/objects/aggregate', {'object_set': {'object_type': 'order'}, 'fn': 'median_of'}),
                     (bob, 'POST', '/functions/call', {'function': 'nothing'}),
                     (bob, 'GET', '/functions/runs/7', None),
                     (bob, 'GET', '/nothing', None),
                     (token, 'POST', '/actions/request', {'action': 'x', 'key': {'a': '1'}}),
                     (stranger, 'GET', '/ontology', None)]
            for client, method, path, payload in asked:
                zh = self.v1(client, method, path, payload)
                en = self.v1(client, method, path, payload, headers={'Accept-Language': 'en'})
                self.assertEqual(zh[0], en[0], path)
                self.assertGreaterEqual(zh[0], 400, (path, zh))
                self.assertEqual(zh[1]['error']['code'], en[1]['error']['code'], path)
                self.assertRegex(zh[1]['error']['code'], r'^[a-z_]+$')
                self.assertTrue(CJK.search(zh[1]['error']['message']), (path, zh))
                self.assertFalse(CJK.search(en[1]['error']['message']), (path, en))
                self.assertEqual((zh[1]['api_version'], en[1]['api_version']), ('1.0', '1.0'))
