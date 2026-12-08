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
import os
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import quote as url_quote

from ontology_poc_generator import access
from ontology_poc_generator.agent_harness import AGENTS
from ontology_poc_generator.recognition import ModelCompletion
from tests.test_rule_items import FIXTURE, ITEMS, ITEMS_URL, STATES, DosingCase, confirm_type, entry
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
        self.assertEqual(item['drafted'], {'agent': 'rule_drafter', 'model': 'fake-drafter-1', 'prompt_version': 'rule_drafter.v1', 'by': 'Ann',
                                           'settings': {'max_tokens': 8192}})   # a fake names no provider: the default limits, as asked
        self.assertEqual((item['proposed_by'], item['state'], item['level']['level']), ('Ann', 'checked', 'drafted'))
        self.ok(self.ann.post(ITEMS_URL + '/confirm', {'id': item['id'], 'version': item['version'], 'answered': []}), 403)   # who pressed the button put it forward
        logged = [json.loads(line) for line in (self.out / 'model_calls.jsonl').read_text(encoding='utf-8').splitlines()]
        self.assertEqual([(r['agent'], r['prompt_version'], r['model'], r['outcome']) for r in logged], [('rule_drafter', 'rule_drafter.v1', 'fake-drafter-1', 'ok')])


VOCABULARIES_URL = ITEMS_URL + '/vocabularies'


class VocabularyPickTests(Case):
    """The first-hour walk (2026-12-08): drafting asked for the vocabulary type by name, and refused an empty one with "the rule items on this document do not
    share one". The confirmed vocabulary types (a type whose data has a term column) are a pick list, in the API and on the page, each with its English and
    Chinese label; a name may still be typed. With none named and none shared by the document's items, the only confirmed one is used and the reply says so;
    with two or more the refusal names them, with none it says where one is made."""

    def without_basis(self, by_clause=None):
        model = Drafter(by_clause)
        with mock.patch('tests.test_rule_items.NoModel', lambda: model):
            DosingCase.start(self, basis=False)
        self.drafter = model
        return model

    def bare(self, clauses, status, who=None):
        return self.ok((who or self.ann).post(DRAFT_URL, {'document': self.doc['id'], 'clauses': clauses}, headers=EN), status)

    def test_the_confirmed_vocabulary_types_are_listed_with_their_english_and_chinese_labels(self):
        self.begin()
        self.ok(self.ann.post('/api/workspace/types', {'english_name': 'signal', 'name': '信号', 'dataset': 'vocabulary', 'key': ['term'],
                                                       'properties': [{'column': 'term'}, {'column': 'kind'}]}))   # put forward, not confirmed: not listed
        listed = self.ok(self.ann.get(VOCABULARIES_URL))['vocabularies']
        self.assertEqual(listed, [{'vocabulary': 'term', 'labels': {'en': 'term', 'zh': 'Term'}}])   # pump_state_map has no term column
        self.assertEqual(self.vera.get(VOCABULARIES_URL)[0], 403)   # drafting is a builder's

    def test_with_none_named_the_only_confirmed_vocabulary_is_used_and_the_reply_names_it(self):
        self.begin({'R1.1': [as_drafted('R1.1')]})
        body = self.bare(['R1.1'], 200)
        self.assertEqual(body['vocabulary'], 'term')
        self.assertEqual(self.drafter.calls, 1)

    def test_with_two_confirmed_vocabularies_and_none_named_the_refusal_names_both(self):
        self.begin()
        self.ok(self.ann.post('/api/workspace/types', {'english_name': 'signal', 'name': '信号', 'dataset': 'vocabulary', 'key': ['term'],
                                                       'properties': [{'column': 'term'}, {'column': 'kind'}]}))
        confirm_type(self.bob, 'signal')
        said = self.bare(['R1.1'], 400)['error']
        self.assertIn('term', said)
        self.assertIn('signal', said)
        self.assertEqual(self.drafter.calls, 0)

    def test_with_no_confirmed_vocabulary_the_refusal_says_where_one_is_made(self):
        self.without_basis()
        said = self.bare(['R1.1'], 400)['error']
        self.assertIn('term column', said)
        self.assertIn('Object types', said)
        self.assertEqual(self.ok(self.ann.get(VOCABULARIES_URL))['vocabularies'], [])
        self.assertEqual(self.drafter.calls, 0)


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


