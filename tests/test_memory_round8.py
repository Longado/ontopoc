"""Memory items, the eighth review round: a superseded item keeps its document, no state is in a log line, a reply is read in one moment, and the slug words.

Walked through the real service with the fake model of test_memory_items; no real model is asked."""
import json
import sqlite3
import unittest
from unittest import mock

from ontology_poc_generator import memory_items
from tests.test_ask_in_steps import CHAIN
from tests.test_ask_threads import AMOUNT, AMOUNT_QUESTION
from tests.test_derived_properties import ORDER
from tests.test_memory_items import URL, MemoryCase, MemoryModel
from tests.test_memory_round5 import PLAIN
from tests.test_memory_round6 import OutcomeLineTests


class SupersededTests(MemoryCase):
    held_pair = OutcomeLineTests.held_pair

    def test_a_superseded_item_stays_hidden_from_a_reader_who_could_not_open_its_document(self):
        model = MemoryModel(AMOUNT, {'items': [PLAIN]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, ann, bob = team['admin'], team['ann'], team['bob']
            admin.post('/api/users', {'username': 'dan', 'display_name': 'Dan', 'role': 'builder', 'password': 'first password 1'})
            dan = self.signed_in(base, 'dan')
            model.plan = CHAIN
            _, wider = self.asked(ann)
            model.plan = AMOUNT
            thread, answer = self.asked(ann, AMOUNT_QUESTION)
            (first,) = self.propose(ann, thread)['items']
            ticket = next(d for d in wider['datasets'] if '工单' in d)
            first = self.decide(bob, first, against={'dataset': ticket, 'version': wider['datasets'][ticket]})
            model.memory[:] = [{'items': [{**PLAIN, 'text': 'The desk counts a case once per customer.'}]}]
            thread2, _ = self.asked(ann, AMOUNT_QUESTION)
            (second,) = self.propose(ann, thread2)['items']
            self.assertEqual(second['state'], 'conflict')
            self.decide(bob, second, 'replace', against=self.against(answer))
            self.assertEqual(self.ok(bob.get(f'{URL}/{first["id"]}'))['state'], 'superseded')
            self.assertEqual(self.ok(dan.get(f'{URL}/{first["id"]}'))['state'], 'superseded')   # while he could open its document
            self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'ticket', 'visible_to': [self.user_id(admin, 'ann'), self.user_id(admin, 'bob')]})[0], 200)
            self.assertEqual(dan.get(f'{URL}/{first["id"]}'), dan.get(f'{URL}/9999'))
            self.assertEqual(self.ok(dan.get(URL))['counts']['superseded'], 0)
            self.assertEqual(self.ok(bob.get(URL))['counts']['superseded'], 1)

    def test_a_token_hashes_the_confirmation_only_while_the_item_is_confirmed(self):
        base_item = {'id': 1, 'kind': 'knowledge', 'about': 'a', 'text': 'b c', 'by_model': 1, 'about_by_model': 1, 'state': 'superseded', 'confirmed_by': 'Bob', 'confirmed_at': 't1',
                     'against': None, 'conflicts_with': None, 'source': {}, 'proposer_id': 1, 'editors': []}
        user = {'id': 2, 'role': 'builder'}
        one = memory_items._token_of(None, user, base_item)
        other = memory_items._token_of(None, user, {**base_item, 'confirmed_by': 'Eve', 'confirmed_at': 't2'})
        self.assertEqual(one, other)   # what is not shown of a superseded item moves nothing
        confirmed = {**base_item, 'state': 'confirmed'}
        self.assertNotEqual(memory_items._token_of(None, user, confirmed), memory_items._token_of(None, user, {**confirmed, 'confirmed_by': 'Eve', 'confirmed_at': 't2'}))   # while it is confirmed, who confirmed it moves it


