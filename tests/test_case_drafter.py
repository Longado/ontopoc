"""The case drafter (C5a, agent case_drafter): a model drafts test cases from the clauses of a confirmed document; code checks every field, every citation and
where every expected value comes from; the case check runs on the set at once; a person rules on what it leaves open.

Walked on the invented dosing-pump controller (tests/fixtures/dosing), with a fake model whose replies are written here (invented: they prove the mechanics
only, not how well a real model drafts).

- A term or a state outside the vocabulary is refused with up to 3 near matches; a reply of the wrong shape or the wrong types is refused with a reason, never
  a crash.
- A citation is an error only when it is certainly wrong (D26: a flag must not be wrong): a clause id the document does not have, a term outside the
  vocabulary, a clause that was not sent to the model. A cited clause that does not name the case's terms exactly (D25) may still support it (R2.2 names
  only the state Dosing): a note, as is a clause that names no term at all.
- Every expected value is labelled rule, evidence or default by the case check, beside the model's own claim; the default count heads the set, grouped by
  value ("within 500 ms x 3").
- The set is stored as a model-drafted dataset version in the plain grammar, the case check runs on it at once, and its errors and omissions go to the
  question queue (source case_check). Nothing drafted is confirmed; the model and the prompt version are recorded.
- Cross-clause behaviour: with two clauses or more, one call (the last) sees every clause asked together and drafts only interaction cases (order and
  timing between clauses, combined conditions, conflicts and precedence, recovery after a fault, which fault is blamed); each verifies two clauses or more
  and may cite any clause asked, and a case of that call that verifies one clause is refused. The 2026-12-08 measurement (G2) is why: drafted 9 clauses at a
  time, the set covered 53 and 54 of 96 required behaviours, missing nearly every cross-clause one.
- At most 3 model calls in one action: at most 2 for the clauses, as many a call as the provider's output limit holds (14 at OpenRouter's 32000, 3 at
  8192) and a section (R6.1, R6.2, R6.3) never split between them, and one for the interactions. A clause counts as covered, and backs an interaction
  case (two at least), only when some step or expected value of the case cites it; a reply cut off at the limit is named in `cut`; each call's max_tokens by provider (OpenRouter 32000, otherwise 8192) and its
  thinking setting by provider and model (model_gateway.reasoning_for), the settings on the call log and on the set; the whole action is written or
  nothing is; a reply holding a lone surrogate is not JSON; a refusal repeats at most 300 characters of what the model wrote; a reply cut off keeps its complete cases and lists the clauses it did not reach as not_returned. What the model is sent holds
  no data row and no column marked not to be sent.
- Uncovered clauses are worked out by code from the clause list; when the model claims otherwise, both are shown."""
import importlib
import importlib.util
import json
import os
import re
import unittest
from pathlib import Path
from unittest import mock
from urllib.error import HTTPError
from urllib.parse import quote as url_quote, unquote
from urllib.request import Request, urlopen

from ontology_poc_generator import access
from ontology_poc_generator.agent_harness import AGENTS
from ontology_poc_generator.recognition import ModelCompletion, RecognitionError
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

    def __init__(self, by_clause=None, report=None, raw=None, cut=None, provider=None, model=None, interactions=None):
        self.by_clause, self.report, self.raw = by_clause or {}, report, raw
        self.interactions = interactions or []   # the cases the interaction call answers, whatever it is asked
        self.provider = provider   # who serves it, as OpenAICompatibleGateway says ("openrouter", "deepseek"); None: a fake that names none
        if model:
            self.model = model
        self.cut = cut or {}   # call number -> a whole reply cut at this many characters (finish_reason length), or 0: thinking only, nothing written
        self.requests, self.systems, self.limits = [], [], []

    @property
    def calls(self) -> int:
        return len(self.requests)

    def complete_json(self, *, system_prompt, user_prompt, **limits):
        request = json.loads(user_prompt)
        self.requests.append(request)
        self.systems.append(system_prompt)
        self.limits.append(limits)
        if self.cut.get(len(self.requests)) == 0:
            exc = RecognitionError('invalid model response (finish_reason: length)')
            exc.raw, exc.finish_reason, exc.usage = None, 'length', {'completion_tokens': 16000, 'completion_tokens_details': {'reasoning_tokens': 16000}}
            raise exc
        if self.raw is not None:
            return ModelCompletion(provider='fake', model=self.model, content=self.raw)
        asked = [c['id'] for c in request.get('clauses', [])]
        if system_prompt == getattr(drafter(), 'INTERACTION_PROMPT', None):
            content = json.dumps({'cases': self.interactions, 'report': {'contradictions': [], 'decisions': [], 'not_automatable': []}})
        else:
            cases = [c for a in asked for c in self.by_clause.get(a, [])]
            report = self.report if self.report is not None else {'covered': asked, 'uncovered': [], 'contradictions': [], 'decisions': [], 'not_automatable': []}
            content = json.dumps({'covering': {'clauses': asked, 'cannot_read': []}, 'cases': cases, 'report': report})
        at = self.cut.get(len(self.requests))
        if at:
            return ModelCompletion(provider='fake', model=self.model, content=content[:at], finish_reason='length')
        return ModelCompletion(provider='fake', model=self.model, content=content)


