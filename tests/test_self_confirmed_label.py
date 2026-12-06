"""An answer says what kind of confirmation it rests on. With two-person confirmation off (or only one person who can confirm), a builder may confirm what they
put forward themselves; the confirmation records it (confirmation.self_confirmed). Every place that tells a reader who confirmed a definition then says so too:
the definition line under an answer (caliber.line_of), the answer's own list of definitions and the views beside it, the live standing, the type page, the relations
list, a derived property's confirmation history, the skill folder and the MCP tools. A definition a second person confirmed reads exactly as before, with no tag and
no new field. Labelling only: a self-confirmed definition still answers."""
import io
import json
import sqlite3
import zipfile

from ontology_poc_generator import lang
from ontology_poc_generator.caliber import line_of
from tests.test_access import Client
from tests.test_agent_standing import STANDING, StandingCase, bearer
from tests.test_derived_properties import ORDER
from tests.test_object_types import TABLES, shifted_orders_csv
from tests.test_workspace_questions import AskModel, cancelled

ZH_TAG, EN_TAG = '（自己提出，没有第二个人）', ' (own proposal, no second person)'
COUNT = 'SELECT count(o) FROM (o:订单)'


class SelfConfirmedCase(StandingCase):
    def definition_line(self, out, element_id, language='zh'):
        conn = sqlite3.connect(out / 'workspace.sqlite')
        conn.row_factory = sqlite3.Row
        self.addCleanup(conn.close)
        token = lang.use(language)
        try:
            return line_of(conn, element_id)
        finally:
            lang._LANG.reset(token)

    def query(self, client, language='zh'):
        status, body = client.post('/api/workspace/query', {'text': COUNT}, headers={'Accept-Language': language})
        self.assertEqual(status, 200, body)
        return next(d for d in body['definitions'] if d['id'] == 'objtype:order')

    def skill_text(self, client):
        """The skill folder's markdown files, as {name: text}."""
        folder = zipfile.ZipFile(io.BytesIO(self.download(client)[2]))
        return {n.rsplit('/', 1)[1]: folder.read(n).decode('utf-8') for n in folder.namelist() if n.endswith('.md')}

    def beside(self, client):
        status, body = client.post('/api/workspace/query', {'text': COUNT})
        self.assertEqual(status, 200, body)
        return body['beside']['views']

    def own_order(self, client):
        """`client` puts the order type forward and confirms it (its code meanings first) themselves."""
        self.assertEqual(client.post('/api/workspace/types', ORDER)[0], 200)
        self.confirm_type(client, 'order', ('状态码',))


class SecondPersonTests(SelfConfirmedCase):
    def test_a_definition_a_second_person_confirmed_carries_no_tag_anywhere(self):
        with self.service(gateway=AskModel(cancelled())) as (base, out):
            team = self.team(base)
            self.world(team)   # Ann puts forward, Bob confirms
            ann, admin = team['ann'], team['admin']
            for language, said in (('zh', '订单，Bob 确认于 订单 v1'), ('en', ', confirmed by Bob on 订单 v1')):
                line = self.definition_line(out, 'objtype:order', language)
                self.assertTrue(line['line'].endswith(said), line['line'])
                self.assertNotIn('self_confirmed', line)
                self.assertNotIn('self_confirmed', self.query(ann, language))
            entry = self.standing(ann, element_id='objtype:order')
            self.assertEqual(entry['confirmed_by'], 'Bob')
            files = self.skill_text(ann)
            self.assertIn('Bob 确认于 订单 v1。', files['order.md'])
            self.assertNotIn('没有第二个人', json.dumps(files, ensure_ascii=False))
            views = [v for v in self.beside(ann) if not v.get('all_rows')]
            self.assertEqual([v['confirmed_by'] for v in views], ['Bob'])
            self.assertFalse(any({'self_confirmed', 'confirmed_line'} & set(v) for v in views))
            self.assertFalse(any('self_confirmed' in r for r in ann.get('/api/workspace/relations')[1]['relations']))
            self.assertFalse(any('self_confirmed' in c for c in ann.get('/api/workspace/types/customer/derived/cancelled_orders/log')[1]['confirmations']))
            self.assertFalse({'self_confirmed', 'confirmed_line'} & set(entry))
            self.assertNotIn('self_confirmed', ann.get('/api/workspace/types/order')[1])
            token = self.token_for(admin, 'ann')['token']
            replies = self.mcp(base, token, [('definition_standing', {'id': 'objtype:order'}), ('describe_definitions', {}), ('ontopoc_query', {'text': COUNT}),
                                             ('read_derived_property', {'type': 'customer', 'name': 'cancelled_orders', 'page': 1})])
            for i in (10, 11, 12, 13):
                said = json.dumps(self.payload(replies[i]), ensure_ascii=False)
                self.assertNotIn('self_confirmed', said)
                self.assertNotIn('没有第二个人', said)