# --- replies cut off at the output limit (the second real-model run: two calls of ten clauses came back as "invalid model response") ---------------------

CUT = json.loads((FIXTURE / 'drafter-reply-cut.json').read_text(encoding='utf-8'))['body']   # recorded: cut in the middle of the third item
CUT_EMPTY = {'model': 'invented/cut-model-1', 'choices': [{'finish_reason': 'length', 'message': {'role': 'assistant', 'content': None}}],
             'usage': {'prompt_tokens': 4120, 'completion_tokens': 8192, 'total_tokens': 12312}}
KEY = 'sk-or-not-a-real-key'


def provider(*bodies) -> tuple:
    """An OpenAI-compatible gateway whose endpoint answers these bodies in turn; the requests it was sent, as sent."""
    from ontology_poc_generator.model_gateway import OpenAICompatibleGateway
    from tests.test_model_gateway import FakeResponse
    sent = []

    def opener(request, timeout):
        sent.append(json.loads(request.data.decode('utf-8')))
        return FakeResponse(bodies[len(sent) - 1])

    return OpenAICompatibleGateway(api_base='https://models.example/v1', api_key=KEY, model='invented/cut-model-1', opener=opener, temperature=0), sent


class CutReplyTests(Case):
    def begin_provider(self, *bodies) -> list:
        gateway, sent = provider(*bodies)
        with mock.patch('tests.test_rule_items.NoModel', lambda: gateway):
            DosingCase.start(self)
        return sent

    def test_a_reply_cut_at_the_output_limit_keeps_the_items_before_the_cut_and_lists_the_rest_as_not_returned(self):
        self.begin_provider(CUT)
        body = self.draft(['R1.1', 'R1.2', 'R1.3'], headers=EN)
        self.assertEqual([d['clause'] for d in body['drafted']], ['R1.1', 'R1.2'])
        self.assertEqual((body['not_returned'], body['empty'], body['failed']), (['R1.3'], [], []))
        self.assertEqual(sorted(i['clause'] for i in self.listed()), ['R1.1', 'R1.2'])

    def test_every_call_sets_an_output_limit_the_model_allows(self):
        from ontology_poc_generator import rule_drafter
        sent = self.begin_provider(CUT)
        self.draft(['R1.1', 'R1.2', 'R1.3'])
        self.assertEqual(sent[0]['max_tokens'], rule_drafter.DEFAULT_LIMITS['max_tokens'])   # an endpoint the table does not name: the default
        self.assertNotIn('reasoning', sent[0])   # its way of limiting the thinking is not known, so none is sent

    def test_a_cut_reply_nested_too_deep_recovers_nothing_says_why_and_never_crashes(self):
        """Review of the case drafter: _items_before_cut let raw_decode raise RecursionError on a cut reply nested 100000 deep. A cut reply nested past
        agent_harness.MAX_JSON_DEPTH recovers nothing, not even the items before the deep one, and says why."""
        from ontology_poc_generator.agent_harness import MAX_JSON_DEPTH
        item = json.dumps(as_drafted('R1.1'))
        for deep in ('[' * 100000, '[' * (MAX_JSON_DEPTH + 1) + ']' * (MAX_JSON_DEPTH + 1) + ', {"clau'):
            with self.subTest(depth=len(deep)):
                body = {'model': 'invented/cut-model-1', 'choices': [{'finish_reason': 'length', 'message': {'role': 'assistant', 'content': '{"items": [' + item + ', ' + deep}}]}
                self.begin_provider(body)
                said = self.draft(['R1.1', 'R1.2'], status=502, headers=EN)
                self.assertIn('nests too deep', said['error'])
                self.assertEqual(self.listed(), [])
        from ontology_poc_generator import rule_drafter
        with self.assertRaises(rule_drafter.TooDeep):
            rule_drafter._items_before_cut('{"items": [' + '[' * 100000)

    def test_an_empty_reply_cut_at_the_limit_lists_all_its_clauses_as_not_returned(self):
        self.begin_provider(CUT_EMPTY)
        body = self.draft(['R1.1', 'R1.2'], headers=EN)
        self.assertEqual((body['drafted'], body['not_returned'], body['failed'], body['empty']), ([], ['R1.1', 'R1.2'], [], []))
        self.assertEqual(self.listed(), [])

    def test_the_clauses_are_spread_evenly_over_the_calls(self):
        from ontology_poc_generator import rule_drafter
        model = self.begin({c: [as_drafted(c)] for c in ('R1.1', 'R1.2')})
        with mock.patch.object(rule_drafter, 'CLAUSES_PER_CALL', 4):
            self.draft(['R1.1', 'R1.2', 'R1.3', 'R2.1', 'R2.2'])
        self.assertEqual([len(r['clauses']) for r in model.requests], [3, 2])   # not 4 and 1: the largest reply is as small as the calls allow