class Case(DosingCase):
    """The dosing workspace on a service whose model is a fake case drafter: every rule item proposed by ann and confirmed by bob (R12.2, which fits no
    form, stays a question), and the executed records uploaded as a dataset."""

    def begin(self, by_clause=None, report=None, raw=None, items=True, cut=None, provider=None, model=None, interactions=None, records=True) -> CaseModel:
        self.model_ = CaseModel(by_clause, report, raw, cut, provider, model, interactions)
        with mock.patch('tests.test_rule_items.NoModel', lambda: self.model_):
            DosingCase.start(self)
        if items:
            for e in ITEMS:
                self.propose(e['clause'])
                if e['clause'] != NO_FORM:
                    self.confirm(e['clause'])
        if records:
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
    def test_a_citation_to_a_clause_that_names_other_terms_is_a_note_not_an_error(self):
        """R1.1 names start_cmd and Standby (pump_state) by exact name, never dose_mode or pump_run_cmd: names alone cannot say it does not support the case."""
        wrong = case('Dose mode 5 stops the pump', ['R2.1'], 'equivalence_class', [step('dose_mode', '5', ['R1.1', 'dose_mode'])],
                     [expect('pump_run_cmd', '0', 'clause', ['R1.1'])])
        nowhere = case('A start edge cited to a clause that does not exist', ['R1.1'], 'state_transition',
                       [step('pump_state', 'Standby', ['R99.9']), edge('start_cmd', '0', '1', ['R1.1', 'start_cmd'])], [expect('pump_state', 'Priming', 'clause', ['R1.1'])])
        self.begin({'R1.1': [R11_POSITIVE, nowhere], 'R2.1': [wrong]})
        made = self.draft(['R1.1', 'R2.1'], headers=EN)['set']
        self.assertEqual(by_purpose(made, R11_POSITIVE['purpose'])['errors'], [])
        drafted = by_purpose(made, wrong['purpose'])
        self.assertEqual(drafted['errors'], [])
        self.assertIn('cited source R1.1 doesn\'t mention dose_mode, pump_run_cmd', [n['says'] for n in drafted['notes']])
        said = [e['says'] for e in by_purpose(made, nowhere['purpose'])['errors']]
        self.assertEqual(len(said), 1, said)
        self.assertIn('R99.9', said[0])
        self.assertEqual(made['citation_failures'], 1)
        self.assertEqual(made, self.latest_set(headers=EN)['set'])   # stored as returned

    def test_a_correct_case_whose_clauses_name_other_terms_carries_no_citation_error(self):
        """The review's failing input: R2.2 names only the state Dosing, R1.1 and R1.2 name start_cmd and Priming/Dosing; the case check finds no error
        in it. It needs a look rather than passing: its pump_run_cmd=1 rests on R2.2, which its steps leave undecided, and no passed run has its setup
        (review of 99af8df8)."""
        r22 = case('Dose mode 3 runs the pump in Dosing', ['R2.2'], 'equivalence_class',
                   [step('dose_mode', '3', ['R2.2']), edge('start_cmd', '0', '1', ['R1.1']), step('flow_rate', '8', ['R1.2'], **{'for': {'value': 3, 'unit': 's'}})],
                   [expect('pump_run_cmd', '1', 'clause', ['R2.2'])])
        self.begin({'R2.2': [r22]})
        made = self.draft(['R1.1', 'R1.2', 'R2.2'], headers=EN)['set']
        drafted = by_purpose(made, r22['purpose'])
        self.assertEqual((drafted['errors'], drafted['verdict']), ([], 'needs_runs'))
        self.assertEqual(made['citation_failures'], 0)
        # W4: each cited clause names a term of the steps that cite it, once names are normalised ("the flow rate", "dose modes") and a short
        # vocabulary description counts as a name ("the pump run command"): R2.2, R1.1 and R1.2 each support their steps, so no note is left
        self.assertEqual(drafted['notes'], [])

    def test_a_clause_that_was_not_sent_to_the_model_is_an_error(self):
        """R5.1 is in the document, but neither asked about nor named by R1.1: the model never saw it, so citing it is certainly not reading it."""
        unseen = case('A start edge cited to a clause the model was not sent', ['R1.1'], 'state_transition',
                      [step('pump_state', 'Standby', ['R5.1']), edge('start_cmd', '0', '1', ['R1.1'])], [expect('pump_state', 'Priming', 'clause', ['R1.1'])])
        self.begin({'R1.1': [unseen]})
        made = self.draft(['R1.1'], headers=EN)['set']
        self.assertEqual([e['says'] for e in by_purpose(made, unseen['purpose'])['errors']], ['cited source R5.1 was not sent to the AI'])

    def test_a_clause_that_names_its_terms_in_words_supports_the_case(self):
        """R2.1 says "dose modes" and "the pump run command", never a term by its exact name. W4 reads names after normalising ("_" as a space, a plural)
        and takes the vocabulary's short description ("Pump run command") as a name, so R2.1 supports both steps: no note. (Before W4 this was the note
        "can't check this citation by name"; a clause that names nothing of the vocabulary still gets it: tests/test_doc_figures.py.)"""
        r21 = case('Dose mode 5 stops the pump', ['R2.1'], 'equivalence_class', [step('dose_mode', '5', ['R2.1', 'dose_mode'])],
                   [expect('pump_run_cmd', '0', 'clause', ['R2.1'])])
        self.begin({'R2.1': [r21]})
        made = self.draft(['R2.1'], headers=EN)['set']
        drafted = by_purpose(made, r21['purpose'])
        self.assertEqual((drafted['errors'], drafted['notes']), ([], []))
        self.assertEqual((made['citation_failures'], made['citation_notes']), (0, 0))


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
        self.assertEqual((made['model'], made['prompt_version'], made['by']), ('fake-case-drafter', 'case_drafter.v2', 'Ann'))
        dataset = self.ok(self.bob.get(f'/api/workspace/datasets/{made["dataset"]}'))
        self.assertEqual(dataset['origin'], 'case_drafter:case_drafter.v2:fake-case-drafter')   # on the dataset version itself
        self.assertEqual(dataset['version'], made['dataset_version'])
        logged = [json.loads(line) for line in (self.out / 'model_calls.jsonl').read_text(encoding='utf-8').splitlines()]
        self.assertEqual([(r['agent'], r['prompt_version'], r['model'], r['outcome']) for r in logged], [('case_drafter', 'case_drafter.v2', 'fake-case-drafter', 'ok')])


class LimitsTests(Case):
    def test_a_fourth_call_in_one_action_is_refused(self):
        module = drafter()
        model = self.begin({c: [R11_POSITIVE] for c in ('R1.1',)})
        with mock.patch.object(module, 'MAX_CLAUSES_PER_CALL', 1):
            said = self.draft(['R1.1', 'R1.2', 'R2.1'], status=400, headers=EN)   # 3 calls for the clauses and one for their interactions
            self.assertIn('3 model calls', said['error'])
            self.assertEqual(model.calls, 0)   # refused before any call
            made = self.draft(['R1.1', 'R2.1'])['set']
        self.assertEqual((model.calls, made['calls'], made['max_calls']), (3, 3, 3))
        calls = module.Calls()
        for _ in range(3):
            calls.spend()
        with self.assertRaises(module.DraftRefused):
            calls.spend()

    def test_up_to_28_clauses_go_in_one_action_in_two_calls_by_section_and_a_third_for_interactions(self):
        """A case reply is longer than a rule-item reply: 14 clauses of about 5 cases each, about 250 tokens a case written compactly, leave room under the
        32000 tokens a call has on OpenRouter after the thinking. A section's clauses go in the same call: they talk about the same thing."""
        module = drafter()
        self.assertEqual((module.MAX_CLAUSES_PER_CALL, module.MAX_CLAUSE_CALLS, module.MAX_CALLS), (14, 2, 3))
        dosing = [e['clause'] for e in ITEMS]
        batches = module._batches(dosing)
        self.assertEqual([len(b) for b in batches], [13, 14])
        self.assertEqual((batches[0][-1], batches[1][0]), ('R5.2', 'R6.1'))   # R1 to R5, then R6 to R12: no section split
        self.assertEqual(sum(batches, []), dosing)
        self.assertEqual([len(b) for b in module._batches([f'R{n}.1' for n in range(1, 11)])], [10])
        self.assertEqual([len(b) for b in module._batches([f'R{n}.1' for n in range(1, 29)])], [14, 14])   # sections of one clause: as evenly as they go
        self.assertEqual([len(b) for b in module._batches(['R1.1', 'R1.2'] + [f'R2.{n}' for n in range(1, 16)])], [9, 8])   # a section too big for a call: split evenly by count
        with self.assertRaises(module.DraftRefused):
            module._batches([f'R{n}.1' for n in range(1, 30)])

    def test_the_clauses_a_call_takes_follow_the_providers_output_limit(self):
        """Review of 1ba9e245: DeepSeek's own API and any other endpoint answer at most 8192 tokens, which cannot hold 14 clauses of cases. A call takes
        as many clauses as its limit holds (about TOKENS_PER_CLAUSE each, MAX_CLAUSES_PER_CALL at most), and an action that needs more than
        MAX_CLAUSE_CALLS calls at that size is refused before any call."""
        module = drafter()
        self.assertEqual(module.TOKENS_PER_CLAUSE, 2250)
        self.assertEqual([module.clauses_per_call(limits) for limits in ({'max_tokens': 32000}, {'max_tokens': 8192}, {'max_tokens': 1000})], [14, 3, 1])
        small = self.begin({'R1.1': [R11_POSITIVE]})   # a fake naming no provider: the default 8192
        said = self.draft(['R1.1', 'R1.2', 'R1.3', 'R2.1', 'R2.2', 'R2.3', 'R3.1'], status=400, headers=EN)
        self.assertIn('6 clauses', said['error'])
        self.assertEqual(small.calls, 0)
        self.draft(['R1.1', 'R1.2', 'R1.3', 'R2.1', 'R2.2', 'R2.3'])
        self.assertEqual([[c['id'] for c in r['clauses']] for r in small.requests[:2]], [['R1.1', 'R1.2', 'R1.3'], ['R2.1', 'R2.2', 'R2.3']])
        self.assertEqual(small.limits[0]['max_tokens'], 8192)
        wide = self.begin({'R1.1': [R11_POSITIVE]}, provider='openrouter', model='invented/thinking-model-1')
        self.draft(['R1.1', 'R1.2', 'R1.3', 'R2.1', 'R2.2', 'R2.3', 'R3.1'])
        self.assertEqual(len(wide.requests[0]['clauses']), 7)   # one call holds them at 32000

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


