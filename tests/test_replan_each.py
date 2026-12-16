"""Row 34: the multi-step Q&A may plan again after any step that returned rows, not only after an empty one. The question writer marks a step it wants to look at
(`"review": true`); once that step has run, the writer is shown the results so far (under the asker's access: `_told`, as for a re-plan after an empty step) and
the steps it planned for the rest, and answers either {"keep": true} or the steps it now wants for the rest. Every look is a model call counted against the
question's call budget (ONTOPOC_ASK_CALLS, 3 unless set), and every one is recorded on the answer (`revisions`): after which step, kept or changed, and why in the
model's words, marked as the model's. Recorded replies only: no real model."""
import json
import os
from unittest import mock

from ontology_poc_generator.recognition import RecognitionError
from tests.test_ask_in_steps import (CHAIN, MOTOR, MOTOR_CUSTOMERS, QUESTION, SOURCES, TABLES, THEIR_TICKETS, MOTOR_CUSTOMERS_SQL, PlanModel, StepsCase, planted_sql)
from tests.test_ask_threads import ThreadCase
from tests.test_relations_many import table

REVIEWED = {**CHAIN, 'steps': [CHAIN['steps'][0], {**CHAIN['steps'][1], 'review': True}, CHAIN['steps'][2]]}   # look after step 2, the customers
THEIR_ORDERS = 'SELECT count(o) FROM (o:订单)-[:订单属于客户]->(c:客户) WHERE c IN (STEP 2)'
CHANGE = {'reasoning': '客户有 24 个，改数他们的订单更直接', 'steps': [{'purpose': '这些客户的订单', 'query': THEIR_ORDERS}]}
KEEP = {'keep': True, 'reasoning': '客户数合理，照原计划数工单'}
ORDERS_OF_MOTOR_CUSTOMERS = f'''SELECT count(*) FROM "订单" WHERE "客户编号" IN ({MOTOR_CUSTOMERS_SQL})'''


class Flagged:
    """The asks of these tests carry the flag that turns the looks on (review: steps), as the Q&A page's do."""

    def ask(self, client, question=QUESTION, conversation=None, **more):
        return client.post('/api/workspace/ask', {'question': question, 'writes': 'steps', 'review': 'steps', **({'conversation': conversation} if conversation else {})}, **more)

    def start(self, client, question=QUESTION, **more):
        return client.post('/api/workspace/ask', {'question': question, 'thread': 'new', 'review': 'steps'}, **more)

    def follow(self, client, thread, question='那这些客户有多少个？', **more):
        return client.post('/api/workspace/ask', {'question': question, 'thread': thread, 'review': 'steps'}, **more)


