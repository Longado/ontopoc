"""The case drafter (C5a, agent case_drafter): a model drafts test cases from the clauses of a confirmed document; code checks every field, every citation and
where every expected value comes from; the case check runs on the set at once; a person rules on what it leaves open.

Walked on the invented dosing-pump controller (tests/fixtures/dosing), with a fake model whose replies are written here (invented: they prove the mechanics
only, not how well a real model drafts).

- A term or a state outside the vocabulary is refused with up to 3 near matches; a reply of the wrong shape or the wrong types is refused with a reason, never
  a crash.
- Every cited source must exist (a clause of the document, a term of the vocabulary), and a cited clause must name one of the case's terms exactly (D25): a
  citation that fails is an error on the case.
- Every expected value is labelled rule, evidence or default by the case check, beside the model's own claim; the default count heads the set, grouped by
  value ("within 500 ms x 3").
- The set is stored as a model-drafted dataset version in the plain grammar, the case check runs on it at once, and its errors and omissions go to the
  question queue (source case_check). Nothing drafted is confirmed; the model and the prompt version are recorded.
- At most 3 model calls in one action; what the model is sent holds no data row and no column marked not to be sent.
- Uncovered clauses are worked out by code from the clause list; when the model claims otherwise, both are shown."""
import importlib
import importlib.util
import json
import re
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import quote as url_quote

from ontology_poc_generator import access
from ontology_poc_generator.agent_harness import AGENTS
from ontology_poc_generator.recognition import ModelCompletion
from tests.test_case_check import NO_FORM, RECORDS_TEXT
from tests.test_question_queue import URL as QUEUE_URL
from tests.test_rule_items import FIXTURE, ITEMS, STATES, DosingCase, part

DRAFT_URL = '/api/workspace/case-sets/draft'
SETS_URL = '/api/workspace/case-sets'
EN = {'Accept-Language': 'en'}
ROOT = Path(__file__).resolve().parents[1]
RECORDED = FIXTURE / 'case-drafter-replies-v1.json'


def drafter():
    """The module, imported when a test needs it (so that each test fails on its own before the module exists)."""
    return importlib.import_module('ontology_poc_generator.case_drafter')


def step(term, value, sources, **more) -> dict:
    return {'term': term, 'value': value, 'sources': sources, **more}


def edge(term, before, after, sources) -> dict:
    return {'term': term, 'from': before, 'value': after, 'sources': sources}


def expect(term, value, comes_from='clause', sources=None, within=None) -> dict:
    out = {'term': term, 'value': value, 'comes_from': comes_from, 'sources': sources or []}
    if within:
        out['within'] = within
    return out


def case(purpose, clauses, method, steps, expected, **more) -> dict:
    return {'purpose': purpose, 'clauses': clauses, 'method': method, 'steps': steps, 'expected': expected, **more}


START = [step('pump_state', 'Standby', ['R1.1', 'pump_state']), edge('start_cmd', '0', '1', ['R1.1', 'start_cmd'])]
R11_POSITIVE = case('Start edge in Standby enters Priming', ['R1.1'], 'state_transition', START, [expect('pump_state', 'Priming', 'clause', ['R1.1'])])
R11_NEGATIVE = case('Start edge outside Standby leaves the pump Off', ['R1.1'], 'decision_table',
                    [step('pump_state', 'Off', ['R1.1', 'pump_state']), edge('start_cmd', '0', '1', ['R1.1', 'start_cmd'])],
                    [expect('pump_state', 'Off', 'observed', ['R1.1'])])
SLOW = {'value': 500, 'unit': 'ms', 'comes_from': 'clause'}   # no rule gives 500 ms and no passed run with this trigger was timed: a default, claimed as the clause's


def slow(purpose, more_steps=()) -> dict:
    return case(purpose, ['R1.1'], 'boundary', START + list(more_steps), [expect('pump_state', 'Priming', 'clause', ['R1.1'], within=SLOW)])