SETTINGS = {'max_tokens': 32000, 'reasoning': {'max_tokens': 3000}}


class BudgetTests(Case):
    """The sibling rule drafter's real runs: one call spent all 8192 of its output tokens thinking (finish_reason length). Each call's max_tokens follows
    the provider and its thinking setting the provider and model (on OpenRouter deepseek/* ignores reasoning.max_tokens, so it gets effort low); what a
    cut-off reply did write is kept."""

    def test_every_call_asks_for_the_providers_limits_and_the_settings_are_kept(self):
        module = drafter()
        self.assertEqual(module.OUTPUT_LIMITS, {'openrouter': {'max_tokens': 32000}, 'deepseek': {'max_tokens': 8192}})
        self.assertEqual(module.DEFAULT_LIMITS, {'max_tokens': 8192})
        model = self.begin({'R1.1': [R11_POSITIVE]}, provider='openrouter', model='invented/thinking-model-1')
        made = self.draft(['R1.1'])['set']
        self.assertEqual(model.limits[0], {'timeout_seconds': module.MODEL_SECONDS, **SETTINGS})
        self.assertEqual(made['settings'], SETTINGS)   # a fake that does not say what it sent: what was asked
        logged = [json.loads(line) for line in (self.out / 'model_calls.jsonl').read_text(encoding='utf-8').splitlines()]
        self.assertEqual([r['settings'] for r in logged], [SETTINGS])

    def test_deepseek_on_openrouter_thinks_at_effort_low_and_a_fake_naming_no_provider_gets_the_default(self):
        module = drafter()
        model = self.begin({'R1.1': [R11_POSITIVE]}, provider='openrouter', model='deepseek/deepseek-v4.1-flash')
        self.assertEqual(self.draft(['R1.1'])['set']['settings'], {'max_tokens': 32000, 'reasoning': {'effort': 'low'}})
        self.assertEqual(model.limits[0]['reasoning'], {'effort': 'low'})
        self.assertEqual(module.limits_for(CaseModel()), {'max_tokens': 8192})
        self.assertEqual(module.limits_for(CaseModel(provider='deepseek', model='deepseek-flash')), {'max_tokens': 8192})

    def test_a_reply_cut_off_keeps_its_complete_cases_and_lists_the_clauses_not_reached(self):
        r12 = case('Leak alarm in Dosing stops the pump', ['R1.2'], 'fault_injection', [step('pump_state', 'Dosing', ['R1.2', 'pump_state'])],
                   [expect('pump_state', 'Fault', 'clause', ['R1.2'])])
        whole = json.dumps({'covering': {'clauses': ['R1.1', 'R1.2'], 'cannot_read': []}, 'cases': [R11_POSITIVE, R11_NEGATIVE, r12]})
        at = whole.index('Leak alarm in Dosing')   # mid-way through the third case
        self.begin({'R1.1': [R11_POSITIVE, R11_NEGATIVE], 'R1.2': [r12]}, cut={1: at})
        made = self.draft(['R1.1', 'R1.2'], headers=EN)['set']
        self.assertEqual([c['purpose'] for c in made['cases']], [R11_POSITIVE['purpose'], R11_NEGATIVE['purpose']])
        self.assertEqual((made['not_returned'], made['failed']), (['R1.2'], []))
        self.assertEqual(made['cut'], [{'pass': 'clauses', 'clauses': ['R1.1', 'R1.2']}])
        self.assertEqual(made['coverage']['uncovered'], ['R1.2'])
        self.assertTrue(made['coverage']['report_problem'])   # the report came after the cut

    def test_a_reply_cut_off_after_every_clause_was_reached_still_says_it_was_cut(self):
        """Review of 1ba9e245: in a live run two calls ended at the length limit having reached all their clauses, and the set said nothing. A reply cut
        off is named in `cut` whether or not a clause was left unreached; so is a cut interaction call."""
        whole = json.dumps({'covering': {'clauses': ['R1.1'], 'cannot_read': []}, 'cases': [R11_POSITIVE, R11_NEGATIVE]})
        self.begin({'R1.1': [R11_POSITIVE, R11_NEGATIVE]}, interactions=[STOP_THEN_CLOSE], cut={1: whole.index(R11_NEGATIVE['purpose']), 2: 0})
        made = self.draft(['R1.1', 'R10.1'], headers=EN)['set']
        self.assertEqual(made['not_returned'], ['R10.1'])
        self.assertEqual(made['cut'], [{'pass': 'clauses', 'clauses': ['R1.1', 'R10.1']}, {'pass': 'interactions', 'clauses': ['R1.1', 'R10.1']}])
        self.assertEqual(made['interactions']['returned'], 'nothing')
        clean = self.begin({'R1.1': [R11_POSITIVE]})
        self.assertEqual(self.draft(['R1.1'])['set']['cut'], [])

    def test_a_reply_that_parses_but_stopped_at_the_length_limit_is_named_as_cut(self):
        """Measured (breadth-final): 3 of 6 live calls stopped with finish_reason length yet came back as JSON that parses, and `cut` stayed empty. The
        stop reason decides, not whether the text parses."""
        self.begin({'R1.1': [R11_POSITIVE]}, cut={1: 10 ** 9})   # the whole reply, finish_reason length
        made = self.draft(['R1.1'], headers=EN)['set']
        self.assertEqual([c['purpose'] for c in made['cases']], [R11_POSITIVE['purpose']])
        self.assertEqual(made['cut'], [{'pass': 'clauses', 'clauses': ['R1.1']}])

    def test_a_call_that_only_thought_lists_all_its_clauses_as_not_returned(self):
        module = drafter()
        self.begin({'R1.1': [R11_POSITIVE]}, cut={2: 0})
        with mock.patch.object(module, 'MAX_CLAUSES_PER_CALL', 1):
            made = self.draft(['R1.1', 'R1.2'], headers=EN)['set']
        self.assertEqual([c['purpose'] for c in made['cases']], [R11_POSITIVE['purpose']])
        self.assertEqual((made['not_returned'], made['failed']), (['R1.2'], []))

    def test_a_single_call_that_only_thought_keeps_an_empty_set_that_says_so(self):
        self.begin({'R1.1': [R11_POSITIVE]}, cut={1: 0})
        made = self.draft(['R1.1'], headers=EN)['set']
        self.assertEqual((made['cases'], made['not_returned'], made['failed']), ([], ['R1.1'], []))
        self.assertTrue(made['check']['refused'])