class SelfConfirmedTests(SelfConfirmedCase):
    def check_tagged(self, base, out, client, admin, who, mcp=True):
        """Everything that names who confirmed the order type says it was their own proposal, in both languages."""
        line = self.definition_line(out, 'objtype:order')
        self.assertTrue(line['line'].endswith(f'，{who} 确认于 订单 v1{ZH_TAG}'), line['line'])
        self.assertIs(line['self_confirmed'], True)
        self.assertTrue(self.definition_line(out, 'objtype:order', 'en')['line'].endswith(f', confirmed by {who} on 订单 v1{EN_TAG}'))
        meaning = self.definition_line(out, 'enum:order:状态码')
        self.assertTrue(meaning['line'].endswith(ZH_TAG), meaning['line'])
        # the answer's own list of definitions
        used = self.query(client)
        self.assertEqual((used['confirmed_by'], used['self_confirmed'], used['confirmed_line']), (who, True, f'{who} 确认{ZH_TAG}'))
        self.assertEqual(self.query(client, 'en')['confirmed_line'], f'confirmed by {who}{EN_TAG}')
        # the live standing and the type page
        entry = self.standing(client, element_id='objtype:order')
        self.assertEqual((entry['confirmed_by'], entry['self_confirmed'], entry['confirmed_line']), (who, True, f'{who} 确认于 订单 v1{ZH_TAG}'))
        status, english = client.get(STANDING + '?id=objtype%3Aorder', headers={'Accept-Language': 'en'})
        self.assertEqual((status, english['confirmed_line']), (200, f'confirmed by {who} on 订单 v1{EN_TAG}'))
        self.assertIs(client.get('/api/workspace/types/order')[1]['self_confirmed'], True)
        if not mcp:   # an admin's account is not given an agent token
            return
        # MCP: definition_standing, describe_definitions and an answer pass the field and the sentence
        token = self.token_for(admin, who.lower())['token']
        replies = self.mcp(base, token, [('definition_standing', {'id': 'objtype:order'}), ('describe_definitions', {}), ('ontopoc_query', {'text': COUNT})])
        standing = self.payload(replies[10])
        self.assertEqual((standing['self_confirmed'], standing['confirmed_line']), (True, f'{who} 确认于 订单 v1{ZH_TAG}'))
        order = next(t for t in self.payload(replies[11])['types'] if t['id'] == 'order')
        self.assertEqual((order['self_confirmed'], order['confirmed_line']), (True, f'{who} 确认于 订单 v1{ZH_TAG}'))
        self.assertEqual((order['meanings']['状态码']['self_confirmed'], order['meanings']['状态码']['confirmed_line']), (True, f'{who} 确认于 订单 v1{ZH_TAG}'))
        answered = next(d for d in self.payload(replies[12])['definitions'] if d['id'] == 'objtype:order')
        self.assertEqual((answered['self_confirmed'], answered['confirmed_line']), (True, f'{who} 确认{ZH_TAG}'))

    def test_with_two_person_confirmation_switched_off_a_builder_s_own_confirmation_is_labelled(self):
        with self.service(gateway=AskModel(cancelled())) as (base, out):
            team = self.team(base)
            ann, admin = team['ann'], team['admin']
            self.assertEqual(admin.post('/api/settings', {'two_person': False})[0], 200)
            self.own_order(ann)
            self.check_tagged(base, out, ann, admin, 'Ann')

    def test_with_a_single_person_who_can_confirm_their_own_confirmation_is_labelled(self):
        with self.service(gateway=AskModel(cancelled())) as (base, out):
            admin = Client(base)
            self.assertEqual(admin.login('root')[0], 200)
            self.assertEqual(admin.post('/api/workspace/datasets/upload', {'files': TABLES})[0], 200)
            self.assertIs(admin.get('/api/settings')[1]['two_person']['active'], False)   # one person who can confirm: the rule is off by itself
            self.own_order(admin)
            self.check_tagged(base, out, admin, admin, '管理员', mcp=False)

    def test_a_whole_world_confirmed_by_its_proposer_is_labelled_in_the_skill_folder_beside_an_answer_and_in_the_lists(self):
        with self.service(gateway=AskModel(cancelled())) as (base, out):
            team = self.team(base)
            ann, admin = team['ann'], team['admin']
            self.assertEqual(admin.post('/api/settings', {'two_person': False})[0], 200)
            self.world({**team, 'bob': ann})   # Ann puts forward and confirms every type, meaning, relation, view and derived property herself
            files = self.skill_text(ann)
            self.assertIn(f'Ann 确认于 订单 v1{ZH_TAG}。', files['order.md'])
            self.assertIn(f'（Ann 确认于 订单 v1{ZH_TAG}）', files['order.md'])   # the meanings of 状态码
            for name in ('relations.md', 'views.md', 'derived.md'):
                self.assertIn(ZH_TAG, files[name], name)
            self.assertNotRegex(files['relations.md'] + files['derived.md'], r'Ann 确认于 [^（]+）')   # no line names Ann without the tag
            # the views worked out beside an answer, through the page's API and MCP
            views = [v for v in self.beside(ann) if not v.get('all_rows')]
            self.assertTrue(views)
            self.assertTrue(all((v['confirmed_by'], v['self_confirmed'], v['confirmed_line']) == ('Ann', True, f'Ann 确认{ZH_TAG}') for v in views), views)
            token = self.token_for(admin, 'ann')['token']
            replies = self.mcp(base, token, [('ontopoc_query', {'text': COUNT}), ('read_derived_property', {'type': 'customer', 'name': 'cancelled_orders', 'page': 1})])
            mcp_views = [v for v in self.payload(replies[10])['beside']['views'] if not v.get('all_rows')]
            self.assertTrue(all(v['self_confirmed'] is True and v['confirmed_line'] == f'Ann 确认{ZH_TAG}' for v in mcp_views), mcp_views)
            value = self.payload(replies[11])
            self.assertEqual((value['confirmed_by'], value['self_confirmed']), ('Ann', True))
            self.assertTrue(value['confirmed_line'].startswith('Ann 确认于 ') and value['confirmed_line'].endswith(ZH_TAG), value['confirmed_line'])
            # the relations list and a derived property's confirmation history
            relations = ann.get('/api/workspace/relations')[1]['relations']
            self.assertTrue(relations)
            self.assertTrue(all(r['self_confirmed'] is True for r in relations if r['state'] == 'confirmed'))
            history = ann.get('/api/workspace/types/customer/derived/cancelled_orders/log')[1]['confirmations']
            self.assertEqual([(c['confirmed_by'], c.get('self_confirmed')) for c in history], [('Ann', True)])

    def test_a_self_confirmed_definition_that_needs_another_look_and_is_then_confirmed_by_a_second_person_loses_the_tag(self):
        with self.service(gateway=AskModel(cancelled())) as (base, out):
            team = self.team(base)
            ann, bob, admin = team['ann'], team['bob'], team['admin']
            self.assertEqual(admin.post('/api/settings', {'two_person': False})[0], 200)
            self.own_order(ann)
            self.assertIs(self.definition_line(out, 'objtype:order')['self_confirmed'], True)
            self.assertEqual(ann.post('/api/workspace/datasets/upload', {'files': [shifted_orders_csv()]})[0], 200)   # the data moved: it needs another look
            line = self.definition_line(out, 'objtype:order')
            self.assertFalse(line['confirmed'])
            self.assertNotIn('self_confirmed', line)   # a line that is not confirmed names no confirmer, so no tag either
            self.assertNotIn('没有第二个人', line['line'])
            entry = self.standing(ann, element_id='objtype:order')
            self.assertEqual((entry['confirmed'], entry['confirmed_by'], entry['self_confirmed']), (False, 'Ann', True))   # the standing keeps what its last confirmation was
            self.assertIs(ann.get('/api/workspace/types/order')[1]['self_confirmed'], True)
            shifted = [{'value': '0', 'label': ''}, {'value': '1', 'label': '已交付'}, {'value': '2', 'label': '生产中'}, {'value': '3', 'label': '已取消'}]
            self.assertEqual(ann.post('/api/workspace/types/meanings', {'id': 'order', 'column': '状态码', 'values': shifted})[0], 200)   # the codes moved: Ann puts the meanings forward again
            self.confirm_type(bob, 'order', ('状态码',))   # and a second person confirms them and the type
            line = self.definition_line(out, 'objtype:order')
            self.assertTrue(line['confirmed'])
            self.assertTrue(line['line'].endswith('，Bob 确认于 订单 v2'), line['line'])
            self.assertNotIn('self_confirmed', line)
            entry = self.standing(ann, element_id='objtype:order')
            self.assertEqual(entry['confirmed_by'], 'Bob')
            self.assertFalse({'self_confirmed', 'confirmed_line'} & set(entry))
            self.assertNotIn('self_confirmed', ann.get('/api/workspace/types/order')[1])
