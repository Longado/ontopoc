"""The lineage draws low-code pages (A13) and agent profiles (A9, with their skills and outside tools: A10, A3) as nodes. Walked through the real service on the
planted tables (tests/test_app_pages for pages, tests/test_agent_profiles for profiles).

- A page is drawn for whoever the pages list shows it to, with a line from each board whose card it holds, each type and view its object views read and each
  action its buttons submit. A profile is drawn for whoever the profiles page shows it to, with a line from each type, relation, view and measure of its scope;
  it names its skills and how many imported skills and outside tools it holds (never their outside text).
- What a change touches reaches them: a page through the definitions its parts read (a board card only when that card reads what changed, or the board itself
  changes), a profile through its scope.
- A type kept from the reader draws no line to them, and a page or profile on it reads exactly like one on a type that is not there.
- A stored spec or profile that cannot be read is skipped (listed as can't trace to whoever may mend it), never a failing lineage; the lineage writes nothing.
Expected ids and edges are written from the fixtures here, never read back from the service."""
import json
import sqlite3

import tests  # noqa: F401  the package turns check D-1 on (tests/__init__.py)
from tests.test_agent_profiles import PROFILE, ProfileCase
from tests.test_app_pages import ACTION, CANCELLED_VIEW, PAGES, PageCase, page_spec
from tests.test_board_query import WHO, card as query_card, spec as query_spec
from tests.test_lineage_more import IMPACT, LINEAGE, no_writes_in_lineage

STRIP = ('id', 'key', 'name', 'version')
DEEP = '{"components": [' + '[' * 200000 + ']' * 200000 + ']}'   # nested deeper than the JSON reader goes
EN = {'headers': {'Accept-Language': 'en'}}   # what differs between two pages or profiles by construction


def node(graph, node_id):
    return next((n for n in graph['nodes'] if n['id'] == node_id), None)


def into(graph, node_id):
    return {e['from'] for e in graph['edges'] if e['to'] == node_id}


def same(a, b):
    return {k: v for k, v in a.items() if k not in STRIP} == {k: v for k, v in b.items() if k not in STRIP}