STOP_THEN_CLOSE = case('A stop from a running pump stops it, and 30 s later the valve closes', ['R10.1', 'R6.1'], 'state_transition',
                       [step('pump_state', 'Dosing', ['pump_state']), step('tank_level', '50', ['R10.1', 'tank_level']), edge('stop_cmd', '0', '1', ['R10.1']),
                        {'wait': {'value': 30, 'unit': 's'}, 'sources': ['R6.1']}],
                       [expect('pump_run_cmd', '0', 'clause', ['R10.1']), expect('inlet_valve_cmd', '0', 'clause', ['R6.1'])])
ONE_CLAUSE = case('A stop sets the pump run command to 0', ['R10.1'], 'state_transition', [edge('stop_cmd', '0', '1', ['R10.1'])],
                  [expect('pump_run_cmd', '0', 'clause', ['R10.1'])])


class InteractionTests(Case):
    """Behaviour that lives between clauses (a stop, then the valve 30 s later; a reset that a leak alarm blocks; two clauses that want different values)
    was not drafted by calls that saw one batch of clauses each (citing a clause a call was not sent is an error). The last call drafts it from them all;
    each clause call also sees the other clauses asked, as context."""

    def test_the_last_call_sees_every_clause_asked_and_keeps_a_case_citing_both(self):
        module = drafter()
        per_clause = {**STOP_THEN_CLOSE, 'purpose': 'The same case, written by a call that saw R6.1 only'}
        model = self.begin({'R6.1': [per_clause]}, interactions=[STOP_THEN_CLOSE])
        with mock.patch.object(module, 'MAX_CLAUSES_PER_CALL', 1):
            made = self.draft(['R6.1', 'R10.1'], headers=EN)['set']
        self.assertEqual((model.calls, made['calls']), (3, 3))
        self.assertEqual([[c['id'] for c in r['clauses']] for r in model.requests], [['R6.1'], ['R10.1'], ['R6.1', 'R10.1']])
        self.assertEqual(model.systems[:2], [module.SYSTEM_PROMPT] * 2)
        self.assertEqual(model.systems[2], module.INTERACTION_PROMPT)
        self.assertEqual({k: v for k, v in model.requests[2].items() if k not in ('clauses', 'context')},
                         {k: v for k, v in model.requests[0].items() if k not in ('clauses', 'context')})   # the same vocabulary, states and observed values
        self.assertEqual([c['id'] for c in model.requests[0]['context']], ['R10.1'])   # the other clause asked, as context only: drafted from R6.1
        drafted = by_purpose(made, STOP_THEN_CLOSE['purpose'])
        self.assertEqual(drafted['clauses'], ['R10.1', 'R6.1'])
        self.assertEqual(drafted['errors'], [])   # both clauses were sent to the call that wrote it
        self.assertLessEqual({'R10.1', 'R6.1'}, set(drafted['sources']))
        self.assertEqual(made['interactions'], {'asked': True, 'cases': 1, 'refused': 0, 'returned': 'whole'})
        self.assertEqual(made['coverage']['uncovered'], [])
        self.assertIsNotNone(drafted['verdict'])   # the case check ran on it like on any other

    def test_each_clause_call_sees_the_other_clauses_asked_as_context(self):
        """Measured: the call holding R6.1 never saw R2.1, and three runs out of three started R6.1's cases in dose mode 1, where R2.1 already holds the
        pump at 0, so the stop never made the 1 to 0 change R6.1 needs. Each clause call now gets the other clauses asked, as context it may cite."""
        module = drafter()
        r61 = case('A stop from dose mode 2 closes the valve 30 s later', ['R6.1'], 'state_transition',
                   [step('dose_mode', '2', ['R2.1', 'dose_mode']), step('pump_state', 'Dosing', ['pump_state']), edge('stop_cmd', '0', '1', ['stop_cmd']),
                    {'wait': {'value': 30, 'unit': 's'}, 'sources': ['R6.1']}], [expect('inlet_valve_cmd', '0', 'clause', ['R6.1'])])
        model = self.begin({'R6.1': [r61]})
        with mock.patch.object(module, 'MAX_CLAUSES_PER_CALL', 1):
            made = self.draft(['R2.1', 'R6.1'], headers=EN)['set']
        self.assertEqual([c['id'] for c in model.requests[1]['clauses']], ['R6.1'])
        self.assertIn('R2.1', [c['id'] for c in model.requests[1]['context']])
        self.assertIn('R6.1', [c['id'] for c in model.requests[0]['context']])
        self.assertEqual(by_purpose(made, r61['purpose'])['errors'], [])   # R2.1 was sent, as context

    def test_an_interaction_case_that_verifies_one_clause_is_refused_with_a_reason(self):
        self.begin({}, interactions=[ONE_CLAUSE, STOP_THEN_CLOSE])
        made = self.draft(['R6.1', 'R10.1'], headers=EN)['set']
        self.assertEqual(made['calls'], 2)   # one call for the two clauses, one for their interactions
        self.assertEqual([c['purpose'] for c in made['cases']], [STOP_THEN_CLOSE['purpose']])
        self.assertEqual(len(made['refused']), 1, made['refused'])
        self.assertIn('two clauses or more', made['refused'][0]['reason'])
        self.assertEqual((made['refused'][0]['call'], made['refused'][0]['quotes_model']), (2, True))
        self.assertEqual(made['interactions'], {'asked': True, 'cases': 1, 'refused': 1, 'returned': 'whole'})

    def test_the_two_clause_gate_counts_only_sent_clauses_a_step_or_expected_value_cites(self):
        """Review of 1ba9e245: a case that tests R10.1 only but lists R1.1 (cited by no step or expected value), or a clause the document does not have,
        passed the gate and counted as covering it. Only a clause of the document, sent to the call, that some step or expected value cites backs a case."""
        listed = {**ONE_CLAUSE, 'purpose': 'Lists R1.1 too, but nothing in it cites R1.1', 'clauses': ['R10.1', 'R1.1']}
        missing = {**ONE_CLAUSE, 'purpose': 'Lists a clause the document does not have', 'clauses': ['R10.1', 'R99.9'],
                   'steps': [edge('stop_cmd', '0', '1', ['R10.1', 'R99.9'])]}
        self.begin({}, interactions=[listed, missing, STOP_THEN_CLOSE])
        made = self.draft(['R1.1', 'R6.1', 'R10.1'], headers=EN)['set']
        self.assertEqual([c['purpose'] for c in made['cases']], [STOP_THEN_CLOSE['purpose']])
        self.assertEqual(len(made['refused']), 2, made['refused'])
        for refused in made['refused']:
            self.assertIn('two clauses or more', refused['reason'])
        self.assertIn('R1.1', made['coverage']['uncovered'])   # listed by a refused case only

    def test_a_clause_a_case_lists_but_never_cites_does_not_count_as_covered_and_is_noted(self):
        unbacked = {**R11_POSITIVE, 'purpose': 'Lists R1.2 but cites only R1.1', 'clauses': ['R1.1', 'R1.2']}
        self.begin({'R1.1': [unbacked]})
        made = self.draft(['R1.1', 'R1.2'], headers=EN)['set']
        drafted = by_purpose(made, unbacked['purpose'])
        self.assertIn("verifies R1.2, but no step or expected value cites it", [n['says'] for n in drafted['notes']])
        self.assertEqual((made['coverage']['covered'], made['coverage']['uncovered']), (['R1.1'], ['R1.2']))

    def test_one_clause_asks_no_interaction_call(self):
        model = self.begin({'R1.1': [R11_POSITIVE]}, interactions=[STOP_THEN_CLOSE])
        made = self.draft(['R1.1'])['set']
        self.assertEqual((model.calls, made['interactions']), (1, {'asked': False, 'cases': 0, 'refused': 0, 'returned': None}))

    def test_an_interaction_call_that_brings_nothing_back_keeps_the_clause_cases_and_says_so(self):
        self.begin({'R1.1': [R11_POSITIVE]}, interactions=[STOP_THEN_CLOSE], cut={2: 0})
        made = self.draft(['R1.1', 'R10.1'], headers=EN)['set']
        self.assertEqual([c['purpose'] for c in made['cases']], [R11_POSITIVE['purpose']])
        self.assertEqual((made['not_returned'], made['failed']), ([], []))   # no clause is blamed for it
        self.assertEqual(made['interactions'], {'asked': True, 'cases': 0, 'refused': 0, 'returned': 'nothing'})

    def test_the_interaction_prompt_asks_for_cases_that_cite_every_clause_they_rely_on(self):
        prompt = drafter().INTERACTION_PROMPT
        for words in ('two clauses or more', 'every clause it relies on', 'order', 'precedence', 'recover', 'which fault'):
            self.assertIn(words, prompt)


