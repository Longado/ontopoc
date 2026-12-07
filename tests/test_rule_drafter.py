"""The rule drafter (C4, agent rule_drafter): a model drafts rule items for clauses of a confirmed document, in the catalogue's forms; code checks every
draft through the validator rule_items.propose uses, field by field; a person confirms.

Walked on the invented dosing-pump controller (tests/fixtures/dosing), with a fake model whose replies are written here or recorded in
drafter-replies-v1.json (invented: they prove the mechanics only, not how well a real model drafts).

- A quote that is not word for word in the clause is dropped and listed; a term not in the vocabulary is refused with up to 3 near matches; a threshold
  written into a term name is refused; a sentence that fits no form becomes a question in the question queue, never an invented form.
- Items land at level drafted, put forward by the person who pressed the button, with the agent, the model and the prompt version on the item.
- Identical drafts from two runs earn no level (only a "look here first" flag); a re-draft never overwrites a person's edit or a confirmed item.
- At most 3 model calls in one action; what the model is sent holds no data row and no column marked not to be sent."""
import importlib.util
import json
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import quote as url_quote

from ontology_poc_generator import access
from ontology_poc_generator.agent_harness import AGENTS
from ontology_poc_generator.recognition import ModelCompletion
from tests.test_rule_items import FIXTURE, ITEMS, ITEMS_URL, STATES, DosingCase, entry
from tests.test_question_queue import URL as QUEUE_URL

DRAFT_URL = ITEMS_URL + '/draft'
EN = {'Accept-Language': 'en'}
ROOT = Path(__file__).resolve().parents[1]
RECORDED = FIXTURE / 'drafter-replies-v1.json'


def as_drafted(clause: str, **changes) -> dict:
    """The hand-written item of a clause as the model would write it: references and links name clauses ("R4.1"), not ids."""
    e = entry(clause)
    item = {k: v for k, v in e.items() if k in ('clause', 'quote', 'kind', 'start', 'when', 'then', 'links')}
    text = json.dumps(item).replace('"@R', '"R')
    return {**json.loads(text), **changes}


class Drafter:
    """A fake model: for each clause it is asked about, the items written for it in `by_clause`. Every request is kept, as sent."""
    model = 'fake-drafter-1'

    def __init__(self, by_clause=None):
        self.by_clause = by_clause or {}
        self.requests, self.systems = [], []

    @property
    def calls(self) -> int:
        return len(self.requests)

    def complete_json(self, *, system_prompt, user_prompt, **_):
        request = json.loads(user_prompt)
        self.requests.append(request)
        self.systems.append(system_prompt)
        items = [it for c in request.get('clauses', []) for it in self.by_clause.get(c['id'], [])]
        return ModelCompletion(provider='fake', model=self.model, content=json.dumps({'items': items}))


def started(test: DosingCase, by_clause=None) -> Drafter:
    """The dosing workspace on a service whose model is a fake drafter."""
    model = Drafter(by_clause)
    with mock.patch('tests.test_rule_items.NoModel', lambda: model):
        DosingCase.start(test)
    return model


class Case(DosingCase):
    def begin(self, by_clause=None) -> Drafter:
        self.drafter = started(self, by_clause)
        return self.drafter

    def draft(self, clauses, who=None, status=200, headers=None, **more):
        body = {'document': self.doc['id'], **({'clause': clauses} if isinstance(clauses, str) else {'clauses': clauses}), 'vocabulary': 'term', 'states': STATES, **more}
        return self.ok((who or self.ann).post(DRAFT_URL, body, headers=headers), status)

    def listed(self, who=None):
        return self.ok((who or self.bob).get(f'{ITEMS_URL}?document={url_quote(self.doc["id"], safe="")}'))['items']