class ScorerRawFailureTests(unittest.TestCase):
    def test_a_failed_call_keeps_the_raw_body_its_finish_reason_and_usage_without_the_key(self):
        from ontology_poc_generator.recognition import RecognitionError
        module = scorer()
        leaky = {**CUT_EMPTY, 'echo': f'Bearer {KEY}'}   # a provider that echoed the key back: it is still not saved
        gateway, _ = provider(leaky, CUT)
        kept = module.Kept(gateway)
        prompt = json.dumps({'clauses': [{'id': 'R1.1', 'text': '...'}]})
        with mock.patch.dict('os.environ', {'OPENROUTER_API_KEY': KEY}):
            with self.assertRaises(RecognitionError):
                kept.complete_json(system_prompt='s', user_prompt=prompt)
            kept.complete_json(system_prompt='s', user_prompt=prompt)
        failed, cut = kept.replies
        self.assertIn('invalid model response', failed['error'])
        self.assertEqual((failed['finish_reason'], failed['usage']), ('length', CUT_EMPTY['usage']))
        self.assertEqual(json.loads(failed['raw'])['choices'], CUT_EMPTY['choices'])
        self.assertLessEqual(len(failed['raw']), 20000)
        self.assertEqual((cut['finish_reason'], cut['usage']), ('length', CUT['usage']))
        self.assertEqual(cut['content'], CUT['choices'][0]['message']['content'].strip())
        self.assertNotIn(KEY, json.dumps(kept.replies))

# --- the thinking budget (the second real-model run: one call spent all 8192 tokens thinking) -----------------------------------------------------------

THINKING_CUT = json.loads((FIXTURE / 'drafter-reply-thinking-cut.json').read_text(encoding='utf-8'))
OPENROUTER = 'https://openrouter.ai/api/v1'


def written(*clauses) -> dict:
    """A whole reply, as the endpoint sends it, with the hand-written items of these clauses."""
    return {'model': 'invented/thinking-model-1', 'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps({'items': [as_drafted(c) for c in clauses]})}}],
            'usage': {'prompt_tokens': 2242, 'completion_tokens': 1700, 'total_tokens': 3942, 'completion_tokens_details': {'reasoning_tokens': 900}}}


class ThinkingTests(Case):
    def begin_openrouter(self, *bodies) -> list:
        from ontology_poc_generator.model_gateway import OpenAICompatibleGateway
        from tests.test_model_gateway import FakeResponse, TextResponse
        sent = []

        def opener(request, timeout):
            sent.append(json.loads(request.data.decode('utf-8')))
            body = bodies[len(sent) - 1]
            return TextResponse(body) if isinstance(body, str) else FakeResponse(body)

        gateway = OpenAICompatibleGateway(api_base=OPENROUTER, api_key=KEY, model='invented/thinking-model-1', opener=opener, temperature=0)
        with mock.patch('tests.test_rule_items.NoModel', lambda: gateway):
            DosingCase.start(self)
        return sent

    def test_every_call_caps_the_thinking_and_the_settings_are_on_the_item_the_log_and_the_answer(self):
        sent = self.begin_openrouter(written('R1.1'))
        body = self.draft('R1.1')
        settings = {'max_tokens': 16000, 'reasoning': {'max_tokens': 3000}}
        self.assertEqual((sent[0]['max_tokens'], sent[0]['reasoning']), (16000, {'max_tokens': 3000}))
        self.assertEqual(body['settings'], settings)
        self.assertEqual(body['drafted'][0]['drafted']['settings'], settings)
        logged = [json.loads(line) for line in (self.out / 'model_calls.jsonl').read_text(encoding='utf-8').splitlines()]
        self.assertEqual([(r['prompt_version'], r['settings']) for r in logged], [('rule_drafter.v1', settings)])
        self.assertEqual(logged[0]['usage']['completion_tokens_details'], {'reasoning_tokens': 900})

    def test_a_reply_cut_off_while_thinking_lists_all_its_clauses_as_not_returned(self):
        from ontology_poc_generator import rule_drafter
        self.begin_openrouter(written('R1.1', 'R1.2'), THINKING_CUT['lead'] + json.dumps(THINKING_CUT['body']))
        with mock.patch.object(rule_drafter, 'CLAUSES_PER_CALL', 2):
            body = self.draft(['R1.1', 'R1.2', 'R1.3', 'R2.1'], headers=EN)
        self.assertEqual(sorted(d['clause'] for d in body['drafted']), ['R1.1', 'R1.2'])
        self.assertEqual((body['not_returned'], body['failed'], body['empty']), (['R1.3', 'R2.1'], [], []))


