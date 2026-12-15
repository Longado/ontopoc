"""Stage 5.4: the multi-step Q&A plans again after a step that returns nothing (an empty middle step, or a filter value that is not in the data), once, within the
step cap (5 steps in all, the re-planned ones numbered after the ones already run) and the three model calls a user action may make. The re-plan is told, for each
step that ran, what it wrote, whether it found nothing and how many objects it found: under the asker's access only, so a reader whose rows are hidden gets the
very request a world without those rows would give (twin world). Recorded replies only: no real model."""
import json
from unittest import TestCase, mock

from ontology_poc_generator import ask_steps, heavy_work
from ontology_poc_generator.recognition import RecognitionError
from tests.test_ask_in_steps import (CHAIN, CUSTOMER_ONE_KEY, MOTOR, MOTOR_CUSTOMERS, ORDER, PRODUCT, QUESTION, SOURCES, TABLES, TICKET, PlanModel, StepsCase)
from ontology_poc_generator.object_types import VIEW_PREFIX
from tests.test_object_types import VALID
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
        unchanged = {'steps': [EMPTY_FIRST['steps'][0], {'purpose': '客户', 'query': MOTOR_CUSTOMERS.replace('STEP 1', 'STEP 2')}]}   # the same plan, its reference renumbered
        for second in (six, 'not json', EMPTY_FIRST, unchanged, {'steps': []}):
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
        dear = "SELECT LIST p FROM (p:产品) WHERE p.单价 > 4000"   # only the hidden controllers cost more: empty for her, not for a reader of every row
        empty = {'steps': [{'purpose': '贵的', 'query': dear}, {'purpose': '客户', 'query': MOTOR_CUSTOMERS}]}
        second = {'steps': [{'purpose': '传动', 'query': "SELECT count(p) FROM (p:产品) WHERE p.品类 = '传动'"}]}
        (hidden, hbody), (plain, pbody) = self.worlds([empty, second], '买过贵的产品的客户有多少？')
        self.assertEqual(hidden.requests[1], plain.requests[1])
        self.assertEqual(hidden.requests[1]['replan']['results'][0]['result'], 'empty')
        self.assertEqual(hbody['answer']['total'], pbody['answer']['total'])
        whole = PlanModel(empty, second)   # the control: a reader of every row finds some, so no re-plan
        with self.service(gateway=whole) as (base, _):
            team = self.planted_team(base)
            self.assertEqual(self.ask(team['ann'], '买过贵的产品的客户有多少？')[1]['trace'][0]['status'], 'answered')

    def test_a_step_that_found_some_is_told_by_its_count_alike_in_both_worlds(self):
        some = {'steps': [{'purpose': '产品', 'query': 'SELECT LIST p FROM (p:产品)'},   # unfiltered: how many she finds is what her rows decide
                          {'purpose': '客户', 'query': "SELECT count(c) FROM (c:客户)<-[:订单属于客户]-(o:订单)-[:订单买的产品]->(p:产品) WHERE c.城市 = '没有这个城市' AND p IN (STEP 1)"}]}
        second = {'steps': [{'purpose': '传动', 'query': "SELECT count(p) FROM (p:产品) WHERE p.品类 = '传动'"}]}
        (hidden, _), (plain, _) = self.worlds([some, second], '买过产品的没有这个城市的客户有多少？')
        self.assertEqual(hidden.requests[1], plain.requests[1])
        self.assertEqual([r['result'] for r in hidden.requests[1]['replan']['results']], ['found', 'not_in_data'])
        self.assertEqual(hidden.requests[1]['replan']['results'][0]['found'], 2)
        whole = PlanModel(some, second)   # the control: a reader of every row finds all twelve, so the count she is told is what her rows decide
        with self.service(gateway=whole) as (base, _):
            team = self.planted_team(base)
            self.ask(team['ann'], '买过产品的没有这个城市的客户有多少？')
            self.assertEqual(whole.requests[1]['replan']['results'][0]['found'], 12)

    def test_a_column_hidden_from_the_reader_is_told_as_a_world_without_that_column(self):
        grade = {**CUSTOMER_ONE_KEY, 'properties': [{'column': '客户名称'}, {'column': '城市'}]}   # the world that never had the grade column
        absent = {'steps': [{'purpose': '城市', 'query': "SELECT LIST c FROM (c:客户) WHERE c.城市 = '没有这个城市'"}, {'purpose': '数', 'query': 'SELECT count(c) FROM (c:客户) WHERE c IN (STEP 1)'}]}
        second = {'steps': [{'purpose': '客户', 'query': 'SELECT count(c) FROM (c:客户)'}]}
        out = []
        for hidden in (True, False):
            model = PlanModel(absent, second)
            with self.service(gateway=model) as (base, _):
                team = self.planted_team(base, types=(ORDER, CUSTOMER_ONE_KEY if hidden else grade, PRODUCT, TICKET))
                if hidden:
                    admin = team['admin']
                    self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'customer', 'column': '客户等级', 'visible_to': [self.user_id(admin, 'ann'), self.user_id(admin, 'bob')]})[0], 200)
                self.assertEqual(self.ask(team['vera'], '没有这个城市的客户有多少？')[0], 200)
                out.append(model)
        self.assertEqual(out[0].requests[1]['replan'], out[1].requests[1]['replan'])
        self.assertNotIn('客户等级', json.dumps(out[0].requests[1], ensure_ascii=False))

    def test_a_type_hidden_from_the_reader_is_told_as_a_world_without_that_type(self):
        absent = {'steps': [{'purpose': '马达', 'query': "SELECT LIST p FROM (p:产品) WHERE p.品类 = '马达'"}, {'purpose': '客户', 'query': MOTOR_CUSTOMERS}]}
        second = {'steps': [{'purpose': '产品', 'query': 'SELECT count(p) FROM (p:产品)'}]}
        out = []
        for hidden in (True, False):
            model = PlanModel(absent, second)
            with self.service(gateway=model) as (base, _):
                team = self.planted_team(base, types=(ORDER, CUSTOMER_ONE_KEY, PRODUCT, TICKET) if hidden else (ORDER, CUSTOMER_ONE_KEY, PRODUCT))
                if hidden:
                    admin = team['admin']
                    self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'ticket', 'visible_to': [self.user_id(admin, 'ann'), self.user_id(admin, 'bob')]})[0], 200)
                self.assertEqual(self.ask(team['vera'], '买过马达类产品的客户有多少？')[0], 200)
                out.append(model)
        self.assertEqual(out[0].requests[1]['replan'], out[1].requests[1]['replan'])
        self.assertNotIn('售后工单', json.dumps(out[0].requests[1]['replan'], ensure_ascii=False))