class ReviewTests(Flagged, StepsCase):
    def test_a_step_the_writer_marked_is_looked_at_and_the_rest_is_changed(self):
        model = PlanModel(REVIEWED, CHANGE)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            status, body = self.ask(team['ann'])
            truth = planted_sql().execute(ORDERS_OF_MOTOR_CUSTOMERS).fetchone()[0]
            self.assertEqual((status, body['status'], body['answer']['total']), (200, 'answered', truth), body)
            self.assertNotEqual(truth, 36)   # the changed step is what answered, not the planned one
            self.assertEqual(len(model.requests), 2)   # the plan, and the look
            self.assertEqual([(s['step'], s['status']) for s in body['trace']], [(1, 'answered'), (2, 'answered'), (3, 'answered')])
            self.assertEqual(body['trace'][2]['written'], THEIR_ORDERS)
            (revision,) = body['revisions']
            self.assertEqual({k: revision[k] for k in ('after_step', 'kept', 'steps')}, {'after_step': 2, 'kept': False, 'steps': [3]})
            (dropped,) = revision['dropped']   # the step the change replaced, kept with the number it was planned under: the new step 3 is another
            self.assertEqual((dropped['planned_n'], dropped['written'], dropped['purpose']), (3, THEIR_TICKETS, CHAIN['steps'][2]['purpose']))
            self.assertEqual((revision['reason'], revision['from_model']), (CHANGE['reasoning'], True))   # the model's words, marked as the model's
            seen = model.requests[1]['replan']
            self.assertEqual((seen['after_step'], seen['steps_left']), (2, 3))
            self.assertEqual([(r['step'], r['result'], r['found']) for r in seen['results']], [(1, 'found', 3), (2, 'found', 24)])
            self.assertEqual(seen['remaining'], [{'step': 3, 'query': THEIR_TICKETS}])
            kept = team['ann'].get(f'/api/workspace/ask/{body["id"]}')[1]
            self.assertEqual(kept['revisions'], body['revisions'])

    def test_keeping_the_plan_is_recorded_and_counts_as_a_call(self):
        model = PlanModel(REVIEWED, KEEP)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            body = self.ask(team['ann'])[1]
            self.assertEqual((body['status'], body['answer']['total'], len(model.requests)), ('answered', 36, 2), body)   # the check was a call
            (revision,) = body['revisions']
            self.assertEqual({k: revision[k] for k in ('after_step', 'kept')}, {'after_step': 2, 'kept': True})
            self.assertEqual((revision['reason'], revision['from_model']), (KEEP['reasoning'], True))

    def test_a_plan_with_no_marked_step_makes_one_call_and_has_no_revisions(self):
        model = PlanModel(CHAIN)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            body = self.ask(team['ann'])[1]
            self.assertEqual((body['status'], len(model.requests)), ('answered', 1))
            self.assertNotIn('revisions', body)

    def test_the_call_budget_holds_and_is_a_setting(self):
        four = {'steps': [{'purpose': 'a', 'query': MOTOR, 'review': True}, {'purpose': 'b', 'query': MOTOR, 'review': True}, {'purpose': 'c', 'query': MOTOR, 'review': True},
                          {'purpose': 'd', 'query': MOTOR}]}
        for budget, calls in ((None, 3), ('2', 2), ('1', 1), ('5', 4)):   # the plan, then a look after each marked step the budget lets
            model = PlanModel(four, KEEP)
            env = {} if budget is None else {'ONTOPOC_ASK_CALLS': budget}
            with mock.patch.dict(os.environ, env), self.service(gateway=model) as (base, out):
                team = self.planted_team(base)
                body = self.ask(team['ann'], '电机类产品有哪些？')[1]
                self.assertEqual((body['status'], len(model.requests)), ('answered', calls), (budget, body))
                self.assertEqual(len(body.get('revisions', [])), calls - 1)

    def test_a_change_that_cannot_be_used_leaves_the_plan_and_says_so(self):
        for second in ('not json', {'steps': []}, {'steps': [{'purpose': 'x', 'query': 'SELECT count(o) FROM (o:订单)'}] * 5},
                       {'steps': [{'purpose': 'x', 'query': 'SELECT count(c) FROM (c:客户) WHERE c IN (STEP 9)'}]}):
            model = PlanModel(REVIEWED, second)
            with self.service(gateway=model) as (base, out):
                team = self.planted_team(base)
                body = self.ask(team['ann'])[1]
                self.assertEqual((body['status'], body['answer']['total'], len(model.requests)), ('answered', 36, 2), (second, body))   # no repair of a look
                (revision,) = body['revisions']
                self.assertEqual((revision['kept'], revision['unusable']), (True, True))

    def test_a_gateway_error_on_the_look_keeps_the_plan(self):
        class Broken(PlanModel):
            def complete_json(self, **kw):
                if len(self.requests) == 1:
                    self.requests.append({})
                    raise RecognitionError('gateway down')
                return super().complete_json(**kw)
        model = Broken(REVIEWED)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            body = self.ask(team['ann'])[1]
            self.assertEqual((body['status'], body['answer']['total']), ('answered', 36), body)
            self.assertEqual(body['revisions'][0]['unusable'], True)

    def test_a_change_may_use_an_earlier_step_but_not_one_that_does_not_exist(self):
        again = {'steps': [{'purpose': '客户的订单', 'query': THEIR_ORDERS}, {'purpose': '再数', 'query': 'SELECT count(o) FROM (o:订单)-[:订单属于客户]->(c:客户) WHERE c IN (STEP 2)'}]}
        model = PlanModel(REVIEWED, again)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            body = self.ask(team['ann'])[1]
            self.assertEqual((body['status'], [s['step'] for s in body['trace']], body['revisions'][0]['steps']), ('answered', [1, 2, 3, 4], [3, 4]), body)

    def test_a_change_that_drops_the_definition_the_question_names_is_not_used(self):
        question = '买过电机类产品的客户，有多少已取消的订单？'
        plan = {'steps': [{'purpose': '电机', 'query': MOTOR}, {'purpose': '客户', 'query': MOTOR_CUSTOMERS, 'review': True},
                          {'purpose': '订单', 'query': "SELECT count(o) FROM (o:订单)-[:订单属于客户]->(c:客户) WHERE o.状态码 = '已取消' AND c IN (STEP 2)"}]}
        model = PlanModel(plan, CHANGE)   # the change counts every order: 已取消 is no longer applied
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            body = self.ask(team['ann'], question)[1]
            self.assertEqual(body['status'], 'answered', body)
            self.assertEqual((body['revisions'][0]['kept'], body['revisions'][0]['unusable']), (True, True))
            self.assertIn('已取消', body['trace'][2]['written'])