class ScorerReportTests(unittest.TestCase):
    def test_each_refused_item_is_listed_with_its_reason_and_what_the_model_wrote(self):
        import tempfile
        module = scorer()
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            report = module.score(module.Recorded(RECORDED), out)
            markdown = (out / 'report.md').read_text(encoding='utf-8')
        refused = [r for r in report['refused'] if r['clause'] == 'R3.2']
        self.assertEqual(len(refused), 1, report['refused'])
        self.assertIn('threshold written into the term name', refused[0]['reason'])
        self.assertIn('tank_level_below_15', json.dumps(refused[0]['wrote']))   # the item as the model wrote it, beside the reason
        self.assertIn('## Refused', markdown)
        self.assertIn('threshold written into the term name', markdown)
        self.assertIn('tank_level_below_15', markdown)
        self.assertEqual(report['settings'], {'max_tokens': 8192})   # recorded replies name no provider: the default limits

    def test_the_model_flag_names_another_model_through_the_same_gateway(self):
        module = scorer()
        used = []
        with mock.patch.dict('os.environ', {'OPENROUTER_API_KEY': KEY}, clear=False), mock.patch.object(module, 'score', lambda gateway, out=None, reasoning=None: used.append(gateway) or {
                'model': gateway.model, 'prompt_version': 'v', 'calls': 0, 'totals': {k: 0 for k in ('matched', 'expected', 'extra', 'missing', 'refused', 'dropped')}}):
            for name in ('DEEPSEEK_API_KEY', 'EIP_MODEL_API_KEY', 'EIP_MODEL_NAME', 'EIP_MODEL_API_BASE'):
                os.environ.pop(name, None)
            self.assertEqual(module.main(['--model', 'anthropic/claude-sonnet-5.5']), 0)
            self.assertEqual(module.main([]), 0)
            self.assertNotIn('EIP_MODEL_NAME', os.environ)
        self.assertEqual([g.model for g in used], ['anthropic/claude-sonnet-5.5', 'deepseek/deepseek-v4.1-flash'])


# --- review of 553641b6 -------------------------------------------------------------------------------------------------------------------------------------

