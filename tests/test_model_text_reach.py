"""Check D-1 meets real model text at each exit: the model's words come in at the door (agent_harness.ask_model, through a
fake model) and go out through the product's own routes, so that the Ask reply, the kept answer, the MCP ask tool, a run
of the team's question list, a kept assistant turn and an approval notice each see them. Where the product shows them it
labels them, and the tests say where."""
import json
import unittest
from http.client import HTTPException

import tests  # noqa: F401  the package turns the check on (tests/__init__.py), also when this file runs alone
from ontology_poc_generator import ask_budget, mcp_server, model_text
from tests.test_action_drafts_main import Model, Workspace, draft
from tests.test_needed_questions import REFUSED, ByQuestion, NeededCase
from tests.test_pipeline_assist import Assistant, DRAFT_SPEC, PIPELINES, SENTENCE, AssistantTests
from tests.test_two_person import SigningTestCase
from tests.test_which_ones import Sample, Scripted, item
from tests.test_workspace_questions import AskModel, QuestionTests

LONG_KEY = '客户要求推迟到下周三再交货的那一张补单'   # a key value the model wrote: prose, not in the question
SUMMARY = '先把已经取消的订单全部剔除掉，再按照客户把订单金额加起来'


def load_tests(loader, standard, pattern):   # the helper classes lent below keep their own tests where they are defined
    suite = loader.suiteClass()
    for case in (AskReach, LookupReach, NeededReach, AssistantReach):
        suite.addTests(loader.loadTestsFromTestCase(case))
    return suite


class Session:
    def __init__(self, body):
        self.body = body

    def request(self, path, payload=None):
        return self.body


def seen(exit, where, key_start=''):
    return any(e == exit and w == where and k.startswith(key_start) for e, w, k in model_text.SEEN_ALLOWED)


class AskReach(SigningTestCase):
    team, confirm, confirmed_orders, ask = QuestionTests.team, QuestionTests.confirm, QuestionTests.confirmed_orders, QuestionTests.ask

    def test_a_reasoning_the_product_reshapes_is_still_caught_in_the_reason(self):
        """_for_reader drops the sentence about the JSON format and joins what is left with its own: the model's first sentence is still there."""
        reasoning = '要按周分组，但是订单数据里没有按周分组的写法。所以 query 为 null，missing 为 query_language。'
        with self.service(gateway=AskModel({'reasoning': reasoning, 'query': None, 'missing': 'query_language', 'definitions_used': []})) as (base, out):
            team = self.team(base)
            self.confirmed_orders(team)
            status, body = self.ask(team['ann'], '每周有多少订单？')
            self.assertEqual((status, body['status']), (200, 'query_limit'), body)
            self.assertNotEqual(body['reason'], reasoning)   # reshaped, not copied whole
            self.assertIn('要按周分组，但是订单数据里没有按周分组的写法', body['reason'])
            lean = mcp_server.ask(Session(body), {'question': '每周有多少订单？'})   # the MCP ask tool, checked at its boundary
            self.assertEqual(lean['reason'], body['reason'])

    def test_a_reason_with_none_of_the_models_sentences_left_is_not_labelled_as_the_models(self):
        """The reasoning talks only about the JSON it wrote: _for_reader leaves all of it out and the reason is the service's own sentence."""
        with self.service(gateway=AskModel({'reasoning': '所以 query 为 null，missing 为 query_language。', 'query': None, 'missing': 'query_language', 'definitions_used': []})) as (base, out):
            team = self.team(base)
            self.confirmed_orders(team)
            status, body = self.ask(team['ann'], '每周有多少订单？')
            self.assertEqual((status, body['status'], body['reason']), (200, 'query_limit', '现在的查询写法还表达不了这个问题。'), body)
            self.assertNotIn('reason_from_model', body)
            self.assertEqual([s.get('from_model') for s in body['steps'] if s.get('failed')], [None])   # the Result step is the service's too
            self.assertNotIn('reason_from_model', team['ann'].get(f'/api/workspace/ask/{body["id"]}')[1])   # and kept so

    def test_an_accepted_draft_reaches_the_mcp_ask_tool_and_its_approval_reaches_a_notice(self):
        limits = (ask_budget.PERSON_LIMIT, ask_budget.TOKEN_LIMIT)
        ask_budget.PERSON_LIMIT = ask_budget.TOKEN_LIMIT = 10000
        case, model = Workspace(), Model()
        case.setUp()
        try:
            with case.service(gateway=model) as (base, folder):
                team = case.setup(base, 'some')
                ann, bob, carl = team['ann'], team['bob'], team['carl']
                carl_id = case.user_id(team['admin'], 'carl')
                self.assertEqual(ann.post('/api/workspace/actions/notify', {'action': '新建订单', 'recipients': [{'kind': 'people', 'user_ids': [carl_id]}]})[0], 200)
                model.replies = [draft('新建订单', {'订单号': LONG_KEY}, {'金额': '1200', '状态码': '1', '客户编号': 'KH001'}, '电话下单')]
                status, body = ann.post('/api/workspace/ask', {'question': '新建一张补单，金额 1200，客户 KH001'})
                self.assertEqual((status, body['status']), (200, 'draft'), body)
                self.assertIn(LONG_KEY, json.dumps(body['steps'], ensure_ascii=False))   # the Result step says the key the model wrote
                self.assertIs(body['quotes_model'], True)   # and says that it quotes the model: on the answer and on the step whose sentence quotes it
                self.assertEqual([s.get('quotes_model') for s in body['steps']], [None, None, True])
                self.assertIs(ann.get(f'/api/workspace/ask/{body["id"]}')[1]['quotes_model'], True)   # kept and reopened so
                self.assertIs(mcp_server.ask(Session(body), {'question': '新建一张补单，金额 1200，客户 KH001'})['quotes_model'], True)
                self.assertTrue(seen('mcp', 'ask', 'draft.'), model_text.SEEN_ALLOWED)   # the draft's own fields, allowed as the model's proposal
                status, made = ann.post('/api/workspace/actions/submit', body['draft']['submit'])
                self.assertEqual(status, 200, made)
                status, decided = bob.post('/api/workspace/actions/decide', {'id': made['record'], 'decision': 'approve'})
                self.assertEqual((status, decided.get('state')), (200, 'approved'), decided)
                self.assertIn(LONG_KEY, carl.get('/api/workspace/notices')[1]['notices'][0]['text'])
                self.assertTrue(seen('record', 'notice/approved', 'text'), model_text.SEEN_ALLOWED)
        finally:
            case.doCleanups()
            ask_budget.PERSON_LIMIT, ask_budget.TOKEN_LIMIT = limits