class ToldTests(TestCase):
    def test_closest_values_are_withheld_for_a_column_kept_from_the_model_on_any_type_the_step_walks(self):
        sc = {'relations': {'order_product': {'content': {'from': 'order', 'to': 'product'}}}, 'types': {'order': {'content': {'key': ['订单号']}, 'dataset': {'name': '订单'}}, 'product': {'content': {'key': ['产品编号']}, 'dataset': {'name': '产品'}}}}
        step = {'n': 1, 'query': {'start': 'order', 'via': ['order_product'], 'group_by': None, 'within': []}}
        trace = [{'step': 1, 'written': 'SELECT ...', 'status': 'stopped'}]
        stop = {'refusal': {'kind': 'not_in_data', 'anchors': [{'field': '品类', 'value': '马达', 'closest': ['电机']}]}}
        kept = {'objtype:product': {'品类'}}
        with mock.patch.object(ask_steps, 'hidden_values', lambda conn, type_element: kept.get(type_element, set())):
            (told,) = ask_steps._told(None, sc, [step], trace, stop)
        self.assertEqual(told['absent'], [{'field': '品类', 'value': '马达'}])


class NoSignInTests(TestCase):
    def test_with_no_sign_in_a_column_kept_on_a_sibling_type_of_the_same_dataset_is_kept_from_a_follow_up(self):
        import sqlite3
        conn = sqlite3.connect(':memory:')
        conn.execute('CREATE TABLE element_state (element_id TEXT, content_json TEXT)')
        scope = {'types': {'order': {'dataset': {'name': '订单'}}, 'order_again': {'dataset': {'name': '订单'}}}}
        kept = {'objtype:order_again': {'金额'}}
        record = {'types': [{'id': 'order'}]}
        query = {'measure': {'field': 'o.金额'}}
        asked = []
        with mock.patch.object(ask_steps, 'hidden_values', lambda c, t: kept.get(t, set())), \
                mock.patch.object(ask_steps.wq, 'scope', lambda c, user: asked.append(user) or scope):
            self.assertIs(ask_steps.amount_kept(conn, record, query, None), True)   # nobody signed in: the same scope rule, the local session's
        self.assertEqual(asked, [None])


