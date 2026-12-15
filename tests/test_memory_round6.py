"""Memory items, the sixth review round: a type hidden whole hides every name it has, outcome lines name no rival, a token follows the rival's words, a visible
unconfirmed document is a plain 409, and the HTTP gates for a real bearer token and a real demo guest.

Walked through the real service with the fake model of test_memory_items; no real model is asked."""
import json
import sqlite3
import unittest

from tests.test_ask_in_steps import CHAIN
from tests.test_ask_threads import AMOUNT, AMOUNT_QUESTION
from tests.test_derived_properties import ORDER
from tests.test_demo_mode import Browser, serving
from tests.test_memory_items import URL, MemoryCase, MemoryModel
from tests.test_memory_round5 import PLAIN


class WholeTypeTests(MemoryCase):
    def setup(self, base, out, team):
        admin = team['admin']
        self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'ticket', 'visible_to': [self.user_id(admin, 'ann'), self.user_id(admin, 'bob')]})[0], 200)
        conn = sqlite3.connect(out / 'workspace.sqlite')
        content = json.loads(conn.execute("SELECT content_json FROM element_state WHERE element_id = 'objtype:ticket'").fetchone()[0])
        content['other_names'] = ['Support Case']
        conn.execute("UPDATE element_state SET content_json = ? WHERE element_id = 'objtype:ticket'", (json.dumps(content, ensure_ascii=False),))
        conn.commit()
        conn.close()
        return content

    def test_every_name_and_column_of_a_type_hidden_whole_from_some_of_the_audience_is_refused_in_the_text_and_the_topic(self):
        model = MemoryModel(AMOUNT, {'items': [PLAIN]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ann = team['ann']
            content = self.setup(base, out, team)
            columns = [p['column'] for p in content['properties'] if p['column'] not in ('订单号',)]
            thread, _ = self.asked(ann, AMOUNT_QUESTION)
            (mine,) = self.propose(ann, thread)['items']
            variants = [('text', content['name']), ('text', content['english_name'].upper()), ('text', 'Ｓｕｐｐｏｒｔ Ｃａｓｅ'), ('about', content['name']), ('about', columns[0]), ('text', f'See {columns[-1]} first')]
            for field, words in variants:
                status, body = ann.post(f'{URL}/edit', {'id': mine['id'], 'version': self.token(ann, mine), field: words})
                self.assertEqual((status, body.get('code')), (409, 'words'), (field, words))

    def test_a_kind_only_edit_runs_the_words_check_too(self):
        model = MemoryModel(AMOUNT, {'items': [PLAIN]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ann = team['ann']
            thread, _ = self.asked(ann, AMOUNT_QUESTION)
            (mine,) = self.propose(ann, thread)['items']
            self.setup(base, out, team)
            conn = sqlite3.connect(out / 'workspace.sqlite')
            conn.execute("UPDATE memory_item SET text = 'Reconcile with the ticket desk.' WHERE id = ?", (mine['id'],))
            conn.commit()
            conn.close()
            status, body = ann.post(f'{URL}/edit', {'id': mine['id'], 'version': self.token(ann, mine), 'kind': 'experience'})
            self.assertEqual((status, body.get('code')), (409, 'words'))


class OutcomeLineTests(MemoryCase):
    def held_pair(self, team, model):
        ann, bob = team['ann'], team['bob']
        thread, answer = self.asked(ann, AMOUNT_QUESTION)
        (first,) = self.propose(ann, thread)['items']
        first = self.decide(bob, first, against=self.against(answer))
        model.memory[:] = [{'items': [{**PLAIN, 'text': 'The desk counts a case once per customer.'}]}]
        thread2, _ = self.asked(ann, AMOUNT_QUESTION)
        (held,) = self.propose(ann, thread2)['items']
        self.assertEqual(held['state'], 'conflict')
        return first, held, answer

    def test_keep_replace_and_reject_lines_name_no_rival_and_no_state_lacks_its_line(self):
        model = MemoryModel(AMOUNT, {'items': [PLAIN]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ann, bob = team['ann'], team['bob']
            first, held, answer = self.held_pair(team, model)
            self.decide(bob, held, 'keep')
            log = self.ok(ann.get(f'{URL}/{held["id"]}'))['log']
            self.assertEqual([e['action'] for e in log], ['rejected', 'held', 'proposed'])   # a kept note is a rejected one: the held line says why
            self.assertNotIn('conflicts_with', json.dumps(log[0]))
            model.memory[:] = [{'items': [{**PLAIN, 'text': 'The desk counts a case once per day.'}]}]
            thread3, _ = self.asked(ann, AMOUNT_QUESTION)
            (again,) = self.propose(ann, thread3)['items']
            self.decide(bob, again, 'replace', against=self.against(answer))
            old = self.ok(ann.get(f'{URL}/{first["id"]}'))
            self.assertEqual(old['state'], 'superseded')
            self.assertEqual(old['log'][0]['action'], 'superseded')
            self.assertNotIn('superseded_by', json.dumps(old['log'][0]))

    def test_a_token_follows_the_rivals_words_and_a_real_conflict_diverges_cleanly(self):
        model = MemoryModel(AMOUNT, {'items': [PLAIN]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, ann, bob, vera = team['admin'], team['ann'], team['bob'], team['vera']
            first, held, answer = self.held_pair(team, model)
            seen = self.ok(ann.get(f'{URL}/{held["id"]}'))
            self.assertNotEqual(self.token(ann, held), self.token(bob, held))   # one per reader
            self.assertEqual(self.ok(ann.post(f'{URL}/edit', {'id': held['id'], 'version': self.token(bob, held), 'text': 'x words here'}), 409)['code'], 'stale')   # and refused across readers
            self.assertEqual(self.ok(bob.post(f'{URL}/decide', {'id': held['id'], 'version': seen['version'], 'decision': 'reject'}), 409)['code'], 'stale')   # ann's token is not bob's
            conn = sqlite3.connect(out / 'workspace.sqlite')
            conn.execute("UPDATE memory_item SET text = 'The desk counts a case once per week.' WHERE id = ?", (first['id'],))   # the rival's words moved
            conn.commit()
            conn.close()
            self.assertNotEqual(self.token(ann, held), seen['version'])
            self.assertEqual(self.ok(bob.get(URL))['counts']['conflict'], 1)
            rejected = self.decide(bob, held, 'reject')   # while the audiences are one
            self.assertEqual([e['action'] for e in self.ok(ann.get(f'{URL}/{held["id"]}'))['log']][:2], ['rejected', 'held'])
            model.memory[:] = [{'items': [{**PLAIN, 'text': 'The desk counts a case once per month.'}]}]
            thread, _ = self.asked(ann, AMOUNT_QUESTION)
            (second,) = self.propose(ann, thread)['items']
            self.assertEqual(second['state'], 'conflict')
            conn = sqlite3.connect(out / 'workspace.sqlite')   # the rival's document leaves its audience: it stands on a dataset only some may open
            self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'ticket', 'visible_to': [self.user_id(admin, 'ann'), self.user_id(admin, 'bob')]})[0], 200)
            ticket = conn.execute("SELECT name FROM dataset WHERE name LIKE '%工单%' LIMIT 1").fetchone()
            conn.execute("UPDATE memory_item SET against_json = json_set(against_json, '$.name', ?) WHERE id = ?", (ticket[0], first['id']))
            conn.commit()
            conn.close()
            counts = self.ok(ann.get(URL))['counts']
            self.assertEqual((counts['conflict'], counts['candidate']), (0, 1))   # no longer one audience: no conflict is shown
            self.assertEqual(self.decide(bob, second, 'keep', 409)['code'], 'not_held')
            self.assertEqual(self.decide(bob, second, against=self.against(answer))['state'], 'confirmed')   # and no hold
            self.assertEqual([i['id'] for i in self.ok(vera.get(URL))['items']], [second['id']])   # she reads the confirmed note, not the rival


class AgainstTests(MemoryCase):
    def test_a_visible_unconfirmed_document_is_a_plain_409_and_a_missing_one_is_not_found(self):
        model = MemoryModel(AMOUNT, {'items': [PLAIN]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ann, bob = team['ann'], team['bob']
            self.ok(ann.post('/api/workspace/types', {**ORDER, 'english_name': 'order_two', 'name': '订单二'}))   # put forward, not confirmed
            thread, _ = self.asked(ann, AMOUNT_QUESTION)
            (mine,) = self.propose(ann, thread)['items']
            shown = self.ok(bob.get('/api/workspace/types/order_two'))
            body = self.decide(bob, mine, 'confirm', 409, against={'element': 'objtype:order_two', 'version': shown['version']})
            self.assertEqual(body['code'], 'against')
            self.decide(bob, mine, 'confirm', 404, against={'element': 'objtype:no_such_type', 'version': 1})


class HttpGateTests(MemoryCase):
    def test_a_real_bearer_token_reaches_no_memory_route_and_no_memory_audit_line(self):
        model = MemoryModel(CHAIN, {'items': [PLAIN]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            made = self.ok(team['ann'].post('/api/auth/tokens', {'label': 'memory', 'scope': 'all'}))
            _, answer, (desk,) = self.one(team, model, reply=(PLAIN,))
            self.decide(team['bob'], desk, against=self.against(answer))
            from tests import test_access
            token = test_access.Client(base)
            head = {'Authorization': f'Bearer {made["token"]}'}
            for method, path, body in (('get', URL, None), ('get', f'{URL}/{desk["id"]}', None), ('post', f'{URL}/propose', {'thread': 1}), ('post', f'{URL}/switch', {'on': False}),
                                       ('post', f'{URL}/edit', {'id': 1, 'version': 'x', 'text': 'a b'}), ('post', f'{URL}/decide', {'id': 1, 'version': 'x', 'decision': 'reject'})):
                status, reply = token.get(path, headers=head) if method == 'get' else token.post(path, body, headers=head)
                self.assertEqual(status, 403, (path, reply))
            for path in ('/api/workspace/audit', f'/api/workspace/audit?element=memory:{desk["id"]}'):
                lines = token.get(path, headers=head)[1].get('lines', [])
                self.assertEqual([x for x in lines if str(x.get('element_id') or '').startswith('memory:')], [], path)

    def test_a_real_demo_guest_session_reaches_no_memory_route(self):
        with serving(True) as (base, _):
            guest = Browser(base)
            self.assertEqual(guest.call('POST', '/api/auth/demo', {})[0], 200)
            for method, path, body in (('GET', URL, None), ('GET', f'{URL}/1', None), ('POST', f'{URL}/propose', {'thread': 1}), ('POST', f'{URL}/switch', {'on': False}),
                                       ('POST', f'{URL}/edit', {'id': 1, 'version': 'x', 'text': 'a b'}), ('POST', f'{URL}/decide', {'id': 1, 'version': 'x', 'decision': 'reject'})):
                status, reply = guest.call(method, path, body)
                self.assertIn(status, (403, 404), (path, reply))
                self.assertNotEqual(status, 200, path)
            status, reply = guest.call('GET', '/api/workspace/audit')
            self.assertEqual([x for x in reply.get('lines', []) if str(x.get('element_id') or '').startswith('memory')], [])