class ReviewTests(Case):
    def test_a_failure_part_way_leaves_no_dataset_version_no_check_run_and_no_set(self):
        module = drafter()
        self.begin({'R1.1': [R11_POSITIVE]})
        before = self.ok(self.ann.get('/api/workspace/datasets'))
        with mock.patch.object(module, '_store', side_effect=RuntimeError('disk full')):   # after the dataset version and the check run were written
            try:
                self.ann.post(DRAFT_URL, {'document': self.doc['id'], 'records': 'executed-records', 'clauses': ['R1.1']})
            except OSError:
                pass   # however the failure is answered (this route closes the connection on one it did not expect)
        self.assertEqual(self.ok(self.ann.get('/api/workspace/datasets')), before)   # no drafted-cases dataset
        self.assertIsNone(self.ok(self.bob.get('/api/workspace/case-check'))['run'])   # and no case check run kept
        self.assertIsNone(self.latest_set()['set'])

    def test_a_reply_holding_a_lone_surrogate_is_not_json(self):
        self.begin(raw='{"covering": {"clauses": ["R1.1"]}, "cases": [{"purpose": "flow\\ud800"}], "report": {}}', items=False)
        said = self.draft(['R1.1'], status=502, headers=EN, vocabulary='term', states=STATES)
        self.assertIn('agreed JSON', said['error'])

    def test_a_cut_reply_is_cut_before_a_case_holding_a_lone_surrogate(self):
        drafted = drafter()._cut('{"covering": {"clauses": ["R1.1"]}, "cases": [{"purpose": "a"}, {"purpose": "b\\ud800"}, {"purpose": "c"')
        self.assertEqual(drafted['cases'], [{'purpose': 'a'}])

    def test_a_refusal_repeats_at_most_300_characters_of_what_the_model_wrote(self):
        long = 'x' * 1000
        self.begin({'R1.1': [R11_POSITIVE, case('A long term', ['R1.1'], 'boundary', [step(long, '1', ['R1.1'])], [expect('pump_state', 'Priming', 'clause', ['R1.1'])]),
                             {**R11_POSITIVE, long: 1}]})
        made = self.draft(['R1.1'], headers=EN)['set']
        for refused in made['refused']:
            self.assertNotIn('x' * 301, refused['reason'])
            self.assertIn('x' * 300 + '…(700 more)', refused['reason'])


