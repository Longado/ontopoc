"""W5: follow-ups. A plan in steps holds up to 5 queries, still written in one model call. A follow-up carries the previous turns of the conversation with the
figures each answer showed, as numbers (a total, a measure, group values), never a row, never a group's label, never an amount of a column whose values are
kept from the model. The confirmation gate still checks every step before any runs. A carried turn that read a type the reader can no longer see, or that was
worked out under row rules or hidden columns that have changed since, is dropped from the call, and the answer says so with a reason that names nothing kept.
A shared thread carries its turns the same way, under the continuer's access.

Walked through the real service with a model that writes the plan it is told to write. Expected numbers come from hand-written SQL over the planted rows."""
import importlib.util
import json
from pathlib import Path

from tests.test_ask_in_steps import CHAIN, MOTOR, MOTOR_CUSTOMERS, MOTOR_CUSTOMERS_SQL, QUESTION, THEIR_TICKETS, PlanModel, StepsCase, planted_sql

MOTOR_COUNT = {'reasoning': '先找电机类产品，再数买过它们的客户', 'steps': [{'purpose': '电机类产品', 'query': MOTOR}, {'purpose': '买过的客户', 'query': MOTOR_CUSTOMERS}]}
OF_THOSE_NINGBO = {'reasoning': '上一轮的客户里，城市是宁波的',
                   'steps': [{'purpose': '电机类产品', 'query': MOTOR}, {'purpose': '买过的客户', 'query': MOTOR_CUSTOMERS},
                             {'purpose': '其中宁波的', 'query': "SELECT count(c) FROM (c:客户) WHERE c.城市 = '宁波' AND c IN (STEP 2)"}]}
THEIR_ORDERS = 'SELECT count(o) FROM (o:订单)-[:订单属于客户]->(c:客户) WHERE c IN (STEP 2)'
ORDER_TICKETS = 'SELECT count(t) FROM (t:售后工单)-[:工单属于订单]->(o:订单) WHERE o IN (STEP 3)'
TICKET_CUSTOMERS = 'SELECT count(c) FROM (c:客户)<-[:订单属于客户]-(o:订单)<-[:工单属于订单]-(t:售后工单) WHERE t IN (STEP 4)'
FIVE = {'reasoning': '五步', 'steps': [{'purpose': p, 'query': q} for p, q in (('电机类产品', MOTOR), ('买过的客户', MOTOR_CUSTOMERS), ('他们的订单', THEIR_ORDERS),
                                                                         ('这些订单的工单', ORDER_TICKETS), ('有工单的客户', TICKET_CUSTOMERS))]}
FIVE_SQL = f'''SELECT count(DISTINCT o."客户编号") FROM "售后工单" t JOIN "订单" o ON o."订单号" = t."订单号" WHERE o."客户编号" IN ({MOTOR_CUSTOMERS_SQL})'''
BY_CITY = {'reasoning': '按城市数客户', 'steps': [{'purpose': '每个城市的客户', 'query': 'SELECT c.城市, count(c) FROM (c:客户) GROUP BY c.城市'}]}
AMOUNT_BY_GRADE = {'reasoning': '按等级的订单金额', 'steps': [{'purpose': '金额', 'query': 'SELECT c.客户等级, sum(o.金额) FROM (o:订单)-[:订单属于客户]->(c:客户) GROUP BY c.客户等级'}]}