class DroppedStepTests(Flagged, StepsCase):
    def test_a_step_a_change_dropped_names_what_it_was_written_on_so_reopening_and_follow_ups_withhold_the_answer(self):
        model = PlanModel(REVIEWED, CHANGE, CHANGE, CHANGE)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, vera = team['admin'], team['vera']
            body = self.ask(vera, conversation='c1')[1]
            self.assertEqual(body['status'], 'answered', body)
            (dropped,) = body['revisions'][0]['dropped']
            self.assertIn('ticket', [d['id'].partition(':')[2] for d in dropped['definitions']])   # what the dropped step stood on
            self.assertTrue(dropped['datasets'])
            self.assertIn('ticket', [t['id'] for t in body['types']])   # the answer names it, though only the dropped step read it
            self.assertIn('ticket', [d['id'].partition(':')[2] for d in body['definitions']])
            self.assertIn('售后工单', body['datasets'])
            self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'ticket', 'visible_to': [self.user_id(admin, 'ann'), self.user_id(admin, 'bob')]})[0], 200)
            self.assertIn('withheld', vera.get(f'/api/workspace/ask/{body["id"]}')[1])
            before = len(model.requests)
            follow = self.ask(vera, '订单一共有多少？', conversation='c1')[1]
            self.assertEqual([d['why'] for d in follow['carried']['dropped']], ['type_not_visible'])
            self.assertNotIn('earlier', model.requests[before])


class ReviewAccessTests(Flagged, StepsCase):
    ONLY = '传动'

    def worlds(self, plans, question):
        out = []
        for hidden in (True, False):
            model = PlanModel(*plans)
            tables = TABLES if hidden else [t for t in TABLES if not t['filename'].startswith('产品')] + \
                [table('产品', [r for r in SOURCES['产品']['records'] if r['品类'] == self.ONLY])]
            with self.service(gateway=model) as (base, _):
                team = self.planted_team(base, tables=tables)
                if hidden:
                    rule = {'type': 'product', 'rules': [{'column': '品类', 'value': self.ONLY, 'user_ids': [self.user_id(team['admin'], 'vera')]}]}
                    self.assertEqual(team['admin'].post('/api/workspace/row-rules', rule)[0], 200)
                status, body = self.ask(team['vera'], question)
                self.assertEqual(status, 200, body)
                out.append((model, body))
        return out

    def test_what_the_look_is_told_is_what_a_world_without_the_hidden_rows_would_tell(self):
        plan = {'steps': [{'purpose': '产品', 'query': 'SELECT LIST p FROM (p:产品)', 'review': True},
                          {'purpose': '客户', 'query': 'SELECT count(c) FROM (c:客户)<-[:订单属于客户]-(o:订单)-[:订单买的产品]->(p:产品) WHERE p IN (STEP 1)'}]}
        (hidden, hbody), (plain, pbody) = self.worlds([plan, KEEP], '买过产品的客户有多少？')
        self.assertEqual(hidden.requests[1], plain.requests[1])
        self.assertEqual(hidden.requests[1]['replan']['results'][0]['found'], 2)
        self.assertEqual(hbody['answer']['total'], pbody['answer']['total'])
        whole = PlanModel(plan, KEEP)   # the control: a reader of every row is told twelve
        with self.service(gateway=whole) as (base, _):
            team = self.planted_team(base)
            self.ask(team['ann'], '买过产品的客户有多少？')
            self.assertEqual(whole.requests[1]['replan']['results'][0]['found'], 12)

    def test_an_empty_look_after_hidden_rows_reads_as_an_empty_world(self):
        plan = {'steps': [{'purpose': '贵的', 'query': 'SELECT LIST p FROM (p:产品) WHERE p.单价 > 4000', 'review': True}, {'purpose': '客户', 'query': MOTOR_CUSTOMERS}]}
        second = {'steps': [{'purpose': '传动', 'query': "SELECT count(p) FROM (p:产品) WHERE p.品类 = '传动'"}]}
        (hidden, _), (plain, _) = self.worlds([plan, second], '买过贵的产品的客户有多少？')
        self.assertEqual(hidden.requests[1], plain.requests[1])   # the stop is the same re-plan as before: nothing was a review, so no remaining steps are shown twice
        self.assertEqual(hidden.requests[1]['replan']['results'][0]['result'], 'empty')