class SecondReviewTests(Case):
    def test_a_draft_never_writes_over_a_dataset_it_did_not_draft(self):
        """The set is named from the document's id; a dataset under that name that the case drafter did not draft for this document is refused, never
        given a new current version."""
        module = drafter()
        self.begin({'R1.1': [R11_POSITIVE]})
        own = 'id,purpose\nX1,a person\'s own row\n'
        self.ok(self.ann.post('/api/workspace/datasets/upload', {'files': [part('drafted-cases-dosing-spec-md.csv', own)]}))
        made = self.draft(['R1.1'])['set']
        self.assertEqual(made['dataset'], 'drafted-cases-' + self.doc['id'].split(':', 1)[1])
        self.assertEqual(self.ok(self.ann.get('/api/workspace/datasets/drafted-cases-dosing-spec-md'))['current_version'], 1)   # the old name: untouched
        taken = module._dataset_name({'element_id': self.doc['id']})
        self.assertEqual(taken, made['dataset'])
        self.ok(self.ann.post('/api/workspace/datasets/upload', {'files': [part(f'{taken}.csv', own, target=taken, mode='overwrite')]}))   # a person's version on top
        said = self.draft(['R1.1'], status=409, headers=EN)
        self.assertIn(taken, said['error'])
        self.assertEqual(self.ok(self.ann.get(f'/api/workspace/datasets/{taken}'))['current_version'], 2)   # theirs stays current

    def test_only_values_the_vocabulary_takes_are_sent_as_observed(self):
        """A record's free text (a value outside a term's listed values or range, a state the map does not have, any value of a term with neither) never
        goes to the model."""
        records = ('run,requirement,outcome,steps,observed\n'
                   'Z1,R1.1,passed,pump_state=Standby; start_cmd=0->1,pump_state=Priming; leak_alarm=maybe; flow_rate=lots; pump_state=Banana\n')
        model = self.begin({'R1.1': [R11_POSITIVE]})
        self.ok(self.ann.post('/api/workspace/datasets/upload', {'files': [part('odd-records.csv', records)]}))
        self.draft(['R1.1'], records='odd-records')
        sent = {o['term']: o['values'] for o in model.requests[0]['observed']}
        self.assertEqual(sent.get('pump_state'), ['Priming'])
        for word in ('maybe', 'lots', 'Banana'):
            self.assertNotIn(word, json.dumps(model.requests[0]))

    def test_model_text_in_a_drafted_set_is_labelled_by_its_origin_not_its_name(self):
        from ontology_poc_generator import model_text
        self.begin({'R1.1': [R11_POSITIVE]})
        made = self.draft(['R1.1'])
        self.assertIs(made['run']['drafted_by_model'], True)
        self.assertIs(self.ok(self.bob.get(f'/api/workspace/datasets/{made["set"]["dataset"]}'))['drafted_by_model'], True)
        self.assertIs(self.ok(self.bob.get('/api/workspace/case-check'))['run']['drafted_by_model'], True)
        self.ok(self.ann.post('/api/workspace/datasets/upload', {'files': [part('external-cases.csv', (FIXTURE / 'external-cases.csv').read_text(encoding='utf-8'))]}))
        run = self.ok(self.ann.post('/api/workspace/case-check/run', {'document': self.doc['id'], 'cases': 'external-cases', 'records': 'executed-records'}))['run']
        self.assertNotIn('drafted_by_model', run)   # a set written elsewhere: no label
        self.assertNotIn('drafted_by_model', self.ok(self.bob.get('/api/workspace/datasets/external-cases')))
        for where, key in (('GET /api/workspace/datasets/drafted-cases-anything', 'preview.rows[0][1]'), ('GET /api/workspace/case-check', 'run.verdicts[0].purpose'),
                           ('POST /api/workspace/case-check/run', 'run.verdicts[0].purpose')):
            self.assertFalse(model_text.allowed('http', where, key), (where, key))   # no longer allowed by a route or a name

    def download(self, who, path):
        """(status, the response's headers, its bytes) of a file download, as the page's link gets it."""
        request = Request(self.base + path, headers={'Cookie': f'{who.cookie_name}={who.cookie}', 'Accept-Language': 'en'})
        try:
            with urlopen(request, timeout=30) as response:
                return response.status, response.headers, response.read()
        except HTTPError as exc:
            return exc.code, exc.headers, exc.read()

    def test_a_drafted_set_downloaded_as_csv_or_excel_says_it_is_the_models(self):
        """The first-hour walk (2026-12-08): the CSV of a drafted set carried the model's purposes with no label (check D-1). Each download of a version the
        case drafter wrote says so in its file name and in X-OntoPoc-Drafted-By-Model (the version's origin); a set written elsewhere carries neither."""
        self.begin({'R1.1': [R11_POSITIVE]})
        made = self.draft(['R1.1'])
        name = made['set']['dataset']
        origin = self.ok(self.bob.get(f'/api/workspace/datasets/{name}'))['origin']
        for kind in ('csv', 'xlsx'):
            status, headers, body = self.download(self.bob, f'/api/workspace/datasets/{name}?format={kind}')
            self.assertEqual(status, 200, body[:300])
            self.assertTrue(headers['X-OntoPoc-Drafted-By-Model'].startswith('case_drafter:'), headers)
            self.assertIn('AI-drafted', unquote(headers['Content-Disposition']))
            if kind == 'csv':
                self.assertIn(R11_POSITIVE['purpose'], body.decode('utf-8-sig'))   # the rows as they are: the label is beside them, not in them
        self.assertEqual(headers['X-OntoPoc-Drafted-By-Model'], origin)
        self.ok(self.ann.post('/api/workspace/datasets/upload', {'files': [part('external-cases.csv', (FIXTURE / 'external-cases.csv').read_text(encoding='utf-8'))]}))
        status, headers, _ = self.download(self.bob, '/api/workspace/datasets/external-cases?format=csv')
        self.assertEqual((status, headers['X-OntoPoc-Drafted-By-Model']), (200, None))
        self.assertNotIn('AI', unquote(headers['Content-Disposition']))

    def test_ask_model_reads_a_reply_nested_past_the_depth_limit_as_not_json(self):
        from ontology_poc_generator import agent_harness

        class Says:
            model = 'm'

            def __init__(self, content):
                self.content = content

            def complete_json(self, **_):
                return ModelCompletion(provider='fake', model='m', content=self.content)

        deep = agent_harness.MAX_JSON_DEPTH
        self.assertEqual(agent_harness.ask_model(Says('[' * deep + ']' * deep), 'case_drafter', 'v', 's', {}).failure, None)
        for depth in (deep + 1, 100000):
            judgement = agent_harness.ask_model(Says('[' * depth + ']' * depth), 'case_drafter', 'v', 's', {})
            self.assertEqual((judgement.reply, judgement.failure), (None, 'not_json'))

    def test_a_cut_reply_nested_too_deep_recovers_nothing_says_why_and_never_crashes(self):
        from ontology_poc_generator.agent_harness import MAX_JSON_DEPTH
        module = drafter()
        deep = case('A deep one', ['R1.1'], 'boundary', START, [expect('pump_state', 'Priming', 'clause', ['R1.1'])])
        nest = 'x'
        for _ in range(MAX_JSON_DEPTH + 1):
            nest = [nest]
        deep['to_be_confirmed'] = nest
        whole = json.dumps({'covering': {'clauses': ['R1.1'], 'cannot_read': []}, 'cases': [R11_POSITIVE, deep, R11_NEGATIVE]})
        self.begin({'R1.1': [R11_POSITIVE, deep, R11_NEGATIVE]}, cut={1: whole.index(R11_NEGATIVE['purpose'])})
        said = self.draft(['R1.1'], status=502, headers=EN)
        self.assertIn('nests too deep', said['error'])   # not even the case before the deep one is kept
        self.assertIsNone(self.latest_set()['set'])
        with self.assertRaises(module.TooDeep):
            module._cut('{"covering": {}, "cases": [' + '[' * 100000)

    def test_a_deeply_nested_reply_is_not_json_and_the_connection_stays(self):
        for depth in (100, 100000):
            with self.subTest(depth=depth):
                self.begin(raw='[' * depth + ']' * depth, items=False)
                said = self.draft(['R1.1'], status=502, headers=EN, vocabulary='term', states=STATES)
                self.assertIn('agreed JSON', said['error'])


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


    def test_a_drafted_case_that_needs_a_look_lands_in_the_queue(self):
        """Review of 99af8df8: C15's case (R3.2 opening the valve in Dosing, where the runs show it at 1 already) was an error and a question; since D37 it
        needs a look, and is still a question: exactly what a person should look at."""
        c15 = case('Refill request below 15 % opens the valve', ['R3.2'], 'boundary',
                   [step('pump_state', 'Dosing', ['R3.2']), step('dose_mode', '3', ['dose_mode']), edge('tank_level', '20', '12', ['R3.2'])],
                   [expect('inlet_valve_cmd', '1', 'clause', ['R3.2']), expect('pump_run_cmd', '1', 'clause', ['R3.2'])])
        self.begin({'R3.2': [c15]})
        made = self.draft(['R3.2'], headers=EN)['set']
        drafted = by_purpose(made, c15['purpose'])
        self.assertEqual(drafted['verdict'], 'needs_runs')
        queue = self.ok(self.bob.get(f'{QUEUE_URL}?document={url_quote(self.doc["id"], safe="")}', headers=EN))
        looks = [q for q in queue['questions'] if q['source'] == 'case_check' and q.get('check') == 'drafted_case_look']
        self.assertEqual([q['cases'] for q in looks], [[drafted['id']]])
        self.assertIn('may not be able to fail', looks[0]['statement']['en'])
        self.assertTrue(looks[0]['statement']['zh'])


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