class ReviewTests(Case):
    def test_a_state_map_column_marked_not_to_send_refuses_the_draft_before_any_call(self):
        model = self.begin({'R1.1': [as_drafted('R1.1')]})
        self.ok(self.ann.post('/api/workspace/types/privacy', {'id': STATES['type'], 'column': STATES['column'], 'hide_values': True}))
        said = self.draft('R1.1', status=409, headers=EN)
        self.assertIn('not to be sent', said['error'])
        self.assertEqual(model.calls, 0)   # no state name went out

    def test_a_lone_surrogate_in_a_reply_writes_nothing_and_the_answer_still_goes_out(self):
        good = as_drafted('R1.1')
        for bad in (as_drafted('R1.2', when={'all': [{'form': 'threshold', 'term': 'flow\ud800', 'op': 'gt', 'value': 5, 'unit': 'L/h'}]}),
                    {**as_drafted('R1.2'), 'kin\ud800d': 'state'}):
            with self.subTest(bad=list(bad)):
                self.begin({'R1.1': [good], 'R1.2': [bad]})
                said = self.draft(['R1.1', 'R1.2'], status=502, headers=EN)
                self.assertIn('agreed JSON', said['error'])
                self.assertEqual(self.listed(), [])   # not R1.1 either: pressing again makes no twin

    def test_the_writes_of_one_action_are_kept_or_taken_back_together(self):
        from ontology_poc_generator import rule_items
        self.begin({c: [as_drafted(c)] for c in ('R1.1', 'R1.2')})
        real, made = rule_items.propose, []

        def second_fails(*args, **kw):
            made.append(1)
            if len(made) == 2:
                raise RuntimeError('a failure after the first item was written')
            return real(*args, **kw)

        with mock.patch.object(rule_items, 'propose', second_fails):
            try:
                self.ann.post(DRAFT_URL, {'document': self.doc['id'], 'clauses': ['R1.1', 'R1.2'], 'vocabulary': 'term', 'states': STATES})
            except OSError:
                pass   # however the failure is answered (this route closes the connection on one it did not expect)
        self.assertEqual(self.listed(), [])
        self.assertEqual(len(self.draft(['R1.1', 'R1.2'])['drafted']), 2)   # pressed again: two items, no twin

    def test_a_long_echo_in_a_refusal_is_cut_with_a_count(self):
        self.begin({'R1.1': [as_drafted('R1.1', then=[{'form': 'reach', 'state': 'S' * 1000}])]})
        reason = self.draft('R1.1', headers=EN)['refused'][0]['reason']
        self.assertIn('S' * 300 + '…(700 more)', reason)
        self.assertNotIn('S' * 301, reason)

    def test_a_long_dropped_quote_is_cut_with_a_count(self):
        said = 'Q' * 1000
        self.begin({'R1.1': [as_drafted('R1.1', quote=said)]})
        dropped = self.draft('R1.1', headers=EN)['dropped'][0]
        self.assertEqual(dropped['said'], 'Q' * 300 + '…(700 more)')
        self.assertNotIn('Q' * 301, json.dumps(dropped))

    def test_a_first_cause_with_too_few_values_names_its_own_field(self):
        item = as_drafted('R3.3', then=[{'form': 'first_cause', 'term': 'first_fault', 'of': ['dry_run']}])
        self.begin({'R3.3': [item]})
        reason = self.draft('R3.3', headers=EN)['refused'][0]['reason']
        self.assertIn('of needs', reason)
        self.assertNotIn('one_of', reason)

    def test_the_limits_come_from_a_table_by_provider(self):
        from ontology_poc_generator import rule_drafter
        from ontology_poc_generator.agent_harness import LoggedGateway
        from ontology_poc_generator.model_gateway import OpenAICompatibleGateway
        at = lambda base: OpenAICompatibleGateway(api_base=base, api_key='k', model='m')
        self.assertEqual(rule_drafter.OUTPUT_LIMITS, {'openrouter': {'max_tokens': 16000}, 'deepseek': {'max_tokens': 8192}})   # the thinking: model_gateway.reasoning_for
        self.assertEqual(rule_drafter.DEFAULT_LIMITS, {'max_tokens': 8192})
        capped = {'max_tokens': 16000, 'reasoning': {'max_tokens': 3000}}   # model "m" on OpenRouter: not a DeepSeek model
        self.assertEqual(rule_drafter.limits_for(at(OPENROUTER)), capped)
        self.assertEqual(rule_drafter.limits_for(LoggedGateway(at(OPENROUTER), Path('unused.jsonl'))), capped)   # as the service wraps it
        self.assertEqual(rule_drafter.limits_for(scorer().Kept(at('https://api.deepseek.com'))), {'max_tokens': 8192})   # as the scorer wraps it
        self.assertEqual(rule_drafter.limits_for(at('https://models.example/v1')), rule_drafter.DEFAULT_LIMITS)
        self.assertEqual(rule_drafter.limits_for(Drafter()), rule_drafter.DEFAULT_LIMITS)


