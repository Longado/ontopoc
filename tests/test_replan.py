"""Stage 5.4: the multi-step Q&A plans again after a step that returns nothing (an empty middle step, or a filter value that is not in the data), once, within the
step cap (5 steps in all, the re-planned ones numbered after the ones already run) and the three model calls a user action may make. The re-plan is told, for each
step that ran, what it wrote, whether it found nothing and how many objects it found: under the asker's access only, so a reader whose rows are hidden gets the
very request a world without those rows would give (twin world). Recorded replies only: no real model."""
import json

from tests.test_ask_in_steps import (CHAIN, MOTOR, MOTOR_CUSTOMERS, QUESTION, SOURCES, TABLES, PlanModel, StepsCase)
from tests.test_relations_many import table
from tests.test_ask_threads import ThreadCase

EMPTY_FIRST = {'reasoning': '先找贵的电机，再数买过的客户',
               'steps': [{'purpose': '贵的电机', 'query': "SELECT LIST p FROM (p:产品) WHERE p.品类 = '电机' AND p.单价 > 99999999"},
                         {'purpose': '客户', 'query': MOTOR_CUSTOMERS}]}
SECOND = {'reasoning': '放宽价格，重新算',
          'steps': [{'purpose': '电机类产品', 'query': MOTOR},
                    {'purpose': '买过的客户', 'query': MOTOR_CUSTOMERS.replace('STEP 1', 'STEP 2')}]}   # the steps are numbered after the one already run


class ReplanTests(StepsCase):
    def test_a_first_step_that_finds_nothing_is_planned_again_and_answered(self):
        model = PlanModel(EMPTY_FIRST, SECOND)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            status, body = self.ask(team['ann'])
            self.assertEqual((status, body['status'], body['answer']['total']), (200, 'answered', 24), body)
            self.assertEqual(len(model.requests), 2)
            self.assertEqual([(s['step'], s['status']) for s in body['trace']], [(1, 'stopped'), (2, 'answered'), (3, 'answered')])
            self.assertEqual(body['replanned'], {'after_step': 1, 'steps': [2, 3]})
            self.assertTrue(body['trace'][0]['replanned_after'])
            self.assertEqual([s.get('replanned') for s in body['trace']], [None, True, True])
            self.assertEqual(body['numbers'][-1]['step'], 3)
            kept = team['ann'].get(f'/api/workspace/ask/{body["id"]}')[1]
            self.assertEqual(kept['replanned'], {'after_step': 1, 'steps': [2, 3]})
            seen = model.requests[1]['replan']
            self.assertEqual(seen['steps_left'], 4)
            self.assertEqual(seen['results'], [{'step': 1, 'query': EMPTY_FIRST['steps'][0]['query'], 'result': 'empty', 'found': 0}])
            self.assertNotIn('replan', model.requests[0])
            self.assertIn('replan', model.prompts[1].lower())
            self.assertNotIn('replan', model.prompts[0].lower())

    def test_an_answer_that_needed_no_replan_is_as_before(self):
        model = PlanModel(CHAIN)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            body = self.ask(team['ann'])[1]
            self.assertEqual((body['status'], len(model.requests)), ('answered', 1))
            self.assertNotIn('replanned', body)
            self.assertNotIn('replanned', json.dumps(body['trace']))

    def test_a_value_not_in_the_data_is_planned_again_with_the_closest_values(self):
        absent = {'steps': [{'purpose': '马达', 'query': "SELECT LIST p FROM (p:产品) WHERE p.品类 = '马达'"}, {'purpose': '客户', 'query': MOTOR_CUSTOMERS}]}
        model = PlanModel(absent, SECOND)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            body = self.ask(team['ann'], '买过马达类产品的客户有多少？')[1]
            self.assertEqual((body['status'], body['answer']['total'], len(model.requests)), ('answered', 24, 2), body)
            result = model.requests[1]['replan']['results'][0]
            self.assertEqual((result['result'], result['absent'][0]['field'], result['absent'][0]['value']), ('not_in_data', '品类', '马达'))
            self.assertIn('电机', result['absent'][0]['closest'])

    def test_a_column_whose_values_are_kept_from_the_model_sends_no_closest_values(self):
        absent = {'steps': [{'purpose': '马达', 'query': "SELECT LIST p FROM (p:产品) WHERE p.品类 = '马达'"}, {'purpose': '客户', 'query': MOTOR_CUSTOMERS}]}
        model = PlanModel(absent, SECOND)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            self.assertEqual(team['ann'].post('/api/workspace/types/privacy', {'id': 'product', 'column': '品类', 'hide_values': True})[0], 200)
            self.ask(team['ann'], '买过马达类产品的客户有多少？')
            result = model.requests[1]['replan']['results'][0]
            self.assertEqual(result['absent'], [{'field': '品类', 'value': '马达'}])

    def test_one_replan_only_and_the_calls_stay_within_three(self):
        again_empty = {'steps': [{'purpose': '再试', 'query': "SELECT LIST p FROM (p:产品) WHERE p.品类 = '电机' AND p.单价 > 88888888"},
                                 {'purpose': '客户', 'query': MOTOR_CUSTOMERS.replace('STEP 1', 'STEP 2')}]}
        model = PlanModel(EMPTY_FIRST, again_empty)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            body = self.ask(team['ann'])[1]
            self.assertEqual(len(model.requests), 2)   # the second plan finds nothing too: it is stopped, not planned a third time
            self.assertEqual(body['status'], 'stopped', body)
            self.assertEqual([(s['step'], s['status']) for s in body['trace']], [(1, 'stopped'), (2, 'stopped'), (3, 'not_run')])
        model = PlanModel('not json', EMPTY_FIRST, SECOND, SECOND)   # a repair, a plan, a re-plan: three calls, the most
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            body = self.ask(team['ann'])[1]
            self.assertEqual((body['status'], len(model.requests)), ('answered', 3), body)
        model = PlanModel('not json', 'not json again', SECOND)   # no plan after the repair: nothing to re-plan
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            self.ask(team['ann'])
            self.assertEqual(len(model.requests), 2)

    def test_a_replan_over_the_step_cap_or_unreadable_or_unchanged_leaves_the_stop_as_it_was(self):
        six = {'steps': [{'purpose': str(i), 'query': MOTOR} for i in range(5)]}   # 1 step ran, so 4 are left: 5 more is over the cap
        for second in (six, 'not json', EMPTY_FIRST, {'steps': []}):
            model = PlanModel(EMPTY_FIRST, second)
            with self.service(gateway=model) as (base, out):
                team = self.planted_team(base)
                body = self.ask(team['ann'])[1]
                self.assertEqual((body['status'], len(model.requests)), ('stopped', 2), (second, body))   # asked once, and no repair of the re-plan
                self.assertEqual([s['status'] for s in body['trace']], ['stopped', 'not_run'])
                self.assertNotIn('replanned', body)
                self.assertNotIn('replanned_after', body['trace'][0])

    def test_a_replan_naming_an_unconfirmed_definition_is_not_run(self):
        second = {'steps': [{'purpose': '工单', 'query': 'SELECT count(t) FROM (t:售后工单)'}]}
        model = PlanModel(EMPTY_FIRST, second)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base, ticket_confirmed=False)
            body = self.ask(team['ann'], '买过贵的电机的客户有多少？')[1]
            self.assertEqual((body['status'], len(model.requests)), ('stopped', 2), body)
            self.assertNotIn('replanned', body)


