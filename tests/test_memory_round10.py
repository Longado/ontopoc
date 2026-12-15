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
        self.ok(client.post('/api/workspace/ask', {'question': AMOUNT_QUESTION, 'profile': profile, 'writes': 'steps'}))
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
            model.memory[:] = [{'items': [{**PLAIN, 'about': 'wider desk', 'text': 'The wider desk is read as stated.'}]}]
            wide, wanswer = self.asked(ann)
            (outside,) = self.propose(ann, wide)['items']
            self.decide(bob, outside, against=self.against(wanswer))   # rests on customers, products and more
            model.plan = AMOUNT
            model.memory[:] = [{'items': [{**PLAIN, 'about': 'naming desk', 'text': 'Customers get the same count as orders do.'}]}]
            thread3, answer3 = self.asked(ann, AMOUNT_QUESTION)
            (names,) = self.propose(ann, thread3)['items']
            self.decide(bob, names, against=self.against(answer3))   # rests on orders, but its words name a type outside the profile
            plain = self.prompt_of(model, ann)
            for text in (PLAIN['text'], 'The wider desk is read as stated.', 'Customers get the same count as orders do.'):
                self.assertIn(text, plain)   # without a profile: all of them
            through = self.through(model, ann, 'order_desk')
            self.assertIn('TEAM MEMORY', through)
            self.assertIn(PLAIN['text'], through)
            self.assertNotIn('The wider desk is read as stated.', through)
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
            per = {}
            for element, change, *_ in rows:
                per.setdefault(int(element.split(':')[1]), []).append(change)
            expected = {first['id']: ['memory_confirmed', 'memory_proposed', 'memory_superseded'], held['id']: ['memory_held', 'memory_proposed', 'memory_rejected']}
            rest = sorted(ids - set(expected))   # the rejected one, then the replacing one
            expected[rest[0]] = ['memory_held', 'memory_proposed', 'memory_rejected']
            expected[rest[1]] = ['memory_confirmed', 'memory_held', 'memory_proposed']
            self.assertEqual({k: sorted(v) for k, v in per.items()}, expected)   # each item's own rows, a memory_rejected one on each rejected item
            texts = {'The desk counts a case once per customer.', 'The desk counts a case once per month.', 'The desk counts a case once per year.', PLAIN['text']}
            document = next(iter(answer['datasets']))
            for element, change, before, after in rows:
                if change in ('memory_rejected', 'memory_confirmed', 'memory_superseded'):
                    for other in (*texts, document):
                        self.assertNotIn(other, (before or '') + (after or ''), (element, change))
            for line in audit:
                if line['change'] in ('memory_rejected', 'memory_confirmed', 'memory_superseded'):
                    for other in (*texts, document):
                        self.assertNotIn(other, json.dumps(line, ensure_ascii=False), line['change'])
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
            self.decide(bob, held, 'replace', against=self.against(answer))   # B is confirmed, A superseded
            model.memory[:] = [{'items': [{**PLAIN, 'text': 'The desk counts a case once per day.'}]}]
            thread, _ = self.asked(ann, AMOUNT_QUESTION)
            (second,) = self.propose(ann, thread)['items']
            self.assertEqual(second['state'], 'conflict')   # held against the replacement
            self.ok(ann.post(f'{URL}/edit', {'id': second['id'], 'version': self.token(ann, second), 'text': 'The desk counts a case once per week.'}))
            conn = sqlite3.connect(out / 'workspace.sqlite')
            name = conn.execute("SELECT name FROM dataset WHERE name LIKE '%工单%' LIMIT 1").fetchone()[0]

            def stand_on_ticket(*ids):
                conn.execute(f"UPDATE memory_item SET against_json = json_set(against_json, '$.name', ?) WHERE id IN ({','.join('?' * len(ids))})", (name, *ids))
                conn.commit()

            def held_lines(client, item):
                status, shown = client.get(f'{URL}/{item["id"]}')
                audit = [x for x in self.ok(client.get('/api/workspace/audit?kind=memory_held'))['lines'] if x.get('element_id') == f'memory:{item["id"]}']
                return status, [e['action'] for e in shown['log']] if status == 200 else None, audit
            stand_on_ticket(first['id'])   # only the first, the superseded rival, rests on a document dan cannot open
            self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'ticket', 'visible_to': [self.user_id(admin, 'ann'), self.user_id(admin, 'bob')]})[0], 200)
            self.assertEqual(dan.get(f'{URL}/{first["id"]}'), dan.get(f'{URL}/9999'))
            status, actions, audit = held_lines(dan, held)
            self.assertEqual(status, 200)   # dan reads the replacement itself
            self.assertNotIn('held', actions)
            self.assertEqual(audit, [])
            self.assertIn('held', held_lines(ann, held)[1])   # ann, who sees both, reads it, in the log and in the audit
            self.assertTrue(held_lines(ann, held)[2])
            stand_on_ticket(held['id'])   # now the replacement too: second's rival is hidden from dan
            status, actions, audit = held_lines(dan, second)
            self.assertEqual(status, 200)
            self.assertNotIn('held', actions)
            self.assertEqual(audit, [])
            self.assertIn('held', held_lines(ann, second)[1])
            conn.close()


class RivalMarkTests(MemoryCase):
    held_pair = OutcomeLineTests.held_pair

    def test_the_rival_of_a_held_item_carries_the_models_mark_when_the_model_wrote_it_and_not_when_a_person_did(self):
        model = MemoryModel(AMOUNT, {'items': [PLAIN]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ann, bob = team['ann'], team['bob']
            first, held, answer = self.held_pair(team, model)
            seen = self.ok(ann.get(f'{URL}/{held["id"]}'))
            self.assertTrue(seen['conflicts_with']['from_model'])   # the page marks the words the model wrote
            listed = next(i for i in self.ok(ann.get(URL))['items'] if i['id'] == held['id'])   # by id, no default
            self.assertTrue(listed['conflicts_with']['from_model'])
            self.decide(bob, held, 'keep')
            # a rival a person wrote: edited by ann in both fields, confirmed by bob, then another proposal says otherwise
            mine = self.ok(ann.post(f'{URL}/edit', {'id': first['id'], 'version': self.token(ann, first), 'text': 'A person wrote this rival sentence.', 'about': 'Order Desk'}))
            human = self.decide(bob, mine, against=self.against(answer))
            self.assertNotIn('from_model', human)
            model.memory[:] = [{'items': [{**PLAIN, 'text': 'The desk counts a case once per quarter.'}]}]
            thread, _ = self.asked(ann, AMOUNT_QUESTION)
            (rival,) = self.propose(ann, thread)['items']
            self.assertEqual(rival['state'], 'conflict')
            self.assertNotIn('from_model', rival['conflicts_with'])
            self.assertNotIn('from_model', next(i for i in self.ok(ann.get(URL))['items'] if i['id'] == rival['id'])['conflicts_with'])