class LookupReach(Sample):   # Sample has helpers only

    def test_a_lookup_that_finds_nothing_says_the_key_the_model_wrote(self):
        model = Scripted('not json')
        with self.service(gateway=model) as (base, out):
            ann = self.setup(base, view=False)['ann']
            body = self.ask(ann, model, '这个订单的金额？', item({'start': 'order', 'lookup': {'订单号': LONG_KEY}}))
            self.assertEqual(body['status'], 'no_data', body)
            self.assertIn(LONG_KEY, body['reason'])


class NeededReach(NeededCase):
    def test_a_run_of_the_question_list_keeps_and_shows_the_models_reason_labelled(self):
        question, unset = '订单颜色有几种？', '订单尺寸有几种？'
        reasoning = '订单表里没有颜色这一列，所以回答不了这个问题'
        unset_reasoning = '订单表里没有尺寸这一列，所以也回答不了这个问题'
        replies = {question: [{'reasoning': reasoning, 'query': None, 'missing': 'ontology'}], unset: [{'reasoning': unset_reasoning, 'query': None, 'missing': 'ontology'}]}
        with self.service(gateway=ByQuestion(replies)) as (base, out):
            team = self.team(base)
            self.write(team['ann'], question, REFUSED)
            self.confirm(team['bob'], question)
            self.write(team['ann'], unset)   # no expectation: what it came back as is shown as the answer
            results = self.results(self.run_list(team['bob'], 1))
            result = results[question]
            self.assertEqual((result['outcome'], result['reason']), ('no_answer', reasoning))
            self.assertIs(result['reason_from_model'], True)   # the reason is the model's own words: said so where it is shown, and where the run keeps it
            answer = results[unset]
            self.assertEqual((answer['outcome'], answer['answer']['reason']), ('no_expectation', unset_reasoning))
            self.assertIs(answer['answer']['reason_from_model'], True)
            self.assertTrue(seen('record', 'needed_result', 'asks[0].reason'), model_text.SEEN_ALLOWED)   # each kept ask carries it too
            self.assertTrue(seen('http', 'GET /api/workspace/needed', 'questions['), model_text.SEEN_ALLOWED)


@unittest.skipUnless(model_text._MODE == '1', 'the exit raises only under ONTOPOC_MODEL_TEXT_CHECK=1')
class AssistantReach(SigningTestCase):
    team = AssistantTests.team

    def test_a_kept_turn_meets_the_ai_drafts_words_and_an_outcome_that_carries_them_fails(self):
        steps = [{'summary': SUMMARY, 'step': {'type': 'transform', 'from': 'o', 'operators': [{'op': 'filter', 'where': {'all': [{'column': '状态码', 'cmp': 'ne', 'meaning': '已取消'}]}}]}}]
        with self.service(gateway=Assistant(steps=steps)) as (base, out):
            ann = self.team(base)['ann']
            status, drafted = ann.post(f'{PIPELINES}/ai/draft', {'spec': DRAFT_SPEC, 'selected': ['o'], 'text': SENTENCE})
            self.assertEqual(status, 200, drafted)
            self.assertEqual(drafted['steps'][0]['summary'], SUMMARY)
            status, turn = ann.post('/api/workspace/assistant/turns', {'mode': 'pipeline', 'message': SENTENCE, 'scope': {}, 'card': {'kind': 'pipeline_draft', 'steps': drafted['steps']}})
            self.assertEqual(status, 200, turn)
            self.assertTrue(seen('record', 'assistant_turn', 'card.steps[0].summary'), model_text.SEEN_ALLOWED)
            before = len(model_text.LEAKS)
            try:   # the outcome names the draft in the model's words: the exit fails, and the reply does not go out as a 200
                self.assertNotEqual(ann.post(f'/api/workspace/assistant/turns/{turn["id"]}/outcome', {'state': 'saved', 'name': SUMMARY})[0], 200)
            except (HTTPException, OSError):
                pass
            self.assertTrue(any('record assistant_turn key outcome.name' in leak for leak in model_text.LEAKS[before:]), model_text.LEAKS[before:])
            del model_text.LEAKS[before:]