def scorer():
    spec = importlib.util.spec_from_file_location('score_ask_in_steps', Path(__file__).resolve().parent.parent / 'scripts' / 'score_ask_in_steps.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FollowUpTests(StepsCase):
    def test_of_those_reads_the_previous_turn_with_its_figures_as_numbers_and_answers_the_sql_count(self):
        model = PlanModel(MOTOR_COUNT, OF_THOSE_NINGBO)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ann = team['ann']
            status, first = self.ask(ann, '买过电机类产品的客户有多少个？', conversation='c1')
            self.assertEqual((status, first['answer']['total']), (200, 24), first)
            status, body = self.ask(ann, '这些客户里，有多少是宁波的？', conversation='c1')
            self.assertEqual((status, body['status']), (200, 'answered'), body)
            truth = len(planted_sql(customer_city='宁波').execute(MOTOR_CUSTOMERS_SQL).fetchall())
            self.assertEqual((body['answer']['total'], truth), (4, 4))
            (earlier,) = model.requests[1]['earlier']
            self.assertEqual(earlier['figures'], [{'step': 2, 'what': 'total', 'value': 24}])   # the number the answer showed, as a number
            self.assertEqual([s['count'] for s in earlier['results']], [3, 24])
            self.assertNotIn('carried', body)   # nothing dropped; how many turns went in is not said: it would depend on what is kept from the reader (D-2)
            self.assertEqual(len(model.requests), 2)   # one call a question

    def test_group_values_are_carried_as_numbers_without_their_labels_and_an_amount_kept_from_the_model_is_not(self):
        model = PlanModel(BY_CITY, MOTOR_COUNT, AMOUNT_BY_GRADE, MOTOR_COUNT)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ann = team['ann']
            status, body = self.ask(ann, '每个城市各有多少客户？', conversation='g1')
            self.assertEqual((status, body['status']), (200, 'answered'), body)
            groups = body['answer']['groups']
            self.ask(ann, '那电机呢？', conversation='g1')
            (earlier,) = model.requests[1]['earlier']
            carried = [f for f in earlier['figures'] if f['what'] == 'group']
            self.assertEqual([f['value'] for f in carried], [g[1] for g in groups][:len(carried)])
            self.assertTrue(carried and all(set(f) == {'step', 'what', 'value', 'group'} for f in carried), carried)
            sent = json.dumps(earlier, ensure_ascii=False)
            for group in groups:
                self.assertNotIn(str(group[0]), sent)   # a group's label is a value of a row: never carried
            # an amount of a column whose values are kept from the model: neither the measure nor its group values go
            self.assertEqual(ann.post('/api/workspace/types/privacy', {'id': 'order', 'column': '金额', 'hide_values': True})[0], 200)
            status, body = self.ask(ann, '每个等级的客户订单金额合计是多少？', conversation='g2')
            self.assertEqual((status, body['status']), (200, 'answered'), body)
            self.ask(ann, '那电机呢？', conversation='g2')
            (earlier,) = model.requests[3]['earlier']
            self.assertEqual([f for f in earlier.get('figures', []) if f['what'] in ('group', 'measure')], [])
            sent = json.dumps(earlier, ensure_ascii=False)
            for group in body['answer']['groups']:
                self.assertNotIn(str(group[1]), sent)

    def test_a_five_step_chain_runs_and_a_sixth_step_is_refused(self):
        six = {'reasoning': '六步', 'steps': [*FIVE['steps'], {'purpose': '再一步', 'query': MOTOR}]}
        model = PlanModel(FIVE, six)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            status, body = self.ask(team['ann'], '买过电机类产品的客户里，有售后工单的有几个？')
            self.assertEqual((status, body['status']), (200, 'answered'), body)
            truth = planted_sql().execute(FIVE_SQL).fetchone()[0]
            self.assertEqual(body['answer']['total'], truth)
            self.assertEqual([s['step'] for s in body['trace']], [1, 2, 3, 4, 5])
            self.assertEqual(len(model.requests), 1)   # five queries, one model call
            self.assertEqual(next(n for n in body['numbers'] if n['what'] == 'total')['step'], 5)
            status, body = self.ask(team['ann'], '再多一步呢？')
            self.assertEqual((status, body['status'], body['refusal']['kind'], body['refusal']['most']), (200, 'refused', 'too_many_steps', 5), body)
            self.assertIn('5', body['reason'])
            self.assertEqual(body['trace'], [])
            self.assertEqual(len(model.requests), 2)   # no repair call for a sixth step
            self.assertIn('at most 5', model.prompts[0])

    def test_the_confirmation_gate_still_checks_every_one_of_five_steps_before_any_runs(self):
        model = PlanModel(FIVE)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base, ticket_confirmed=False)
            status, body = self.ask(team['ann'], '买过电机类产品的客户里，后来又找过我们的有几个？')   # the words name no type: the plan's step 4 does
            self.assertEqual((status, body['status'], body['refusal']['step']), (200, 'refused', 4), body)
            self.assertEqual([s['status'] for s in body['trace']], ['not_run', 'not_run', 'not_run', 'refused', 'not_run'])
            self.assertNotIn('answer', body)

    def test_a_carried_turn_on_a_type_the_reader_can_no_longer_see_is_dropped_with_a_reason_that_names_nothing_kept(self):
        model = PlanModel(CHAIN, MOTOR_COUNT)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, vera = team['admin'], team['vera']
            status, first = self.ask(vera, conversation='v1')
            self.assertEqual((status, first['status']), (200, 'answered'), first)
            self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'ticket', 'visible_to': [self.user_id(admin, 'ann'), self.user_id(admin, 'bob')]})[0], 200)
            status, body = self.ask(vera, '买过电机类产品的客户有多少个？', conversation='v1')
            self.assertEqual((status, body['status']), (200, 'answered'), body)
            self.assertNotIn('earlier', model.requests[1])   # the turn is not carried at all
            self.assertEqual(set(body['carried']), {'dropped'})
            (dropped,) = body['carried']['dropped']
            self.assertEqual(dropped['question_id'], first['id'])
            self.assertEqual(dropped['why'], 'type_not_visible')
            self.assertTrue(dropped['reason'])
            self.assertNotIn('售后工单', json.dumps(body['carried'], ensure_ascii=False))
            self.assertNotIn('ticket', json.dumps(body['carried'], ensure_ascii=False))

    def test_after_a_row_rule_changes_the_carried_turn_is_dropped(self):
        model = PlanModel(CHAIN, MOTOR_COUNT)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, vera = team['admin'], team['vera']
            status, first = self.ask(vera, conversation='v2')
            self.assertEqual((status, first['answer']['total']), (200, 36), first)
            rule = {'type': 'customer', 'rules': [{'column': '城市', 'value': '宁波', 'user_ids': [self.user_id(admin, 'vera')]}]}
            self.assertEqual(admin.post('/api/workspace/row-rules', rule)[0], 200)
            status, body = self.ask(vera, '买过电机类产品的客户有多少个？', conversation='v2')
            self.assertEqual((status, body['status'], body['answer']['total']), (200, 'answered', 4), body)
            self.assertNotIn('earlier', model.requests[1])
            self.assertNotIn('36', json.dumps(model.requests[1], ensure_ascii=False))
            (dropped,) = body['carried']['dropped']
            self.assertEqual((dropped['question_id'], dropped['why']), (first['id'], 'access_changed'))


