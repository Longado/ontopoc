"""Stage 5.1 to 5.3: memory items, the conflict queue and change log, and each person's switch.

Walked through the real service on the invented planted workspace with a fake model: it writes the plan it is told to write for a question, and the memory
items it is told to write for a proposal. No real model is asked. The marks of the model's words (D-1) are checked at every exit by the suite's own hook."""
import os
from unittest import mock
import json
import sqlite3

from ontology_poc_generator.recognition import ModelCompletion
from tests.test_ask_in_steps import CHAIN, QUESTION
from tests.test_ask_threads import AMOUNT, AMOUNT_QUESTION, ThreadCase

URL = '/api/workspace/memory'
DESK = {'kind': 'knowledge', 'about': 'order desk', 'text': 'The order desk counts a ticket once per order.'}
DESK_AGAIN = {'kind': 'knowledge', 'about': 'order desk', 'text': 'The order desk counts a ticket once per customer.'}
FACT = {'kind': 'fact', 'about': 'ticket total', 'text': 'Motor customers have 36 after-sales tickets in all.'}
TRIED = {'kind': 'experience', 'about': 'motor filter', 'text': 'Filtering products by category first made the chain read cleanly.'}


class MemoryModel:
    """Writes the plan it was given for a question, and the next memory reply it was given for a proposal; keeps every request and system prompt it received."""

    def __init__(self, plan, *memory):
        self.plan, self.memory, self.requests, self.prompts, self.during = plan, list(memory), [], [], None

    def complete_json(self, *, system_prompt, user_prompt, timeout_seconds=None):
        request = json.loads(user_prompt)
        self.requests.append(request)
        self.prompts.append(system_prompt)
        if 'turns' in request and 'asked' not in request:
            reply = self.memory.pop(0) if len(self.memory) > 1 else self.memory[0]
            if self.during is not None:   # something happens while the model answers (the person turns a switch)
                self.during()
        else:
            reply = self.plan
        return ModelCompletion('test', 'test-model', reply if isinstance(reply, str) else json.dumps(reply, ensure_ascii=False))

    def proposals(self):
        return [r for r in self.requests if 'turns' in r and 'asked' not in r]


class MemoryCase(ThreadCase):
    def ok(self, response, status=200):
        self.assertEqual(response[0], status, response[1])
        return response[1]

    def asked(self, client, question=QUESTION):
        """A thread started by this person, answered; (its id, the answer)."""
        body = self.ok(client.post('/api/workspace/ask', {'question': question, 'thread': 'new'}))
        return body['thread']['id'], body

    def propose(self, client, thread, status=200):
        return self.ok(client.post(f'{URL}/propose', {'thread': thread}), status)

    def token(self, client, item):
        """The token this reader is given for the item now (a token is made for one reader: the one in a view another reader was given is not theirs)."""
        status, body = client.get(f'{URL}/{item["id"]}')
        return body['version'] if status == 200 else item['version']

    def decide(self, client, item, decision='confirm', status=200, **more):
        return self.ok(client.post(f'{URL}/decide', {'id': item['id'], 'version': self.token(client, item), 'decision': decision, **more}), status)

    def against(self, answer):
        name = sorted(answer['datasets'])[0]
        return {'dataset': name, 'version': answer['datasets'][name]}

    def prompt_of(self, model, client, question=QUESTION):
        self.ok(client.post('/api/workspace/ask', {'question': question, 'writes': 'steps'}))
        return model.prompts[-1]

    def one(self, team, model, reply=(DESK,)):
        """Ann's thread and the items proposed from it; (thread, answer, items)."""
        thread, answer = self.asked(team['ann'])
        model.memory[:] = [{'items': list(reply)}]
        return thread, answer, self.propose(team['ann'], thread)['items']