class CheckedFieldByFieldTests(Case):
    def test_a_quote_not_in_the_clause_is_dropped_and_listed(self):
        said = 'When start_cmd goes from 0 to 1 while the pump waits in Standby'
        self.begin({'R1.1': [as_drafted('R1.1', quote=said)]})
        body = self.draft('R1.1', headers=EN)
        self.assertEqual(body['drafted'], [])
        self.assertEqual([(d['clause'], d['said'], d['quotes_model']) for d in body['dropped']], [('R1.1', said, True)])
        self.assertIn('word for word', body['dropped'][0]['reason'])
        self.assertEqual(self.listed(), [])   # nothing was kept

    def test_a_threshold_in_a_term_name_is_refused_and_an_unknown_term_comes_with_near_matches(self):
        hidden = as_drafted('R3.2', when={'all': [{'form': 'value', 'term': 'tank_level_below_15', 'equals': '1'}]})
        unknown = as_drafted('R2.3', when={'all': [{'form': 'value', 'term': 'dose_mod', 'equals': '6'}]})
        self.begin({'R3.2': [hidden], 'R2.3': [unknown]})
        body = self.draft(['R2.3', 'R3.2'], headers=EN)
        refused = {r['clause']: r for r in body['refused']}
        self.assertEqual(sorted(refused), ['R2.3', 'R3.2'])
        self.assertIn('threshold written into the term name', refused['R3.2']['reason'])
        self.assertEqual(refused['R2.3']['near'][0], 'dose_mode')
        self.assertLessEqual(len(refused['R2.3']['near']), 3)
        self.assertTrue(all(r['quotes_model'] for r in body['refused']))
        self.assertEqual((body['drafted'], self.listed()), ([], []))

    def test_an_unknown_form_becomes_a_question_in_the_queue_never_a_form(self):
        self.begin({'R12.2': [as_drafted('R12.2')]})   # the hand-written R12.2 uses "hysteresis", which the catalogue does not hold
        body = self.draft('R12.2', headers=EN)
        self.assertEqual(len(body['questions']), 1)
        item = self.read(body['questions'][0]['item'])
        self.assertEqual((item['when'], item['then'], item['forms']), (None, None, []))
        self.assertEqual([q['kind'] for q in item['questions']], ['no_form'])
        queue = self.ok(self.bob.get(QUEUE_URL, headers=EN))
        asked = [q for q in queue['questions'] if q['source'] == 'no_form']
        self.assertEqual([(q['clauses'], q['items']) for q in asked], [(['R12.2'], [item['id']])])
        self.assertIn('fits no form', asked[0]['statement']['en'])
        self.assertTrue(asked[0]['statement']['zh'])
        self.assertIn('no_form', queue['sources'])


class LevelsAndRedraftTests(Case):
    def test_identical_drafts_from_two_runs_earn_no_level(self):
        self.begin({'R1.1': [as_drafted('R1.1')]})
        first = self.draft('R1.1')['drafted'][0]
        second = self.draft('R1.1', who=self.carl)['drafted'][0]
        self.assertNotEqual(first['id'], second['id'])   # added alongside, never written over
        a, b = self.read(first['id']), self.read(second['id'])
        self.assertEqual((a['level']['level'], b['level']['level']), ('drafted', 'drafted'))
        self.assertEqual((a['look_here_first'], b['look_here_first']), ([second['id']], [first['id']]))

    def test_a_redraft_never_overwrites_a_persons_edit_or_a_confirmed_item(self):
        self.begin({'R3.1': [as_drafted('R3.1')]})
        drafted = self.draft('R3.1')['drafted'][0]
        edited = {'all': [{'form': 'threshold', 'term': 'tank_level', 'op': 'lt', 'value': 12, 'unit': '%'}]}
        suffix = drafted['id'].rpartition('-')[2]
        mine = self.propose('R3.1', who=self.bob, suffix=suffix, when=edited)   # bob edits the draft: it is his now
        self.assertEqual((mine['id'], mine['proposed_by'], mine.get('drafted')), (drafted['id'], 'Bob', None))
        again = self.draft('R3.1', who=self.carl)
        self.assertEqual(self.read(drafted['id'])['when'], edited)   # bob's edit stands
        self.assertNotEqual(again['drafted'][0]['id'], drafted['id'])   # the model's reading is added alongside
        self.drafter.by_clause['R3.1'] = [as_drafted('R3.1', when=edited)]
        covered = self.draft('R3.1', who=self.carl)
        self.assertEqual((covered['drafted'], [c['by'] for c in covered['covered']]), ([], [drafted['id']]))   # what bob wrote already says it
        self.propose('R2.1')
        self.confirm('R2.1')
        before = self.read(self.ids['R2.1'])
        self.drafter.by_clause['R2.1'] = [as_drafted('R2.1')]
        body = self.draft('R2.1', who=self.carl)
        self.assertEqual((body['drafted'], [c['by'] for c in body['covered']]), ([], [self.ids['R2.1']]))
        self.assertEqual(self.read(self.ids['R2.1']), before)   # the confirmed item is untouched