class EdgeTests(StepsCase):
    ABSENT = {'steps': [{'purpose': '马达', 'query': "SELECT LIST p FROM (p:产品) WHERE p.品类 = '马达'"}, {'purpose': '客户', 'query': MOTOR_CUSTOMERS}]}

    def test_a_one_step_replan_that_applies_no_definition_the_question_names_leaves_the_stop_as_it_was(self):
        question = '买过电机类产品的客户，有多少已取消的订单？'
        first = {'steps': [{'purpose': '电机', 'query': "SELECT LIST p FROM (p:产品) WHERE p.品类 = '电机' AND p.单价 > 99999999"}, {'purpose': '客户', 'query': MOTOR_CUSTOMERS},
                           {'purpose': '订单', 'query': "SELECT count(o) FROM (o:订单)-[:订单属于客户]->(c:客户) WHERE o.状态码 = '已取消' AND c IN (STEP 2)"}]}
        model = PlanModel(first, {'steps': [{'purpose': '订单', 'query': 'SELECT count(o) FROM (o:订单)'}]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            body = self.ask(team['ann'], question)[1]
            self.assertEqual((body['status'], len(model.requests)), ('stopped', 2), body)
            self.assertNotIn('replanned', body)

    def test_a_gateway_error_on_the_replan_leaves_the_stop_and_no_slot_held(self):
        gate = heavy_work.from_environment({'ONTOPOC_HEAVY_SLOTS': '1'})
        held = []

        class Broken(PlanModel):
            def complete_json(self, **kw):
                held.append((heavy_work.holding(), gate.running()))   # at every call: is a slot held now?
                if len(self.requests) == 1:
                    self.requests.append({})
                    raise RecognitionError('gateway down')
                return super().complete_json(**kw)
        model = Broken(EMPTY_FIRST)
        with mock.patch.object(heavy_work, 'GATE', gate), self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            body = self.ask(team['ann'])[1]
            self.assertEqual((body['status'], len(model.requests)), ('stopped', 2), body)
            self.assertNotIn('replanned', body)
            self.assertEqual(held, [(False, 0), (False, 0)])   # the plan's call and the re-plan's: no slot held while the model is asked
            self.assertEqual(gate.running(), 0)   # and none left behind by the error
            again = self.ask(team['ann'])[1]   # the one slot there is: the next ask is not refused as busy
            self.assertEqual(again['status'], 'stopped', again)
            self.assertEqual(gate.running(), 0)

    def test_the_models_words_keep_their_mark_after_a_replan(self):
        model = PlanModel(self.ABSENT, SECOND)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            body = self.ask(team['ann'], '买过马达类产品的客户有多少？')[1]
            self.assertEqual(body['status'], 'answered', body)
            self.assertIs(body['trace'][0]['quotes_model'], True)
            self.assertIs(body['quotes_model'], True)   # the steps' lines quote what the model wrote: said so on the answer
            self.assertNotIn('quotes_model', body['trace'][1])
        again = {'steps': [{'purpose': '再试', 'query': "SELECT LIST p FROM (p:产品) WHERE p.品类 = '电动机'"}, {'purpose': '客户', 'query': MOTOR_CUSTOMERS.replace('STEP 1', 'STEP 2')}]}
        model = PlanModel(self.ABSENT, again)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            body = self.ask(team['ann'], '买过马达类产品的客户有多少？')[1]
            self.assertEqual((body['status'], body['replanned']['after_step']), ('stopped', 1), body)
            self.assertIs(body['quotes_model'], True)
            self.assertEqual([s.get('quotes_model') for s in body['trace']], [True, True, None])

    def test_a_stop_at_the_fifth_step_asks_for_no_replan(self):
        five = {'steps': [*({'purpose': str(i), 'query': MOTOR} for i in range(4)), {'purpose': '马达', 'query': "SELECT LIST p FROM (p:产品) WHERE p.品类 = '马达'"}]}
        model = PlanModel(five, SECOND)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            body = self.ask(team['ann'], '马达类产品有哪些？')[1]
            self.assertEqual((body['status'], len(model.requests), body['trace'][4]['status']), ('stopped', 1, 'stopped'), body)
            self.assertNotIn('replanned', body)


    def test_closest_values_of_a_key_column_are_never_sent(self):
        key = {'steps': [{'purpose': '客户', 'query': "SELECT LIST c FROM (c:客户) WHERE c.客户编号 = 'KH999'"},
                         {'purpose': '订单', 'query': 'SELECT count(o) FROM (o:订单)-[:订单属于客户]->(c:客户) WHERE c IN (STEP 1)'}]}
        model = PlanModel(key, SECOND)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            self.ask(team['ann'], '客户 KH999 的订单有多少？')
            self.assertEqual(model.requests[1]['replan']['results'][0]['absent'], [{'field': '客户编号', 'value': 'KH999'}])
            self.assertNotIn('KH001', json.dumps(model.requests[1], ensure_ascii=False))

    def test_a_renumbered_repeat_of_a_later_stopped_step_is_not_run_again(self):
        stops = "SELECT count(c) FROM (c:客户)<-[:订单属于客户]-(o:订单)-[:订单买的产品]->(p:产品) WHERE c.城市 = '没有这个城市' AND p IN (STEP {})"
        first = {'steps': [{'purpose': '电机', 'query': MOTOR}, {'purpose': '客户', 'query': stops.format(1)},
                           {'purpose': '工单', 'query': 'SELECT count(t) FROM (t:售后工单)-[:工单属于订单]->(o:订单)-[:订单属于客户]->(c:客户) WHERE c IN (STEP 2)'}]}
        repeat = {'steps': [{'purpose': '电机', 'query': MOTOR}, {'purpose': '客户', 'query': stops.format(3)}]}   # the same two steps, renumbered after the two that ran
        model = PlanModel(first, repeat)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            body = self.ask(team['ann'], '买过电机的没有这个城市的客户的工单有多少？')[1]
            self.assertEqual((body['status'], len(model.requests)), ('stopped', 2), body)
            self.assertNotIn('replanned', body)
            self.assertEqual([s['status'] for s in body['trace']], ['answered', 'stopped', 'not_run'])

    def test_a_replan_that_ran_keeps_the_types_of_the_step_it_replaced_so_reopening_withholds_it(self):
        absent = {'steps': [{'purpose': '马达', 'query': "SELECT LIST p FROM (p:产品) WHERE p.品类 = '马达'"}, {'purpose': '客户', 'query': MOTOR_CUSTOMERS}]}
        model = PlanModel(absent, {'steps': [{'purpose': '订单', 'query': 'SELECT count(o) FROM (o:订单)'}]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, vera = team['admin'], team['vera']
            body = self.ask(vera, '买过马达类产品的客户有多少？')[1]
            self.assertEqual((body['status'], body['replanned']['after_step']), ('answered', 1), body)
            self.assertIn('product', [t['id'] for t in body['types']])   # the answer says it read the product rows too
            self.assertEqual(vera.get(f'/api/workspace/ask/{body["id"]}')[1].get('status'), 'answered')
            self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'product', 'visible_to': [self.user_id(admin, 'ann'), self.user_id(admin, 'bob')]})[0], 200)
            shown = vera.get(f'/api/workspace/ask/{body["id"]}')[1]
            self.assertIn('withheld', shown)
            self.assertNotIn('closest', json.dumps(shown, ensure_ascii=False))

    def test_a_type_only_a_grouping_of_the_stopped_step_walks_to_is_kept_so_reopening_and_follow_ups_withhold_it(self):
        grouped = {'steps': [{'purpose': '按品类', 'query': "SELECT p.品类, count(o) FROM (o:订单)-[:订单买的产品]->(p:产品) WHERE o.订单号 = 'DD99999999' GROUP BY p.品类"},
                             {'purpose': '订单', 'query': 'SELECT count(o) FROM (o:订单)'}]}
        count = {'steps': [{'purpose': '订单', 'query': 'SELECT count(o) FROM (o:订单)'}]}
        model = PlanModel(grouped, count, count, count)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, vera = team['admin'], team['vera']
            body = self.ask(vera, '订单 DD99999999 按品类有多少？', conversation='c1')[1]
            self.assertEqual((body['status'], body['replanned']['after_step']), ('answered', 1), body)
            self.assertIn('product', [t['id'] for t in body['types']])   # the grouping read product rows
            self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'product', 'visible_to': [self.user_id(admin, 'ann'), self.user_id(admin, 'bob')]})[0], 200)
            self.assertIn('withheld', vera.get(f'/api/workspace/ask/{body["id"]}')[1])
            follow = self.ask(vera, '订单一共有多少？', conversation='c1')[1]
            self.assertEqual([d['why'] for d in follow['carried']['dropped']], ['type_not_visible'])
            self.assertNotIn('DD99999999', json.dumps(model.requests[-1].get('earlier', []), ensure_ascii=False))

    def test_a_one_step_lookup_replan_that_applies_no_view_the_question_names_leaves_the_stop_as_it_was(self):
        first = {'steps': [{'purpose': '贵的', 'query': "SELECT LIST p FROM (p:产品) WHERE p.品类 = '电机' AND p.单价 > 99999999"},
                           {'purpose': '有效订单', 'query': 'SELECT count(o) FROM (o:订单)', 'views': ['有效订单']}]}
        model = PlanModel(first, {'steps': [{'purpose': '一张订单', 'query': "SELECT ONE o FROM (o:订单) WHERE o.订单号 = 'DD20260001'"}]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ann, bob = team['ann'], team['bob']
            self.assertEqual(ann.post('/api/workspace/types/views', VALID)[0], 200)
            shown = next(v for v in bob.get('/api/workspace/types/order/views')[1]['views'] if v['name'] == '有效订单')
            self.assertEqual(bob.post('/api/workspace/types/views/confirm', {'id': '有效订单', 'version': shown['version'], 'seen': shown['seen']})[0], 200)
            body = self.ask(ann, '有效订单有多少，和贵的电机有关的？')[1]
            self.assertEqual((body['status'], len(model.requests)), ('stopped', 2), body)
            self.assertNotIn('replanned', body)
            self.assertEqual([s['status'] for s in body['trace']], ['stopped', 'not_run'])


    def test_a_column_kept_on_another_type_of_the_same_dataset_sends_no_closest_values(self):
        twin = {**PRODUCT, 'english_name': 'product_again', 'name': '产品又一型'}   # a second type on the product table
        absent = {'steps': [{'purpose': '马达', 'query': "SELECT LIST p FROM (p:产品) WHERE p.品类 = '马达'"}, {'purpose': '客户', 'query': MOTOR_CUSTOMERS}]}
        model = PlanModel(absent, SECOND)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base, types=(ORDER, CUSTOMER_ONE_KEY, PRODUCT, TICKET, twin))
            self.assertEqual(team['ann'].post('/api/workspace/types/privacy', {'id': 'product_again', 'column': '品类', 'hide_values': True})[0], 200)
            self.ask(team['ann'], '买过马达类产品的客户有多少？')
            self.assertEqual(model.requests[1]['replan']['results'][0]['absent'], [{'field': '品类', 'value': '马达'}])   # the catalog keeps that column's values from the model, on both types

    def test_a_follow_up_sends_no_amount_of_a_column_kept_on_another_type_of_the_same_dataset(self):
        twin = {'english_name': 'order_again', 'name': '订单又一型', 'dataset': '订单', 'key': ['订单号'], 'properties': [{'column': '金额'}]}
        one = {'reasoning': '一张订单的金额', 'steps': [{'purpose': '金额', 'query': "SELECT sum(o.金额) FROM (o:订单) WHERE o.订单号 = 'DD20260001'"}]}
        model = PlanModel(one, {'reasoning': '电机', 'steps': [{'purpose': '电机', 'query': MOTOR}]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base, types=(ORDER, CUSTOMER_ONE_KEY, PRODUCT, TICKET, twin))
            ann = team['ann']
            self.assertEqual(ann.post('/api/workspace/types/privacy', {'id': 'order_again', 'column': '金额', 'hide_values': True})[0], 200)
            body = self.ask(ann, '订单 DD20260001 的金额是多少？', conversation='c1')[1]
            self.assertEqual((body['status'], body['answer']['measure']['value']), ('answered', 2520), body)
            self.ask(ann, '那电机呢？', conversation='c1')
            self.assertNotIn('2520', json.dumps(model.requests[1]['earlier'], ensure_ascii=False))


class StoppedViewTests(ThreadCase):
    def test_a_step_stopped_on_a_value_not_in_the_data_keeps_the_view_it_was_written_on(self):
        first = {'steps': [{'purpose': '有效订单', 'query': "SELECT count(o) FROM (o:订单) WHERE o.订单号 = 'DD99999999'", 'views': ['有效订单']},
                           {'purpose': '订单', 'query': 'SELECT count(o) FROM (o:订单)'}]}
        for second in ('not json', {'steps': [{'purpose': '订单', 'query': 'SELECT count(o) FROM (o:订单)'}]}):   # the stop stands, and a re-plan answers
            model = PlanModel(first, second)
            with self.service(gateway=model) as (base, out):
                team = self.planted_team(base)
                ann, bob = team['ann'], team['bob']
                self.assertEqual(ann.post('/api/workspace/types/views', VALID)[0], 200)
                shown = next(v for v in bob.get('/api/workspace/types/order/views')[1]['views'] if v['name'] == '有效订单')
                self.assertEqual(bob.post('/api/workspace/types/views/confirm', {'id': '有效订单', 'version': shown['version'], 'seen': shown['seen']})[0], 200)
                body = self.ask(ann, '有效订单 DD99999999 有多少？')[1]
                self.assertEqual(body['trace'][0]['status'], 'stopped', body)
                self.assertIn(VIEW_PREFIX + '有效订单', [d['id'] for d in body['trace'][0]['definitions']])   # the step's own record
                self.assertIn(VIEW_PREFIX + '有效订单', [d['id'] for d in body['definitions']])   # and the answer's: what it stood on, for reopening to compare
                self.assertEqual(ann.get(f'/api/workspace/ask/{body["id"]}')[1].get('status'), body['status'])


class NotRunTests(StepsCase):
    def test_a_type_only_a_step_that_did_not_run_names_is_kept_so_reopening_and_follow_ups_withhold_it(self):
        first = {'steps': [{'purpose': '贵的', 'query': "SELECT LIST p FROM (p:产品) WHERE p.品类 = '电机' AND p.单价 > 99999999"},
                           {'purpose': '工单', 'query': 'SELECT count(t) FROM (t:售后工单)'}]}
        model = PlanModel(first, 'not json', 'not json')   # the re-plan cannot be read: the stop stands, step 2 stays not run
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, vera = team['admin'], team['vera']
            body = self.ask(vera, '贵的电机和售后工单有多少？', conversation='c1')[1]
            self.assertEqual([s['status'] for s in body['trace']], ['stopped', 'not_run'], body)
            self.assertIn('ticket', [t['id'] for t in body['types']])   # the answer names what the not-run step is written on
            self.assertIn('ticket', [d['id'].partition(':')[2] for d in body['definitions']])
            self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'ticket', 'visible_to': [self.user_id(admin, 'ann'), self.user_id(admin, 'bob')]})[0], 200)
            self.assertIn('withheld', vera.get(f'/api/workspace/ask/{body["id"]}')[1])
            before = len(model.requests)
            follow = self.ask(vera, '订单一共有多少？', conversation='c1')[1]
            self.assertEqual([d['why'] for d in follow['carried']['dropped']], ['type_not_visible'])
            self.assertNotIn('earlier', model.requests[before])


