"""Memory items, the eleventh review round: a profile's prompt carries a note only if everything it rests on lies within the profile's scope: the types, every
definition its answers stood on, and the document it was confirmed against."""
import json
import sqlite3

from tests.test_ask_in_steps import CHAIN
from tests.test_ask_threads import AMOUNT, AMOUNT_QUESTION
from tests.test_memory_items import MemoryCase, MemoryModel
from tests.test_memory_round10 import ORDER_ONLY
from tests.test_memory_round5 import PLAIN


class ProfileClosedTests(MemoryCase):
    def make_profile(self, team):
        made = self.ok(team['ann'].post('/api/workspace/profiles', ORDER_ONLY))
        self.ok(team['bob'].post('/api/workspace/profiles/confirm', {'id': made['id'], 'version': made['version']}))

    def through(self, model, client):
        self.ok(client.post('/api/workspace/ask', {'question': AMOUNT_QUESTION, 'profile': 'order_desk', 'writes': 'steps'}))
        return model.prompts[-1]

    def test_a_note_on_orders_confirmed_against_another_types_dataset_stays_out_of_the_profile_and_a_document_definition_puts_a_note_out(self):
        model = MemoryModel(AMOUNT, {'items': [PLAIN]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ann, bob = team['ann'], team['bob']
            self.make_profile(team)
            model.plan = CHAIN
            _, wider = self.asked(ann)
            model.plan = AMOUNT
            ticket = next(d for d in wider['datasets'] if '工单' in d)
            thread, answer = self.asked(ann, AMOUNT_QUESTION)
            (against_other,) = self.propose(ann, thread)['items']
            self.decide(bob, against_other, against={'dataset': ticket, 'version': wider['datasets'][ticket]})   # on orders, standing on the tickets' dataset
            model.memory[:] = [{'items': [{**PLAIN, 'about': 'answered desk', 'text': 'The answers of the policy are read as stated.'}]}]
            thread2, answer2 = self.asked(ann, AMOUNT_QUESTION)
            (from_document,) = self.propose(ann, thread2)['items']
            conn = sqlite3.connect(out / 'workspace.sqlite')   # the answers it came from stood on a document (a confirmed one, which every reader may open)
            conn.execute("INSERT INTO element_state(element_id, state, confirmed_by, confirmed_at, version, content_json) VALUES ('document:policy', 'confirmed', 'Ann', 't', 1, '{}')")
            source = json.loads(conn.execute('SELECT source_json FROM memory_item WHERE id = ?', (from_document['id'],)).fetchone()[0])
            source['record']['definitions'].append({'id': 'document:policy'})
            conn.execute('UPDATE memory_item SET source_json = ? WHERE id = ?', (json.dumps(source, ensure_ascii=False), from_document['id']))
            conn.commit()
            conn.close()
            self.decide(bob, from_document, against=self.against(answer2))
            model.memory[:] = [{'items': [{**PLAIN, 'about': 'plain desk', 'text': 'The plain desk counts once per order.'}]}]
            thread3, answer3 = self.asked(ann, AMOUNT_QUESTION)
            (inside,) = self.propose(ann, thread3)['items']
            self.decide(bob, inside, against=self.against(answer3))
            plain = self.prompt_of(model, ann)
            for text in ('The plain desk counts once per order.', 'The answers of the policy are read as stated.', PLAIN['text']):
                self.assertIn(text, plain)   # without a profile all three
            through = self.through(model, ann)
            self.assertIn('The plain desk counts once per order.', through)
            self.assertNotIn(PLAIN['text'], through)   # confirmed against a dataset of a type outside the profile
            self.assertNotIn('The answers of the policy are read as stated.', through)   # a document stood under its answers
