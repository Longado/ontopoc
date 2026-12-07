"""A7, an AI-generated derived property: a property of a type whose value for each row comes from the model, built on the pipelines' LLM step (the same prompt
compiler, answer check, kept answers, batching and limits) and its sample review (the same labels, count and pass bar). Walked through the real service on the 45
planted tickets with two builders, a viewer and an admin; the model is a fake one that answers by keyword and keeps every request it was sent.

The eight rules of the round, one test each: an unreviewed AI property is not confirmed; its proposer does not confirm it; a prompt (or model) change sends it back;
a column marked "don't send" cannot be chosen and never reaches a request; an answer off the list is refused and counted, never coerced; a new data version marks
the values stale; Q&A over an unconfirmed one is refused, labelled AI-generated, with who can confirm; a token neither creates nor confirms one."""
import json
import unittest

import tests  # noqa: F401  the package turns the model-text check on
from ontology_poc_generator.pipeline_llm import SYSTEM_PROMPT, effective, parse_reply
from ontology_poc_generator.recognition import ModelCompletion
from tests.test_object_relations import table_csv
from tests.test_object_types import TABLES
from tests.test_pipeline_llm import CATEGORIES, TICKETS, RowModel, keyword_answer
from tests.test_token_no_confirm import bearer
from tests.test_two_person import SigningTestCase
from tests.test_access import Client

TICKET_TABLE = [t for t in TABLES if t['filename'].startswith('售后工单')]
TICKET = {'english_name': 'ticket', 'name': '售后工单', 'dataset': '售后工单', 'key': ['工单号'],
          'properties': [{'column': c} for c in ('订单号', '问题类型', '问题描述', '处理状态', '负责工程师')]}
AI = {'type': 'ticket', 'english_name': 'issue_class', 'name': '工单类别', 'prompt': '这张售后工单属于哪一类：$问题描述',
      'output': {'kind': 'choice', 'choices': CATEGORIES}, 'min_match': 17}
ENGINEERS = {r['负责工程师'] for r in TICKETS}
AI_PATH = '/api/workspace/types/derived/ai'
DEFECTS = {'start': 'ticket', 'where': [{'field': '工单类别', 'equals': '质量缺陷'}], 'via': [], 'group_by': None, 'share': None, 'measure': None}


class QuestionAndRowModel(RowModel):
    """The row judge's answers by keyword, and for a question the query counting the tickets the property calls 质量缺陷."""

    def complete_json(self, *, system_prompt, user_prompt, timeout_seconds=None):
        if system_prompt == SYSTEM_PROMPT:
            return super().complete_json(system_prompt=system_prompt, user_prompt=user_prompt, timeout_seconds=timeout_seconds)
        asked = json.loads(user_prompt)['asked']
        return ModelCompletion('test', 'test-model', json.dumps({'questions': [{'question': asked, 'reasoning': 'r', 'query': DEFECTS, 'definitions_used': []}]}, ensure_ascii=False))


class AiPropertyCase(SigningTestCase):
    def team(self, base):
        team = self.people(base, 'ann', 'bob', 'vera', roles={'vera': 'viewer'})
        ann, bob = team['ann'], team['bob']
        self.assertEqual(ann.post('/api/workspace/datasets/upload', {'files': TICKET_TABLE})[0], 200)
        self.assertEqual(ann.post('/api/workspace/types', TICKET)[0], 200)
        shown = bob.get('/api/workspace/types/ticket')[1]
        status, body = bob.post('/api/workspace/types/confirm', {'id': 'ticket', 'version': shown['version'], 'seen': shown['seen']})
        self.assertEqual(status, 200, body)
        status, body = ann.post('/api/workspace/types/privacy', {'id': 'ticket', 'column': '负责工程师', 'hide_values': True})   # who handled it is never sent
        self.assertEqual(status, 200, body)
        return team

    def line(self, client, name='issue_class'):
        status, body = client.get('/api/workspace/types/ticket/derived')
        self.assertEqual(status, 200, body)
        return next((d for d in body['derived'] if d['id'] == name), None)

    def act(self, client, route, **more):
        return client.post(f'{AI_PATH}/{route}', {'type': 'ticket', 'english_name': AI['english_name'], **more})

    def create(self, client, payload=AI):
        status, body = client.post(AI_PATH, payload)
        self.assertEqual(status, 200, body)
        return body

    def review(self, client, answer=keyword_answer):
        """20 different rows drawn and labelled with what `answer` makes of each description, then the labelled rows run and counted."""
        status, drawn = self.act(client, 'draw', n=20, seed=1)
        self.assertEqual(status, 200, drawn)
        self.assertEqual(drawn['fields'], ['问题描述'])
        labels = [{'fields': r['fields'], 'expected': answer(r['fields']['问题描述'])} for r in drawn['rows']]
        status, saved = self.act(client, 'label', labels=labels)
        self.assertEqual((status, saved['saved']), (200, 20), saved)
        status, counted = self.act(client, 'review')
        self.assertEqual(status, 200, counted)
        return counted

    def confirm(self, client, name='issue_class'):
        line = self.line(client, name)
        return client.post('/api/workspace/types/derived/confirm', {'type': 'ticket', 'english_name': name, 'version': line['version'], 'seen': line['seen']})

    def confirmed(self, team):
        """Ann proposes, reviews and computes it; Bob confirms it."""
        self.create(team['ann'])
        self.assertTrue(self.review(team['ann'])['passed'])
        self.assertEqual(self.act(team['ann'], 'recompute')[0], 200)
        status, body = self.confirm(team['bob'])
        self.assertEqual(status, 200, body)