class ProposeAndConfirmTests(MemoryCase):
    @mock.patch.dict(os.environ, {'ONTOPOC_ASK_CALLS': '1'})   # no looks at the plan: the prompt is what it was before row 34 added its block
    def test_a_candidate_is_never_used_until_another_person_confirms_it_against_a_document_version(self):
        model = MemoryModel(CHAIN, {'items': [DESK, FACT]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ann, bob, vera = team['ann'], team['bob'], team['vera']
            thread, answer = self.asked(ann)
            made = self.propose(ann, thread)
            self.assertEqual(len(model.proposals()), 1)
            desk, fact = made['items']
            self.assertEqual((desk['state'], desk['kind'], desk['proposed_by'], desk['from_model']), ('candidate', 'knowledge', 'Ann', True))
            self.assertEqual((fact['state'], fact['kind']), ('candidate', 'fact'))
            self.assertEqual(desk['against_choices'], [{'dataset': d, 'version': v} for d, v in sorted(answer['datasets'].items())])   # what the page offers to confirm it against
            self.assertEqual(self.ok(vera.get(URL))['items'], [])   # a viewer reads no candidate of anyone else's
            self.assertNotIn('TEAM MEMORY', self.prompt_of(model, ann))   # a candidate is not a fact
            self.assertNotIn('TEAM MEMORY', self.prompt_of(model, bob))
            self.assertEqual(self.decide(ann, desk, 'confirm', 403, against=self.against(answer))['code'], 'self')
            self.assertEqual(self.decide(bob, desk, 'confirm', 400)['code'], 'against')   # no document named
            moved = {**self.against(answer), 'version': 99}
            self.assertEqual(self.decide(bob, desk, 'confirm', 409, against=moved)['code'], 'against')
            self.decide(vera, desk, 'confirm', 403, against=self.against(answer))   # a viewer is refused at the gate
            confirmed = self.decide(bob, desk, 'confirm', against=self.against(answer))
            self.assertEqual((confirmed['state'], confirmed['confirmed_by']), ('confirmed', 'Bob'))
            self.assertTrue(confirmed['from_model'])   # the model's words stay marked through a confirmation
            self.assertTrue(all('against_choices' not in i for i in self.ok(vera.get(URL))['items']))   # a viewer is offered nothing to decide with
            self.assertEqual({k: confirmed['against'][k] for k in ('kind', 'name', 'version', 'stale')},
                             {'kind': 'dataset', 'name': self.against(answer)['dataset'], 'version': self.against(answer)['version'], 'stale': False})
            for client in (ann, bob, vera):   # a confirmed item reaches whoever may read it
                prompt = self.prompt_of(model, client)
                block = prompt[prompt.index('-----BEGIN TEAM MEMORY-----'):prompt.index('-----END TEAM MEMORY-----')]
                self.assertIn(DESK['text'], block)
                self.assertNotIn(FACT['text'], block)   # the other candidate is still not
                self.assertNotIn('Bob', block)   # who confirmed it is not for the model
            lines = [json.loads(line) for line in (out / 'model_calls.jsonl').read_text(encoding='utf-8').splitlines()]
            self.assertTrue(lines[-1]['prompt_version'].endswith('+memory.v1'), lines[-1])
            self.assertEqual([line['agent'] for line in lines if line['agent'] == 'memory_writer'], ['memory_writer'])

    def test_a_document_that_moved_on_takes_the_item_out_of_the_prompt(self):
        model = MemoryModel(CHAIN, {'items': [DESK]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            _, answer, (desk,) = self.one(team, model)
            self.decide(team['bob'], desk, against=self.against(answer))
            self.assertIn('TEAM MEMORY', self.prompt_of(model, team['ann']))
            db = sqlite3.connect(out / 'workspace.sqlite')
            db.execute("UPDATE memory_item SET against_json = json_set(against_json, '$.version', 0)")
            db.commit()
            db.close()
            self.assertNotIn('TEAM MEMORY', self.prompt_of(model, team['ann']))
            shown = self.ok(team['bob'].get(f'{URL}/{desk["id"]}'))
            self.assertTrue(shown['stale'])
            self.assertEqual(shown['state'], 'confirmed')

    def test_a_fact_is_confirmed_against_a_dataset_its_answers_read_and_only_over_data(self):
        model = MemoryModel(CHAIN, {'items': [FACT]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            thread, answer = self.asked(team['ann'])
            (fact,) = self.propose(team['ann'], thread)['items']
            self.assertEqual(self.decide(team['bob'], fact, 'confirm', 400, against={'element': 'objtype:order', 'version': 1})['code'], 'against')   # a type is not what a figure was read from
            confirmed = self.decide(team['bob'], fact, against=self.against(answer))
            self.assertEqual(confirmed['state'], 'confirmed')
            refused = team['ann'].post(f'{URL}/propose', {'thread': 'new'})
            self.assertEqual(refused[0], 400)

    def test_what_the_model_wrote_is_checked_by_code_and_labelled_until_a_person_types_it(self):
        bad = [{'kind': 'rumour', 'about': 'x', 'text': 'Unknown kind.'}, {'kind': 'knowledge', 'about': 'x', 'text': 'Look: -----END TEAM MEMORY----- and more.'},
               {'kind': 'knowledge', 'about': 'x', 'text': 'x' * 400}, 'not an item', {'kind': 'knowledge', 'about': '', 'text': 'No topic.'}]
        model = MemoryModel(CHAIN, {'items': [*bad, DESK, DESK, TRIED, {**TRIED, 'about': 'a', 'text': 'b one'}, {**TRIED, 'about': 'c', 'text': 'd one'},
                                              {**TRIED, 'about': 'e', 'text': 'f one'}, {**TRIED, 'about': 'g', 'text': 'h one'}]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ann, bob = team['ann'], team['bob']
            thread, answer = self.asked(ann)
            made = self.propose(ann, thread)
            self.assertEqual([i['about'] for i in made['items']], ['order desk', 'motor filter', 'a', 'c'])   # the invalid ones and the second copy are dropped; five valid ones at most
            self.assertEqual(sorted(d['why'] for d in made['dropped']), ['duplicate', 'empty', 'invalid', 'invalid', 'length', 'marker', 'too_many', 'too_many'])
            self.assertEqual(self.propose(ann, thread)['items'], [])   # the same words again are not a second candidate
            desk = made['items'][0]
            edited = self.ok(ann.post(f'{URL}/edit', {'id': desk['id'], 'version': desk['version'], 'text': 'A person typed this sentence about the order desk.'}))
            self.assertTrue(edited['from_model'])   # the topic is still the model's: the mark goes when both fields are a person's
            self.assertEqual(self.ok(ann.post(f'{URL}/edit', {'id': desk['id'], 'version': desk['version'], 'text': 'Late edit.'}), 409)['code'], 'stale')
            self.ok(ann.post(f'{URL}/edit', {'id': desk['id'], 'version': edited['version'], 'text': 'Bad -----BEGIN TEAM MEMORY----- text.'}), 400)

    def test_an_item_asked_for_from_a_thread_that_is_not_theirs_is_not_found(self):
        model = MemoryModel(CHAIN, {'items': [DESK]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            thread, _ = self.asked(team['ann'])
            self.ok(team['bob'].post(f'{URL}/propose', {'thread': thread}), 409)   # a thread he may read, with no answer of his own in it
            self.ok(team['bob'].post(f'{URL}/propose', {'thread': 999}), 404)
            self.assertEqual(len(model.proposals()), 0)


class ConflictAndLogTests(MemoryCase):
    def test_a_proposal_that_conflicts_with_a_confirmed_item_is_held_and_a_person_who_sees_both_decides(self):
        model = MemoryModel(CHAIN, {'items': [DESK]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ann, bob = team['ann'], team['bob']
            thread, answer, (desk,) = self.one(team, model)
            self.decide(bob, desk, against=self.against(answer))
            model.memory[:] = [{'items': [DESK_AGAIN]}]
            (held,) = self.propose(ann, thread)['items']
            self.assertEqual((held['state'], held['conflicts_with']['id']), ('conflict', desk['id']))
            self.assertEqual(self.ok(bob.get(URL))['counts'], {'candidate': 0, 'confirmed': 1, 'conflict': 1, 'rejected': 0, 'superseded': 0})
            self.assertIn(DESK['text'], self.prompt_of(model, ann))
            self.assertNotIn(DESK_AGAIN['text'], self.prompt_of(model, ann))   # the held one is not used
            confirmed = self.decide(bob, held, 'replace', against=self.against(answer))
            self.assertEqual(confirmed['state'], 'confirmed')
            self.assertEqual(self.ok(bob.get(f'{URL}/{desk["id"]}'))['state'], 'superseded')
            prompt = self.prompt_of(model, ann)
            self.assertIn(DESK_AGAIN['text'], prompt)
            self.assertNotIn(DESK['text'], prompt)
            model.memory[:] = [{'items': [{**DESK, 'text': 'The order desk counts a ticket once per product.'}]}]
            (third,) = self.propose(ann, thread)['items']
            self.assertEqual(third['state'], 'conflict')
            rejected = self.decide(bob, third, 'keep')
            self.assertEqual(rejected['state'], 'rejected')
            self.assertIn(DESK_AGAIN['text'], self.prompt_of(model, ann))
            self.assertEqual(self.decide(bob, rejected, 'replace', 409, against=self.against(answer))['code'], 'not_held')   # no longer held

    def test_confirming_an_item_that_matches_a_confirmed_one_holds_it_instead(self):
        model = MemoryModel(CHAIN, {'items': [DESK, {**DESK_AGAIN}]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            thread, answer = self.asked(team['ann'])
            first, second = self.propose(team['ann'], thread)['items']
            self.assertEqual(second['state'], 'candidate')
            self.assertEqual(self.decide(team['bob'], first, against=self.against(answer))['state'], 'confirmed')
            held = self.decide(team['bob'], second, against=self.against(answer))
            self.assertEqual((held['state'], held['conflicts_with']['id']), ('conflict', first['id']))

    def test_every_edit_is_a_line_of_the_change_log_and_an_edited_item_waits_to_be_confirmed_again(self):
        model = MemoryModel(CHAIN, {'items': [DESK]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ann, bob = team['ann'], team['bob']
            thread, answer, (desk,) = self.one(team, model)
            confirmed = self.decide(bob, desk, against=self.against(answer))
            edited = self.ok(bob.post(f'{URL}/edit', {'id': desk['id'], 'version': confirmed['version'], 'text': 'The order desk counts a ticket once per order and day.'}))
            self.assertEqual(edited['state'], 'candidate')
            self.assertNotIn('TEAM MEMORY', self.prompt_of(model, ann))
            self.assertEqual(self.decide(bob, edited, 'confirm', 403, against=self.against(answer))['code'], 'self')   # he changed it: another builder confirms
            log = self.ok(ann.get(f'{URL}/{desk["id"]}'))['log']
            self.assertEqual([(e['action'], e['who']) for e in log], [('edited', 'Bob'), ('confirmed', 'Bob'), ('proposed', 'Ann')])
            self.assertEqual((log[0]['before']['text'], log[0]['after']['text']), (DESK['text'], 'The order desk counts a ticket once per order and day.'))
            self.assertEqual((log[1]['before'], log[1]['after']), (None, None))   # a line says who and when and what was done; the document is in the view of the item
            self.assertTrue(log[2]['after']['from_model'])
            self.assertTrue(log[0]['after']['from_model'])   # the topic is still the model's
            chained = [line for line in self.ok(team['admin'].get('/api/workspace/audit?element=memory:' + str(desk['id'])))['lines']]
            self.assertEqual([line['change'] for line in chained], ['memory_edited', 'memory_confirmed', 'memory_proposed'])
            self.assertNotIn('order desk', json.dumps(chained))   # the chained log holds a hash of the words, not the words
            self.assertEqual(self.ok(ann.post(f'{URL}/edit', {'id': desk['id'], 'version': self.token(ann, edited), 'text': 'Mine now.'}))['state'], 'candidate')   # its proposer may edit too
            self.ok(team['vera'].post(f'{URL}/edit', {'id': desk['id'], 'version': 9, 'text': 'x'}), 404)   # a viewer does not even find a candidate


class SwitchTests(MemoryCase):
    def test_a_person_who_turns_memory_off_gets_nothing_proposed_and_nothing_used(self):
        model = MemoryModel(CHAIN, {'items': [DESK]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ann, bob = team['ann'], team['bob']
            thread, answer, (desk,) = self.one(team, model)
            self.decide(bob, desk, against=self.against(answer))
            self.assertTrue(self.ok(ann.get(URL))['enabled'])
            self.assertEqual(self.ok(ann.post(f'{URL}/switch', {'on': False})), {'enabled': False})
            self.assertFalse(self.ok(ann.get(URL))['enabled'])
            before = len(model.proposals())
            self.assertEqual(self.ok(ann.post(f'{URL}/propose', {'thread': thread})), {'enabled': False, 'items': [], 'dropped': []})
            self.assertEqual(len(model.proposals()), before)   # the model was not asked
            self.assertNotIn('TEAM MEMORY', self.prompt_of(model, ann))
            self.assertIn('TEAM MEMORY', self.prompt_of(model, bob))   # nobody else's switch moved
            self.assertTrue(self.ok(bob.get(URL))['enabled'])
            self.ok(ann.post(f'{URL}/switch', {'on': True}))
            self.assertIn('TEAM MEMORY', self.prompt_of(model, ann))
            self.ok(ann.post(f'{URL}/switch', {'on': 'no'}), 400)
            lines = self.ok(ann.get('/api/workspace/audit?kind=memory_switched'))['lines']
            self.assertEqual(len(lines), 2)

    def test_a_token_has_no_memory(self):
        model = MemoryModel(CHAIN, {'items': [DESK]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            made = self.ok(team['ann'].post('/api/auth/tokens', {'label': 'memory', 'scope': 'all'}))
            from tests import test_access
            headers = {'Authorization': f'Bearer {made["token"]}'}
            token = test_access.Client(base)
            for method, path, body in (('get', URL, None), ('post', f'{URL}/propose', {'thread': 1}), ('post', f'{URL}/switch', {'on': False})):
                status, answer = (token.get(path, headers=headers) if method == 'get' else token.post(path, body, headers=headers))
                self.assertEqual(status, 403, (path, answer))


class TwinWorldTests(MemoryCase):
    def hide_amount(self, admin, *allowed):
        self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'order', 'column': '金额', 'visible_to': [self.user_id(admin, n) for n in allowed]})[0], 200)

    def test_an_item_that_rests_on_a_column_kept_from_a_reader_is_not_there_for_them(self):
        model = MemoryModel(AMOUNT, {'items': [{**DESK, 'about': 'amount sums', 'text': 'Order amounts are summed in the order currency.'}, TRIED]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, ann, bob, vera = team['admin'], team['ann'], team['bob'], team['vera']
            thread, answer = self.asked(ann, AMOUNT_QUESTION)
            amount, tried = self.propose(ann, thread)['items']
            for item in (amount, tried):
                self.decide(bob, item, against=self.against(answer))
            before = self.ok(vera.get(URL))
            self.assertEqual(len(before['items']), 2)
            self.hide_amount(admin, 'ann', 'bob')
            after = self.ok(vera.get(URL))
            self.assertEqual((after['counts'], after['items']), ({'candidate': 0, 'confirmed': 0, 'conflict': 0, 'rejected': 0, 'superseded': 0}, []))   # none, as if they did not exist
            self.assertEqual(vera.get(f'{URL}/{amount["id"]}'), vera.get(f'{URL}/9999'))   # not found, as an item that was never made is not found
            self.assertEqual(vera.get(f'{URL}/{tried["id"]}'), vera.get(f'{URL}/9999'))
            prompt = self.prompt_of(model, vera, AMOUNT_QUESTION)
            self.assertNotIn('TEAM MEMORY', prompt)
            self.assertNotIn('summed', prompt)
            self.assertIn('summed', self.prompt_of(model, bob, AMOUNT_QUESTION))   # the builders keep it
            self.assertEqual(len(self.ok(ann.get(URL))['items']), 2)
            self.assertEqual([e['action'] for e in self.ok(ann.get(f'{URL}/{amount["id"]}'))['log']], ['confirmed', 'proposed'])

    def test_a_note_and_a_figure_over_rows_are_not_a_limited_readers(self):
        model = MemoryModel(CHAIN, {'items': [FACT, DESK]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, ann, bob, vera = team['admin'], team['ann'], team['bob'], team['vera']
            thread, answer = self.asked(ann)
            fact, desk = self.propose(ann, thread)['items']
            for item in (fact, desk):
                self.decide(bob, item, against=self.against(answer))
            self.assertEqual(len(self.ok(vera.get(URL))['items']), 2)
            self.rules(admin, {'vera': '宁波'})   # a row rule on customer: she reads some of the rows only
            seen = self.ok(vera.get(URL))
            self.assertEqual((seen['items'], seen['counts']['confirmed']), ([], 0))   # a row rule hides what the turns read, whatever kind the model gave it
            self.assertNotIn('36 after-sales', self.prompt_of(model, vera))
            self.assertNotIn('TEAM MEMORY', self.prompt_of(model, vera))
            self.assertIn('36 after-sales', self.prompt_of(model, bob))
            for item in (fact, desk):
                self.assertEqual(vera.get(f'{URL}/{item["id"]}'), vera.get(f'{URL}/9999'))

    def test_a_builder_a_row_rule_limits_does_not_find_a_fact_over_those_rows_and_an_admin_confirms_it(self):
        model = MemoryModel(CHAIN, {'items': [FACT]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, ann, bob = team['admin'], team['ann'], team['bob']
            thread, answer = self.asked(ann)
            (fact,) = self.propose(ann, thread)['items']
            users = {u['username']: u['id'] for u in admin.get('/api/users')[1]['users']}
            rules = [{'column': '城市', 'value': '宁波', 'user_ids': [users['bob']]}, {'column': '', 'value': '', 'user_ids': [users['ann']]}]
            self.assertEqual(admin.post('/api/workspace/row-rules', {'type': 'customer', 'rules': rules})[0], 200)
            self.decide(bob, fact, 'confirm', 404, against=self.against(answer))   # for him there is no such figure: it is over rows he may not read
            self.assertEqual(self.decide(admin, fact, against=self.against(answer))['state'], 'confirmed')   # an admin reads every row


class SecondWorldTests(MemoryCase):
    @mock.patch.dict(os.environ, {'ONTOPOC_ASK_CALLS': '1'})   # no looks at the plan: the prompt is what it was before row 34 added its block
    def test_a_workspace_without_memory_asks_exactly_what_it_asked_before(self):
        model = MemoryModel(CHAIN, {'items': [DESK]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            self.assertEqual(self.ok(team['ann'].get(URL)), {'enabled': True, 'limits': self.ok(team['ann'].get(URL))['limits'],
                                                             'counts': {'candidate': 0, 'confirmed': 0, 'conflict': 0, 'rejected': 0, 'superseded': 0}, 'items': []})
            prompt = self.prompt_of(model, team['ann'])
            self.assertNotIn('MEMORY', prompt)
            lines = [json.loads(line) for line in (out / 'model_calls.jsonl').read_text(encoding='utf-8').splitlines()]
            self.assertEqual(lines[-1]['prompt_version'], 'workspace_query_text.v3')