class CaseModel:
    """A fake model: for each call, the cases written here for the clauses it is asked about (by the first clause each verifies), and a coverage report that
    claims everything asked is covered unless `report` says otherwise. Every request is kept, as sent. `raw`: answer these words, whatever is asked."""
    model = 'fake-case-drafter'

    def __init__(self, by_clause=None, report=None, raw=None):
        self.by_clause, self.report, self.raw = by_clause or {}, report, raw
        self.requests, self.systems = [], []

    @property
    def calls(self) -> int:
        return len(self.requests)

    def complete_json(self, *, system_prompt, user_prompt, **_):
        request = json.loads(user_prompt)
        self.requests.append(request)
        self.systems.append(system_prompt)
        if self.raw is not None:
            return ModelCompletion(provider='fake', model=self.model, content=self.raw)
        asked = [c['id'] for c in request.get('clauses', [])]
        cases = [c for a in asked for c in self.by_clause.get(a, [])]
        report = self.report if self.report is not None else {'covered': asked, 'uncovered': [], 'contradictions': [], 'decisions': [], 'not_automatable': []}
        content = json.dumps({'covering': {'clauses': asked, 'cannot_read': []}, 'cases': cases, 'report': report})
        return ModelCompletion(provider='fake', model=self.model, content=content)


class Case(DosingCase):
    """The dosing workspace on a service whose model is a fake case drafter: every rule item proposed by ann and confirmed by bob (R12.2, which fits no
    form, stays a question), and the executed records uploaded as a dataset."""

    def begin(self, by_clause=None, report=None, raw=None, items=True) -> CaseModel:
        self.model_ = CaseModel(by_clause, report, raw)
        with mock.patch('tests.test_rule_items.NoModel', lambda: self.model_):
            DosingCase.start(self)
        if items:
            for e in ITEMS:
                self.propose(e['clause'])
                if e['clause'] != NO_FORM:
                    self.confirm(e['clause'])
        self.ok(self.ann.post('/api/workspace/datasets/upload', {'files': [part('executed-records.csv', RECORDS_TEXT)]}))
        return self.model_

    def draft(self, clauses=None, who=None, status=200, headers=None, **more) -> dict:
        body = {'document': self.doc['id'], 'records': 'executed-records', **({'clauses': clauses} if clauses is not None else {}), **more}
        return self.ok((who or self.ann).post(DRAFT_URL, body, headers=headers), status)

    def latest_set(self, who=None, status=200, headers=None) -> dict:
        return self.ok((who or self.bob).get(f'{SETS_URL}?document={url_quote(self.doc["id"], safe="")}', headers=headers), status)


def by_purpose(made: dict, purpose: str) -> dict:
    return next(c for c in made['cases'] if c['purpose'] == purpose)


class VocabularyTests(Case):
    def test_an_out_of_vocabulary_term_or_state_is_refused_with_near_matches(self):
        typo = case('Tank level just under the refill line opens the valve', ['R1.1'], 'boundary',
                    [step('tank_levl', '14', ['R1.1'])], [expect('inlet_valve_cmd', '1', 'clause', ['R1.1'])])
        state = case('Start edge from a misspelt state', ['R1.1'], 'state_transition',
                     [step('pump_state', 'Standbye', ['R1.1']), edge('start_cmd', '0', '1', ['R1.1'])], [expect('pump_state', 'Priming', 'clause', ['R1.1'])])
        self.begin({'R1.1': [R11_POSITIVE, typo, state]})
        made = self.draft(['R1.1'], headers=EN)['set']
        self.assertEqual([c['purpose'] for c in made['cases']], [R11_POSITIVE['purpose']])   # only the case in the vocabulary is kept
        refused = made['refused']
        self.assertEqual(len(refused), 2, refused)
        self.assertIn('"tank_levl" is not in the vocabulary', refused[0]['reason'])
        self.assertEqual(refused[0]['near'][0], 'tank_level')
        self.assertLessEqual(len(refused[0]['near']), 3)
        self.assertIn('Standbye', refused[1]['reason'])
        self.assertIn('Standby', refused[1]['near'])
        self.assertTrue(all(r['quotes_model'] for r in refused))