class PageLineageTests(PageCase):
    def ok(self, response, status=200):
        self.assertEqual(response[0], status, response[1])
        return response[1]

    def test_a_page_is_drawn_with_lines_from_the_board_types_view_and_action_it_uses(self):
        with self.service() as (base, out):
            team = self.team(base)
            ann, bob = team['ann'], team['bob']
            self.world(team)
            board = self.make(ann, scope='everyone')
            self.confirmed_action(team)
            self.ok(ann.post('/api/workspace/types/views', CANCELLED_VIEW))
            spec = page_spec(board['id'])
            spec['components'].append({'id': 'gone', 'kind': 'object', 'title': '取消的订单', 'type': 'order', 'view': CANCELLED_VIEW['name'], 'span': 1})
            made = self.page(ann, spec, scope='everyone')
            pid = f'page:{made["id"]}'
            with no_writes_in_lineage(self):
                graph = self.ok(bob.get(LINEAGE))
                touched_by_customer = set(self.ok(bob.post(IMPACT, {'touches': 'objtype:customer'}))['touched'])
            page = node(graph, pid)
            self.assertEqual((page['kind'], page['key'], page['name'], page['parts'], page['owner'], page['cant_trace']), ('page', made['id'], '订单工作台', 5, 'Ann', []))
            self.assertEqual(into(graph, pid), {f'board:{board["id"]}', 'objtype:order', f'objview:{CANCELLED_VIEW["name"]}', f'objaction:{ACTION}'})
            for source in ('objtype:order', f'board:{board["id"]}', f'objaction:{ACTION}', 'objview:有效订单', f'objview:{CANCELLED_VIEW["name"]}'):
                self.assertIn(pid, self.ok(bob.post(IMPACT, {'touches': source}))['touched'], source)   # the card it holds reads 有效订单
            self.assertIn(f'board:{board["id"]}', touched_by_customer)   # another card of the board counts customers
            self.assertNotIn(pid, touched_by_customer)   # the page holds only the 有效订单 card: a change to 客户 does not reach it
            self.assertEqual(self.ok(bob.post(IMPACT, {'touches': pid}))['touched'], [])   # nothing reads a page

    def test_a_part_on_a_type_kept_from_the_reader_draws_no_line_and_reads_like_one_on_a_missing_type(self):
        with self.service() as (base, out):
            team = self.team(base)
            ann, bob, admin = team['ann'], team['bob'], team['admin']
            self.world(team)
            parts = lambda first: {'columns': 1, 'components': [{'id': 'c1', 'kind': 'object', 'title': '客户', 'type': first, 'span': 1},
                                                                {'id': 'c0', 'kind': 'object', 'title': '订单', 'type': 'order', 'span': 1}]}
            hidden = self.page(ann, parts('customer'), name='一页', scope='everyone')
            missing = self.page(ann, parts('customer'), name='二页', scope='everyone')
            spec = self.stored(out, missing['id'])
            spec['components'][0]['type'] = 'nobody_made_this'   # edited by hand: a part on a type nobody made
            self.hand_edit(out, missing['id'], json.dumps(spec, ensure_ascii=False))
            only = self.page(ann, {'columns': 1, 'components': [parts('customer')['components'][0]]}, name='客户页', scope='everyone')
            self.assertIn('objtype:customer', into(self.ok(bob.get(LINEAGE)), f'page:{hidden["id"]}'))
            self.ok(admin.post('/api/workspace/permissions', {'type': 'customer', 'visible_to': [self.ids(admin)['ann']]}))
            for english in (False, True):
                with no_writes_in_lineage(self):
                    graph = self.ok(bob.get(LINEAGE, **({'headers': {'Accept-Language': 'en'}} if english else {})))
                a, b = node(graph, f'page:{hidden["id"]}'), node(graph, f'page:{missing["id"]}')
                self.assertTrue(same(a, b), (a, b))
                self.assertEqual((into(graph, a['id']), into(graph, b['id'])), ({'objtype:order'}, {'objtype:order'}))
                self.assertIsNone(node(graph, f'page:{only["id"]}'))   # every part closed to Bob: not drawn, as the pages list leaves it out
            self.assertEqual(bob.post(IMPACT, {'touches': f'page:{only["id"]}'}), bob.post(IMPACT, {'touches': 'page:99999'}))
            mine = self.ok(ann.get(LINEAGE))   # its owner still sees all of it
            self.assertIn('objtype:customer', into(mine, f'page:{hidden["id"]}'))
            self.assertIsNotNone(node(mine, f'page:{only["id"]}'))

    def test_a_page_whose_stored_spec_cannot_be_read_is_skipped_and_the_rest_is_drawn(self):
        with self.service() as (base, out):
            team = self.team(base)
            ann, bob = team['ann'], team['bob']
            made = self.setting(team)
            broken = self.page(ann, made['spec'], name='坏的', scope='everyone')
            deep = self.page(ann, made['spec'], name='很深', scope='everyone')
            spec = self.stored(out, made['id'])
            spec['components'] += [{'id': 'x', 'kind': 'chart3d'}, 'not a part', {'id': 'big', 'kind': 'board', 'board': 2 ** 63, 'component': 'valid', 'span': 1}]
            self.hand_edit(out, made['id'], json.dumps(spec, ensure_ascii=False))
            self.hand_edit(out, broken['id'], '{not json')
            self.hand_edit(out, deep['id'], '{"columns": 1, "components": [' + '[' * 200000 + ']' * 200000 + ']}')
            with no_writes_in_lineage(self):
                graph = self.ok(bob.get(LINEAGE))
            good = node(graph, f'page:{made["id"]}')
            self.assertEqual(len(good['cant_trace']), 3)   # the parts that do not read, each with its reason
            self.assertTrue(all(c['card'] and c['reason'] for c in good['cant_trace']))
            self.assertIn('objtype:order', into(graph, good['id']))   # the parts that read are still drawn
            for gone in (broken, deep):   # nothing on it reads for Bob: not drawn, as the pages list leaves it out
                self.assertIsNone(node(graph, f'page:{gone["id"]}'))
            mine = self.ok(ann.get(LINEAGE))   # its owner sees it is there and could not be read, to mend it
            for gone in (broken, deep):
                drawn = node(mine, f'page:{gone["id"]}')
                self.assertEqual((drawn['parts'], len(drawn['cant_trace']), into(mine, drawn['id'])), (0, 1, set()))
            touched = self.ok(ann.post(IMPACT, {'touches': 'objtype:order'}))
            self.assertIn(f'page:{made["id"]}', touched['touched'])
            self.assertEqual(len([c for c in touched['cant_trace'] if c['at'] == f'page:{made["id"]}']), 3)

    def test_a_board_or_watch_whose_stored_spec_nests_too_deep_is_skipped_and_the_rest_is_drawn(self):
        with self.service() as (base, out):
            team = self.team(base)
            ann, bob = team['ann'], team['bob']
            made = self.setting(team)
            board = made['spec']['components'][0]['board']
            watch = self.ok(ann.post('/api/workspace/watches', {'name': '订单数', 'type': 'order', 'fn': 'count', 'when': {'op': 'gt', 'value': 1},
                                                                'channel': 'in_app', 'recipients': []}))
            bad_watch = self.ok(ann.post('/api/workspace/watches', {'name': '坏的提醒', 'type': 'order', 'fn': 'count', 'when': {'op': 'gt', 'value': 1},
                                                                    'channel': 'in_app', 'recipients': []}))
            conn = sqlite3.connect(out / 'workspace.sqlite')
            with conn:
                conn.execute('UPDATE dashboard SET spec_json = ? WHERE id = ?', (DEEP, board))
                conn.execute('UPDATE watch SET spec_json = ? WHERE id = ?', (DEEP, bad_watch['id']))
            conn.close()
            with no_writes_in_lineage(self):
                graph = self.ok(bob.get(LINEAGE))
            drawn = {n['id'] for n in graph['nodes']}
            self.assertNotIn(f'board:{board}', drawn)   # someone else cannot be told who may open it
            self.assertNotIn(f'watch:{bad_watch["id"]}', drawn)
            self.assertIn(f'watch:{watch["id"]}', drawn)
            self.assertEqual(into(graph, f'page:{made["id"]}'), {'objtype:order', f'objaction:{ACTION}'})   # the card of the board that does not read is closed
            mine = self.ok(ann.get(LINEAGE))   # its owner sees each is there and could not be read
            for nid in (f'board:{board}', f'watch:{bad_watch["id"]}'):
                alone = node(mine, nid)
                self.assertEqual((len(alone['cant_trace']), into(mine, nid)), (1, set()), nid)
            self.assertIn(f'page:{made["id"]}', self.ok(ann.post(IMPACT, {'touches': 'objtype:order'}))['touched'])

    def test_a_query_card_held_on_a_page_and_a_skipped_part_are_listed_as_cant_trace_on_the_page_in_the_readers_language(self):
        with self.service() as (base, out):
            team = self.team(base)
            ann, bob = team['ann'], team['bob']
            self.world(team)
            board = self.make(ann, spec=query_spec(query_card('who', WHO, title='某客户的订单')), scope='everyone')
            made = self.page(ann, {'columns': 1, 'components': [{'id': 'q', 'kind': 'board', 'board': board['id'], 'component': 'who', 'span': 1},
                                                               {'id': 'c0', 'kind': 'object', 'title': '订单', 'type': 'order', 'span': 1}]}, scope='everyone')
            spec = self.stored(out, made['id'])
            spec['components'].append('not a part')
            self.hand_edit(out, made['id'], json.dumps(spec, ensure_ascii=False))
            for more, part in (({}, '第 3 个部件'), (EN, 'Part 3')):
                graph = self.ok(bob.get(LINEAGE, **more))
                page = node(graph, f'page:{made["id"]}')
                self.assertEqual([c['card'] for c in page['cant_trace']], ['某客户的订单', part])
                held = node(graph, f'board:{board["id"]}')['cant_trace'][0]['reason']
                self.assertEqual(page['cant_trace'][0]['reason'], held)   # the board's own words for its query card
                self.assertIn(f'board:{board["id"]}', into(graph, page['id']))
                touched = self.ok(bob.post(IMPACT, {'touches': f'board:{board["id"]}'}, **more))
                self.assertIn(page['id'], touched['touched'])
                self.assertIn('某客户的订单', [c['card'] for c in touched['cant_trace'] if c['at'] == page['id']])

    def test_the_lineage_makes_no_page_table(self):
        with self.service() as (base, out):
            team = self.team(base)
            self.world(team)
            with no_writes_in_lineage(self):
                graph = self.ok(team['bob'].get(LINEAGE))
            self.assertFalse([n for n in graph['nodes'] if n['kind'] == 'page'])
            conn = sqlite3.connect(out / 'workspace.sqlite')
            self.assertIsNone(conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'app_page'").fetchone())
            conn.close()


class ProfileLineageTests(ProfileCase):
    def ok(self, response, status=200):
        self.assertEqual(response[0], status, response[1])
        return response[1]

    def test_a_profile_is_drawn_with_lines_from_the_definitions_it_uses_and_names_its_skills(self):
        with self.service(gateway=None) as (base, out):
            team = self.planted_team(base)
            bob, vera = team['bob'], team['vera']
            made = self.confirmed(team)
            pid = f'agentprofile:{made["id"]}'
            for person in (bob, vera):
                with no_writes_in_lineage(self):
                    graph = self.ok(person.get(LINEAGE))
                drawn = node(graph, pid)
                self.assertEqual((drawn['kind'], drawn['key'], drawn['name'], drawn['state'], drawn['skills'], drawn['imported_skills'], drawn['tools']),
                                 ('profile', PROFILE['english_name'], PROFILE['name'], 'confirmed', ['ask_steps'], 0, 0))
                self.assertEqual(into(graph, pid), {'objtype:order', 'objtype:customer', 'objtype:product', 'relation:order_customer', 'relation:order_product'})
            for source in ('relation:order_customer', 'objtype:product'):
                self.assertIn(pid, self.ok(bob.post(IMPACT, {'touches': source}))['touched'], source)
            self.assertNotIn(pid, self.ok(bob.post(IMPACT, {'touches': 'objtype:ticket'}))['touched'])
            self.assertEqual(self.ok(bob.post(IMPACT, {'touches': pid}))['touched'], [])

    def test_an_unconfirmed_profile_is_drawn_for_builders_only(self):
        with self.service(gateway=None) as (base, out):
            team = self.planted_team(base)
            made = self.propose(team['ann'])
            pid = f'agentprofile:{made["id"]}'
            drawn = node(self.ok(team['bob'].get(LINEAGE)), pid)
            self.assertEqual(drawn['state'], 'checked')
            self.assertIsNone(node(self.ok(team['vera'].get(LINEAGE)), pid))   # a viewer is not shown a profile waiting for confirmation, as on the profiles page

    def test_a_type_kept_from_the_reader_draws_no_line_and_reads_like_a_profile_without_it(self):
        with self.service(gateway=None) as (base, out):
            team = self.planted_team(base)
            bob, admin = team['bob'], team['admin']
            wide = self.confirmed(team)
            narrow = self.confirmed(team, english_name='parts_desk', name='产品助手',
                                    scope={'types': ['order', 'product'], 'relations': ['order_product'], 'views': [], 'measures': []})
            self.ok(admin.post('/api/workspace/permissions', {'type': 'customer', 'visible_to': [self.user_id(admin, 'ann')]}))
            for person in (bob, team['vera']):
                with no_writes_in_lineage(self):
                    graph = self.ok(person.get(LINEAGE))
                a, b = node(graph, f'agentprofile:{wide["id"]}'), node(graph, f'agentprofile:{narrow["id"]}')
                self.assertTrue(same(a, b), (a, b))
                self.assertEqual(into(graph, a['id']), into(graph, b['id']))
                self.assertEqual(into(graph, a['id']), {'objtype:order', 'objtype:product', 'relation:order_product'})
            self.assertIn('objtype:customer', into(self.ok(team['ann'].get(LINEAGE)), f'agentprofile:{wide["id"]}'))

    def test_a_profile_whose_stored_record_cannot_be_read_is_skipped_and_the_rest_is_drawn(self):
        with self.service(gateway=None) as (base, out):
            team = self.planted_team(base)
            good = self.confirmed(team)
            bad = self.confirmed(team, english_name='parts_desk', name='产品助手')
            conn = sqlite3.connect(out / 'workspace.sqlite')
            with conn:
                conn.execute('UPDATE element_state SET content_json = ? WHERE element_id = ?', ('{"scope": 5', f'agentprofile:{bad["id"]}'))
            conn.close()
            with no_writes_in_lineage(self):
                graph = self.ok(team['bob'].get(LINEAGE))
            self.assertIn('objtype:order', into(graph, f'agentprofile:{good["id"]}'))
            broken = node(graph, f'agentprofile:{bad["id"]}')   # a builder, who may mend it, sees it is there and could not be read
            self.assertEqual((broken['kind'], broken['key'], len(broken['cant_trace']), into(graph, broken['id'])), ('profile', 'parts_desk', 1, set()))
            self.assertEqual(broken['name'], '读不出来的智能体配置')   # named in the reader's language, not by its English id
            self.assertEqual(node(self.ok(team['bob'].get(LINEAGE, **EN)), broken['id'])['name'], 'An agent profile that cannot be read')
            self.assertIsNone(node(self.ok(team['vera'].get(LINEAGE)), f'agentprofile:{bad["id"]}'))