class RefusedPlanTests(StepsCase):
    TICKETS = {'steps': [{'purpose': '电机', 'query': MOTOR},
                         {'purpose': '工单', 'query': 'SELECT count(t) FROM (t:售后工单)-[:工单属于订单]->(o:订单)-[:订单买的产品]->(p:产品) WHERE p IN (STEP 1)'}]}

    def test_a_follow_up_drops_a_plan_refused_for_a_definition_it_names_once_that_type_is_hidden(self):
        model = PlanModel(self.TICKETS, {'steps': [{'purpose': '订单', 'query': 'SELECT count(o) FROM (o:订单)'}]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base, ticket_confirmed=False)
            admin, ann = team['admin'], team['ann']
            body = self.ask(ann, '电机产品的相关记录有多少？', conversation='c1')[1]   # the question does not name it: the model's plan does
            self.assertEqual((body['status'], body['refusal']['kind']), ('refused', 'unsettled'), body)
            self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'ticket', 'visible_to': [self.user_id(admin, 'bob')]})[0], 200)   # no longer hers to see
            before = len(model.requests)
            follow = self.ask(ann, '订单一共有多少？', conversation='c1')[1]
            self.assertEqual([d['why'] for d in follow['carried']['dropped']], ['type_not_visible'])
            self.assertNotIn('earlier', model.requests[before])
            self.assertNotIn('售后工单', json.dumps(model.requests[before], ensure_ascii=False))

    def test_a_follow_up_drops_a_plan_refused_for_another_step_once_a_type_only_a_non_blocking_step_names_is_hidden(self):
        model = PlanModel(self.TICKETS, {'steps': [{'purpose': '订单', 'query': 'SELECT count(o) FROM (o:订单)'}]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base, ticket_confirmed=False)
            admin, ann = team['admin'], team['ann']
            body = self.ask(ann, '电机产品的相关记录有多少？', conversation='c1')[1]
            self.assertEqual((body['status'], body['refusal']['kind'], body['refusal']['step']), ('refused', 'unsettled', 2), body)
            self.assertIn('product', [t['id'] for t in body['types']])   # step 1 was not the blocking one: the answer still names what it reads
            self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'product', 'visible_to': [self.user_id(admin, 'bob')]})[0], 200)
            before = len(model.requests)
            follow = self.ask(ann, '订单一共有多少？', conversation='c1')[1]
            self.assertEqual([d['why'] for d in follow['carried']['dropped']], ['type_not_visible'])
            self.assertNotIn('earlier', model.requests[before])

    def test_a_plan_refused_because_no_step_applies_a_definition_names_what_its_steps_are_written_on(self):
        question = '买过电机类产品的客户，有多少已取消的订单？'
        dropped = {'steps': [{'purpose': '电机', 'query': MOTOR}, {'purpose': '客户', 'query': MOTOR_CUSTOMERS},
                             {'purpose': '订单', 'query': 'SELECT count(o) FROM (o:订单)-[:订单属于客户]->(c:客户) WHERE c IN (STEP 2)'}]}   # nothing applies 已取消
        model = PlanModel(dropped, {'steps': [{'purpose': '订单', 'query': 'SELECT count(o) FROM (o:订单)'}]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, ann = team['admin'], team['ann']
            body = self.ask(ann, question, conversation='c1')[1]
            self.assertEqual((body['status'], body['refusal']['kind']), ('refused', 'definition_unmet'), body)
            self.assertTrue({'product', 'customer', 'order'} <= {t['id'] for t in body['types']}, body['types'])
            self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'customer', 'visible_to': [self.user_id(admin, 'bob')]})[0], 200)
            before = len(model.requests)
            follow = self.ask(ann, '订单一共有多少？', conversation='c1')[1]
            self.assertEqual([d['why'] for d in follow['carried']['dropped']], ['type_not_visible'])
            self.assertNotIn('earlier', model.requests[before])