class CitationTests(Case):
    def test_a_citation_to_a_clause_that_does_not_name_the_cases_terms_is_an_error(self):
        """R2.1 says "dose modes" and "the pump run command", never dose_mode or pump_run_cmd: by exact name (D25) it names none of the case's terms."""
        r21 = case('Dose mode 5 stops the pump', ['R2.1'], 'equivalence_class', [step('dose_mode', '5', ['R2.1', 'dose_mode'])],
                   [expect('pump_run_cmd', '0', 'clause', ['R2.1'])])
        nowhere = case('A start edge cited to a clause that does not exist', ['R1.1'], 'state_transition',
                       [step('pump_state', 'Standby', ['R99.9']), edge('start_cmd', '0', '1', ['R1.1', 'start_cmd'])], [expect('pump_state', 'Priming', 'clause', ['R1.1'])])
        self.begin({'R1.1': [R11_POSITIVE, nowhere], 'R2.1': [r21]})
        made = self.draft(['R1.1', 'R2.1'], headers=EN)['set']
        self.assertEqual(by_purpose(made, R11_POSITIVE['purpose'])['errors'], [])   # R1.1 names start_cmd and Standby (pump_state): it stands
        said = [e['says'] for e in by_purpose(made, r21['purpose'])['errors']]
        self.assertEqual(said, ['cited source R2.1 doesn\'t mention dose_mode, pump_run_cmd'])
        said = [e['says'] for e in by_purpose(made, nowhere['purpose'])['errors']]
        self.assertEqual(len(said), 1, said)
        self.assertIn('R99.9', said[0])
        self.assertEqual(made['citation_failures'], 2)
        self.assertEqual(made, self.latest_set(headers=EN)['set'])   # stored as returned


class DefaultTests(Case):
    def test_the_default_count_heads_the_set_and_groups_by_value(self):
        cases = [slow('Priming within 500 ms of the start edge'), slow('Priming within 500 ms in dose mode 2', [step('dose_mode', '2', ['dose_mode'])]),
                 slow('Priming within 500 ms with the tank half full', [step('tank_level', '50', ['tank_level'])]), R11_POSITIVE]
        self.begin({'R1.1': cases})
        made = self.draft(['R1.1'], headers=EN)['set']
        self.assertEqual(list(made)[0], 'defaults')   # the default count comes first
        self.assertEqual(made['defaults']['count'], 3)
        self.assertEqual(made['defaults']['by_value'][0], {'value': 'within 500 ms', 'count': 3})
        cell = by_purpose(made, 'Priming within 500 ms of the start edge')['expected'][0]
        self.assertEqual((cell['cell'], cell['label'], cell['claimed'], cell['differs']), ('pump_state=Priming within 500 ms', 'default', 'rule', True))
        plain_cell = by_purpose(made, R11_POSITIVE['purpose'])['expected'][0]
        self.assertEqual((plain_cell['label'], plain_cell['by'], plain_cell['differs']), ('rule', ['R1.1'], False))


class LevelTests(Case):
    def test_nothing_drafted_is_confirmed_and_the_model_and_prompt_are_recorded(self):
        self.begin({'R1.1': [R11_POSITIVE, R11_NEGATIVE]})
        made = self.draft(['R1.1'])['set']
        self.assertEqual(made['level'], 'drafted')
        self.assertEqual({c['level'] for c in made['cases']}, {'drafted'})
        self.assertEqual(set(re.findall(r'"level": "([a-z_]+)"', json.dumps({k: v for k, v in made.items() if k != 'check'}))), {'drafted'})   # no level of the set is confirmed
        self.assertEqual((made['model'], made['prompt_version'], made['by']), ('fake-case-drafter', 'case_drafter.v1', 'Ann'))
        dataset = self.ok(self.bob.get(f'/api/workspace/datasets/{made["dataset"]}'))
        self.assertEqual(dataset['origin'], 'case_drafter:case_drafter.v1:fake-case-drafter')   # on the dataset version itself
        self.assertEqual(dataset['version'], made['dataset_version'])
        logged = [json.loads(line) for line in (self.out / 'model_calls.jsonl').read_text(encoding='utf-8').splitlines()]
        self.assertEqual([(r['agent'], r['prompt_version'], r['model'], r['outcome']) for r in logged], [('case_drafter', 'case_drafter.v1', 'fake-case-drafter', 'ok')])


