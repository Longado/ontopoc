"""An answer says what kind of confirmation it rests on. With two-person confirmation off (or only one person who can confirm), a builder may confirm what they
put forward themselves; the confirmation records it (confirmation.self_confirmed). Every place that tells a reader who confirmed a definition then says so too:
the definition line under an answer (caliber.line_of), the answer's own list of definitions, the live standing, the type page and the MCP tools. A definition a
second person confirmed reads exactly as before, with no tag and no new field."""
import json
import sqlite3

from ontology_poc_generator import lang
from ontology_poc_generator.caliber import line_of
from tests.test_access import Client
from tests.test_agent_standing import STANDING, StandingCase, bearer
from tests.test_derived_properties import ORDER
from tests.test_object_types import TABLES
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
            self.assertFalse({'self_confirmed', 'confirmed_line'} & set(entry))
            self.assertNotIn('self_confirmed', ann.get('/api/workspace/types/order')[1])
            token = self.token_for(admin, 'ann')['token']
            replies = self.mcp(base, token, [('definition_standing', {'id': 'objtype:order'}), ('describe_definitions', {}), ('ontopoc_query', {'text': COUNT})])
            for i in (10, 11, 12):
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