class DeepSeekDirectTests(Case):
    def test_deepseek_direct_gets_8192_and_no_thinking_cap(self):
        from ontology_poc_generator.model_gateway import OpenAICompatibleGateway
        from tests.test_model_gateway import FakeResponse
        sent = []

        def opener(request, timeout):
            sent.append(json.loads(request.data.decode('utf-8')))
            return FakeResponse(written('R1.1'))

        gateway = OpenAICompatibleGateway(api_base='https://api.deepseek.com', api_key=KEY, model='deepseek-flash', opener=opener, temperature=0)
        with mock.patch('tests.test_rule_items.NoModel', lambda: gateway):
            DosingCase.start(self)
        body = self.draft('R1.1')
        self.assertEqual((sent[0]['max_tokens'], 'reasoning' in sent[0]), (8192, False))
        self.assertEqual(body['drafted'][0]['drafted']['settings'], {'max_tokens': 8192})


# --- the thinking setting per model (measured: deepseek on OpenRouter ignores reasoning.max_tokens; effort low and enabled false work) -----------------

class ReasoningByModelTests(Case):
    def begin_at(self, model: str, *bodies) -> list:
        from ontology_poc_generator.model_gateway import OpenAICompatibleGateway
        from tests.test_model_gateway import FakeResponse
        sent = []

        def opener(request, timeout):
            sent.append(json.loads(request.data.decode('utf-8')))
            return FakeResponse(bodies[len(sent) - 1])

        gateway = OpenAICompatibleGateway(api_base=OPENROUTER, api_key=KEY, model=model, opener=opener, temperature=0)
        with mock.patch('tests.test_rule_items.NoModel', lambda: gateway):
            DosingCase.start(self)
        return sent

    def test_a_deepseek_model_on_openrouter_is_asked_for_low_effort_and_the_item_says_so(self):
        sent = self.begin_at('deepseek/deepseek-v4.1-flash', written('R1.1'))
        body = self.draft('R1.1')
        self.assertEqual((sent[0]['max_tokens'], sent[0]['reasoning']), (16000, {'effort': 'low'}))
        self.assertEqual(body['drafted'][0]['drafted']['settings'], {'max_tokens': 16000, 'reasoning': {'effort': 'low'}})

    def test_another_model_on_openrouter_gets_the_token_cap(self):
        sent = self.begin_at('anthropic/claude-sonnet-5.5', written('R1.1'))
        self.draft('R1.1')
        self.assertEqual(sent[0]['reasoning'], {'max_tokens': 3000})


class ScorerReasoningFlagTests(unittest.TestCase):
    def test_the_flag_reads_off_low_and_a_cap(self):
        module = scorer()
        self.assertEqual([module.reasoning_flag(v) for v in ('off', 'low', 'cap:1000')], [{'enabled': False}, {'effort': 'low'}, {'max_tokens': 1000}])
        for bad in ('high', 'cap:', 'cap:0', 'cap:x', ''):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                module.reasoning_flag(bad)

    def test_the_flag_overrides_the_table_for_the_run_and_the_report_says_so(self):
        import tempfile
        module = scorer()
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            report = module.score(module.Recorded(RECORDED), out, reasoning={'enabled': False})
            first = (out / 'report.md').read_text(encoding='utf-8').splitlines()[0]
            replies = [json.loads(line) for line in (out / 'replies.jsonl').read_text(encoding='utf-8').splitlines()]
        self.assertEqual(report['settings'], {'max_tokens': 8192, 'reasoning': {'enabled': False}})
        self.assertEqual(report['reasoning_override'], {'enabled': False})
        self.assertIn('"reasoning": {"enabled": false}', first)
        self.assertIn('reasoning override', first)
        self.assertEqual({json.dumps(r['sent'], sort_keys=True) for r in replies}, {json.dumps({'max_tokens': 8192, 'reasoning': {'enabled': False}}, sort_keys=True)})

    def test_main_passes_the_flag_and_refuses_a_bad_one(self):
        module = scorer()
        seen = []
        fake = lambda gateway, out=None, reasoning=None: seen.append(reasoning) or {
            'model': 'recorded', 'prompt_version': 'v', 'calls': 0, 'totals': {k: 0 for k in ('matched', 'expected', 'extra', 'missing', 'refused', 'dropped')}}
        with mock.patch.object(module, 'score', fake):
            self.assertEqual(module.main(['--recorded', str(RECORDED), '--reasoning', 'cap:1000']), 0)
            self.assertEqual(module.main(['--recorded', str(RECORDED)]), 0)
            with self.assertRaises(SystemExit), mock.patch('sys.stderr'):
                module.main(['--recorded', str(RECORDED), '--reasoning', 'high'])
        self.assertEqual(seen, [{'max_tokens': 1000}, None])