class AiPropertyTests(AiPropertyCase):
    def test_1_an_unreviewed_ai_property_cannot_be_confirmed(self):
        model = RowModel()
        with self.service(gateway=model) as (base, _):
            team = self.team(base)
            self.create(team['ann'])
            self.assertEqual(self.line(team['ann'])['state'], 'checked')
            status, body = self.act(team['ann'], 'recompute')
            self.assertEqual(status, 200, body)
            line = self.line(team['bob'])
            self.assertTrue(line['ai_generated'])
            self.assertFalse(line['ai']['review']['passed'])
            self.assertFalse(line['can_confirm'])
            status, body = self.confirm(team['bob'])
            self.assertEqual(status, 409, body)
            self.assertIn('样本审核', body['error'])
            self.assertEqual(self.line(team['bob'])['state'], 'checked')

    def test_2_the_proposer_cannot_confirm_it(self):
        model = RowModel()
        with self.service(gateway=model) as (base, _):
            team = self.team(base)
            self.create(team['ann'])
            counted = self.review(team['ann'])
            self.assertEqual((counted['total'], counted['matched'], counted['passed']), (20, 20, True), counted)
            self.assertEqual(self.act(team['ann'], 'recompute')[0], 200)
            self.assertFalse(self.line(team['ann'])['can_confirm'])
            status, body = self.confirm(team['ann'])
            self.assertEqual(status, 403, body)
            self.assertEqual(self.line(team['ann'])['state'], 'checked')
            self.assertTrue(self.line(team['bob'])['can_confirm'])
            self.assertIn('Bob', self.line(team['ann'])['confirmers'])
            status, body = self.confirm(team['bob'])
            self.assertEqual(status, 200, body)
            self.assertEqual(self.line(team['bob'])['state'], 'confirmed')

    def test_3_a_prompt_change_sends_it_back_and_so_does_a_model_change(self):
        model = RowModel()
        with self.service(gateway=model) as (base, _):
            team = self.team(base)
            self.confirmed(team)
            line = self.line(team['ann'])
            status, body = team['ann'].post(f'{AI_PATH}/update', {**AI, 'prompt': '这张工单说的是哪一类问题：$问题描述', 'version': line['version']})
            self.assertEqual(status, 200, body)
            self.assertTrue(body['reset'])
            line = self.line(team['ann'])
            self.assertEqual(line['state'], 'checked')
            self.assertFalse(line['ai']['review']['passed'])   # the count was made with the old prompt
            self.assertTrue(line['ai']['review']['needs_rerun'])
            self.assertEqual(self.confirm(team['bob'])[0], 409)
            # the model the service uses changes: nothing is computed with it until the property is saved with it, which sends it back again
            status, counted = self.act(team['ann'], 'review')   # the labels stay with the property: the count is made again with the new prompt
            self.assertEqual((status, counted['passed']), (200, True), counted)
            self.assertEqual(self.act(team['ann'], 'recompute')[0], 200)
            self.assertEqual(self.confirm(team['bob'])[0], 200)
            model.model = 'another-model'
            status, body = self.act(team['ann'], 'recompute')
            self.assertEqual(status, 409, body)
            self.assertIn('another-model', body['error'])
            line = self.line(team['ann'])
            status, body = team['ann'].post(f'{AI_PATH}/update', {**AI, 'prompt': '这张工单说的是哪一类问题：$问题描述', 'version': line['version']})
            self.assertEqual(status, 200, body)
            line = self.line(team['ann'])
            self.assertEqual((line['state'], line['ai']['model']), ('checked', 'another-model'))

    def test_4_a_dont_send_column_cannot_be_chosen_and_never_reaches_the_request(self):
        model = RowModel()
        with self.service(gateway=model) as (base, _):
            team = self.team(base)
            ann = team['ann']
            status, body = ann.post(AI_PATH, {**AI, 'prompt': '$问题描述（处理人：$负责工程师）属于哪一类'})
            self.assertEqual(status, 400, body)
            self.assertIn('负责工程师', body['error'])
            self.assertIn('不发送', body['error'])
            self.assertIsNone(self.line(ann))
            self.create(ann)
            line = self.line(ann)
            self.assertNotIn('负责工程师', line['ai']['allowed'])
            self.assertIn('负责工程师', line['ai']['unsent'])
            self.review(ann)
            self.assertEqual(self.act(ann, 'recompute')[0], 200)
            self.assertTrue(model.requests)
            for request in model.requests:
                self.assertEqual(set(request['inputs']), {'问题描述'})
                self.assertFalse(any(e in json.dumps(request, ensure_ascii=False) for e in ENGINEERS))
            # a column it reads marked "don't send" after the fact: nothing more is sent
            asked = len(model.requests)
            self.assertEqual(ann.post('/api/workspace/types/privacy', {'id': 'ticket', 'column': '问题描述', 'hide_values': True})[0], 200)
            status, body = self.act(ann, 'recompute')
            self.assertEqual(status, 409, body)
            self.assertIn('问题描述', body['error'])
            self.assertEqual(self.act(ann, 'review')[0], 409)
            self.assertEqual(len(model.requests), asked)

    def test_5_an_answer_off_the_list_is_refused_and_counted(self):
        off = lambda text: '退货' if '破损' in text else keyword_answer(text)
        model = RowModel(answer=off)
        with self.service(gateway=model) as (base, _):
            team = self.team(base)
            self.create(team['ann'])
            status, body = self.act(team['ann'], 'recompute')
            self.assertEqual(status, 200, body)
            broken = [r for r in TICKETS if '破损' in r['问题描述']]
            self.assertTrue(broken)
            self.assertEqual(body['counts']['refused'], len(broken), body)
            self.assertEqual(body['refused_answers'], {'退货': len(broken)})
            self.assertEqual(body['counts']['answered'], len(TICKETS) - len(broken))
            line = self.line(team['ann'])
            self.assertEqual(line['trial']['numbers']['with_value'], len(TICKETS) - len(broken))
            self.assertTrue(any(str(len(broken)) in l['text'] and '不在' in l['text'] for l in line['trial']['lines']), line['trial']['lines'])
            shown = team['ann'].get('/api/workspace/types/ticket/objects')[1]
            cells = [row[0] for row in shown['rows']]
            self.assertNotIn('退货', cells)   # never coerced into a value
            self.assertTrue(shown['columns'][0]['ai_generated'])
        # a number outside its range is refused the same way (the step's own answer check)
        eff = effective({'name': '紧急程度', 'template': 'empty', 'prompt': '$x', 'output': 'number', 'range': [1, 5]})
        self.assertEqual(parse_reply(eff, {'answer': 9})['status'], 'off_list')
        self.assertEqual(parse_reply(eff, {'answer': 4})['values'], [4])

    def test_6_a_new_data_version_marks_the_values_stale(self):
        model = RowModel()
        with self.service(gateway=model) as (base, _):
            team = self.team(base)
            self.confirmed(team)
            line = self.line(team['ann'])
            self.assertFalse(line['ai']['values']['stale'])
            self.assertEqual(line['trial']['numbers']['with_value'], len(TICKETS))
            changed = [dict(r) for r in TICKETS]
            changed[0]['问题描述'] = '客户反映包装破损，外壳有裂纹。'
            status, body = team['ann'].post('/api/workspace/datasets/upload', {'files': [table_csv('售后工单.csv', changed, target='售后工单', mode='overwrite')]})
            self.assertEqual(status, 200, body)
            line = self.line(team['ann'])
            self.assertTrue(line['ai']['values']['stale'])
            self.assertEqual(line['trial']['numbers']['with_value'], 0)   # the values of the old version are not given for the new one
            self.assertEqual(line['state'], 'needs_look')
            asked = len(model.requests)
            status, body = self.act(team['ann'], 'recompute')
            self.assertEqual(status, 200, body)
            self.assertEqual(len(model.requests) - asked, 1)   # only the one changed description is asked; the rest are the kept answers
            line = self.line(team['ann'])
            self.assertFalse(line['ai']['values']['stale'])
            self.assertEqual(line['trial']['numbers']['with_value'], len(TICKETS))

    def test_7_qa_over_an_unconfirmed_ai_property_is_refused_and_labelled(self):
        model = RowModel()
        with self.service(gateway=model) as (base, _):
            team = self.team(base)
            self.create(team['ann'])
            asked = len(model.requests)
            status, body = team['bob'].post('/api/workspace/ask', {'question': '工单类别是质量缺陷的工单有几张？'})
            self.assertEqual(status, 200, body)
            self.assertEqual(body['status'], 'refused', body)
            line = next(d for d in body['refusal']['definitions'] if d['id'] == 'derived:ticket:issue_class')
            self.assertTrue(line['ai_generated'])
            self.assertIn('AI 生成', line['text'])
            self.assertIn('Bob', line['who_can_confirm'])
            self.assertIn('Bob', line['text'])
            self.assertEqual(len(model.requests), asked)   # refused before any model call

    def test_8_a_token_can_neither_create_nor_confirm_one(self):
        model = RowModel()
        with self.service(gateway=model) as (base, _):
            team = self.team(base)
            token = team['bob'].post('/api/auth/tokens', {'label': 'agent', 'scope': 'all'})[1]['token']
            agent = Client(base)
            status, body = agent.post(AI_PATH, AI, **bearer(token))
            self.assertEqual(status, 403, body)
            self.assertTrue(body['needs_person'])
            status, body = agent.post('/api/workspace/types/derived', {**AI, 'kind': 'ai'}, **bearer(token))   # nor through the door of the other kinds
            self.assertEqual(status, 400, body)
            self.assertIsNone(self.line(team['bob']))
            for route in ('draw', 'label', 'review', 'recompute', 'update'):
                status, body = agent.post(f'{AI_PATH}/{route}', {'type': 'ticket', 'english_name': 'issue_class'}, **bearer(token))
                self.assertEqual((status, body.get('needs_person')), (403, True), route)
            self.create(team['ann'])
            self.review(team['ann'])
            self.assertEqual(self.act(team['ann'], 'recompute')[0], 200)
            line = self.line(team['bob'])
            status, body = agent.post('/api/workspace/types/derived/confirm', {'type': 'ticket', 'english_name': 'issue_class', 'version': line['version'], 'seen': line['seen']},
                                      **bearer(token))
            self.assertEqual(status, 403, body)
            self.assertTrue(body['needs_person'])
            self.assertEqual(self.line(team['bob'])['state'], 'checked')

    def test_a_confirmed_ai_property_answers_in_qa_labelled_ai_generated(self):
        model = QuestionAndRowModel()
        with self.service(gateway=model) as (base, _):
            team = self.team(base)
            self.confirmed(team)
            status, body = team['vera'].post('/api/workspace/ask', {'question': '工单类别是质量缺陷的工单有几张？'})
            self.assertEqual((status, body['status']), (200, 'answered'), body)
            self.assertEqual(body['answer']['total'], sum(keyword_answer(r['问题描述']) == '质量缺陷' for r in TICKETS))
            used = next(d for d in body['definitions'] if d['id'] == 'derived:ticket:issue_class')
            self.assertTrue(used['ai_generated'])
            self.assertTrue(used['says'].startswith('AI 生成'))