class NoRecordsTests(Case):
    """The first-hour walk's wall (2026-12-08): a lab with only a requirements document could not draft cases, because the action asked for executed records.
    The drafter never needed them for its words: the terms and states come from the confirmed vocabulary type and state map the rule items name. Without
    records nothing is sent as observed, the model is offered no "observed" source, a value it still says a run observed counts as a default (with a note),
    the case check runs on no run, and the set says that no run evidence was used."""

    def draft_alone(self, clauses, status=200, headers=EN) -> dict:
        return self.ok(self.ann.post(DRAFT_URL, {'document': self.doc['id'], 'clauses': clauses}, headers=headers), status)

    def test_cases_are_drafted_from_confirmed_clauses_alone_and_no_value_is_seen_in_a_run(self):
        model = self.begin({'R1.1': [R11_POSITIVE, R11_NEGATIVE, slow('Priming within 500 ms of the start edge')]}, records=False)
        body = self.draft_alone(['R1.1'])
        made, run = body['set'], body['run']
        self.assertEqual((made['records'], made['records_version']), (None, None))
        request = model.requests[0]
        self.assertEqual(request['observed'], [])
        self.assertEqual(request['comes_from'], ['clause', 'default'])   # no "observed" source is offered
        cells = [c for x in made['cases'] for c in x['expected']]
        self.assertEqual(len(made['cases']), 3)
        self.assertTrue(cells)
        for c in cells:
            self.assertIn(c['label'], ('rule', 'default'), c)
            self.assertNotEqual(c['claimed'], 'evidence', c)
            self.assertNotEqual(c['claimed_value'], 'evidence', c)
        negative = by_purpose(made, R11_NEGATIVE['purpose'])   # the model said "observed": with no run, it counts as a default, and a note says why
        self.assertEqual(negative['expected'][0]['claimed'], 'default')
        self.assertEqual([n['kind'] for n in negative['notes'] if n['kind'] == 'no_runs'], ['no_runs'])
        self.assertIn('no executed records were used', next(n['says'] for n in negative['notes'] if n['kind'] == 'no_runs'))
        self.assertEqual(made['citation_notes'], sum(len([n for n in x['notes'] if n['kind'] != 'no_runs']) for x in made['cases']))
        self.assertEqual(made['defaults']['basis'], 'checked')   # labelled by the case check, which ran on no run
        self.assertGreaterEqual(made['defaults']['count'], 1)
        self.assertEqual(made['check']['run'], run['id'])
        self.assertEqual(made['coverage']['required'], {'covered': run['omissions']['of'] - run['omissions']['count'], 'of': 66})   # computed by code
        self.assertEqual((run['records_dataset'], run['records_version'], run['record_columns'], run['moved']), (None, None, None, False))
        self.assertFalse([c for v in run['verdicts'] for c in v['cells'] if c['source'] == 'evidence'])
        self.assertEqual(made, self.latest_set(headers=EN)['set'])
        self.assertEqual(self.ok(self.bob.get(f'/api/workspace/case-check?document={url_quote(self.doc["id"], safe="")}', headers=EN))['run']['records_dataset'], None)

    def test_an_empty_records_field_is_no_records_and_a_named_one_that_is_missing_is_still_refused(self):
        model = self.begin({'R1.1': [R11_POSITIVE]}, records=False)
        self.assertIsNone(self.draft(['R1.1'], records='', headers=EN)['set']['records'])
        said = self.draft(['R1.1'], records='no-such-runs', status=404, headers=EN)
        self.assertIn('no-such-runs', said['error'])
        said = self.ok(self.ann.post(DRAFT_URL, {'document': self.doc['id'], 'clauses': ['R1.1'], 'record_columns': {'id': 'run'}}, headers=EN), 400)
        self.assertIn('records', said['error'])
        self.assertEqual(model.calls, 1)   # both refused before any call

    def test_a_case_whose_verdict_needs_a_run_needs_a_look_and_is_counted_apart(self):
        """Review of 9d59915f: C15's case (R3.2 opening the valve in Dosing, where it rests at 1 already) passed with no records. With no run the check cannot
        tell whether the valve was 1 before the trigger, so the case needs a look; the set and its check count it apart from passes and fails."""
        c15 = case('Refill request below 15 % opens the valve', ['R3.2'], 'boundary',
                   [step('pump_state', 'Dosing', ['R3.2']), step('dose_mode', '3', ['dose_mode']), edge('tank_level', '20', '12', ['R3.2'])],
                   [expect('inlet_valve_cmd', '1', 'clause', ['R3.2']), expect('pump_run_cmd', '1', 'clause', ['R3.2'])])   # R2.2 runs the pump in dose mode 3
        self.begin({'R3.2': [c15]}, records=False)
        body = self.draft_alone(['R3.2'])
        made, run = body['set'], body['run']
        self.assertEqual(by_purpose(made, c15['purpose'])['verdict'], 'needs_runs')
        self.assertEqual((made['check']['passes'], made['check']['needs_runs']), (0, 1))
        self.assertEqual((run['passes'], run['needs_runs'], run['evidence']), (0, 1, False))
        self.assertEqual([n['check'] for n in run['verdicts'][0]['no_runs']], ['positives_fail'])
        self.assertIn('no run', run['verdicts'][0]['no_runs'][0]['says'])

    def test_with_records_the_observed_source_is_still_offered(self):
        model = self.begin({'R1.1': [R11_POSITIVE]})
        made = self.draft(['R1.1'])['set']
        self.assertEqual(made['records'], 'executed-records')
        self.assertEqual(model.requests[0]['comes_from'], ['clause', 'observed', 'default'])
        self.assertTrue(model.requests[0]['observed'])
        self.assertFalse([n for x in made['cases'] for n in x['notes'] if n['kind'] == 'no_runs'])

    def test_the_case_check_route_itself_still_needs_the_executed_records(self):
        self.begin({'R1.1': [R11_POSITIVE]}, records=False)
        made = self.draft_alone(['R1.1'])['set']
        said = self.ok(self.ann.post('/api/workspace/case-check/run', {'document': self.doc['id'], 'cases': made['dataset']}, headers=EN), 404)
        self.assertIn('executed records', said['error'])

    def test_with_no_rule_items_and_no_vocabulary_named_the_refusal_names_what_is_missing_and_links_to_it(self):
        model = self.begin(items=False, records=False)
        said = self.draft_alone(['R1.1'], status=409)
        self.assertIn('no rule items', said['error'])
        self.assertIn('vocabulary', said['error'])
        self.assertIn(self.doc['name'], said['error'])
        self.assertEqual(said['next'], f'#/documents/{url_quote(self.doc["id"], safe="")}')
        self.assertEqual(model.calls, 0)
        zh = self.draft_alone(['R1.1'], status=409, headers={'Accept-Language': 'zh-CN'})
        self.assertIn('规则条目', zh['error'])

    def test_an_unconfirmed_vocabulary_named_links_to_its_type(self):
        self.begin(items=False, records=False)
        self.ok(self.ann.post('/api/workspace/types', {'english_name': 'draft_terms', 'name': 'Draft terms', 'dataset': 'vocabulary', 'key': ['term'],
                                                       'properties': [{'column': 'term'}]}))
        said = self.ok(self.ann.post(DRAFT_URL, {'document': self.doc['id'], 'clauses': ['R1.1'], 'vocabulary': 'draft_terms'}, headers=EN), 409)
        self.assertIn('not confirmed', said['error'])
        self.assertEqual(said['next'], '#/types/draft_terms')


