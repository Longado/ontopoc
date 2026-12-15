"""Memory items, the review round: what a reader is given of an item's prompt line, its change log, its row scope and its edits is what they would be given if
what is kept from them did not exist; nothing a reader does answers differently for an item they cannot see.

Walked through the real service with the fake model of test_memory_items; no real model is asked."""
import os
import json
import sqlite3
from unittest import mock

from ontology_poc_generator import memory_items
from tests.test_ask_in_steps import CHAIN, QUESTION
from tests.test_ask_threads import AMOUNT, AMOUNT_QUESTION
from tests.test_memory_items import DESK, DESK_AGAIN, URL, FACT, MemoryCase, MemoryModel
from tests.test_object_relations import table_csv


class PromptLineTests(MemoryCase):
    def test_the_prompt_carries_only_a_notes_kind_and_words(self):
        words = {'kind': 'knowledge', 'about': 'zzzaboutzzz', 'text': 'The desk counts a case once per order.'}
        model = MemoryModel(CHAIN, {'items': [words]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            _, answer, (desk,) = self.one(team, model, reply=(words,))
            self.decide(team['bob'], desk, against=self.against(answer))
            prompt = self.prompt_of(model, team['ann'])
            block = prompt[prompt.index('-----BEGIN TEAM MEMORY-----'):prompt.index('-----END TEAM MEMORY-----')]
            lines = block.splitlines()
            self.assertEqual(lines[0], '-----BEGIN TEAM MEMORY-----')
            self.assertEqual(lines[2:], ['- [knowledge] The desk counts a case once per order.'])   # the notes, exactly: the topic is not in the prompt
            self.assertNotIn('zzzaboutzzz', prompt)
            for leaked in ('Bob', 'against ' + self.against(answer)['dataset'], 'version ' + str(self.against(answer)['version']), 'confirmed by'):
                self.assertNotIn(leaked, block)

    def test_a_document_that_moved_on_takes_the_item_out_of_the_prompt_through_a_real_new_version(self):
        model = MemoryModel(CHAIN, {'items': [DESK]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            thread, answer, (desk,) = self.one(team, model)
            self.decide(team['bob'], desk, against={'dataset': '客户', 'version': answer['datasets']['客户']})
            self.assertIn('TEAM MEMORY', self.prompt_of(model, team['ann']))
            from tests.test_object_relations import CUSTOMERS
            rows, seen = [], set()
            for r in CUSTOMERS:
                if r['客户编号'] not in seen:
                    rows.append({**r, '城市': '南京'} if not rows else r)
                seen.add(r['客户编号'])
            self.assertEqual(team['ann'].post('/api/workspace/datasets/upload', {'files': [table_csv('客户.csv', rows, target='客户', mode='overwrite')]})[0], 200)
            self.assertNotIn('TEAM MEMORY', self.prompt_of(model, team['ann']))
            self.assertTrue(self.ok(team['bob'].get(f'{URL}/{desk["id"]}'))['stale'])

    def test_a_note_is_confirmed_against_an_object_type_version_too_and_a_fact_not_against_a_dataset_it_did_not_read(self):
        model = MemoryModel(AMOUNT, {'items': [DESK, FACT]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            bob = team['bob']
            thread, answer = self.asked(team['ann'], AMOUNT_QUESTION)
            desk, fact = self.propose(team['ann'], thread)['items']
            model.plan = CHAIN
            _, wider = self.asked(team['ann'])   # reads more datasets than the amount question did
            model.plan = AMOUNT
            other = next(d for d in sorted(wider['datasets']) if d not in answer['datasets'])
            self.assertEqual(self.decide(bob, fact, 'confirm', 400, against={'dataset': other, 'version': wider['datasets'][other]})['code'], 'against')
            order = self.ok(bob.get('/api/workspace/types/order'))
            confirmed = self.decide(bob, desk, against={'element': 'objtype:order', 'version': order['version']})
            self.assertEqual((confirmed['state'], confirmed['against']['kind']), ('confirmed', 'type'))


class HiddenDocumentTests(MemoryCase):
    def hide_ticket(self, admin, *allowed):
        self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'ticket', 'visible_to': [self.user_id(admin, n) for n in allowed]})[0], 200)

    def test_an_item_confirmed_against_a_document_kept_from_a_reader_is_not_there_for_them(self):
        model = MemoryModel(AMOUNT, {'items': [DESK]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, bob, vera = team['admin'], team['bob'], team['vera']
            model.plan = CHAIN
            _, wider = self.asked(team['ann'])
            model.plan = AMOUNT
            thread, answer = self.asked(team['ann'], AMOUNT_QUESTION)
            (desk,) = self.propose(team['ann'], thread)['items']
            name = next(d for d in wider['datasets'] if '工单' in d)
            ticket_dataset = (name, wider['datasets'][name])
            self.decide(bob, desk, against={'dataset': ticket_dataset[0], 'version': ticket_dataset[1]})
            self.assertEqual(len(self.ok(vera.get(URL))['items']), 1)
            self.assertIn('TEAM MEMORY', self.prompt_of(model, vera, AMOUNT_QUESTION))
            self.hide_ticket(admin, 'ann', 'bob')
            seen = self.ok(vera.get(URL))
            self.assertEqual((seen['items'], seen['counts']['confirmed']), ([], 0))
            self.assertEqual(vera.get(f'{URL}/{desk["id"]}'), vera.get(f'{URL}/9999'))
            self.assertNotIn('TEAM MEMORY', self.prompt_of(model, vera, AMOUNT_QUESTION))
            self.assertIn('TEAM MEMORY', self.prompt_of(model, bob, AMOUNT_QUESTION))
            shown = json.dumps(self.ok(bob.get(f'{URL}/{desk["id"]}')), ensure_ascii=False)
            self.assertIn(ticket_dataset[0], shown)   # whoever may open the dataset is told what it was confirmed against


    def test_an_edit_and_a_re_confirmation_leave_no_trace_of_the_first_document_in_a_readers_log(self):
        model = MemoryModel(AMOUNT, {'items': [{'kind': 'knowledge', 'about': 'order desk', 'text': 'The desk counts a case once per order.'}]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, ann, bob, vera = team['admin'], team['ann'], team['bob'], team['vera']
            model.plan = CHAIN
            _, wider = self.asked(ann)
            model.plan = AMOUNT
            thread, answer = self.asked(ann, AMOUNT_QUESTION)
            (desk,) = self.propose(ann, thread)['items']
            name = next(d for d in wider['datasets'] if '工单' in d)
            confirmed = self.decide(bob, desk, against={'dataset': name, 'version': wider['datasets'][name]})
            self.hide_ticket(admin, 'ann', 'bob')
            edited = self.ok(ann.post(f'{URL}/edit', {'id': desk['id'], 'version': self.token(ann, confirmed), 'text': 'The desk counts a case once per order and day.'}))
            self.decide(bob, edited, against=self.against(answer))   # now against a document every reader may open
            for reader in (vera, bob):
                shown = self.ok(reader.get(f'{URL}/{desk["id"]}'))
                self.assertEqual([e['action'] for e in shown['log']], ['confirmed', 'edited', 'confirmed', 'proposed'])
                self.assertNotIn('against', json.dumps(shown['log']))
                self.assertNotIn(name, json.dumps(shown['log'], ensure_ascii=False))
            audit = self.ok(admin.get(f'/api/workspace/audit?element=memory:{desk["id"]}'))['lines']
            self.assertNotIn(name, json.dumps(audit, ensure_ascii=False))


class LogAndConflictTests(MemoryCase):
    def test_a_conflict_with_an_item_kept_from_a_reader_is_in_none_of_their_answers(self):
        first_words = {'kind': 'knowledge', 'about': 'order desk', 'text': 'The desk counts a case once per order.'}
        again_words = {'kind': 'knowledge', 'about': 'order desk', 'text': 'The desk counts a case once per customer.'}
        model = MemoryModel(CHAIN, {'items': [first_words]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, ann, bob, vera = team['admin'], team['ann'], team['bob'], team['vera']
            thread, answer, (first,) = self.one(team, model, reply=(first_words,))   # reads the ticket type among others
            self.decide(bob, first, against=self.against(answer))
            self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'ticket', 'visible_to': [self.user_id(admin, 'ann'), self.user_id(admin, 'bob')]})[0], 200)
            model.plan = AMOUNT
            vthread, vanswer = self.asked(vera, AMOUNT_QUESTION)
            model.memory[:] = [{'items': [again_words]}]
            (mine,) = self.propose(vera, vthread)['items']
            self.assertEqual(mine['state'], 'candidate')   # in her world there is nothing to conflict with
            self.assertNotIn('conflicts_with', mine)
            confirmed = self.decide(bob, mine, 'confirm', against=self.against(vanswer))
            self.assertEqual(confirmed['state'], 'confirmed')   # another audience: nothing is held, nothing replaced
            self.assertEqual(self.ok(bob.get(f'{URL}/{first["id"]}'))['state'], 'confirmed')
            hers = self.ok(vera.get(f'{URL}/{mine["id"]}'))
            self.assertEqual((hers['state'], 'conflicts_with' in hers), ('confirmed', False))
            self.assertEqual([e['action'] for e in hers['log']], ['confirmed', 'proposed'])
            self.assertEqual(self.ok(vera.get(URL))['counts']['conflict'], 0)

class RowScopeTests(MemoryCase):
    def test_an_item_proposed_under_a_row_rule_is_scoped_and_never_reaches_an_unrestricted_reader(self):
        model = MemoryModel(CHAIN, {'items': [FACT, DESK]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, ann, bob, vera = team['admin'], team['ann'], team['bob'], team['vera']
            self.rules(admin, {'vera': '宁波'})
            thread, answer = self.asked(vera)
            made = self.propose(vera, thread)['items']
            self.assertEqual([i['scoped'] for i in made], [True, True])   # said in the view
            for client in (ann, bob, admin):
                self.assertEqual(self.ok(client.get(URL))['items'], [])
                self.assertEqual(client.get(f'{URL}/{made[0]["id"]}'), client.get(f'{URL}/9999'))
            self.assertEqual(len(self.ok(vera.get(URL))['items']), 2)   # hers
            self.assertEqual(self.ok(vera.get(f'{URL}/{made[0]["id"]}'))['id'], made[0]['id'])

    def test_a_row_rule_gates_an_edit_whatever_kind_the_item_has(self):
        model = MemoryModel(CHAIN, {'items': [DESK]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, ann, bob = team['admin'], team['ann'], team['bob']
            thread, answer, (desk,) = self.one(team, model)
            token = self.ok(bob.get(f'{URL}/{desk["id"]}'))['version']
            users = {u['username']: u['id'] for u in admin.get('/api/users')[1]['users']}
            rules = [{'column': '城市', 'value': '宁波', 'user_ids': [users['bob']]}, {'column': '', 'value': '', 'user_ids': [users['ann']]}]
            self.assertEqual(admin.post('/api/workspace/row-rules', {'type': 'customer', 'rules': rules})[0], 200)   # bob is a builder, who would edit ann's note: now a row rule limits him on what it read
            self.ok(bob.post(f'{URL}/edit', {'id': desk['id'], 'version': token, 'text': 'Bob would write this.'}), 404)
            self.assertEqual(bob.post(f'{URL}/edit', {'id': desk['id'], 'version': token, 'text': 'Bob would write this.'}), bob.post(f'{URL}/edit', {'id': 9999, 'version': token, 'text': 'Bob would write this.'}))
            self.assertEqual(self.ok(ann.post(f'{URL}/edit', {'id': desk['id'], 'version': desk['version'], 'kind': 'experience'}))['kind'], 'experience')


class OracleTests(MemoryCase):
    def test_a_duplicate_of_an_item_a_reader_cannot_see_is_not_a_duplicate_for_them(self):
        model = MemoryModel(AMOUNT, {'items': [DESK]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ann, vera = team['ann'], team['vera']
            thread, _ = self.asked(ann, AMOUNT_QUESTION)
            self.propose(ann, thread)   # ann's candidate: a viewer reads none
            vthread, _ = self.asked(vera, AMOUNT_QUESTION)
            made = self.propose(vera, vthread)
            self.assertEqual((len(made['items']), made['dropped']), (1, []))

    def test_the_cap_counts_a_persons_own_items_only(self):
        model = MemoryModel(AMOUNT, {'items': [DESK]}, {'items': [DESK_AGAIN]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            with mock.patch.object(memory_items, 'MAX_PER_PERSON', 1):
                thread, _ = self.asked(team['ann'], AMOUNT_QUESTION)
                self.assertEqual(len(self.propose(team['ann'], thread)['items']), 1)
                bthread, _ = self.asked(team['bob'], AMOUNT_QUESTION)
                self.assertEqual(len(self.propose(team['bob'], bthread)['items']), 1)   # ann's item is not bob's
                again = self.propose(team['bob'], bthread)
                self.assertEqual((again['items'], [d['why'] for d in again['dropped']]), ([], ['full']))

    def test_a_list_is_filtered_before_it_is_cut(self):
        model = MemoryModel(AMOUNT, {'items': [DESK]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, ann, bob = team['admin'], team['ann'], team['bob']
            thread, answer = self.asked(ann, AMOUNT_QUESTION)
            (desk,) = self.propose(ann, thread)['items']
            self.decide(bob, desk, against=self.against(answer))
            db = sqlite3.connect(out / 'workspace.sqlite')
            source = db.execute('SELECT source_json FROM memory_item WHERE id = 1').fetchone()[0]
            hidden = json.loads(source)
            hidden['record']['types'] = [{'id': 'nonesuch'}]   # a type no builder may open
            for n in range(1100):
                db.execute("INSERT INTO memory_item(kind, about, text, by_model, about_by_model, state, version, proposer_id, proposer, proposed_at, editors_json, source_json, updated_at) "
                           "VALUES ('knowledge', ?, 'x', 1, 1, 'rejected', 1, 1, 'Ann', 'now', '[]', ?, 'now')", (f'old {n}', json.dumps(hidden)))
            db.commit()
            db.close()
            seen = self.ok(bob.get(URL))
            self.assertEqual((len(seen['items']), seen['counts']['confirmed']), (1, 1))


class EditTests(MemoryCase):
    def test_a_viewer_cannot_edit_an_item_once_it_is_confirmed_and_hears_what_a_hidden_item_would_say(self):
        model = MemoryModel(AMOUNT, {'items': [DESK]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            bob, vera = team['bob'], team['vera']
            thread, answer = self.asked(vera, AMOUNT_QUESTION)
            (desk,) = self.propose(vera, thread)['items']
            edited = self.ok(vera.post(f'{URL}/edit', {'id': desk['id'], 'version': desk['version'], 'about': 'amounts'}))   # her own candidate
            confirmed = self.decide(bob, edited, against=self.against(answer))
            mine = vera.post(f'{URL}/edit', {'id': desk['id'], 'version': self.token(vera, confirmed), 'about': 'other'})
            self.assertEqual(mine[0], 404)
            self.assertEqual(mine, vera.post(f'{URL}/edit', {'id': 9999, 'version': 1, 'about': 'other'}))
            self.assertEqual(self.ok(vera.get(f'{URL}/{desk["id"]}'))['state'], 'confirmed')
            self.assertFalse(self.ok(vera.get(f'{URL}/{desk["id"]}'))['may_edit'])

    def test_the_models_mark_comes_off_a_field_only_when_that_field_really_changes(self):
        model = MemoryModel(CHAIN, {'items': [DESK]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ann = team['ann']
            _, _, (desk,) = self.one(team, model)
            self.assertTrue(desk['from_model'])
            same = self.ok(ann.post(f'{URL}/edit', {'id': desk['id'], 'version': desk['version'], 'text': desk['text'], 'kind': 'experience'}))
            self.assertTrue(same['from_model'])   # the same words sent again are not a person's
            texted = self.ok(ann.post(f'{URL}/edit', {'id': desk['id'], 'version': same['version'], 'text': 'A person wrote this sentence about the desk.'}))
            self.assertTrue(texted['from_model'])   # the topic is still the model's
            both = self.ok(ann.post(f'{URL}/edit', {'id': desk['id'], 'version': texted['version'], 'about': 'my own topic'}))
            self.assertNotIn('from_model', both)


class ProposeTests(MemoryCase):
    def test_a_switch_turned_off_while_the_model_answers_keeps_nothing(self):
        model = MemoryModel(CHAIN, {'items': [DESK]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ann = team['ann']
            thread, _ = self.asked(ann)
            model.during = lambda: ann.post(f'{URL}/switch', {'on': False})
            made = self.propose(ann, thread)
            self.assertEqual((made['enabled'], made['items']), (False, []))
            self.assertEqual(self.ok(ann.get(URL))['counts'], {'candidate': 0, 'confirmed': 0, 'conflict': 0, 'rejected': 0, 'superseded': 0})

    def test_a_reply_that_cannot_be_read_is_a_502_with_its_reason(self):
        model = MemoryModel(CHAIN, 'this is not json')
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            thread, _ = self.asked(team['ann'])
            body = self.propose(team['ann'], thread, 502)
            self.assertNotEqual(body['error'], '502')
            self.assertTrue(len(body['error']) > 3)


class SwitchAndBoundaryTests(MemoryCase):
    @mock.patch.dict(os.environ, {'ONTOPOC_ASK_CALLS': '1'})   # no looks at the plan: the prompt is what it was before row 34 added its block
    def test_a_switch_is_the_persons_own_and_hides_everyones_notes_from_them(self):
        model = MemoryModel(CHAIN, {'items': [DESK]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ann, bob, vera = team['ann'], team['bob'], team['vera']
            thread, answer, (desk,) = self.one(team, model)
            self.decide(bob, desk, against=self.against(answer))
            self.assertIn('TEAM MEMORY', self.prompt_of(model, vera))
            self.ok(vera.post(f'{URL}/switch', {'on': False}))   # a viewer opts out too
            off = self.prompt_of(model, vera)
            self.assertNotIn('TEAM MEMORY', off)
            self.ok(ann.post(f'{URL}/switch', {'on': False}))
            self.ok(team['bob'].get(URL))
            lines = [json.loads(line) for line in (out / 'model_calls.jsonl').read_text(encoding='utf-8').splitlines()]
            self.assertEqual(lines[-1]['prompt_version'], 'workspace_query_text.v3')   # her prompt is exactly what it was
            self.assertIn('TEAM MEMORY', self.prompt_of(model, bob))
            self.ok(vera.get(f'{URL}/{desk["id"]}'))

    def test_the_proposer_cannot_decide_a_held_item_by_replacing_and_the_form_is_checked(self):
        model = MemoryModel(CHAIN, {'items': [DESK]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ann, bob = team['ann'], team['bob']
            thread, answer, (desk,) = self.one(team, model)
            desk = self.decide(bob, desk, against=self.against(answer))
            model.memory[:] = [{'items': [DESK_AGAIN]}]
            (held,) = self.propose(ann, thread)['items']
            self.assertEqual(self.decide(ann, held, 'replace', 403, against=self.against(answer))['code'], 'self')
            self.assertEqual(self.decide(bob, held, 'replace', 400)['code'], 'against')
            self.assertEqual(self.decide(bob, desk, 'replace', 409, against=self.against(answer))['code'], 'not_held')

    def test_a_token_reaches_none_of_the_routes(self):
        model = MemoryModel(CHAIN, {'items': [DESK]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            made = self.ok(team['ann'].post('/api/auth/tokens', {'label': 'memory', 'scope': 'all'}))
            from tests import test_access
            headers = {'Authorization': f'Bearer {made["token"]}'}
            token = test_access.Client(base)
            _, answer, (desk,) = self.one(team, model)
            self.decide(team['bob'], desk, against=self.against(answer))
            for method, path, body in (('get', f'{URL}/{desk["id"]}', None), ('post', f'{URL}/decide', {'id': 1, 'version': 1, 'decision': 'reject'}),
                                       ('post', f'{URL}/edit', {'id': 1, 'version': 1, 'text': 'x'})):
                status, reply = token.get(path, headers=headers) if method == 'get' else token.post(path, body, headers=headers)
                self.assertEqual(status, 403, (path, reply))
            before = len(model.prompts)
            status, body = token.post('/api/workspace/ask', {'question': QUESTION, 'writes': 'steps'}, headers=headers)
            self.assertEqual((status, body['status']), (200, 'answered'), body)
            self.assertEqual(len(model.prompts), before + 1)   # the model was asked: there is a prompt to look in
            self.assertNotIn('TEAM MEMORY', model.prompts[-1])   # a token's question has no memory
            self.assertIn('TEAM MEMORY', self.prompt_of(model, team['ann']))   # and a person is given the note