class LimitsTests(Case):
    def test_a_fourth_call_in_one_action_is_refused(self):
        from ontology_poc_generator import rule_drafter
        model = self.begin({c: [as_drafted(c)] for c in ('R1.1', 'R1.2', 'R2.1', 'R2.2')})
        with mock.patch.object(rule_drafter, 'CLAUSES_PER_CALL', 1):
            said = self.draft(['R1.1', 'R1.2', 'R2.1', 'R2.2'], status=400, headers=EN)
            self.assertIn('3 model calls', said['error'])
            self.assertEqual(model.calls, 0)   # refused before any call
            body = self.draft(['R1.1', 'R1.2', 'R2.1'])
        self.assertEqual((model.calls, body['calls'], body['max_calls']), (3, 3, 3))
        calls = rule_drafter.Calls()
        for _ in range(3):
            calls.spend()
        with self.assertRaises(rule_drafter.DraftRefused):
            calls.spend()

    def test_columns_marked_not_to_send_are_absent_from_the_request_and_no_row_is_sent(self):
        model = self.begin({'R1.1': [as_drafted('R1.1')]})
        self.draft('R1.1')
        sent = json.dumps(model.requests[0], ensure_ascii=False)
        self.assertIn('Measured flow', sent)   # the vocabulary's description column, when it may be sent
        for column in ('description', 'unit'):
            self.ok(self.ann.post('/api/workspace/types/privacy', {'id': 'term', 'column': column, 'hide_values': True}))
        self.draft('R1.2')
        request = model.requests[1]
        sent = json.dumps(request, ensure_ascii=False)
        for word in ('Measured flow', 'The dose mode selected by the operator'):
            self.assertNotIn(word, sent)
        self.assertNotIn('L/h', json.dumps(request['vocabulary']))   # the clause itself says "5 L/h": only the vocabulary's unit column is held back
        self.assertTrue(all('description' not in t and 'unit' not in t for t in request['vocabulary']))
        self.assertTrue(any(t['term'] == 'flow_rate' for t in request['vocabulary']))
        rows = (FIXTURE / 'pump-states.csv').read_text(encoding='utf-8').splitlines()
        self.assertNotIn('state_id', sent)   # the state map's own data rows are not sent: only its state names
        self.assertNotIn(rows[1].split(',')[-1], sent)
        self.assertEqual([c['id'] for c in request['clauses']], ['R1.2'])
        self.assertNotIn('R1.1 When', sent)   # only the clauses asked

    def test_the_model_and_prompt_version_are_recorded_on_the_item(self):
        self.begin({'R1.1': [as_drafted('R1.1')]})
        item = self.draft('R1.1')['drafted'][0]
        self.assertEqual(item['drafted'], {'agent': 'rule_drafter', 'model': 'fake-drafter-1', 'prompt_version': 'rule_drafter.v1', 'by': 'Ann'})
        self.assertEqual((item['proposed_by'], item['state'], item['level']['level']), ('Ann', 'checked', 'drafted'))
        self.ok(self.ann.post(ITEMS_URL + '/confirm', {'id': item['id'], 'version': item['version'], 'answered': []}), 403)   # who pressed the button put it forward
        logged = [json.loads(line) for line in (self.out / 'model_calls.jsonl').read_text(encoding='utf-8').splitlines()]
        self.assertEqual([(r['agent'], r['prompt_version'], r['model'], r['outcome']) for r in logged], [('rule_drafter', 'rule_drafter.v1', 'fake-drafter-1', 'ok')])


class RegisteredTests(unittest.TestCase):
    def test_the_agent_the_route_and_the_prompt_are_registered(self):
        from ontology_poc_generator import rule_drafter
        self.assertEqual(AGENTS['rule_drafter'], '规则起草员')
        self.assertEqual((rule_drafter.PROMPT_VERSION, rule_drafter.MAX_CALLS), ('rule_drafter.v1', 3))
        self.assertEqual(access.route_role('POST', DRAFT_URL), 'builder')
        self.assertIn(DRAFT_URL, access.PERSON_ONLY_POSTS)
        self.assertFalse(access.token_allows('POST', DRAFT_URL))
        agents = (ROOT / 'docs' / 'AGENTS.md').read_text(encoding='utf-8')
        self.assertIn('`rule_drafter`', agents)
        self.assertIn('rule_drafter.v1', agents)


def scorer():
    spec = importlib.util.spec_from_file_location('score_rule_drafter', ROOT / 'scripts' / 'score_rule_drafter.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ScorerTests(unittest.TestCase):
    def test_the_scorer_runs_on_the_recorded_replies_and_reports_each_clause(self):
        module = scorer()
        report = module.score(module.Recorded(RECORDED))
        by = {c['clause']: c for c in report['clauses']}
        self.assertEqual(sorted(by), sorted(e['clause'] for e in ITEMS))
        self.assertEqual((by['R1.1']['matched'], by['R1.1']['extra'], by['R1.1']['missing']), (1, 0, 0))
        self.assertEqual(by['R12.2']['matched'], 1)   # a question, as the hand-written item is
        self.assertEqual(by['R7.1']['missing'], 1)   # the recording wrote nothing for it
        self.assertEqual(by['R2.1']['extra'], 1)   # the recording added an item the hand-written set does not have
        self.assertGreaterEqual(by['R3.2']['refused'], 1)   # a threshold written into a term name
        self.assertGreaterEqual(by['R4.2']['dropped'], 1)   # a quote not word for word
        self.assertEqual(report['calls'], 3)
        self.assertEqual(report['totals']['expected'], len(ITEMS))
        self.assertEqual(report['model'], 'recorded')


if __name__ == '__main__':
    unittest.main()