class LimitsTests(Case):
    def test_a_fourth_call_in_one_action_is_refused(self):
        module = drafter()
        model = self.begin({c: [R11_POSITIVE] for c in ('R1.1',)})
        with mock.patch.object(module, 'MAX_CLAUSES_PER_CALL', 1):
            said = self.draft(['R1.1', 'R1.2', 'R2.1', 'R2.2'], status=400, headers=EN)
            self.assertIn('3 model calls', said['error'])
            self.assertEqual(model.calls, 0)   # refused before any call
            made = self.draft(['R1.1', 'R1.2', 'R2.1'])['set']
        self.assertEqual((model.calls, made['calls'], made['max_calls']), (3, 3, 3))
        calls = module.Calls()
        for _ in range(3):
            calls.spend()
        with self.assertRaises(module.DraftRefused):
            calls.spend()

    def test_dont_send_columns_and_data_rows_are_absent_from_the_request(self):
        model = self.begin({'R1.1': [R11_POSITIVE]})
        self.draft(['R1.1'])
        first = json.dumps(model.requests[0], ensure_ascii=False)
        self.assertIn('Measured flow', first)   # the vocabulary's description, when it may be sent
        observed = {o['term']: o for o in model.requests[0]['observed']}
        self.assertIn('Priming', observed['pump_state']['values'])   # distinct values seen in passed runs
        self.assertNotIn('Dosing', observed['leak_alarm']['values'])   # T46, a failed run, saw leak_alarm=0; no run saw it at Dosing
        self.ok(self.ann.post('/api/workspace/types/privacy', {'id': 'term', 'column': 'description', 'hide_values': True}))
        self.ok(self.ann.post('/api/workspace/types', {'english_name': 'run_record', 'name': 'Run', 'dataset': 'executed-records', 'key': ['run'],
                                                       'properties': [{'column': c} for c in ('run', 'requirement', 'outcome', 'steps', 'observed')]}))
        self.ok(self.ann.post('/api/workspace/types/privacy', {'id': 'run_record', 'column': 'observed', 'hide_values': True}))
        self.draft(['R1.1'])
        request = model.requests[1]
        sent = json.dumps(request, ensure_ascii=False)
        for word in ('Measured flow', 'The dose mode selected by the operator'):
            self.assertNotIn(word, sent)
        self.assertEqual(request['observed'], [])   # the observed column is marked not to be sent: no value of it goes
        self.assertTrue(any(t['term'] == 'flow_rate' for t in request['vocabulary']))
        for row in ('T01', 'T17', 'pump_state=Standby; start_cmd=0->1', 'leak_alarm=1 within 80 ms', 'state_id'):
            self.assertNotIn(row, sent)   # no data row of the records nor of the state map
        self.assertEqual([c['id'] for c in request['clauses']], ['R1.1'])


