"""Memory items, the seventh review round: a writer is refused nothing over a name they cannot see, a confirmer is refused words that would tell the audience what it
may not know, outcome lines name no rival and show no conflict before them, and the guest, token and folding gaps.

Walked through the real service with the fake model of test_memory_items; no real model is asked."""
import json
import sqlite3
import unittest

from ontology_poc_generator import memory_items
from tests.test_ask_in_steps import CHAIN
from tests.test_ask_threads import AMOUNT, AMOUNT_QUESTION
from tests.test_memory_items import URL, MemoryCase, MemoryModel
from tests.test_memory_round5 import PLAIN
from tests.test_memory_round6 import OutcomeLineTests


class UnseenNameTests(MemoryCase):
    def test_a_writer_is_refused_nothing_over_a_column_they_cannot_see_of_a_type_that_is_hidden_whole_from_the_audience(self):
        model = MemoryModel(AMOUNT, {'items': [PLAIN]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, ann, bob = team['admin'], team['ann'], team['bob']
            self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'ticket', 'visible_to': [self.user_id(admin, 'ann'), self.user_id(admin, 'bob')]})[0], 200)   # vera: not at all
            orders = {p['column'] for p in self.ok(ann.get('/api/workspace/types/order'))['properties']}
            column = next(p['column'] for p in self.ok(ann.get('/api/workspace/types/ticket'))['properties'] if p['column'] not in orders)   # a column only tickets have
            self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'ticket', 'column': column, 'visible_to': [self.user_id(admin, 'bob')]})[0], 200)   # ann: not this one
            thread, _ = self.asked(ann, AMOUNT_QUESTION)
            (mine,) = self.propose(ann, thread)['items']
            edited = self.ok(ann.post(f'{URL}/edit', {'id': mine['id'], 'version': self.token(ann, mine), 'text': f'Look at {column} for the case.'}))   # taken, as where no such column is
            self.assertEqual(edited['state'], 'candidate')
            model.memory[:] = [{'items': [{**PLAIN, 'about': 'case desk', 'text': f'Read {column} first.'}]}]
            thread2, _ = self.asked(ann, AMOUNT_QUESTION)
            made = self.propose(ann, thread2)
            self.assertEqual((len(made['items']), made['dropped']), (1, []))   # nothing is dropped for a name the proposer cannot see, and the item is hers to read


class ConfirmWordsTests(MemoryCase):
    def test_a_confirmer_who_sees_what_the_words_name_is_refused_when_the_audience_cannot(self):
        model = MemoryModel(AMOUNT, {'items': [{**PLAIN, 'text': 'Orders are reconciled with the ticket desk.'}]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, ann, bob = team['admin'], team['ann'], team['bob']
            thread, answer = self.asked(ann, AMOUNT_QUESTION)
            (desk,) = self.propose(ann, thread)['items']   # fine while every reader sees the type
            self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'ticket', 'visible_to': [self.user_id(admin, 'ann'), self.user_id(admin, 'bob')]})[0], 200)
            self.assertEqual(bob.get(f'{URL}/{desk["id"]}'), bob.get(f'{URL}/9999'))   # since then only an admin is given it
            body = self.decide(admin, desk, 'confirm', 409, against=self.against(answer))   # who may confirm it is refused the words
            self.assertEqual(body['code'], 'words')
            self.assertEqual(self.ok(admin.get(f'{URL}/{desk["id"]}'))['state'], 'candidate')

    def test_replace_is_not_offered_for_an_item_that_needs_rewording(self):
        model = MemoryModel(AMOUNT, {'items': [PLAIN]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, ann, bob = team['admin'], team['ann'], team['bob']
            thread, answer = self.asked(ann, AMOUNT_QUESTION)
            (first,) = self.propose(ann, thread)['items']
            first = self.decide(bob, first, against=self.against(answer))
            model.memory[:] = [{'items': [{**PLAIN, 'text': 'The ticket desk counts a case once per customer.'}]}]
            thread2, _ = self.asked(ann, AMOUNT_QUESTION)
            (held,) = self.propose(ann, thread2)['items']
            self.assertEqual(held['state'], 'conflict')
            self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'ticket', 'visible_to': [self.user_id(admin, 'ann'), self.user_id(admin, 'bob')]})[0], 200)
            self.assertEqual(self.decide(admin, held, 'replace', 409, against=self.against(answer))['code'], 'not_held')   # its audience is the admins' now: it is not held against a note of every reader's