class ReviewKeptTests(Flagged, ThreadCase):
    def test_a_revised_answer_is_worked_out_again_for_another_reader_from_the_steps_it_was_built_from(self):
        model = PlanModel(REVIEWED, CHANGE)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            self.rules(team['admin'], {'vera': '宁波'})
            status, body = self.start(team['ann'])
            self.assertEqual((status, body['status']), (200, 'answered'), body)
            status, seen = self.thread(team['vera'], body['thread']['id'])
            (turn,) = seen['turns']
            ningbo = planted_sql(customer_city='宁波').execute(ORDERS_OF_MOTOR_CUSTOMERS).fetchone()[0]
            self.assertEqual((turn['shown'], turn['answer']['total']), ('again', ningbo), turn)
            self.assertEqual([s['step'] for s in turn['trace']], [1, 2, 3])
            self.assertEqual(len(model.requests), 2)
            # the author's follow-up carries the plan as it ran: the changed third step, never the one it replaced
            self.follow(team['ann'], body['thread']['id'], '其中宁波的订单有多少？')
            sent = json.dumps(model.requests[-1]['earlier'], ensure_ascii=False)
            self.assertIn(THEIR_ORDERS, sent)
            self.assertNotIn(THEIR_TICKETS, sent)


class OptInTests(StepsCase):
    def test_without_the_flag_the_prompt_the_version_and_the_calls_are_what_they_were(self):
        from ontology_poc_generator import ask_steps
        model = PlanModel(REVIEWED, KEEP)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            body = self.ask(team['ann'])[1]   # a plan that marks a step: nothing looks at it
            self.assertEqual((body['status'], body['answer']['total'], len(model.requests)), ('answered', 36, 1), body)
            self.assertNotIn('revisions', body)
            self.assertEqual(model.prompts[0], ask_steps.STEPS_SYSTEM_PROMPT)   # byte for byte
        model = PlanModel(REVIEWED, KEEP)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            status, body = team['ann'].post('/api/workspace/ask', {'question': QUESTION, 'writes': 'steps', 'review': 'steps'})
            self.assertEqual((status, len(model.requests)), (200, 2), body)
            self.assertEqual(model.prompts[0], ask_steps.STEPS_SYSTEM_PROMPT + ask_steps.REVIEW_NOTE)

    def test_the_flag_is_steps_or_nothing(self):
        with self.service(gateway=PlanModel(CHAIN)) as (base, out):
            team = self.planted_team(base)
            for bad in ('yes', True, 'query'):
                status, body = team['ann'].post('/api/workspace/ask', {'question': QUESTION, 'writes': 'steps', 'review': bad})
                self.assertEqual(status, 400, (bad, body))