SUMMARY = {**AI, 'english_name': 'issue_summary', 'name': '问题一句话', 'prompt': '用一句话说这张工单的问题：$问题描述', 'output': {'kind': 'text', 'max_chars': 60}}
SAID = '设备运行一段时间以后外壳明显发热需要尽快上门检查'   # a sentence the model writes: marked at the door (check D-1)


class ModelTextDoorTests(AiPropertyCase):
    """Check D-1: a short text the model wrote for each row goes out only where it is labelled AI-generated, the exits listed in model_text.ALLOWED."""

    def test_a_short_text_the_model_wrote_goes_out_labelled(self):
        from ontology_poc_generator import model_text
        model = RowModel(answer=lambda text: SAID)
        with self.service(gateway=model) as (base, _):
            team = self.team(base)
            ann = team['ann']
            self.create(ann, SUMMARY)
            status, body = ann.post(f'{AI_PATH}/recompute', {'type': 'ticket', 'english_name': 'issue_summary'})
            self.assertEqual((status, body['counts']['answered']), (200, len(TICKETS)), body)
            line = self.line(ann, 'issue_summary')
            self.assertTrue(line['ai_generated'])
            self.assertIn(SAID, [e['value'] for e in line['trial']['examples']])
            shown = ann.get('/api/workspace/types/ticket/objects')[1]
            self.assertTrue(shown['columns'][0]['ai_generated'])
            self.assertIn(SAID, [row[0] for row in shown['rows']])
            status, table = ann.post('/api/workspace/explore/table', {'query': {'type': 'ticket'}})
            self.assertEqual(status, 200, table)
            self.assertTrue(any(SAID in json.dumps(r, ensure_ascii=False) for r in table['rows']))
            places = {(e, w) for e, w, _ in model_text.SEEN_ALLOWED}
            self.assertIn(('http', 'GET /api/workspace/types/ticket/derived'), places)
            self.assertIn(('http', 'GET /api/workspace/types/ticket/objects'), places)


if __name__ == '__main__':
    unittest.main()