class OutcomeLines(MemoryCase):
    held_pair = OutcomeLineTests.held_pair

    def lines(self, client, item_id):
        audit = [x for x in self.ok(client.get(f'/api/workspace/audit?element=memory:{item_id}'))['lines']]
        return self.ok(client.get(f'{URL}/{item_id}'))['log'], audit

    def test_reject_keep_and_replace_lines_on_both_items_name_no_rival_and_show_no_conflict_before(self):
        model = MemoryModel(AMOUNT, {'items': [PLAIN]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ann, bob = team['ann'], team['bob']
            first, held, answer = self.held_pair(team, model)
            self.decide(bob, held, 'keep')
            model.memory[:] = [{'items': [{**PLAIN, 'text': 'The desk counts a case once per month.'}]}]
            thread, _ = self.asked(ann, AMOUNT_QUESTION)
            (second,) = self.propose(ann, thread)['items']
            self.decide(bob, second, 'reject')
            model.memory[:] = [{'items': [{**PLAIN, 'text': 'The desk counts a case once per year.'}]}]
            thread2, _ = self.asked(ann, AMOUNT_QUESTION)
            (third,) = self.propose(ann, thread2)['items']
            self.decide(bob, third, 'replace', against=self.against(answer))
            for item in (held, second, third, first):
                log, audit = self.lines(ann, item['id'])
                for entry in log:
                    if entry['action'] in ('rejected', 'confirmed', 'superseded'):
                        self.assertNotIn('conflict', json.dumps(entry), (item['id'], entry['action']))   # no state of a conflict, no rival
                for line in audit:
                    if line['change'] in ('memory_rejected', 'memory_confirmed', 'memory_superseded'):
                        self.assertNotIn('conflict', json.dumps(line), (item['id'], line['change']))
                        self.assertNotIn('superseded_by', json.dumps(line))

    def test_the_held_line_is_the_readers_only_while_they_see_both_items_in_the_log_and_the_audit(self):
        model = MemoryModel(AMOUNT, {'items': [PLAIN]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, ann, bob = team['admin'], team['ann'], team['bob']
            admin.post('/api/users', {'username': 'dan', 'display_name': 'Dan', 'role': 'builder', 'password': 'first password 1'})
            dan = self.signed_in(base, 'dan')
            first, held, answer = self.held_pair(team, model)
            log, audit = self.lines(dan, held['id'])
            self.assertEqual([e['action'] for e in log], ['held', 'proposed'])   # while he sees both
            self.assertIn('memory_held', [x['change'] for x in audit])
            model_ticket = sqlite3.connect(out / 'workspace.sqlite')
            name = model_ticket.execute("SELECT name FROM dataset WHERE name LIKE '%工单%' LIMIT 1").fetchone()[0]
            model_ticket.execute("UPDATE memory_item SET against_json = json_set(against_json, '$.name', ?) WHERE id = ?", (name, first['id']))
            model_ticket.commit()
            model_ticket.close()
            self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'ticket', 'visible_to': [self.user_id(admin, 'ann'), self.user_id(admin, 'bob'), self.user_id(admin, 'vera')]})[0], 200)   # dan: not the rival's document
            log, audit = self.lines(dan, held['id'])
            self.assertEqual(self.ok(dan.get(f'{URL}/{held["id"]}'))['state'], 'candidate')
            self.assertEqual([e['action'] for e in log], ['proposed'])
            self.assertNotIn('memory_held', [x['change'] for x in audit])
            self.assertIn('memory_proposed', [x['change'] for x in audit])
            self.assertIn('held', [e['action'] for e in self.lines(admin, held['id'])[0]])   # an admin who sees both still reads it


class GuestAndTokenTests(MemoryCase):
    def test_a_demo_guest_is_refused_the_memory_routes_with_items_in_the_file_and_sees_no_memory_audit_line(self):
        model = MemoryModel(CHAIN, {'items': [PLAIN]})
        with self.service(gateway=model, demo=True) as (base, out):
            team = self.planted_team(base)
            _, answer, (desk,) = self.one(team, model, reply=(PLAIN,))
            self.decide(team['bob'], desk, against=self.against(answer))
            self.ok(team['admin'].post(f'{URL}/switch', {'on': False}))   # a memory_switched row, in the file before the guest looks
            admin_id = self.user_id(team['admin'], 'root')
            from tests.test_access import Client
            guest = Client(base)
            self.assertEqual(guest.post('/api/auth/demo', {})[0], 200)
            for method, path, body in (('get', URL, None), ('get', f'{URL}/{desk["id"]}', None), ('post', f'{URL}/propose', {'thread': 1}), ('post', f'{URL}/switch', {'on': False}),
                                       ('post', f'{URL}/edit', {'id': desk['id'], 'version': 'x', 'text': 'a b'}), ('post', f'{URL}/decide', {'id': desk['id'], 'version': 'x', 'decision': 'reject'})):
                status, reply = guest.get(path) if method == 'get' else guest.post(path, body)
                self.assertEqual(status, 403, (path, reply))
            for path in ('/api/workspace/audit', f'/api/workspace/audit?element=memory_setting:{admin_id}', '/api/workspace/audit?kind=memory_switched', f'/api/workspace/audit?element=memory:{desk["id"]}'):
                status, body = guest.get(path)
                self.assertEqual(status, 200, path)
                self.assertEqual([x for x in body.get('lines', []) if 'memory' in str(x.get('element_id') or '')], [], path)
            self.assertTrue(self.ok(team['admin'].get('/api/workspace/audit?kind=memory_switched'))['lines'])   # it is in the file
            self.assertTrue(self.ok(team['admin'].get(f'/api/workspace/audit?element=memory:{desk["id"]}'))['lines'])   # they are in the file

    def test_a_bearer_token_sees_no_switch_line_after_a_switch(self):
        model = MemoryModel(CHAIN, {'items': [PLAIN]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            made = self.ok(team['ann'].post('/api/auth/tokens', {'label': 'memory', 'scope': 'all'}))
            self.ok(team['ann'].post(f'{URL}/switch', {'on': False}))
            from tests import test_access
            status, body = test_access.Client(base).get('/api/workspace/audit', headers={'Authorization': f'Bearer {made["token"]}'})
            self.assertEqual(status, 200)
            self.assertEqual([x for x in body.get('lines', []) if str(x.get('element_id') or '').startswith('memory')], [])
            status, body = test_access.Client(base).get('/api/workspace/audit?kind=memory_switched', headers={'Authorization': f'Bearer {made["token"]}'})
            self.assertEqual(status, 200)
            self.assertEqual(body.get('lines'), [])   # her switch is hers, not her token's
            self.assertTrue([x for x in self.ok(team['admin'].get('/api/workspace/audit?kind=memory_switched'))['lines']])


class FoldingTests(MemoryCase):
    def test_a_homoglyph_type_name_is_a_type_name_in_an_edit_and_a_proposal_names_other_names_and_columns_too(self):
        model = MemoryModel(AMOUNT, {'items': [PLAIN]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, ann = team['admin'], team['ann']
            self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'ticket', 'visible_to': [self.user_id(admin, 'ann'), self.user_id(admin, 'bob')]})[0], 200)
            conn = sqlite3.connect(out / 'workspace.sqlite')
            content = json.loads(conn.execute("SELECT content_json FROM element_state WHERE element_id = 'objtype:ticket'").fetchone()[0])
            content['other_names'] = ['Support Case']
            conn.execute("UPDATE element_state SET content_json = ? WHERE element_id = 'objtype:ticket'", (json.dumps(content, ensure_ascii=False),))
            conn.commit()
            conn.close()
            orders = {p['column'] for p in self.ok(admin.get('/api/workspace/types/order'))['properties']}
            column = next(p['column'] for p in content['properties'] if p['column'] not in orders)   # a column only tickets have
            thread, _ = self.asked(ann, AMOUNT_QUESTION)
            (mine,) = self.propose(ann, thread)['items']
            for words in ('Check the tісket desk.', 'Check the ｔｉｃｋｅｔ desk.'):   # a Cyrillic і; full-width
                status, body = ann.post(f'{URL}/edit', {'id': mine['id'], 'version': self.token(ann, mine), 'text': words})
                self.assertEqual((status, body.get('code')), (409, 'words'), words)
            model.memory[:] = [{'items': [{**PLAIN, 'about': 'case one', 'text': 'Ask the Support Case team.'}, {**PLAIN, 'about': 'case two', 'text': f'Read {column} first.'},
                                          {**PLAIN, 'about': 'case three', 'text': 'Plain words about the order desk.'}]}]
            thread2, _ = self.asked(ann, AMOUNT_QUESTION)
            made = self.propose(ann, thread2)
            self.assertEqual(([i['about'] for i in made['items']], [d['why'] for d in made['dropped']]), (['case three'], ['words', 'words']))

    def test_an_over_long_text_is_refused_as_long_in_an_edit_and_dropped_as_long_in_a_proposal(self):
        model = MemoryModel(AMOUNT, {'items': [PLAIN, {**PLAIN, 'about': 'long one', 'text': 'x ' * 200}]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ann = team['ann']
            thread, _ = self.asked(ann, AMOUNT_QUESTION)
            made = self.propose(ann, thread)
            self.assertEqual([d['why'] for d in made['dropped']], ['length'])
            (mine,) = made['items']
            status, body = ann.post(f'{URL}/edit', {'id': mine['id'], 'version': self.token(ann, mine), 'text': 'word ' * 100})
            self.assertEqual((status, body.get('code')), (400, 'length'))