class ThreadCarryTests(StepsCase):
    def start(self, client, question=QUESTION, **more):
        return client.post('/api/workspace/ask', {'question': question, 'thread': 'new'}, **more)

    def follow(self, client, thread, question='那这些客户有多少个？', **more):
        return client.post('/api/workspace/ask', {'question': question, 'thread': thread}, **more)

    def test_continuing_a_reopened_thread_carries_its_own_figures_and_never_another_persons(self):
        model = PlanModel(CHAIN, MOTOR_COUNT, MOTOR_COUNT)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ann, bob = team['ann'], team['bob']
            thread = self.start(ann)[1]['thread']['id']
            self.assertEqual(ann.get(f'/api/workspace/ask/threads/{thread}')[0], 200)   # reopened, then continued
            status, body = self.follow(ann, thread)
            self.assertEqual((status, body['status']), (200, 'answered'), body)
            (own,) = model.requests[1]['earlier']
            self.assertEqual(own['figures'], [{'step': 3, 'what': 'total', 'value': 36}])
            self.assertEqual([s['query'] for s in own['plan']], [MOTOR, MOTOR_CUSTOMERS, THEIR_TICKETS])
            status, body = self.follow(bob, thread, '再看一次')
            self.assertEqual(status, 200, body)
            for line in model.requests[2]['earlier']:
                self.assertEqual(set(line), {'asked', 'plan'})   # another person's turn: no status, no count, no figure

    def test_an_own_turn_on_a_type_the_continuer_can_no_longer_see_is_dropped_with_a_reason(self):
        model = PlanModel(CHAIN, MOTOR_COUNT)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, vera = team['admin'], team['vera']
            status, first = self.start(vera)
            self.assertEqual((status, first['status']), (200, 'answered'), first)
            self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'ticket', 'visible_to': [self.user_id(admin, 'ann'), self.user_id(admin, 'bob')]})[0], 200)
            status, body = self.follow(vera, first['thread']['id'])
            self.assertEqual((status, body['status']), (200, 'answered'), body)
            self.assertNotIn('earlier', model.requests[1])
            (dropped,) = body['carried']['dropped']
            self.assertEqual((dropped['question_id'], dropped['why']), (first['id'], 'type_not_visible'))
            self.assertNotIn('售后工单', json.dumps(body['carried'], ensure_ascii=False))