class MalformedReplyTests(Case):
    WRONG = {   # what is wrong -> the case as the model wrote it
        'steps as text': {**R11_POSITIVE, 'steps': 'pump_state=Standby'},
        'a step as a list': {**R11_POSITIVE, 'steps': [['pump_state', 'Standby']]},
        'a term as a dict': {**R11_POSITIVE, 'steps': [step({'name': 'pump_state'}, 'Standby', ['R1.1'])]},
        'a value as a number': {**R11_POSITIVE, 'steps': [step('start_cmd', 1, ['R1.1'])]},
        'sources as text': {**R11_POSITIVE, 'steps': [step('pump_state', 'Standby', 'R1.1')]},
        'a method nobody listed': {**R11_POSITIVE, 'method': 'gut_feeling'},
        'no expected value': {**R11_POSITIVE, 'expected': []},
        'comes_from unknown': {**R11_POSITIVE, 'expected': [expect('pump_state', 'Priming', 'vibes', ['R1.1'])]},
        'a time unit as a list': {**R11_POSITIVE, 'expected': [expect('pump_state', 'Priming', 'clause', ['R1.1'], within={'value': 2, 'unit': ['s'], 'comes_from': 'clause'})]},
        'clauses as a number': {**R11_POSITIVE, 'clauses': 11},
        'purpose as a list': {**R11_POSITIVE, 'purpose': ['start']},
        'a field nobody asked for': {**R11_POSITIVE, 'priority': 'high'},
        'a case as text': 'start the pump and see',
    }

    def test_each_case_of_the_wrong_type_is_refused_with_a_reason_never_a_crash(self):
        self.begin({'R1.1': list(self.WRONG.values()) + [R11_POSITIVE]})
        made = self.draft(['R1.1'], headers=EN)['set']
        self.assertEqual([c['purpose'] for c in made['cases']], [R11_POSITIVE['purpose']])
        self.assertEqual(len(made['refused']), len(self.WRONG), [r['reason'] for r in made['refused']])
        for what, refused in zip(self.WRONG, made['refused']):
            self.assertTrue(refused['reason'].strip(), what)

    def test_a_reply_that_is_not_json_or_not_the_agreed_shape_drafts_nothing_and_says_so(self):
        for content in ('not json at all', '[]', '{"cases": "R1.1"}', '{"cases": {"R1.1": []}}', '{"tests": []}'):
            with self.subTest(content=content):
                self.begin(raw=content, items=False)
                said = self.draft(['R1.1'], status=502, headers=EN, vocabulary='term', states=STATES)
                self.assertIn('agreed JSON', said['error'])
                self.assertIsNone(self.latest_set()['set'])

    def test_a_report_of_the_wrong_shape_is_set_aside_and_coverage_still_computed(self):
        self.begin({'R1.1': [R11_POSITIVE]}, report='everything is covered')
        made = self.draft(['R1.1', 'R1.2'], headers=EN)['set']
        self.assertEqual(made['coverage']['uncovered'], ['R1.2'])
        self.assertIsNone(made['coverage']['claimed'])
        self.assertTrue(made['coverage']['report_problem'])


class CheckAndQueueTests(Case):
    def test_the_case_check_runs_at_once_and_its_errors_and_omissions_land_in_the_queue(self):
        wrong = case('Start edge in Standby goes straight to Dosing', ['R1.1'], 'state_transition', START, [expect('pump_state', 'Dosing', 'default', ['R1.1'])])
        self.begin({'R1.1': [R11_POSITIVE, wrong]})
        body = self.draft(['R1.1', 'R1.2'], headers=EN)
        made, run = body['set'], body['run']
        self.assertEqual((run['cases_dataset'], run['cases_version']), (made['dataset'], made['dataset_version']))   # the case check read the drafted set
        self.assertEqual(made['check']['run'], run['id'])
        verdicts = {v['purpose']: v for v in run['verdicts']}
        self.assertEqual(verdicts[wrong['purpose']]['verdict'], 'fails')
        self.assertEqual(by_purpose(made, wrong['purpose'])['verdict'], 'fails')
        self.assertEqual(made['coverage']['required'], {'covered': run['omissions']['of'] - run['omissions']['count'], 'of': 66})
        queue = self.ok(self.bob.get(f'{QUEUE_URL}?document={url_quote(self.doc["id"], safe="")}', headers=EN))
        mine = [q for q in queue['questions'] if q['source'] == 'case_check']
        wrong_id = by_purpose(made, wrong['purpose'])['id']
        self.assertTrue(any(wrong_id in q['cases'] for q in mine), mine)   # the failing drafted case is a question
        omitted = [q for q in mine if q.get('check') == 'drafted_omission']
        self.assertTrue(omitted)   # and so is what no drafted case covers
        self.assertIn('R1.2', {c for q in omitted for c in q['clauses']})
        self.assertTrue(all(q['statement']['en'] and q['statement']['zh'] for q in mine))