class ReplanThreadLeakTests(ThreadCase):
    def test_a_viewer_of_a_shared_thread_is_told_nothing_of_the_authors_absent_value_or_closest_values(self):
        absent = {'steps': [{'purpose': '马达', 'query': "SELECT LIST p FROM (p:产品) WHERE p.品类 = '马达'"}, {'purpose': '客户', 'query': MOTOR_CUSTOMERS}]}
        model = PlanModel(absent, SECOND)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin = team['admin']
            rule = {'type': 'product', 'rules': [{'column': '品类', 'value': '传动', 'user_ids': [self.user_id(admin, 'vera')]},
                                                 {'column': '', 'value': '', 'user_ids': [self.user_id(admin, n) for n in ('ann', 'bob')]}]}   # the builders read every row
            self.assertEqual(admin.post('/api/workspace/row-rules', rule)[0], 200)
            status, body = self.start(team['ann'], '买过马达类产品的客户有多少？')
            self.assertEqual((status, body['status']), (200, 'answered'), body)
            status, seen = self.thread(team['vera'], body['thread']['id'])
            (turn,) = seen['turns']
            text = json.dumps({k: v for k, v in turn.items() if k != 'question'}, ensure_ascii=False)   # the question is the asker's own words, shared with the thread
            for word in ('马达', '传感器', '控制器'):   # the author's absent value and the closest values of every row the author reads (hers are her own, from her rows)
                self.assertNotIn(word, text)
            self.assertEqual(turn['shown'], 'again')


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