class FollowUpSamplesTests(StepsCase):
    PLANS = [   # a plan that answers each follow-up of the scorer's set, in order
        [MOTOR, MOTOR_CUSTOMERS, "SELECT count(c) FROM (c:客户) WHERE c.城市 = '宁波' AND c IN (STEP 2)"],
        ["SELECT count(c) FROM (c:客户) WHERE c.城市 = '合肥' AND c.客户等级 = 'A'"],
        ["SELECT LIST o FROM (o:订单) WHERE o.状态码 = '已取消'", "SELECT count(o) FROM (o:订单)-[:订单买的产品]->(p:产品) WHERE p.品类 = '电机' AND o IN (STEP 1)"],
        ["SELECT LIST c FROM (c:客户) WHERE c.城市 = '合肥'", "SELECT count(o) FROM (o:订单)-[:订单属于客户]->(c:客户) WHERE o.状态码 = '已取消' AND c IN (STEP 1)"],
        ['SELECT LIST t FROM (t:售后工单)', 'SELECT count(o) FROM (o:订单)<-[:工单属于订单]-(t:售后工单) WHERE t IN (STEP 1)',
         'SELECT count(c) FROM (c:客户)<-[:订单属于客户]-(o:订单) WHERE o IN (STEP 2)'],
        [MOTOR, 'SELECT count(t) FROM (t:售后工单)-[:工单属于订单]->(o:订单)-[:订单买的产品]->(p:产品) WHERE p IN (STEP 1)'],
        ["SELECT LIST c FROM (c:客户) WHERE c.客户等级 = 'A'", 'SELECT sum(o.金额) FROM (o:订单)-[:订单属于客户]->(c:客户) WHERE c IN (STEP 1)'],
        ["SELECT count(o) FROM (o:订单)-[:订单买的产品]->(p:产品) WHERE p.品类 = '控制器'"],
    ]

    def test_the_scorers_follow_ups_have_plans_that_give_their_sql_truths(self):
        module = scorer()
        truths = module.follow_up_truths()
        self.assertEqual(len(truths), len(module.FOLLOW_UPS))
        self.assertEqual(len(truths), len(self.PLANS))
        self.assertGreaterEqual(len(truths), 8)
        model = PlanModel(*({'reasoning': '分步', 'steps': [{'purpose': f'第 {i} 步', 'query': q} for i, q in enumerate(plan, 1)]} for plan in self.PLANS))
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            for (_, question, expect, _, _), truth, plan in zip(module.FOLLOW_UPS, truths, self.PLANS):
                status, body = self.ask(team['ann'], question)
                got = (body.get('answer') or {}).get('total') if expect == 'count' else ((body.get('answer') or {}).get('measure') or {}).get('value')
                self.assertEqual((status, body['status'], got), (200, 'answered', truth), (question, body.get('reason'), body.get('trace')))