if __name__ == '__main__':
    unittest.main()


# --- malformed replies (the first real-model run: a crash in the scorer, and the validator's own type checks) ---------------------------------------------

class RawDrafter(Drafter):
    """A fake model that answers with these words, whatever it is asked: not JSON, or JSON of the wrong shape."""

    def __init__(self, content: str):
        super().__init__()
        self.content = content

    def complete_json(self, *, system_prompt, user_prompt, **_):
        self.requests.append(json.loads(user_prompt))
        return ModelCompletion(provider='fake', model=self.model, content=self.content)


R1_2 = entry('R1.2')['quote']
_FLOW = {'form': 'threshold', 'term': 'flow_rate', 'op': 'gt', 'value': 5, 'unit': 'L/h'}
_PRIMING = [{'form': 'reach', 'state': 'Dosing'}]
WRONG_TYPES = {   # what is wrong -> the item as the model wrote it, on clause R1.2
    'op as a list': {'when': {'all': [{**_FLOW, 'op': ['gt']}]}},
    'time unit as a list': {'when': {'all': [{'form': 'duration', 'of': _FLOW, 'at_least': {'value': 3, 'unit': ['s']}}]}},
    'then as text': {'then': 'enter Dosing'},
    'then missing': {'then': None},
    'a result as text': {'then': ['enter Dosing']},
    'when as a list': {'when': [_FLOW]},
    'a condition as text': {'when': {'all': ['flow above 5']}},
    'kind as a number': {'kind': 7},
    'start as a number': {'start': 5},
    'links as text': {'links': 'R1.1'},
    'a link as a list': {'links': [['verifies', 'R1.1']]},
    'a value as a number': {'when': {'all': [{'form': 'value', 'term': 'start_cmd', 'equals': 1}]}},
    'a threshold value as text': {'when': {'all': [{**_FLOW, 'value': 'five'}]}},
    'a form as a list': {'when': {'all': [{**_FLOW, 'form': ['threshold']}]}},
    'a term as a dict': {'when': {'all': [{**_FLOW, 'term': {'name': 'flow_rate'}}]}},
    'ordered as text': {'then': {'ordered': 'yes', 'results': _PRIMING * 2}},
}