class ReplanContinueTests(ThreadCase):
    def test_a_follow_up_in_a_replanned_thread_carries_only_the_steps_the_answer_was_built_from(self):
        dead = {'steps': [{'purpose': '传感器', 'query': "SELECT LIST p FROM (p:产品) WHERE p.品类 = '传感器' AND p.单价 > 99999"}, {'purpose': '客户', 'query': MOTOR_CUSTOMERS}]}
        model = PlanModel(dead, SECOND, SECOND, SECOND)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin = team['admin']
            rule = {'type': 'product', 'rules': [{'column': '品类', 'value': '传动', 'user_ids': [self.user_id(admin, 'vera')]},
                                                 {'column': '', 'value': '', 'user_ids': [self.user_id(admin, n) for n in ('ann', 'bob')]}]}
            self.assertEqual(admin.post('/api/workspace/row-rules', rule)[0], 200)
            status, body = self.start(team['ann'], '买过电机类产品的客户有多少？')
            self.assertEqual((status, body['status']), (200, 'answered'), body)
            thread = body['thread']['id']
            for who in ('vera', 'ann'):   # another reader, and the author
                self.follow(team[who], thread, '其中上海的客户有多少？')
                carried = model.requests[-1]['earlier'][0]
                plan = carried.get('plan') or []
                self.assertEqual([p['step'] for p in plan], [2, 3], (who, carried))
                self.assertNotIn('传感器', json.dumps(carried, ensure_ascii=False), who)
