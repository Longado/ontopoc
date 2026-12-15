"""Memory items, the tenth review round: an agent profile's scope bounds the notes a prompt carries, and the audit rows after every outcome and every divergence.

Walked through the real service with the fake model of test_memory_items; no real model is asked."""
import json
import sqlite3

from tests.test_agent_profiles import PROFILE
from tests.test_ask_in_steps import CHAIN
from tests.test_ask_threads import AMOUNT, AMOUNT_QUESTION
from tests.test_memory_items import URL, MemoryCase, MemoryModel
from tests.test_memory_round5 import PLAIN
from tests.test_memory_round6 import OutcomeLineTests

ORDER_ONLY = {**PROFILE, 'english_name': 'order_desk', 'name': 'Order desk', 'scope': {'types': ['order'], 'relations': [], 'views': [], 'measures': []}}


def keys_anywhere(value, keys) -> bool:
    if isinstance(value, dict):
        return any(k in keys or keys_anywhere(v, keys) for k, v in value.items())
    if isinstance(value, list):
        return any(keys_anywhere(v, keys) for v in value)
    return False


class ProfileScopeTests(MemoryCase):
    def make_profile(self, team):
        made = self.ok(team['ann'].post('/api/workspace/profiles', ORDER_ONLY))
        self.ok(team['bob'].post('/api/workspace/profiles/confirm', {'id': made['id'], 'version': made['version']}))

    def through(self, model, client, profile):
        client.post('/api/workspace/ask', {'question': AMOUNT_QUESTION, 'profile': profile, 'writes': 'steps'})
        return model.prompts[-1]

    def test_a_profile_carries_only_the_notes_that_rest_on_its_scope_and_name_nothing_outside_it(self):
        model = MemoryModel(AMOUNT, {'items': [PLAIN]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ann, bob = team['ann'], team['bob']
            self.make_profile(team)
            thread, answer = self.asked(ann, AMOUNT_QUESTION)
            (inside,) = self.propose(ann, thread)['items']
            self.decide(bob, inside, against=self.against(answer))   # rests on orders
            model.plan = CHAIN
            model.memory[:] = [{'items': [{**PLAIN, 'about': 'wider desk', 'text': 'Customers and products are counted once.'}]}]
            wide, wanswer = self.asked(ann)
            (outside,) = self.propose(ann, wide)['items']
            self.decide(bob, outside, against=self.against(wanswer))   # rests on customers, products and more
            model.plan = AMOUNT
            model.memory[:] = [{'items': [{**PLAIN, 'about': 'naming desk', 'text': 'Customers get the same count as orders do.'}]}]
            thread3, answer3 = self.asked(ann, AMOUNT_QUESTION)
            (names,) = self.propose(ann, thread3)['items']
            self.decide(bob, names, against=self.against(answer3))   # rests on orders, but its words name a type outside the profile
            plain = self.prompt_of(model, ann)
            for text in (PLAIN['text'], 'Customers and products are counted once.', 'Customers get the same count as orders do.'):
                self.assertIn(text, plain)   # without a profile: all of them
            through = self.through(model, ann, 'order_desk')
            self.assertIn('TEAM MEMORY', through)
            self.assertIn(PLAIN['text'], through)
            self.assertNotIn('Customers and products are counted once.', through)
            self.assertNotIn('Customers get the same count as orders do.', through)


class AuditRowTests(MemoryCase):
    held_pair = OutcomeLineTests.held_pair

    def test_the_audit_rows_after_keep_reject_and_replace_carry_no_state_no_document_and_no_rival(self):
        model = MemoryModel(AMOUNT, {'items': [PLAIN]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, ann, bob = team['admin'], team['ann'], team['bob']
            first, held, answer = self.held_pair(team, model)
            self.decide(bob, held, 'keep')
            ids = {first['id'], held['id']}
            for text, how in (('The desk counts a case once per month.', 'reject'), ('The desk counts a case once per year.', 'replace')):
                model.memory[:] = [{'items': [{**PLAIN, 'text': text}]}]
                thread, _ = self.asked(ann, AMOUNT_QUESTION)
                (item,) = self.propose(ann, thread)['items']
                ids.add(item['id'])
                self.decide(bob, item, how, **({'against': self.against(answer)} if how == 'replace' else {}))
            conn = sqlite3.connect(out / 'workspace.sqlite')
            rows = conn.execute("SELECT element_id, change, before_json, after_json FROM log WHERE element_id LIKE 'memory:%'").fetchall()
            conn.close()
            self.assertTrue({'memory_rejected', 'memory_confirmed', 'memory_superseded', 'memory_held', 'memory_proposed'} <= {r[1] for r in rows})   # they happened
            audit = self.ok(admin.get('/api/workspace/audit'))['lines']
            self.assertTrue({'memory_rejected', 'memory_confirmed', 'memory_superseded'} <= {x['change'] for x in audit})
            for element, change, before, after in rows:
                for side in (before, after):
                    self.assertFalse(keys_anywhere(json.loads(side or '{}'), {'state', 'against', 'conflicts_with', 'superseded_by'}), (element, change))
                self.assertEqual(json.loads(after or '{}').get('id'), int(element.split(':')[1]), (element, change))   # the item's own id and no other
            for line in audit:
                if str(line.get('element_id') or '').startswith('memory:'):
                    self.assertFalse(keys_anywhere(line, {'state', 'against', 'conflicts_with', 'superseded_by'}), line['change'])

    def test_the_held_line_stays_out_of_a_limited_readers_log_and_audit_after_a_replace_and_after_an_edit(self):
        model = MemoryModel(AMOUNT, {'items': [PLAIN]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, ann, bob = team['admin'], team['ann'], team['bob']
            admin.post('/api/users', {'username': 'dan', 'display_name': 'Dan', 'role': 'builder', 'password': 'first password 1'})
            dan = self.signed_in(base, 'dan')
            first, held, answer = self.held_pair(team, model)   # held, while the audiences are one
            replaced = self.decide(bob, held, 'replace', against=self.against(answer))   # B is confirmed, A superseded
            model.memory[:] = [{'items': [{**PLAIN, 'text': 'The desk counts a case once per day.'}]}]
            thread, _ = self.asked(ann, AMOUNT_QUESTION)
            (second,) = self.propose(ann, thread)['items']
            self.assertEqual(second['state'], 'conflict')   # held against the replacement
            edited = self.ok(ann.post(f'{URL}/edit', {'id': second['id'], 'version': self.token(ann, second), 'text': 'The desk counts a case once per week.'}))
            conn = sqlite3.connect(out / 'workspace.sqlite')   # then A and the replacement stand on a document dan cannot open
            name = conn.execute("SELECT name FROM dataset WHERE name LIKE '%工单%' LIMIT 1").fetchone()[0]
            conn.execute("UPDATE memory_item SET against_json = json_set(against_json, '$.name', ?) WHERE id IN (?, ?)", (name, first['id'], held['id']))
            conn.commit()
            conn.close()
            self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'ticket', 'visible_to': [self.user_id(admin, 'ann'), self.user_id(admin, 'bob')]})[0], 200)
            for item in (second, held):
                shown = dan.get(f'{URL}/{item["id"]}')
                if shown[0] == 200:
                    self.assertNotIn('held', [e['action'] for e in shown[1]['log']], item['id'])
                for path in ('/api/workspace/audit', f'/api/workspace/audit?element=memory:{item["id"]}', '/api/workspace/audit?kind=memory_held'):
                    lines = self.ok(dan.get(path))['lines']
                    self.assertEqual([x for x in lines if x['change'] == 'memory_held' and x.get('element_id') == f'memory:{item["id"]}'], [], path)
            self.assertIn('held', [e['action'] for e in self.ok(ann.get(f'{URL}/{second["id"]}'))['log']])   # ann, who sees both, reads it


class RivalMarkTests(MemoryCase):
    held_pair = OutcomeLineTests.held_pair

    def test_the_rival_of_a_held_item_carries_the_models_mark_when_the_model_wrote_it(self):
        model = MemoryModel(AMOUNT, {'items': [PLAIN]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ann = team['ann']
            first, held, _ = self.held_pair(team, model)
            seen = self.ok(ann.get(f'{URL}/{held["id"]}'))
            self.assertTrue(seen['conflicts_with']['from_model'])   # the page marks the words the model wrote
            self.assertTrue(self.ok(ann.get(URL))['items'][0].get('conflicts_with', {'from_model': True})['from_model'])
