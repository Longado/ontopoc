"""Memory items, the stage-5 review: no memory under any profile, words checked again when access narrows later, every kind of name counted, and a shared thread's
earlier turns.

Walked through the real service with the fake model of test_memory_items; no real model is asked."""
import json
import sqlite3

from tests.test_ask_in_steps import CHAIN, QUESTION
from tests.test_ask_threads import AMOUNT, AMOUNT_QUESTION
from tests.test_memory_items import URL, MemoryCase, MemoryModel
from tests.test_memory_round11 import ORDER_ONLY
from tests.test_memory_round5 import PLAIN

TICKET_WORDS = {'kind': 'knowledge', 'about': 'order desk', 'text': 'Reconcile the order amount with the ticket desk.'}


class ProfileGateTests(MemoryCase):
    def test_a_profile_with_no_scope_at_all_gets_no_memory(self):
        """A profile as ask_steps may be handed one that carries no scope types (the service refuses to make one, and refuses an ask through one before the model: this
        calls the asking itself, as the gate is read there)."""
        model = MemoryModel(AMOUNT, {'items': [PLAIN]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ann, bob = team['ann'], team['bob']
            thread, answer = self.asked(ann, AMOUNT_QUESTION)
            (desk,) = self.propose(ann, thread)['items']
            self.decide(bob, desk, against=self.against(answer))
            self.assertIn('TEAM MEMORY', self.prompt_of(model, ann))   # a plain ask
            from ontology_poc_generator import ask_steps, workspace_questions as wq
            from ontology_poc_generator.workspace_store import open_workspace
            conn = open_workspace(out / 'workspace.sqlite')
            row = conn.execute("SELECT id, username, display_name, role FROM user WHERE username = 'ann'").fetchone()
            user = dict(zip(('id', 'username', 'display_name', 'role'), row))
            for content in ({}, {'scope': {}}, {'scope': {'types': []}}, {'scope': {'types': ['order']}}):
                before = len(model.prompts)
                ask_steps.answer(conn, model, user, AMOUNT_QUESTION, wq.scope(conn, user), profile={'content': content, 'block': '', 'prompt_version': 'agent_profile.v1'})
                self.assertGreater(len(model.prompts), before, content)   # the model was asked
                self.assertNotIn('TEAM MEMORY', model.prompts[-1], content)
            conn.close()


class ReadTimeWordsTests(MemoryCase):
    def hide_ticket(self, admin):
        self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'ticket', 'visible_to': [self.user_id(admin, 'ann'), self.user_id(admin, 'bob')]})[0], 200)

    def test_words_that_name_something_a_member_cannot_see_after_access_narrows_put_the_item_out_for_all_but_admins_and_rewording_brings_it_back(self):
        model = MemoryModel(AMOUNT, {'items': [TICKET_WORDS]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, ann, bob, vera = team['admin'], team['ann'], team['bob'], team['vera']
            thread, answer = self.asked(ann, AMOUNT_QUESTION)
            (desk,) = self.propose(ann, thread)['items']   # every reader sees the type: fine
            confirmed = self.decide(bob, desk, against=self.against(answer))
            self.assertIn('TEAM MEMORY', self.prompt_of(model, vera, AMOUNT_QUESTION))
            self.hide_ticket(admin)   # access narrows later
            for who in (vera, ann, bob):   # no one but an admin: the audience is empty
                self.assertEqual(self.ok(who.get(URL))['items'], [], who)
                self.assertEqual(who.get(f'{URL}/{desk["id"]}'), who.get(f'{URL}/9999'))
                self.assertNotIn('TEAM MEMORY', self.prompt_of(model, who, AMOUNT_QUESTION))
            seen = self.ok(admin.get(f'{URL}/{desk["id"]}'))
            self.assertTrue(seen['needs_rewording'])   # an admin is told
            self.assertNotIn('TEAM MEMORY', self.prompt_of(model, admin, AMOUNT_QUESTION))
            edited = self.ok(admin.post(f'{URL}/edit', {'id': desk['id'], 'version': self.token(admin, confirmed), 'text': 'Reconcile the order amount every month.'}))
            self.assertNotIn('needs_rewording', edited)
            self.decide(bob, edited, against=self.against(answer))
            self.assertEqual([i['id'] for i in self.ok(vera.get(URL))['items']], [desk['id']])
            log = self.ok(vera.get(f'{URL}/{desk["id"]}'))['log']
            self.assertNotIn('ticket', json.dumps(log))   # her log holds no line whose words named what she cannot see
            self.assertIn('ticket', json.dumps(self.ok(admin.get(f'{URL}/{desk["id"]}'))['log']))


class NamedThingTests(MemoryCase):
    def test_the_names_of_a_hidden_document_and_a_hidden_relation_count_like_a_type_name(self):
        model = MemoryModel(AMOUNT, {'items': [PLAIN]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, ann = team['admin'], team['ann']
            conn = sqlite3.connect(out / 'workspace.sqlite')
            conn.execute("INSERT INTO element_state(element_id, state, confirmed_by, confirmed_at, version, content_json) VALUES ('document:exec_comp', 'confirmed', 'Ann', 't', 1, ?)",
                         (json.dumps({'name': 'Executive pay plan', 'builders_only': True}),))
            conn.commit()
            conn.close()
            relation = self.ok(ann.get('/api/workspace/relations/order_customer'))['name']
            self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'customer', 'visible_to': [self.user_id(admin, 'ann'), self.user_id(admin, 'bob')]})[0], 200)   # the relation to customers goes with it
            thread, _ = self.asked(ann, AMOUNT_QUESTION)
            (mine,) = self.propose(ann, thread)['items']
            for words in ('See the Executive pay plan first.', 'See EXEC_COMP first.', f'See {relation} first.'):
                status, body = ann.post(f'{URL}/edit', {'id': mine['id'], 'version': self.token(ann, mine), 'text': words})
                self.assertEqual((status, body.get('code')), (409, 'words'), words)


class SharedThreadTests(MemoryCase):
    def test_a_turn_that_follows_another_persons_in_a_shared_thread_is_not_proposed_from(self):
        model = MemoryModel(CHAIN, {'items': [PLAIN]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ann, bob = team['ann'], team['bob']
            thread, _ = self.asked(ann)   # ann's turn
            self.ok(bob.post('/api/workspace/ask', {'question': 'Bob follows on.', 'thread': thread}))   # bob's draws on it
            body = self.propose(bob, thread, 409)
            self.assertEqual(body['code'], 'access_changed')
            self.assertEqual(len(model.proposals()), 0)
            self.assertEqual(len(self.propose(ann, thread)['items']), 1)   # ann's own, which nothing of bob's came before


class LimitedWriterTests(MemoryCase):
    def hide_ticket(self, admin):
        self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'ticket', 'visible_to': [self.user_id(admin, 'ann'), self.user_id(admin, 'bob')]})[0], 200)

    def test_a_limited_writers_word_that_matches_a_hidden_name_keeps_the_item_visible_to_them_and_to_everyone_in_its_audience(self):
        model = MemoryModel(AMOUNT, {'items': [PLAIN]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, ann, bob, vera = team['admin'], team['ann'], team['bob'], team['vera']
            self.hide_ticket(admin)
            thread, answer = self.asked(vera, AMOUNT_QUESTION)
            (mine,) = self.propose(vera, thread)['items']
            edited = self.ok(vera.post(f'{URL}/edit', {'id': mine['id'], 'version': self.token(vera, mine), 'text': 'Look at the ticket desk for this.'}))   # she cannot see the type: the word is a word
            for reader in (vera, ann, bob):   # she and the builders: it stays
                shown = self.ok(reader.get(f'{URL}/{mine["id"]}'))
                self.assertEqual(shown['text'], 'Look at the ticket desk for this.')
                self.assertNotIn('needs_rewording', shown)
            self.assertEqual(self.ok(vera.get(URL))['counts']['candidate'], 1)
            status, body = bob.post(f'{URL}/decide', {'id': mine['id'], 'version': self.token(bob, edited), 'decision': 'confirm', 'against': self.against(answer)})
            self.assertEqual((status, body.get('code')), (409, 'words'))   # a confirmer who sees the type is refused the words: and the item stays where it is
            self.assertEqual(self.ok(vera.get(f'{URL}/{mine["id"]}'))['state'], 'candidate')
            model.memory[:] = [{'items': [{**PLAIN, 'about': 'case desk', 'text': 'Ask the ticket team about it.'}]}]
            thread2, _ = self.asked(vera, AMOUNT_QUESTION)
            made = self.propose(vera, thread2)   # the model's words, written for her: the same
            self.assertEqual((len(made['items']), made['dropped']), (1, []))
            self.assertEqual(self.ok(vera.get(f'{URL}/{made["items"][0]["id"]}'))['state'], 'candidate')
