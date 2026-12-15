"""Memory items, the fourth review round: who is shown an item is exactly who is in its audience, a human edit is refused when it names what some of the audience
cannot see, the audit log follows the item's own log line by line, edits are decided inside the write, and the scope of the answers is compared in both directions.

Walked through the real service with the fake model of test_memory_items; no real model is asked."""
import json
import sqlite3
import unittest
from unittest import mock

from ontology_poc_generator import demo, memory_items
from tests.test_ask_in_steps import CHAIN, QUESTION
from tests.test_ask_threads import AMOUNT, AMOUNT_QUESTION
from tests.test_marker_variants import SITES
from tests.test_memory_items import DESK, URL, MemoryCase, MemoryModel
from tests.test_memory_round3 import ONLY_WORDS


class WordsTests(MemoryCase):
    def hide(self, admin, *allowed):
        self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'ticket', 'visible_to': [self.user_id(admin, n) for n in allowed]})[0], 200)

    def test_an_edit_naming_what_the_editor_sees_and_some_of_the_audience_cannot_is_refused_the_same_way_whatever_the_word(self):
        model = MemoryModel(AMOUNT, {'items': [ONLY_WORDS]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, ann, bob, vera = team['admin'], team['ann'], team['bob'], team['vera']
            self.hide(admin, 'ann', 'bob')
            self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'order', 'column': '状态码', 'visible_to': [self.user_id(admin, 'ann'), self.user_id(admin, 'bob')]})[0], 200)
            thread, answer = self.asked(ann, AMOUNT_QUESTION)
            (mine,) = self.propose(ann, thread)['items']
            refusals = []
            for words in ('Check every ticket before counting orders.', 'Check the 状态码 of every order first.'):
                status, body = ann.post(f'{URL}/edit', {'id': mine['id'], 'version': self.token(ann, mine), 'text': words})
                self.assertEqual(status, 409, body)
                refusals.append(body)
            self.assertEqual({b['code'] for b in refusals}, {'words'})
            self.assertEqual(len({b['error'] for b in refusals}), 1)   # one plain message, whatever the word
            self.assertEqual(self.ok(ann.post(f'{URL}/edit', {'id': mine['id'], 'version': self.token(ann, mine), 'text': 'Check every order twice before counting.'}))['state'], 'candidate')
            self.assertEqual(self.ok(bob.get(f'{URL}/{mine["id"]}'))['text'], 'Check every order twice before counting.')

    def test_a_limited_editor_is_refused_nothing_by_a_word_naming_what_they_cannot_see(self):
        model = MemoryModel(AMOUNT, {'items': [ONLY_WORDS]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, vera = team['admin'], team['vera']
            self.hide(admin, 'ann', 'bob')
            thread, _ = self.asked(vera, AMOUNT_QUESTION)
            (mine,) = self.propose(vera, thread)['items']
            for words in ('alpha beta gamma', 'alpha ticket gamma'):   # the same answer for a word that names a hidden type and one that names nothing: the edit is taken
                mine = self.ok(vera.post(f'{URL}/edit', {'id': mine['id'], 'version': self.token(vera, mine), 'text': words}))
                self.assertEqual(self.ok(vera.get(f'{URL}/{mine["id"]}'))['text'], words)   # taken, and still hers to read: nothing vanishes over a name she cannot see

    def test_a_proposal_is_dropped_for_nothing_it_names(self):
        model = MemoryModel(AMOUNT, {'items': [{'kind': 'knowledge', 'about': 'order desk', 'text': 'Orders are reconciled with the ticket desk every Friday.'}]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            self.hide(team['admin'], 'ann', 'bob')
            thread, _ = self.asked(team['vera'], AMOUNT_QUESTION)
            made = self.propose(team['vera'], thread)
            self.assertEqual((len(made['items']), made['dropped']), (1, []))   # as where no such type exists: kept, and hers to read


class AudienceIsVisibilityTests(MemoryCase):
    def test_a_limited_builder_confirms_what_a_hidden_item_would_have_held_as_if_it_were_not_there(self):
        model = MemoryModel(AMOUNT, {'items': [ONLY_WORDS]})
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
            self.decide(bob, first, against={'dataset': ticket, 'version': wider['datasets'][ticket]})   # confirmed against a document every one could open then
            self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'ticket', 'visible_to': [self.user_id(admin, 'ann'), self.user_id(admin, 'bob')]})[0], 200)
            self.assertEqual(dan.get(f'{URL}/{first["id"]}'), dan.get(f'{URL}/9999'))   # dan is not in its audience now
            model.memory[:] = [{'items': [{**ONLY_WORDS, 'text': 'The desk counts a case once per customer.'}]}]
            model.plan = AMOUNT
            thread2, _ = self.asked(ann, AMOUNT_QUESTION)
            (mine,) = self.propose(ann, thread2)['items']
            self.assertEqual(mine['state'], 'candidate')   # not held against an item whose audience is another
            self.assertEqual(self.ok(dan.get(f'{URL}/{mine["id"]}'))['state'], 'candidate')   # dan is shown it, as he would be with no hidden item
            confirmed = self.decide(dan, mine, against=self.against(answer))   # dan himself, who cannot see the other item
            self.assertEqual(confirmed['state'], 'confirmed')
            self.assertEqual(self.ok(dan.get(f'{URL}/{mine["id"]}'))['state'], 'confirmed')
            self.assertEqual(self.ok(bob.get(f'{URL}/{first["id"]}'))['state'], 'confirmed')

    def test_the_audit_log_shows_a_reader_exactly_the_lines_the_items_own_log_shows_them(self):
        model = MemoryModel(AMOUNT, {'items': [ONLY_WORDS]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, ann, bob, vera = team['admin'], team['ann'], team['bob'], team['vera']
            thread, answer = self.asked(ann, AMOUNT_QUESTION)
            (first,) = self.propose(ann, thread)['items']
            first = self.decide(bob, first, against=self.against(answer))
            thread2, _ = self.asked(ann, AMOUNT_QUESTION)
            model.memory[:] = [{'items': [{**ONLY_WORDS, 'text': 'The desk counts a case once per customer.'}]}]
            (held,) = self.propose(ann, thread2)['items']
            self.assertEqual(held['state'], 'conflict')
            edited = self.ok(ann.post(f'{URL}/edit', {'id': held['id'], 'version': self.token(ann, held), 'text': 'The desk counts a case once per day.'}))
            self.assertEqual(self.decide(bob, edited, against=self.against(answer))['state'], 'conflict')   # held again
            for reader in (ann, bob, vera, admin):
                for item in (first, held):
                    shown = reader.get(f'{URL}/{item["id"]}')
                    audit = self.ok(reader.get(f'/api/workspace/audit?element=memory:{item["id"]}'))['lines'] if reader is not vera else []
                    if shown[0] != 200:
                        self.assertEqual(audit, [], (item['id']))
                        continue
                    if reader is vera:
                        continue
                    self.assertEqual(sorted(line['change'] for line in audit), sorted('memory_' + e['action'] for e in shown[1]['log']), (item['id']))
                    self.assertTrue(all(line.get('to') in (None, '') for line in audit))   # no state of the item in an audit line
            lines = self.ok(admin.get(f'/api/workspace/audit?element=memory:{held["id"]}'))['lines']
            self.assertNotIn('conflict', json.dumps(lines))


class InsideTheWriteTests(MemoryCase):
    def test_edit_decides_everything_inside_the_write_like_decide(self):
        model = MemoryModel(CHAIN, {'items': [DESK]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ann = team['ann']
            _, answer, (desk,) = self.one(team, model)
            seen = []
            real = memory_items._found

            def watching(conn, user, payload):
                seen.append(conn.in_transaction)
                return real(conn, user, payload)
            with mock.patch.object(memory_items, '_found', watching):
                self.ok(ann.post(f'{URL}/edit', {'id': desk['id'], 'version': desk['version'], 'text': 'Another sentence about the desk.'}))
            self.assertEqual(seen, [True])   # looked up under BEGIN IMMEDIATE, not before it


class ScopeCompareTests(MemoryCase):
    def rule(self, admin, user, city):
        users = {u['username']: u['id'] for u in admin.get('/api/users')[1]['users']}
        rules = [{'column': '城市', 'value': city, 'user_ids': [users[user]]}, {'column': '', 'value': '', 'user_ids': [users['ann'], users['bob']]}]
        self.assertEqual(admin.post('/api/workspace/row-rules', {'type': 'customer', 'rules': rules})[0], 200)

    def test_a_rule_added_or_removed_or_changed_since_any_answer_refuses_the_proposal(self):
        model = MemoryModel(CHAIN, {'items': [DESK]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, ann, vera = team['admin'], team['ann'], team['vera']
            thread, _ = self.asked(vera)   # no rule yet
            self.rule(admin, 'vera', '宁波')   # added
            self.assertEqual(self.propose(vera, thread, 409)['code'], 'access_changed')
            thread2, _ = self.asked(vera)   # under the rule
            self.rule(admin, 'vera', '苏州')   # changed
            self.assertEqual(self.propose(vera, thread2, 409)['code'], 'access_changed')
            thread3, _ = self.asked(vera)
            self.assertEqual(admin.post('/api/workspace/row-rules', {'type': 'customer', 'rules': []})[0], 200)   # removed
            self.assertEqual(self.propose(vera, thread3, 409)['code'], 'access_changed')
            self.assertEqual(len(model.proposals()), 0)

    def test_an_earlier_turn_under_other_rules_than_now_refuses_the_thread_though_the_later_one_matches(self):
        model = MemoryModel(CHAIN, {'items': [DESK]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, vera = team['admin'], team['vera']
            thread, _ = self.asked(vera)   # turn 1: no rule
            self.rule(admin, 'vera', '宁波')
            self.ok(vera.post('/api/workspace/ask', {'question': 'And again?', 'thread': thread}))   # turn 2: under the rule, which is the rule now
            self.assertEqual(self.propose(vera, thread, 409)['code'], 'access_changed')
            self.assertEqual(len(model.proposals()), 0)

    def test_a_later_turn_under_other_rules_than_now_refuses_the_thread_though_the_first_matches(self):
        model = MemoryModel(CHAIN, {'items': [DESK]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, vera = team['admin'], team['vera']
            self.rule(admin, 'vera', '宁波')
            thread, _ = self.asked(vera)   # turn 1: under the first rule
            self.rule(admin, 'vera', '苏州')
            self.ok(vera.post('/api/workspace/ask', {'question': 'And again?', 'thread': thread}))   # turn 2: under another
            self.rule(admin, 'vera', '宁波')   # the first again: turn 1 matches now, turn 2 does not
            self.assertEqual(self.propose(vera, thread, 409)['code'], 'access_changed')
            self.assertEqual(len(model.proposals()), 0)


class GateTests(MemoryCase):
    def test_a_decider_with_another_origin_is_refused_as_a_forgery_and_nothing_is_decided(self):
        model = MemoryModel(CHAIN, {'items': [DESK]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            bob = team['bob']
            _, answer, (desk,) = self.one(team, model)
            status, body = bob.post(f'{URL}/decide', {'id': desk['id'], 'version': self.token(bob, desk), 'decision': 'confirm', 'against': self.against(answer)}, origin='https://evil.example')
            self.assertEqual(status, 403)
            self.assertEqual(body, bob.post('/api/auth/tokens', {'label': 'x'}, origin='https://evil.example')[1])   # the same refusal as every forged post
            self.assertEqual(self.ok(bob.get(f'{URL}/{desk["id"]}'))['state'], 'candidate')

    def test_a_demo_guest_reads_no_item_and_asks_with_no_memory(self):
        guest = {'id': 9, 'role': 'viewer', 'provider': demo.PROVIDER, 'display_name': 'Guest', 'username': 'g'}
        with self.assertRaises(memory_items.MemoryRefused) as caught:
            memory_items.read(None, guest, 1)
        self.assertEqual(caught.exception.status, 403)
        self.assertFalse(memory_items.enabled(None, guest))
        self.assertEqual(memory_items.prompt_block(None, guest), '')

    def test_a_token_ask_is_answered_without_memory_and_made_a_prompt(self):
        model = MemoryModel(CHAIN, {'items': [DESK]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            made = self.ok(team['ann'].post('/api/auth/tokens', {'label': 'memory', 'scope': 'all'}))
            _, answer, (desk,) = self.one(team, model)
            self.decide(team['bob'], desk, against=self.against(answer))
            from tests import test_access
            token = test_access.Client(base)
            before = len(model.prompts)
            status, body = token.post('/api/workspace/ask', {'question': QUESTION, 'writes': 'steps'}, headers={'Authorization': f'Bearer {made["token"]}'})
            self.assertEqual((status, body['status']), (200, 'answered'), body)
            self.assertEqual(len(model.prompts), before + 1)   # the model was asked
            self.assertNotIn('TEAM MEMORY', model.prompts[-1])
            self.assertIn('TEAM MEMORY', self.prompt_of(model, team['ann']))   # the control: a person is given the note


class DocumentAndPeerTests(MemoryCase):
    def test_a_note_is_not_confirmed_against_a_document_kept_from_the_confirmer_or_from_some_of_its_readers(self):
        model = MemoryModel(AMOUNT, {'items': [ONLY_WORDS]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, ann, bob = team['admin'], team['ann'], team['bob']
            model.plan = CHAIN
            _, wider = self.asked(ann)
            model.plan = AMOUNT
            thread, answer = self.asked(ann, AMOUNT_QUESTION)
            (desk,) = self.propose(ann, thread)['items']
            ticket = next(d for d in wider['datasets'] if '工单' in d)
            against = {'dataset': ticket, 'version': wider['datasets'][ticket]}
            self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'ticket', 'visible_to': [self.user_id(admin, 'ann')]})[0], 200)   # kept from bob
            self.assertEqual(self.decide(bob, desk, 'confirm', 404, against=against)['code'], 'against')
            self.assertEqual(self.ok(bob.get(f'{URL}/{desk["id"]}'))['state'], 'candidate')

    def test_two_readers_under_one_rule_share_a_confirmed_scoped_item_and_two_under_other_rules_do_not(self):
        model = MemoryModel(CHAIN, {'items': [DESK]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, vera = team['admin'], team['vera']
            for name, role in (('walt', 'viewer'), ('dora', 'builder'), ('eve', 'viewer'), ('finn', 'viewer')):
                admin.post('/api/users', {'username': name, 'display_name': name.title(), 'role': role, 'password': 'first password 1'})
            walt, dora, eve, finn = (self.signed_in(base, n) for n in ('walt', 'dora', 'eve', 'finn'))
            self.rules(admin, {'vera': '宁波', 'walt': '宁波', 'dora': '宁波', 'eve': '苏州', 'finn': '无锡'})
            thread, _ = self.asked(vera)
            (item,) = self.propose(vera, thread)['items']
            self.assertTrue(item['scoped'])
            customer = self.ok(dora.get('/api/workspace/types/customer'))
            self.decide(dora, item, against={'element': 'objtype:customer', 'version': customer['version']})
            for peer in (vera, walt):   # the same rule: the confirmed item is theirs, in the list, one by one and in the prompt
                self.assertEqual([i['id'] for i in self.ok(peer.get(URL))['items']], [item['id']])
                self.assertEqual(self.ok(peer.get(f'{URL}/{item["id"]}'))['state'], 'confirmed')
                self.assertIn(DESK['text'], self.prompt_of(model, peer))
            for stranger in (eve, finn):   # two readers under other rules
                self.assertEqual(self.ok(stranger.get(URL))['items'], [])
                self.assertEqual(stranger.get(f'{URL}/{item["id"]}'), stranger.get(f'{URL}/9999'))
                self.assertNotIn('TEAM MEMORY', self.prompt_of(model, stranger))