class MalformedReplyTests(Case):
    def item(self, **changes):
        base = {'clause': 'R1.2', 'quote': R1_2, 'kind': 'state', 'start': 'Priming', 'when': {'all': [{'form': 'duration', 'of': _FLOW, 'at_least': {'value': 3, 'unit': 's'}}]},
                'then': _PRIMING}
        return {k: v for k, v in {**base, **changes}.items() if v is not None}

    def test_each_field_of_the_wrong_type_is_refused_with_a_reason_never_a_crash(self):
        self.begin({'R1.2': [self.item(**changes) for changes in WRONG_TYPES.values()]})
        body = self.draft('R1.2', headers=EN)
        self.assertEqual((body['drafted'], body['dropped']), ([], []))
        self.assertEqual(len(body['refused']), len(WRONG_TYPES), [r['reason'] for r in body['refused']])
        for what, refused in zip(WRONG_TYPES, body['refused']):
            self.assertTrue(refused['reason'].strip(), what)
            self.assertEqual((refused['clause'], refused['quotes_model']), ('R1.2', True), what)
        self.assertEqual(self.listed(), [])   # nothing malformed was kept

    def test_then_as_a_plain_list_of_results_is_a_well_formed_draft(self):
        self.begin({'R1.2': [self.item()]})
        made = self.draft('R1.2')['drafted']
        self.assertEqual([(d['then'], d['forms']) for d in made], [({'ordered': False, 'results': _PRIMING}, ['duration', 'reach', 'threshold'])])

    def test_a_quote_or_an_item_of_the_wrong_type_is_dropped_or_refused(self):
        self.begin({'R1.2': [self.item(quote=12), 'enter Dosing', ['R1.2'], self.item(clause=['R1.2'])]})
        body = self.draft('R1.2', headers=EN)
        self.assertEqual([(d['clause'], d['said']) for d in body['dropped']], [('R1.2', None)])
        self.assertEqual(len(body['refused']), 3, body['refused'])
        self.assertEqual(self.listed(), [])

    def test_a_reply_that_is_not_json_or_not_the_agreed_shape_drafts_nothing_and_says_so(self):
        for content in ('not json at all', '[]', '{"items": "R1.2"}', '{"items": {"R1.2": []}}', '{"rules": []}'):
            with self.subTest(content=content):
                self.drafter = started(self)
                self.drafter.__class__ = RawDrafter
                self.drafter.content = content
                said = self.draft('R1.2', status=502, headers=EN)
                self.assertIn('agreed JSON', said['error'])
                self.assertEqual(self.listed(), [])

    def test_the_validator_refuses_unhashable_fields_instead_of_raising_a_type_error(self):
        from tests.test_rule_items import check, plain
        from ontology_poc_generator import rule_items
        for proposal in (plain({'all': [{**_FLOW, 'op': ['gt']}]}), plain({'all': [{'form': 'relation', 'left': 'flow_rate', 'op': {'gt': 1}, 'right': 'flow_setpoint'}]}),
                         plain({'all': [{'form': 'duration', 'of': _FLOW, 'at_least': {'value': 3, 'unit': ['s']}}]}),
                         plain({'all': [_FLOW]}, then={'ordered': 'yes', 'results': _PRIMING})):
            with self.subTest(proposal=proposal), self.assertRaises(rule_items.RuleItemRefused):
                check(proposal)
        self.assertEqual(rule_items.forms_used({'when': None, 'then': _PRIMING}), ['reach'])   # a plain list of results, as a proposal writes it


class ScorerCompareTests(unittest.TestCase):
    def test_a_missing_item_beside_an_extra_one_is_compared_without_a_crash(self):
        """The first real-model run: R2.1 drafted another reading, so the hand-written R2.1 (then written as a list) was missing beside an extra item."""
        module = scorer()
        expected = [as_drafted('R2.1')]
        other = {'id': 'reqrule:0123456789ab-m1', 'clause': 'R2.1', 'kind': 'state', 'start': None, 'when': {'all': [{'form': 'value', 'term': 'dose_mode', 'equals': '1'}]},
                 'then': {'ordered': False, 'results': [{'form': 'set', 'term': 'pump_run_cmd', 'to': '0'}]}, 'links': []}
        stale = {**other, 'id': 'reqrule:0123456789ab-a'}   # an item this action did not draft: not scored
        body = {'drafted': [{'id': other['id']}], 'refused': [{'clause': 'R2.1', 'reason': 'kind is event or state'}], 'dropped': [], 'covered': []}
        report = module.compare(expected, [other, stale], body)
        c = report['clauses'][0]
        self.assertEqual((c['matched'], c['extra'], c['missing'], c['refused'], c['drafted']), (0, 1, 1, 1, 1))
        self.assertEqual(c['close'], [{'same_forms': False, 'same_terms': True}])   # value against the hand-written value_set; the same two terms
        self.assertEqual(c['reasons'], ['kind is event or state'])
        self.assertEqual(report['totals']['refused'], 1)

    def test_the_raw_replies_are_saved_beside_the_report_without_the_key(self):
        import tempfile
        module = scorer()
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            with mock.patch.dict('os.environ', {'OPENROUTER_API_KEY': 'sk-or-not-a-real-key'}):
                module.score(module.Recorded(RECORDED), out)
            replies = [json.loads(line) for line in (out / 'replies.jsonl').read_text(encoding='utf-8').splitlines()]
            self.assertEqual(len(replies), 3)
            self.assertEqual([r['call'] for r in replies], [1, 2, 3])
            self.assertEqual({r['model'] for r in replies}, {'recorded'})
            self.assertEqual(json.loads(replies[0]['content'])['items'][0]['clause'], 'R1.1')
            self.assertEqual(replies[0]['clauses'][:2], ['R1.1', 'R1.2'])
            for f in out.iterdir():
                self.assertNotIn('sk-or-not-a-real-key', f.read_text(encoding='utf-8'), f.name)