class ConfirmedRulesOnlyTests(Case):
    """Review of 9d59915f (already on main): a drafted set rested on proposed rule items and labelled their values "rule". By D21 drafting rests only on
    confirmed material: the drafter reads confirmed rule items only (the clauses it asks about by default, the vocabulary they name, and the items its
    check holds the cases against). A value only a proposed item gives is a default. The stricter of the two options, and the first hour stays usable: its
    walk confirms the rule items before it drafts, and when only proposed items exist the refusal says so and links to the document."""

    def test_a_value_only_a_proposed_item_gives_is_a_default_and_the_item_is_not_rested_on(self):
        self.begin({'R1.1': [R11_POSITIVE]}, items=False, records=False)
        self.propose('R1.1')   # proposed, never confirmed
        self.propose('R1.2')
        self.confirm('R1.2')
        body = self.ok(self.ann.post(DRAFT_URL, {'document': self.doc['id'], 'clauses': ['R1.1']}, headers=EN))
        made, run = body['set'], body['run']
        cell = by_purpose(made, R11_POSITIVE['purpose'])['expected'][0]
        self.assertEqual((cell['label'], cell['by']), ('default', []))
        self.assertEqual(made['defaults']['count'], 1)
        self.assertNotIn('R1.1', [r['clause'] for v in run['verdicts'] for r in v['rests_on']])
        self.assertEqual({lv for v in run['verdicts'] for lv in [v['level']]} - {'confirmed', 'none'}, set())

    def test_the_clauses_asked_by_default_are_those_confirmed_items_cite(self):
        model = self.begin({'R1.1': [R11_POSITIVE]}, items=False, records=False)
        self.propose('R1.1')
        self.propose('R1.2')
        self.confirm('R1.2')
        self.ok(self.ann.post(DRAFT_URL, {'document': self.doc['id']}, headers=EN))
        self.assertEqual([c['id'] for c in model.requests[0]['clauses']], ['R1.2'])

    def test_with_only_proposed_items_the_refusal_says_they_wait_and_links_to_the_document(self):
        model = self.begin(items=False, records=False)
        self.propose('R1.1')
        said = self.ok(self.ann.post(DRAFT_URL, {'document': self.doc['id'], 'clauses': ['R1.1']}, headers=EN), 409)
        self.assertIn('1 rule item waits for confirmation', said['error'])
        self.assertEqual(said['next'], f'#/documents/{url_quote(self.doc["id"], safe="")}')
        self.assertEqual(model.calls, 0)


class RegisteredTests(unittest.TestCase):
    def test_the_agent_the_route_and_the_prompt_are_registered(self):
        module = drafter()
        self.assertEqual(AGENTS['case_drafter'], '用例起草员')
        self.assertEqual((module.PROMPT_VERSION, module.MAX_CALLS), ('case_drafter.v2', 3))
        self.assertEqual(access.route_role('POST', DRAFT_URL), 'builder')
        self.assertEqual(access.route_role('GET', SETS_URL), 'builder')
        self.assertIn(DRAFT_URL, access.PERSON_ONLY_POSTS)
        self.assertFalse(access.token_allows('POST', DRAFT_URL))
        agents = (ROOT / 'docs' / 'AGENTS.md').read_text(encoding='utf-8')
        self.assertIn('`case_drafter`', agents)
        self.assertIn('case_drafter.v2', agents)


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
        self.assertEqual([r['pass'] for r in replies], ['clauses', 'clauses', 'interactions'])
        # the interaction call sees every clause asked: the 26 the confirmed rule items cite (R12.2's item fits no form and stays proposed: since the
        # review of 9d59915f, D21, a proposed item names no clause to ask about by default)
        self.assertEqual(len(replies[2]['clauses']), 26)
        for key in ('errors', 'notes', 'citation_failures', 'defaults', 'cases', 'refused'):
            self.assertIn(key, report)
        self.assertGreaterEqual(report['refused'], 1)   # the recording holds a term outside the vocabulary
        self.assertEqual(report['model'], 'recorded')
        self.assertEqual(report['settings'], {'max_tokens': 32000, 'reasoning': {'max_tokens': 3000}})   # replayed at OpenRouter's limits, where 27 clauses fit 2 calls
        self.assertIn('citation_notes', report)
        for r in replies:
            self.assertIn('finish_reason', r)
            self.assertIn('usage', r)
        self.assertEqual(sorted(report['reference']), ['direct-ai-cases-v1', 'direct-ai-compact-v1'])   # the independent sets on version 1, held the same way
        reference = report['reference']['direct-ai-cases-v1']['required']
        self.assertEqual(reference['of'], 66)
        self.assertGreaterEqual(reference['covered'], 66 - 8)   # at most 8 omitted: what tests/test_check_precision.py holds

    def test_the_reasoning_flag_overrides_the_thinking_setting_of_every_call(self):
        import tempfile
        module = scorer()
        self.assertEqual([module.reasoning_flag(v) for v in ('off', 'low', 'cap:1000')], [{'enabled': False}, {'effort': 'low'}, {'max_tokens': 1000}])
        for bad in ('', 'high', 'cap:0', 'cap:x'):
            with self.assertRaises(ValueError):
                module.reasoning_flag(bad)
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            report = module.score(module.Recorded(RECORDED), out, reasoning={'enabled': False})
            replies = [json.loads(line) for line in (out / 'replies.jsonl').read_text(encoding='utf-8').splitlines()]
        self.assertEqual(report['settings'], {'max_tokens': 32000, 'reasoning': {'enabled': False}})
        self.assertEqual(report['reasoning_override'], {'enabled': False})
        self.assertEqual({json.dumps(r['sent'], sort_keys=True) for r in replies}, {json.dumps({'max_tokens': 32000, 'reasoning': {'enabled': False}}, sort_keys=True)})
        seen = []
        with mock.patch.object(module, 'score', lambda gateway, out=None, reasoning=None: seen.append(reasoning) or self.done()):
            self.assertEqual(module.main(['--recorded', str(RECORDED), '--reasoning', 'cap:1000']), 0)
        self.assertEqual(seen, [{'max_tokens': 1000}])

    def done(self) -> dict:
        return {'model': 'm', 'prompt_version': 'v', 'calls': 0, 'cases': 0, 'refused': 0, 'required': {'covered': 0, 'of': 66}, 'errors': {'count': 0},
                'notes': {'count': 0}, 'citation_failures': 0, 'citation_notes': 0, 'defaults': {'count': 0, 'of': 0}, 'reference': {}}

    def test_the_model_flag_names_another_model_through_the_same_gateway(self):
        module = scorer()
        used = []
        done = {'model': 'm', 'prompt_version': 'v', 'calls': 0, 'cases': 0, 'refused': 0, 'required': {'covered': 0, 'of': 66}, 'errors': {'count': 0},
                'notes': {'count': 0}, 'citation_failures': 0, 'citation_notes': 0, 'defaults': {'count': 0, 'of': 0}, 'reference': {}}
        with mock.patch.dict('os.environ', {'OPENROUTER_API_KEY': 'sk-or-not-a-real-key'}, clear=False), \
                mock.patch.object(module, 'score', lambda gateway, out=None, reasoning=None: used.append(gateway) or done):
            for name in ('DEEPSEEK_API_KEY', 'EIP_MODEL_API_KEY', 'EIP_MODEL_NAME', 'EIP_MODEL_API_BASE'):
                os.environ.pop(name, None)
            self.assertEqual(module.main(['--model', 'anthropic/claude-sonnet-5.5']), 0)
            self.assertEqual(module.main([]), 0)
            with self.assertRaises(SystemExit):
                module.main(['--model', 'x', '--recorded', str(RECORDED)])
        self.assertEqual([g.model for g in used], ['anthropic/claude-sonnet-5.5', 'deepseek/deepseek-v4.1-flash'])


if __name__ == '__main__':
    unittest.main()