class CoverageTests(Case):
    def test_uncovered_clauses_are_computed_by_code_and_a_different_claim_is_shown_beside(self):
        self.begin({'R1.1': [R11_POSITIVE]}, report={'covered': ['R1.1', 'R1.2', 'R2.1'], 'uncovered': [], 'contradictions': ['R1.3 and R4.1 both reach Fault'],
                                                     'decisions': ['How fast must Priming follow the start edge?'], 'not_automatable': []})
        made = self.draft(['R1.1', 'R1.2', 'R2.1'], headers=EN)['set']
        coverage = made['coverage']
        self.assertEqual((coverage['asked'], coverage['covered'], coverage['uncovered']), (['R1.1', 'R1.2', 'R2.1'], ['R1.1'], ['R1.2', 'R2.1']))
        self.assertEqual(coverage['claimed']['uncovered'], [])
        self.assertTrue(coverage['differs'])
        self.assertEqual(coverage['contradictions'], ['R1.3 and R4.1 both reach Fault'])
        self.assertEqual(coverage['decisions'], ['How fast must Priming follow the start edge?'])


class RegisteredTests(unittest.TestCase):
    def test_the_agent_the_route_and_the_prompt_are_registered(self):
        module = drafter()
        self.assertEqual(AGENTS['case_drafter'], '用例起草员')
        self.assertEqual((module.PROMPT_VERSION, module.MAX_CALLS), ('case_drafter.v1', 3))
        self.assertEqual(access.route_role('POST', DRAFT_URL), 'builder')
        self.assertEqual(access.route_role('GET', SETS_URL), 'builder')
        self.assertIn(DRAFT_URL, access.PERSON_ONLY_POSTS)
        self.assertFalse(access.token_allows('POST', DRAFT_URL))
        agents = (ROOT / 'docs' / 'AGENTS.md').read_text(encoding='utf-8')
        self.assertIn('`case_drafter`', agents)
        self.assertIn('case_drafter.v1', agents)


def scorer():
    spec = importlib.util.spec_from_file_location('score_case_drafter', ROOT / 'scripts' / 'score_case_drafter.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ScorerTests(unittest.TestCase):
    def test_the_scorer_runs_on_the_recorded_replies_and_saves_them_without_the_key(self):
        import tempfile
        module = scorer()
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            with mock.patch.dict('os.environ', {'OPENROUTER_API_KEY': 'sk-or-not-a-real-key'}):
                report = module.score(module.Recorded(RECORDED), out)
            replies = [json.loads(line) for line in (out / 'replies.jsonl').read_text(encoding='utf-8').splitlines()]
            for f in out.iterdir():
                self.assertNotIn('sk-or-not-a-real-key', f.read_text(encoding='utf-8'), f.name)
        self.assertEqual(report['required']['of'], 66)
        self.assertGreater(report['required']['covered'], 0)
        self.assertEqual(report['calls'], 3)
        self.assertEqual([r['call'] for r in replies], [1, 2, 3])
        for key in ('errors', 'notes', 'citation_failures', 'defaults', 'cases', 'refused'):
            self.assertIn(key, report)
        self.assertGreaterEqual(report['refused'], 1)   # the recording holds a term outside the vocabulary
        self.assertEqual(report['model'], 'recorded')
        self.assertEqual(sorted(report['reference']), ['direct-ai-cases-v1', 'direct-ai-compact-v1'])   # the independent sets on version 1, held the same way
        reference = report['reference']['direct-ai-cases-v1']['required']
        self.assertEqual(reference['of'], 66)
        self.assertGreaterEqual(reference['covered'], 66 - 8)   # at most 8 omitted: what tests/test_check_precision.py holds


if __name__ == '__main__':
    unittest.main()