class TwinWorldTests(StepsCase):
    """What the re-plan is told under a reader whose product rows are hidden by a rule equals what it is told in a world where those rows were never uploaded."""
    ONLY = '传动'

    def worlds(self, plans, question):
        """(the model of the hidden-rows world, that of the world with no such rows, each with the bodies of Vera's ask)."""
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

    def test_an_absent_value_caused_by_hidden_rows_is_told_as_when_no_such_rows_exist(self):
        absent = {'steps': [{'purpose': '电机', 'query': MOTOR}, {'purpose': '客户', 'query': MOTOR_CUSTOMERS}]}
        second = {'steps': [{'purpose': '传动', 'query': "SELECT count(p) FROM (p:产品) WHERE p.品类 = '传动'"}]}
        (hidden, hbody), (plain, pbody) = self.worlds([absent, second], '买过电机类产品的客户有多少？')
        self.assertEqual(len(hidden.requests), 2)
        self.assertEqual(hidden.requests[1], plain.requests[1])
        self.assertEqual(hidden.requests[1]['replan']['results'][0]['result'], 'not_in_data')
        self.assertEqual(hidden.requests[1]['replan']['results'][0]['absent'][0]['closest'], [self.ONLY])
        self.assertEqual((hbody['status'], hbody['answer']['total']), (pbody['status'], pbody['answer']['total']))
        self.assertEqual(hbody['replanned'], pbody['replanned'])
        self.assertEqual([s['status'] for s in hbody['trace']], [s['status'] for s in pbody['trace']])

    def test_an_empty_step_caused_by_hidden_rows_is_told_as_an_empty_step_with_no_such_rows(self):
        empty = {'steps': [{'purpose': '电机', 'query': "SELECT LIST p FROM (p:产品) WHERE p.品类 = '传动' AND p.单价 > 99999999"}, {'purpose': '客户', 'query': MOTOR_CUSTOMERS}]}
        second = {'steps': [{'purpose': '传动', 'query': "SELECT count(p) FROM (p:产品) WHERE p.品类 = '传动'"}]}
        (hidden, hbody), (plain, pbody) = self.worlds([empty, second], '买过贵的传动产品的客户有多少？')
        self.assertEqual(hidden.requests[1], plain.requests[1])
        self.assertEqual(hidden.requests[1]['replan']['results'][0]['result'], 'empty')
        self.assertEqual(hbody['answer']['total'], pbody['answer']['total'])


class ReplanThreadTests(ThreadCase):
    def test_a_replanned_answer_is_worked_out_again_for_another_person_from_its_replanned_steps_and_no_model_call(self):
        model = PlanModel(EMPTY_FIRST, SECOND)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            self.rules(team['admin'], {'vera': '宁波'})
            status, body = self.start(team['ann'], '买过电机类产品的客户有多少？')
            self.assertEqual((status, body['status'], body['answer']['total']), (200, 'answered', 24), body)
            self.assertEqual(len(model.requests), 2)
            status, seen = self.thread(team['vera'], body['thread']['id'])
            (turn,) = seen['turns']
            self.assertEqual((turn['shown'], turn['status'], turn['answer']['total']), ('again', 'answered', 4), turn)
            self.assertEqual([s['step'] for s in turn['trace']], [2, 3])
            self.assertEqual(len(model.requests), 2)