class LogHasNoStateTests(MemoryCase):
    held_pair = OutcomeLineTests.held_pair

    def test_no_log_line_and_no_audit_line_carries_a_state(self):
        model = MemoryModel(AMOUNT, {'items': [PLAIN]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, ann, bob = team['admin'], team['ann'], team['bob']
            first, held, answer = self.held_pair(team, model)
            edited = self.ok(ann.post(f'{URL}/edit', {'id': held['id'], 'version': self.token(ann, held), 'text': 'The desk counts a case once per day.'}))
            self.decide(bob, edited, against=self.against(answer))
            self.decide(bob, {'id': first['id'], 'version': self.token(bob, first)}, 'reject', 409)
            for item in (first, held):
                log = self.ok(ann.get(f'{URL}/{item["id"]}'))['log']
                self.assertTrue(log)
                for entry in log:
                    for side in (entry['before'], entry['after']):
                        self.assertNotIn('state', side or {}, (item['id'], entry['action']))
                audit = self.ok(admin.get(f'/api/workspace/audit?element=memory:{item["id"]}'))['lines']
                self.assertTrue(audit)
                for line in audit:
                    self.assertNotIn('state', json.dumps(line.get('view') or {}))
            conn = sqlite3.connect(out / 'workspace.sqlite')
            for (after,) in conn.execute("SELECT after_json FROM log WHERE element_id LIKE 'memory:%'"):
                self.assertNotIn('state', json.loads(after or '{}'))
            conn.close()


class LogInTheFileTests(MemoryCase):
    held_pair = OutcomeLineTests.held_pair

    def test_the_rows_of_the_log_for_reject_keep_and_replace_hold_no_state_and_no_document(self):
        model = MemoryModel(AMOUNT, {'items': [PLAIN]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ann, bob = team['ann'], team['bob']
            first, held, answer = self.held_pair(team, model)
            self.decide(bob, held, 'keep')
            for text, how in (('The desk counts a case once per month.', 'reject'), ('The desk counts a case once per year.', 'replace')):
                model.memory[:] = [{'items': [{**PLAIN, 'text': text}]}]
                thread, _ = self.asked(ann, AMOUNT_QUESTION)
                (item,) = self.propose(ann, thread)['items']
                self.decide(bob, item, how, **({'against': self.against(answer)} if how == 'replace' else {}))
            conn = sqlite3.connect(out / 'workspace.sqlite')
            rows = conn.execute('SELECT action, before_json, after_json FROM memory_log').fetchall()
            conn.close()
            self.assertEqual({r[0] for r in rows}, {'proposed', 'held', 'rejected', 'confirmed', 'superseded'})
            for action, before, after in rows:
                for side in (before, after):
                    self.assertNotIn('state', json.loads(side or '{}'), action)
                    self.assertNotIn('against', json.loads(side or '{}'), action)
                if action in ('rejected', 'confirmed', 'superseded'):
                    self.assertEqual((before, after), (None, None), action)   # what was done, by whom, when: and nothing else


class OneMomentTests(MemoryCase):
    def test_what_propose_edit_and_decide_return_is_read_inside_the_write(self):
        model = MemoryModel(CHAIN, {'items': [PLAIN]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ann, bob = team['ann'], team['bob']
            seen = []
            real = memory_items.view

            def watching(conn, user, item):
                seen.append(conn.in_transaction)
                return real(conn, user, item)
            thread, answer = self.asked(ann)
            with mock.patch.object(memory_items, 'view', watching):
                (mine,) = self.propose(ann, thread)['items']
                self.assertTrue(all(seen) and seen, seen)
                seen.clear()
                edited = self.ok(ann.post(f'{URL}/edit', {'id': mine['id'], 'version': self.token(ann, mine), 'text': 'Another sentence about the desk.'}))
                self.assertTrue(all(seen) and seen, seen)
                seen.clear()
                self.decide(bob, edited, against=self.against(answer))
                self.assertTrue(all(seen) and seen, seen)


class SlugTests(MemoryCase):
    def test_a_type_slug_in_any_spelling_is_a_name_of_that_type(self):
        model = MemoryModel(AMOUNT, {'items': [PLAIN]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ann = team['ann']
            self.ok(ann.post('/api/workspace/types', {**ORDER, 'english_name': 'order_two', 'name': '订单二'}))   # put forward: a viewer cannot see it
            conn = sqlite3.connect(out / 'workspace.sqlite')   # its id keeps the slug; its English name is another
            content = json.loads(conn.execute("SELECT content_json FROM element_state WHERE element_id = 'objtype:order_two'").fetchone()[0])
            content['english_name'] = 'second_orders'
            conn.execute("UPDATE element_state SET content_json = ? WHERE element_id = 'objtype:order_two'", (json.dumps(content, ensure_ascii=False),))
            conn.commit()
            conn.close()
            thread, _ = self.asked(ann, AMOUNT_QUESTION)
            (mine,) = self.propose(ann, thread)['items']
            for words in ('See order_two first.', 'See ORDER-TWO first.', 'See Ｏｒｄｅｒ＿ｔｗｏ first.', 'See Second Orders first.'):   # the slug in any spelling, and the other name
                status, body = ann.post(f'{URL}/edit', {'id': mine['id'], 'version': self.token(ann, mine), 'text': words})
                self.assertEqual((status, body.get('code')), (409, 'words'), words)