class ChatsCarryTests(StepsCase):
    """The page's other chats (W5): a profile's test chat and an agent link's chat send a conversation of their own, and the service carries it as it does on
    the Ask page. Guards: the service already took a conversation there; what was missing was the page sending it."""

    def test_the_test_chat_and_the_link_chat_carry_their_conversation(self):
        from tests.test_agent_links import FULL_SCOPE, LINKS
        from tests.test_agent_profiles import PROFILE
        model = PlanModel(MOTOR_COUNT, OF_THOSE_NINGBO, MOTOR_COUNT, OF_THOSE_NINGBO)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ann, bob, vera = team['ann'], team['bob'], team['vera']
            made = ann.post('/api/workspace/profiles', {**PROFILE, 'scope': FULL_SCOPE})[1]
            ask = lambda client, question, **more: client.post('/api/workspace/ask', {'question': question, **more})
            self.assertEqual(ask(ann, '买过电机类产品的客户有多少个？', profile=made['id'], test=True, conversation='t1')[0], 200)
            status, body = ask(ann, '这些客户里，有多少是宁波的？', profile=made['id'], test=True, conversation='t1')
            self.assertEqual((status, body['answer']['total']), (200, 4), body)
            self.assertEqual(model.requests[1]['earlier'][0]['figures'], [{'step': 2, 'what': 'total', 'value': 24}])
            confirmed = bob.post('/api/workspace/profiles/confirm', {'id': made['id'], 'version': made['version']})[1]
            status, link = ann.post(LINKS, {'profile': confirmed['id'], 'readers': [self.user_id(team['admin'], 'vera')], 'days': 7})
            self.assertEqual(status, 200, link)
            self.assertEqual(ask(vera, '买过电机类产品的客户有多少个？', link=link['token'], conversation='l1')[0], 200)
            status, body = ask(vera, '这些客户里，有多少是宁波的？', link=link['token'], conversation='l1')
            self.assertEqual((status, body['answer']['total']), (200, 4), body)
            self.assertEqual(model.requests[3]['earlier'][0]['figures'], [{'step': 2, 'what': 'total', 'value': 24}])


class ScorerJudgeTests(StepsCase):
    def test_the_scorer_reads_a_group_label_shown_as_name_then_code_by_its_name(self):
        """drafters-2026-12-08 found two right answers labelled "name · code" counted wrong: the judge reads either order."""
        case = {'expect': 'groups', 'truth': [['苏州汽车零部件客户04', 15600]]}
        self.assertEqual(scorer().judge(case, 200, {'status': 'answered', 'answer': {'groups': [['苏州汽车零部件客户04 · KH004', 15600]]}}), 'right')
        self.assertEqual(scorer().judge(case, 200, {'status': 'answered', 'answer': {'groups': [['苏州汽车零部件客户05 · KH005', 15600]]}}), 'wrong')


class DerivedFigureTests(StepsCase):
    def test_a_sum_over_a_derived_property_is_not_carried_once_an_input_column_is_kept_from_the_model(self):
        """Review of 415a1d2e: figures() read only the measure's own column. A sum over 含税金额 (金额 * 1.13), asked before 金额 was marked not to be sent,
        must not be carried after: nothing worked out from a column kept back goes to the model."""
        from tests.test_derived_properties import GROSS
        gross = {'reasoning': '含税金额合计', 'steps': [{'purpose': '含税金额', 'query': 'SELECT sum(o.含税金额) FROM (o:订单)'}]}
        model = PlanModel(gross, MOTOR_COUNT, gross, MOTOR_COUNT)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ann, bob = team['ann'], team['bob']
            self.assertEqual(ann.post('/api/workspace/types/derived', GROSS)[0], 200)
            line = next(d for d in bob.get('/api/workspace/types/order/derived')[1]['derived'] if d['id'] == 'gross')
            self.assertEqual(bob.post('/api/workspace/types/derived/confirm', {'type': 'order', 'english_name': 'gross', 'version': line['version'], 'seen': line['seen']})[0], 200)
            status, body = self.ask(ann, '订单的含税金额一共多少？', conversation='d1')
            self.assertEqual((status, body['status']), (200, 'answered'), body)
            value = body['answer']['measure']['value']
            self.ask(ann, '那电机呢？', conversation='d1')
            self.assertIn({'step': 1, 'what': 'measure', 'value': value}, model.requests[1]['earlier'][0]['figures'])   # carried while 金额 may be sent
            self.assertEqual(ann.post('/api/workspace/types/privacy', {'id': 'order', 'column': '金额', 'hide_values': True})[0], 200)
            self.ask(ann, '再看一次电机', conversation='d1')
            sent = json.dumps(model.requests[2].get('earlier', []), ensure_ascii=False)
            self.assertNotIn(str(value), sent)
            self.assertNotIn('"measure"', sent)
