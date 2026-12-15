"""C6: a question answered in steps. In one model call the question writer returns a plan of at most 5 OntoPoc Queries (3 before W5); a later step may use an earlier
step's objects only as a list condition (`c IN (STEP 1)`), which may cross a confirmed relation, many-to-many included. Code runs each step under the asker's
row rules and hidden columns, checks every step before any runs (an unconfirmed definition refuses the whole answer, naming the step), checks each filter
literal against the stored values (an absent one stops the chain with the closest values the asker may read), and keeps a trace per step. A follow-up carries
the previous turns' questions, plans, counts and figures (numbers, never rows) into the next call, per person and conversation (W5: tests/test_ask_follow_ups.py).

Walked through the real service with a model that writes the plan it is told to write. Expected numbers come from a hand-written SQL join over the planted
rows (or the invented article and tag rows), never from the service."""
import json
import sqlite3
from unittest import mock

from ontology_poc_generator import ask_budget
from ontology_poc_generator.recognition import ModelCompletion
from tests import test_workspace_store as planted
from tests.test_derived_properties import ORDER, PRODUCT, RELATIONS, TABLES, TICKET
from tests.test_object_relations import CUSTOMER, customers_mended
from tests.test_relations_many import ARTICLE, ARTICLES, LINKS, TAG, TAGGED, TAGS, ManyCase, table

SOURCES = planted.planted_bundle()['sources']
CUSTOMER_ONE_KEY = {**CUSTOMER, 'key': ['客户编号'], 'properties': [{'column': '客户名称'}, {'column': '城市'}, {'column': '客户等级'}]}
MOTOR = "SELECT LIST p FROM (p:产品) WHERE p.品类 = '电机'"
MOTOR_CUSTOMERS = 'SELECT count(c) FROM (c:客户)<-[:订单属于客户]-(o:订单)-[:订单买的产品]->(p:产品) WHERE p IN (STEP 1)'
THEIR_TICKETS = 'SELECT count(t) FROM (t:售后工单)-[:工单属于订单]->(o:订单)-[:订单属于客户]->(c:客户) WHERE c IN (STEP 2)'
CHAIN = {'reasoning': '先找电机类产品，再找买过它们的客户，最后数这些客户的订单的售后工单',
         'steps': [{'purpose': '电机类产品', 'query': MOTOR}, {'purpose': '买过这些产品的客户', 'query': MOTOR_CUSTOMERS}, {'purpose': '这些客户的订单的售后工单', 'query': THEIR_TICKETS}]}
QUESTION = '买过电机类产品的客户，他们的订单一共有多少售后工单？'


def planted_sql(customer_city: str | None = None) -> sqlite3.Connection:
    """The planted tables (客户 as mended) in a plain SQLite database, for the joins a person would write by hand."""
    db = sqlite3.connect(':memory:')
    for name, rows in (('产品', SOURCES['产品']['records']), ('订单', SOURCES['订单']['records']), ('售后工单', SOURCES['售后工单']['records'])):
        db.execute(f'CREATE TABLE "{name}" ({", ".join(f"{c!r} TEXT" for c in rows[0])})'.replace("'", '"'))
        db.executemany(f'INSERT INTO "{name}" VALUES ({", ".join("?" for _ in rows[0])})', [tuple(r.values()) for r in rows])
    seen, customers = set(), []
    for r in SOURCES['客户']['records']:   # the mended upload: KH012 once
        if r['客户编号'] not in seen and (customer_city is None or r['城市'] == customer_city):
            customers.append(r)
        seen.add(r['客户编号'])
    db.execute('CREATE TABLE "客户" ("客户编号" TEXT, "客户名称" TEXT, "行业" TEXT, "城市" TEXT, "客户等级" TEXT)')
    db.executemany('INSERT INTO "客户" VALUES (?, ?, ?, ?, ?)', [tuple(r.values()) for r in customers])
    return db


MOTOR_CUSTOMERS_SQL = '''SELECT DISTINCT c."客户编号" FROM "客户" c JOIN "订单" o ON o."客户编号" = c."客户编号" JOIN "产品" p ON p."产品编号" = o."产品编号"
                         WHERE p."品类" = '电机' '''
TICKETS_SQL = f'''SELECT count(*) FROM "售后工单" t JOIN "订单" o ON o."订单号" = t."订单号" WHERE o."客户编号" IN ({MOTOR_CUSTOMERS_SQL})'''


class PlanModel:
    """Writes the plans it was given (one per call, the last one again after that), and keeps every request and system prompt it received."""

    def __init__(self, *replies):
        self.replies, self.requests, self.prompts = list(replies), [], []

    def complete_json(self, *, system_prompt, user_prompt, timeout_seconds=None):
        self.requests.append(json.loads(user_prompt))
        self.prompts.append(system_prompt)
        reply = self.replies[min(len(self.requests), len(self.replies)) - 1]
        return ModelCompletion('test', 'test-model', reply if isinstance(reply, str) else json.dumps(reply, ensure_ascii=False))


class StepsCase(ManyCase):
    def planted_team(self, base, ticket_confirmed=True, tables=TABLES, types=None):
        """The planted workspace (客户 keyed on 客户编号 after the mended upload), put forward by Ann and confirmed by Bob; Vera is a viewer."""
        team = self.people(base, 'ann', 'bob', 'vera', roles={'vera': 'viewer'})
        ann, bob = team['ann'], team['bob']
        self.assertEqual(ann.post('/api/workspace/datasets/upload', {'files': tables})[0], 200)
        self.assertEqual(ann.post('/api/workspace/datasets/upload', {'files': [customers_mended()]})[0], 200)
        types = types or (ORDER, CUSTOMER_ONE_KEY, PRODUCT, TICKET)
        for t in types:
            self.assertEqual(ann.post('/api/workspace/types', t)[0], 200, t['english_name'])
        for t in types:
            if t is TICKET and not ticket_confirmed:
                continue
            for column in (('状态码',) if t is ORDER else ()) + (None,):
                shown = bob.get(f'/api/workspace/types/{t["english_name"]}')[1]
                shown = next(p for p in shown['properties'] if p['column'] == column)['meanings'] if column else shown
                status, body = bob.post('/api/workspace/types/confirm', {'id': t['english_name'], 'version': shown['version'], 'seen': shown['seen'], **({'column': column} if column else {})})
                self.assertEqual(status, 200, body)
        for r in RELATIONS:
            if r['english_name'] in ('order_customer', 'order_product') or (r['english_name'] == 'ticket_order' and ticket_confirmed and TICKET in types):
                self.assertEqual(ann.post('/api/workspace/relations', r)[0], 200, r['english_name'])
                detail = bob.get(f'/api/workspace/relations/{r["english_name"]}')[1]
                status, body = bob.post('/api/workspace/queue/confirm', {'element': f'relation:{r["english_name"]}', 'version': detail['version'], 'seen': detail['check']['signature']})
                self.assertEqual(status, 200, body)
        return team

    def ask(self, client, question=QUESTION, conversation=None, **more):
        return client.post('/api/workspace/ask', {'question': question, 'writes': 'steps', **({'conversation': conversation} if conversation else {})}, **more)

    def user_id(self, admin, name):
        return next(u['id'] for u in admin.get('/api/users')[1]['users'] if u['username'] == name)


class AskInStepsTests(StepsCase):
    def test_a_three_step_chain_gives_three_traced_steps_and_the_final_number_of_the_hand_written_sql(self):
        model = PlanModel(CHAIN)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            status, body = self.ask(team['ann'])
            self.assertEqual(status, 200, body)
            db = planted_sql()
            truth = db.execute(TICKETS_SQL).fetchone()[0]
            customers = len(db.execute(MOTOR_CUSTOMERS_SQL).fetchall())
            self.assertEqual((truth, customers), (36, 24))
            self.assertEqual((body['status'], body['writes'], body['answer']['total']), ('answered', 'steps', truth))
            self.assertEqual(len(model.requests), 1)   # one model call for the whole plan
            trace = body['trace']
            self.assertEqual([s['step'] for s in trace], [1, 2, 3])
            self.assertEqual([s['status'] for s in trace], ['answered', 'answered', 'answered'])
            self.assertEqual([s['count'] for s in trace], [3, customers, truth])   # 3 motor products, the customers who bought one, their tickets
            for s in trace:   # each step says what it ran, on which definitions (and who confirmed them), which data, and how long it took
                self.assertTrue(s['query_text'].startswith('SELECT'), s)
                self.assertIsInstance(s['ms'], int)
                self.assertTrue(s['definitions'] and all(d['confirmed_by'] == 'Bob' for d in s['definitions']), s['definitions'])
                self.assertTrue(s['datasets'], s)
            self.assertIn('STEP 2', trace[2]['query_text'])
            self.assertEqual({d['name'] for d in trace[2]['definitions']} >= {'售后工单', '订单', '客户', '工单属于订单', '订单属于客户'}, True, trace[2]['definitions'])
            # every number in the answer links to the step and the query that worked it out
            final = next(n for n in body['numbers'] if n['value'] == truth)
            self.assertEqual((final['step'], final['query_text']), (3, trace[2]['query_text']))
            self.assertEqual(body['query_text'], trace[2]['query_text'])
            # the model was told the plan form, under its own prompt version, and saw no row
            self.assertIn('STEP', model.prompts[0])
            sent = json.dumps(model.requests[0], ensure_ascii=False)
            self.assertNotIn(SOURCES['产品']['records'][0]['产品名称'], sent)
            self.assertNotIn('DD20260001', sent)
            # the intermediate steps keep counts, not the rows they listed
            self.assertNotIn('objects', json.dumps(trace[0].get('answer') or {}))
            history = team['ann'].get('/api/workspace/ask')[1]['history']
            self.assertEqual(history[0]['status'], 'answered')
            kept = team['ann'].get(f'/api/workspace/ask/{body["id"]}')[1]
            self.assertEqual([s['count'] for s in kept['trace']], [3, customers, truth])

    def test_one_unconfirmed_type_in_step_two_refuses_the_whole_answer_naming_the_step(self):
        plan = {'reasoning': '先找电机类产品，再数它们订单的工单',
                'steps': [{'purpose': '电机类产品', 'query': MOTOR},
                          {'purpose': '这些产品的订单的工单', 'query': 'SELECT count(t) FROM (t:售后工单)-[:工单属于订单]->(o:订单)-[:订单买的产品]->(p:产品) WHERE p IN (STEP 1)'}]}
        model = PlanModel(plan)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base, ticket_confirmed=False)
            status, body = self.ask(team['ann'], '电机类产品的订单出过几次问题？')
            self.assertEqual(status, 200, body)
            self.assertEqual(body['status'], 'refused', body)
            self.assertNotIn('answer', body)
            self.assertEqual(body['refusal']['step'], 2)
            self.assertIn('第 2 步', body['reason'])
            self.assertIn('售后工单', body['reason'])
            self.assertEqual([s['status'] for s in body['trace']], ['not_run', 'refused'])   # checked before any step ran
            self.assertEqual(len(model.requests), 1)

    def test_a_sixth_step_is_refused_and_nothing_runs(self):
        six = {'reasoning': '六步', 'steps': [{'purpose': f'第 {i} 步', 'query': MOTOR} for i in range(1, 7)]}
        model = PlanModel(six)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            status, body = self.ask(team['ann'])
            self.assertEqual(status, 200, body)
            self.assertEqual(body['status'], 'refused', body)
            self.assertEqual(body['refusal']['kind'], 'too_many_steps')
            self.assertIn('5', body['reason'])
            self.assertNotIn('answer', body)
            self.assertEqual(body['trace'], [])
            self.assertEqual(len(model.requests), 1)   # no second call to ask for fewer steps

    def test_a_reply_that_cannot_be_read_gets_one_repair_call_and_no_more(self):
        model = PlanModel('not json at all', 'still not json')
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            status, body = self.ask(team['ann'])
            self.assertEqual(len(model.requests), 2)   # the plan and one repair: within the three calls a user action may make
            self.assertIn('problem', model.requests[1])
            self.assertNotEqual(body.get('status'), 'answered', body)
        model = PlanModel('not json at all', CHAIN)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            status, body = self.ask(team['ann'])
            self.assertEqual((status, body['status'], len(model.requests)), (200, 'answered', 2), body)

    def test_an_absent_filter_value_stops_the_chain_with_the_closest_values_the_asker_may_read(self):
        plan = {'reasoning': '先找马达类产品，再数买过它们的客户',
                'steps': [{'purpose': '马达类产品', 'query': "SELECT LIST p FROM (p:产品) WHERE p.品类 = '马达'"}, {'purpose': '买过的客户', 'query': MOTOR_CUSTOMERS}]}
        model = PlanModel(plan)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin = team['admin']
            rule = {'type': 'product', 'rules': [{'column': '品类', 'value': '传动', 'user_ids': [self.user_id(admin, 'vera')]}]}
            self.assertEqual(admin.post('/api/workspace/row-rules', rule)[0], 200)
            status, body = self.ask(team['vera'], '买过马达类产品的客户有多少？')
            self.assertEqual(status, 200, body)
            self.assertEqual(body['status'], 'stopped', body)
            self.assertNotIn('answer', body)
            self.assertIn('马达', body['reason'])
            first, second = body['trace']
            self.assertEqual((first['status'], second['status']), ('stopped', 'not_run'))
            anchor = first['anchors'][0]
            self.assertEqual((anchor['field'], anchor['value'], anchor['mark']), ('品类', '马达', 'absent'))
            self.assertEqual(anchor['closest'], ['传动'])   # only the categories her row rule lets her read
            self.assertNotIn('电机', json.dumps(body, ensure_ascii=False))
            # the admin, reading every product (a builder no rule names reads none of them), is shown the closest of all of them
            status, body = self.ask(team['admin'], '买过马达类产品的客户有多少？')
            closest = body['trace'][0]['anchors'][0]['closest']
            self.assertTrue(set(closest) <= {'电机', '传感器', '控制器', '传动'} and len(closest) >= 2, closest)

    def test_an_empty_intermediate_step_stops_the_chain_and_never_passes_zero_on(self):
        plan = {'reasoning': '先找电机类的 A 级客户，再数他们的工单',
                'steps': [{'purpose': '电机', 'query': "SELECT LIST p FROM (p:产品) WHERE p.品类 = '电机' AND p.单价 > 99999999"},
                          {'purpose': '客户', 'query': MOTOR_CUSTOMERS}]}
        model = PlanModel(plan)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            status, body = self.ask(team['ann'])
            self.assertEqual((status, body['status']), (200, 'stopped'), body)
            self.assertNotIn('answer', body)
            self.assertEqual([s['status'] for s in body['trace']], ['stopped', 'not_run'])
            self.assertEqual(body['trace'][0]['count'], 0)
            self.assertIn('第 1 步', body['reason'])

    def test_a_follow_up_carries_the_previous_turn_and_sends_no_rows_to_the_model(self):
        follow = {'reasoning': '上一轮的客户里数订单', 'steps': [{'purpose': '电机类产品', 'query': MOTOR}, {'purpose': '客户', 'query': MOTOR_CUSTOMERS}]}
        model = PlanModel(CHAIN, follow)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ann, bob = team['ann'], team['bob']
            self.assertEqual(self.ask(ann, conversation='talk-1')[0], 200)
            status, body = self.ask(ann, '那这些客户有多少个？', conversation='talk-1')
            self.assertEqual((status, body['status']), (200, 'answered'), body)
            earlier = model.requests[1]['earlier']
            self.assertEqual(len(earlier), 1)
            self.assertEqual(earlier[0]['asked'], QUESTION)
            self.assertEqual([s['query'] for s in earlier[0]['plan']], [MOTOR, MOTOR_CUSTOMERS, THEIR_TICKETS])
            self.assertEqual([s['count'] for s in earlier[0]['results']], [3, 24, 36])
            self.assertEqual(set(earlier[0]), {'asked', 'status', 'plan', 'results', 'figures'})   # the question, the plan, counts and the figures (W5)
            self.assertEqual(earlier[0]['figures'], [{'step': 3, 'what': 'total', 'value': 36}])   # a number the answer showed, as a number
            sent = json.dumps(model.requests[1], ensure_ascii=False)
            for r in SOURCES['产品']['records']:
                self.assertNotIn(r['产品名称'], sent)   # step 1 listed products: their rows never go to the model
            self.assertNotIn('KH0', sent)
            # another conversation, and another person on the same conversation id, start with nothing
            self.ask(ann, '再问一次', conversation='talk-2')
            self.assertNotIn('earlier', model.requests[2])
            self.ask(bob, '再问一次', conversation='talk-1')
            self.assertNotIn('earlier', model.requests[3])
            # capped at the last 3 turns
            for _ in range(3):
                self.ask(ann, '又一个问题', conversation='talk-1')
            self.assertEqual(len(model.requests[-1]['earlier']), 3)
            self.assertEqual(model.requests[-1]['earlier'][0]['asked'], '那这些客户有多少个？')

    def test_row_rules_apply_in_every_step(self):
        model = PlanModel(CHAIN)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, vera = team['admin'], team['vera']
            rule = {'type': 'customer', 'rules': [{'column': '城市', 'value': '宁波', 'user_ids': [self.user_id(admin, 'vera')]}]}
            self.assertEqual(admin.post('/api/workspace/row-rules', rule)[0], 200)
            db = planted_sql(customer_city='宁波')
            truth, customers = db.execute(TICKETS_SQL).fetchone()[0], len(db.execute(MOTOR_CUSTOMERS_SQL).fetchall())
            self.assertEqual((customers, truth), (4, 11))
            status, body = self.ask(vera)
            self.assertEqual((status, body['status']), (200, 'answered'), body)
            self.assertEqual([s['count'] for s in body['trace']], [3, customers, truth])
            self.assertEqual(body['answer']['total'], truth)
            self.assertIn('customer', [l['type'] for s in body['trace'] for l in s.get('limited_by_rule') or []])
            whole = self.ask(admin)[1]
            self.assertEqual(whole['answer']['total'], 36)

    def test_a_tokens_ask_in_steps_follows_the_token_rules_and_counts_once(self):
        model = PlanModel(CHAIN)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ids = {u['username']: u['id'] for u in team['admin'].get('/api/users')[1]['users']}
            status, made = team['admin'].post('/api/users/tokens', {'user_id': ids['bob'], 'label': 'agent'})
            self.assertEqual(status, 200, made)
            bearer = {'headers': {'Authorization': f'Bearer {made["token"]}'}, 'origin': None}
            from tests.test_access import Client
            script = Client(base)
            with mock.patch.object(ask_budget, 'TOKEN_LIMIT', 1):
                status, body = self.ask(script, **bearer)
                self.assertEqual((status, body['status'], body['answer']['total']), (200, 'answered', 36), body)
                conn = sqlite3.connect(out / 'workspace.sqlite')
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM ask_budget WHERE who LIKE 'token:%'").fetchone()[0], 1)   # three steps, one question
                conn.close()
                status, body = self.ask(script, **bearer)
                self.assertEqual(status, 429, body)
            self.assertEqual(len(model.requests), 1)


    def test_a_follow_up_never_sends_an_amount_of_a_column_marked_not_to_be_sent(self):
        one = {'reasoning': '一张订单的金额', 'steps': [{'purpose': '金额', 'query': "SELECT sum(o.金额) FROM (o:订单) WHERE o.订单号 = 'DD20260001'"}]}
        model = PlanModel(one, {'reasoning': '电机', 'steps': [{'purpose': '电机', 'query': MOTOR}]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ann = team['ann']
            self.assertEqual(ann.post('/api/workspace/types/privacy', {'id': 'order', 'column': '金额', 'hide_values': True})[0], 200)
            status, body = self.ask(ann, '订单 DD20260001 的金额是多少？', conversation='c1')
            self.assertEqual((status, body['status'], body['answer']['measure']['value']), (200, 'answered', 2520), body)
            self.ask(ann, '那电机呢？', conversation='c1')
            sent = json.dumps(model.requests[1]['earlier'], ensure_ascii=False)
            self.assertNotIn('2520', sent)
            self.assertEqual(model.requests[1]['earlier'][0]['results'], [{'step': 1, 'status': 'answered', 'count': 1}])

    def test_a_meaning_the_question_names_and_no_step_applies_refuses_as_a_single_query_does(self):
        question = '买过电机类产品的客户，有多少已取消的订单？'
        dropped = {'reasoning': '电机客户的订单', 'steps': [{'purpose': '电机', 'query': MOTOR}, {'purpose': '客户', 'query': MOTOR_CUSTOMERS},
                                                     {'purpose': '订单', 'query': 'SELECT count(o) FROM (o:订单)-[:订单属于客户]->(c:客户) WHERE c IN (STEP 2)'}]}
        kept = {'reasoning': '电机客户的已取消订单', 'steps': [{'purpose': '电机', 'query': MOTOR}, {'purpose': '客户', 'query': MOTOR_CUSTOMERS},
                                                      {'purpose': '订单', 'query': "SELECT count(o) FROM (o:订单)-[:订单属于客户]->(c:客户) WHERE o.状态码 = '已取消' AND c IN (STEP 2)"}]}
        single = {'reasoning': '订单', 'steps': [{'purpose': '订单', 'query': 'SELECT count(o) FROM (o:订单)'}]}
        model = PlanModel(dropped, single, kept)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            status, body = self.ask(team['ann'], question)
            self.assertEqual((status, body['status']), (200, 'refused'), body)
            self.assertNotIn('answer', body)
            self.assertIn('问题里提到「已取消」', body['reason'])
            self.assertEqual({s['status'] for s in body['trace']}, {'not_run'})
            status, one = self.ask(team['ann'], '有多少已取消的订单？')
            self.assertEqual((one['status'], len(one['trace'])), ('refused', 1), one)
            said = one['reason'].partition('没有按你确认过的定义回答')[2]
            self.assertTrue(said and said in body['reason'], (one['reason'], body['reason']))   # the same words as a single query's refusal
            status, body = self.ask(team['ann'], question)
            truth = planted_sql().execute(f'''SELECT count(*) FROM "订单" WHERE "状态码" = '2' AND "客户编号" IN ({MOTOR_CUSTOMERS_SQL})''').fetchone()[0]
            self.assertEqual((body['status'], (body.get('answer') or {}).get('total')), ('answered', truth), body)


class BoundNodeTests(StepsCase):
    """`x IN (STEP k)` keeps x to those objects wherever x stands in the path, as `WHERE x.id IN (...)` does in a SQL join: the start, a node in the middle,
    the end, and a node a many-to-many grouping goes through."""
    WALK = "SELECT count(p) FROM (c:客户)<-[:订单属于客户]-(o:订单)-[:订单买的产品]->(p:产品) WHERE c.城市 = '宁波' AND {} IN (STEP 1)"
    JOIN = '''SELECT count(DISTINCT p."产品编号") FROM "客户" c JOIN "订单" o ON o."客户编号" = c."客户编号" JOIN "产品" p ON p."产品编号" = o."产品编号"
              WHERE c."城市" = '宁波' AND {}'''

    def walked(self, first, var, sql):
        plan = {'reasoning': '两步', 'steps': [{'purpose': '先找', 'query': first}, {'purpose': '再数', 'query': self.WALK.format(var)}]}
        with self.service(gateway=PlanModel(plan)) as (base, out):
            team = self.planted_team(base)
            status, body = self.ask(team['ann'], '宁波客户买过几种产品？')
            self.assertEqual((status, body['status']), (200, 'answered'), body)
            truth = planted_sql().execute(self.JOIN.format(sql)).fetchone()[0]
            everything = planted_sql().execute(self.JOIN.format('1 = 1')).fetchone()[0]
            self.assertNotEqual(truth, everything)   # the condition changes the number, so a test that ignored it would fail
            self.assertEqual(body['answer']['total'], truth)
            return truth

    def test_the_end_node(self):
        self.assertEqual(self.walked(MOTOR, 'p', 'p."品类" = \'电机\''), 2)

    def test_a_node_in_the_middle(self):
        self.walked("SELECT LIST o FROM (o:订单) WHERE o.数量 = '6'", 'o', 'o."数量" = \'6\'')

    def test_the_start_node(self):
        self.walked("SELECT LIST c FROM (c:客户) WHERE c.客户等级 = 'B'", 'c', 'c."客户等级" = \'B\'')

    def test_a_many_to_many_grouping_through_the_node(self):
        plan = {'reasoning': '先找标签，再按标签数文章',
                'steps': [{'purpose': '标签', 'query': "SELECT LIST g FROM (g:Tag) WHERE g.tag <> 'T2'"},
                          {'purpose': '文章', 'query': 'SELECT g.label, count(a) FROM (a:Article)-[:article_tag]->(g:Tag) WHERE g IN (STEP 1) GROUP BY g.label'}]}
        with self.service(gateway=PlanModel(plan)) as (base, out):
            team = self.team(base, [table('articles', ARTICLES), table('tags', TAGS), table('article_tags', LINKS)], [ARTICLE, TAG])
            self.propose(team, TAGGED)
            self.confirm(team, 'article_tag')
            db = sqlite3.connect(':memory:')
            db.execute('CREATE TABLE articles (id TEXT, title TEXT, words TEXT)')
            db.execute('CREATE TABLE tags (tag TEXT, label TEXT)')
            db.execute('CREATE TABLE article_tags (article TEXT, tag TEXT)')
            db.executemany('INSERT INTO articles VALUES (:id, :title, :words)', ARTICLES)
            db.executemany('INSERT INTO tags VALUES (:tag, :label)', TAGS)
            db.executemany('INSERT INTO article_tags VALUES (:article, :tag)', LINKS)
            truth = db.execute("""SELECT g.label, count(DISTINCT a.id) FROM articles a JOIN article_tags l ON l.article = a.id JOIN tags g ON g.tag = l.tag
                                  WHERE g.tag <> 'T2' GROUP BY g.label ORDER BY g.label""").fetchall()
            self.assertEqual(truth, [('label 1', 2), ('label 3', 1)])   # A1 is tagged T2 too: that group is not there
            status, body = self.ask(team['ann'], 'How many articles per tag, leaving T2 out?')
            self.assertEqual((status, body['status']), (200, 'answered'), body)
            self.assertEqual(sorted((g[0], g[1]) for g in body['answer']['groups'] if g[1]), truth)

    def test_a_condition_off_the_walk_keeps_the_start_and_the_same_type_further_on_is_not_held_to_it(self):
        """Orders of the customers who placed an order of 6: the list condition is on the first order, the count on the second; only the first is held to step 1."""
        twice = 'SELECT count(o2) FROM (o:订单)-[:订单属于客户]->(c:客户)<-[:订单属于客户]-(o2:订单) WHERE o IN (STEP 1)'
        plan = {'reasoning': '两步', 'steps': [{'purpose': '订单', 'query': "SELECT LIST o FROM (o:订单) WHERE o.数量 = '6'"}, {'purpose': '再数', 'query': twice}]}
        with self.service(gateway=PlanModel(plan)) as (base, out):
            team = self.planted_team(base)
            status, body = self.ask(team['ann'], '下过 6 件订单的客户一共下了多少订单？')
            truth = planted_sql().execute('''SELECT count(DISTINCT o2."订单号") FROM "订单" o JOIN "客户" c ON c."客户编号" = o."客户编号"
                                               JOIN "订单" o2 ON o2."客户编号" = c."客户编号" WHERE o."数量" = '6' ''').fetchone()[0]
            self.assertEqual((status, body['status'], body['answer']['total']), (200, 'answered', truth), body)

    def test_a_held_node_whose_type_the_walk_meets_again_is_refused_with_a_reason(self):
        """Holding the customers' type to step 1 would hold the second order too: the start and the counted orders are one type, so it is refused, not guessed."""
        twice = "SELECT count(o2) FROM (o:订单)-[:订单属于客户]->(c:客户)<-[:订单属于客户]-(o2:订单) WHERE o.数量 = '6' AND c IN (STEP 1)"
        plan = {'reasoning': '两步', 'steps': [{'purpose': '客户', 'query': "SELECT LIST c FROM (c:客户) WHERE c.城市 = '宁波'"}, {'purpose': '再数', 'query': twice}]}
        model = PlanModel(plan)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            status, body = self.ask(team['ann'], '宁波客户里下过 6 件订单的，一共下了多少订单？')
            self.assertEqual(status, 200, body)
            self.assertNotEqual(body['status'], 'answered', body)
            self.assertNotIn('answer', body)
            self.assertIn('第 2 步', body['reason'])
            self.assertIn('订单', body['reason'])
            self.assertEqual(len(model.requests), 2)   # a plan code cannot run exactly is sent back once for repair


    def test_a_list_cut_by_limit_that_a_later_step_uses_is_refused_not_answered(self):
        """LIMIT on a list sets its page, not its objects: a later step would read every one. A step whose list is used later is never cut."""
        cut = {'reasoning': '先找一种电机，再数买过的客户', 'steps': [{'purpose': '电机', 'query': "SELECT LIST p FROM (p:产品) WHERE p.品类 = '电机' LIMIT 1"},
                                                          {'purpose': '客户', 'query': MOTOR_CUSTOMERS}]}
        model = PlanModel(cut)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            status, body = self.ask(team['ann'], '买过第一种电机的客户有多少？')
            self.assertEqual(status, 200, body)
            self.assertNotEqual(body['status'], 'answered', body)
            self.assertNotIn('answer', body)
            self.assertIn('第 1 步', body['reason'])
            self.assertIn('不能截断', body['reason'])
            self.assertEqual(len(model.requests), 2)   # sent back once with the reason, as any plan code cannot run
            self.assertIn('不能截断', model.requests[1]['problem'])
            self.assertIn('LIMIT', model.prompts[0])
        # the same list at the end of a plan, used by no later step, is a page of objects as before
        model = PlanModel({'reasoning': '列出', 'steps': [{'purpose': '电机', 'query': "SELECT LIST p FROM (p:产品) WHERE p.品类 = '电机' LIMIT 1"}]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            status, body = self.ask(team['ann'], '列出一种电机')
            self.assertEqual((status, body['status']), (200, 'answered'), body)


class ManyToManyStepTests(StepsCase):
    def test_a_list_condition_across_a_many_to_many_relation_equals_the_sql_count(self):
        plan = {'reasoning': '先找标签，再数带这些标签的文章',
                'steps': [{'purpose': '标签', 'query': "SELECT LIST g FROM (g:Tag) WHERE g.tag <> 'T3'"},
                          {'purpose': '文章', 'query': 'SELECT count(a) FROM (a:Article)-[:article_tag]->(g:Tag) WHERE g IN (STEP 1)'}]}
        model = PlanModel(plan)
        with self.service(gateway=model) as (base, out):
            team = self.team(base, [table('articles', ARTICLES), table('tags', TAGS), table('article_tags', LINKS)], [ARTICLE, TAG])
            self.propose(team, TAGGED)
            self.confirm(team, 'article_tag')
            db = sqlite3.connect(':memory:')
            db.execute('CREATE TABLE articles (id TEXT, title TEXT, words TEXT)')
            db.execute('CREATE TABLE tags (tag TEXT, label TEXT)')
            db.execute('CREATE TABLE article_tags (article TEXT, tag TEXT)')
            db.executemany('INSERT INTO articles VALUES (:id, :title, :words)', ARTICLES)
            db.executemany('INSERT INTO tags VALUES (:tag, :label)', TAGS)
            db.executemany('INSERT INTO article_tags VALUES (:article, :tag)', LINKS)
            truth = db.execute("SELECT count(DISTINCT a.id) FROM articles a JOIN article_tags l ON l.article = a.id JOIN tags g ON g.tag = l.tag WHERE g.tag <> 'T3'").fetchone()[0]
            self.assertEqual(truth, 2)   # A1 (T1, T2) and A2 (T1)
            status, body = self.ask(team['ann'], 'How many articles carry a tag other than T3?')
            self.assertEqual((status, body['status']), (200, 'answered'), body)
            self.assertEqual([s['count'] for s in body['trace']], [3, truth])
            self.assertEqual(body['answer']['total'], truth)
            self.assertIn('article_tags', body['trace'][1]['datasets'])   # the step says it read the link table


class ReopenStepsTests(StepsCase):
    def test_a_list_at_the_end_of_a_plan_is_not_worked_out_again_without_its_earlier_steps(self):
        plan = {'reasoning': '先找电机，再列出买过的客户',
                'steps': [{'purpose': '电机', 'query': MOTOR}, {'purpose': '客户', 'query': MOTOR_CUSTOMERS},
                          {'purpose': '列出客户', 'query': 'SELECT LIST c FROM (c:客户) WHERE c IN (STEP 2)'}]}
        model = PlanModel(plan)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            status, body = self.ask(team['ann'])
            self.assertEqual((status, body['status'], body['answer']['total']), (200, 'answered', 24), body)
            self.assertEqual(len(body['answer']['objects']['rows']), 24)
            kept = team['ann'].get(f'/api/workspace/ask/{body["id"]}')[1]
            self.assertTrue(kept['rows_not_kept'])
            self.assertEqual(kept['answer']['total'], 24)   # not the 31 customers its last query alone would list
            self.assertNotIn('rows', kept['answer']['objects'])


class ScorerSampleTests(StepsCase):
    """The chained samples of scripts/score_ask_in_steps.py can be written as plans, and those plans give the scorer's SQL truths: a real model that misses
    one misses something the plan form can say."""
    PLANS = [
        [MOTOR, MOTOR_CUSTOMERS, THEIR_TICKETS],
        [MOTOR, MOTOR_CUSTOMERS],
        ["SELECT LIST c FROM (c:客户) WHERE c.城市 = '宁波'", 'SELECT count(t) FROM (t:售后工单)-[:工单属于订单]->(o:订单)-[:订单属于客户]->(c:客户) WHERE c IN (STEP 1)'],
        ["SELECT LIST p FROM (p:产品) WHERE p.品类 = '传感器'", "SELECT count(c) FROM (c:客户)<-[:订单属于客户]-(o:订单)-[:订单买的产品]->(p:产品) WHERE c.客户等级 = 'A' AND p IN (STEP 1)"],
        ['SELECT LIST t FROM (t:售后工单)', 'SELECT count(c) FROM (c:客户)<-[:订单属于客户]-(o:订单)<-[:工单属于订单]-(t:售后工单) WHERE t IN (STEP 1)',
         'SELECT count(o) FROM (o:订单)-[:订单属于客户]->(c:客户) WHERE c IN (STEP 2)'],
        ["SELECT LIST c FROM (c:客户) WHERE c.城市 = '合肥'", "SELECT count(p) FROM (p:产品)<-[:订单买的产品]-(o:订单)-[:订单属于客户]->(c:客户) WHERE p.品类 = '电机' AND c IN (STEP 1)"],
        [MOTOR, "SELECT count(p) FROM (c:客户)<-[:订单属于客户]-(o:订单)-[:订单买的产品]->(p:产品) WHERE c.城市 = '宁波' AND p IN (STEP 1)"],
    ]

    def test_the_scorers_chained_samples_have_plans_that_give_the_sql_truths(self):
        import importlib.util
        from pathlib import Path
        spec = importlib.util.spec_from_file_location('score_ask_in_steps', Path(__file__).resolve().parent.parent / 'scripts' / 'score_ask_in_steps.py')
        scorer = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(scorer)
        truths = scorer.chained_truths()
        self.assertEqual(len(truths), len(self.PLANS))
        self.assertGreaterEqual(len(truths), 5)
        model = PlanModel(*({'reasoning': '分步', 'steps': [{'purpose': f'第 {i} 步', 'query': q} for i, q in enumerate(plan, 1)]} for plan in self.PLANS))
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            for (question, _, _), truth, plan in zip(scorer.CHAINED, truths, self.PLANS):
                status, body = self.ask(team['ann'], question)
                self.assertEqual((status, body['status'], body['answer']['total']), (200, 'answered', truth), (question, body.get('reason'), body.get('trace')))
                self.assertEqual(len(body['trace']), len(plan))

    def test_the_scorer_reads_a_group_label_shown_with_its_code_by_its_name(self):
        import importlib.util
        from pathlib import Path
        spec = importlib.util.spec_from_file_location('score_ask_in_steps', Path(__file__).resolve().parent.parent / 'scripts' / 'score_ask_in_steps.py')
        scorer = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(scorer)
        case = {'expect': 'groups', 'truth': [['苏州汽车零部件客户26', 5]]}
        shown = {'status': 'answered', 'answer': {'groups': [['KH026 · 苏州汽车零部件客户26', 5]]}}
        self.assertEqual(scorer.judge(case, 200, shown), 'right')
        self.assertEqual(scorer.judge(case, 200, {'status': 'answered', 'answer': {'groups': [['KH026 · 苏州汽车零部件客户27', 5]]}}), 'wrong')
        self.assertEqual(scorer.judge(case, 200, {'status': 'answered', 'answer': {'groups': [['苏州汽车零部件客户26', 5]]}}), 'right')

    def test_the_scorer_reads_a_group_label_shown_as_name_then_code_by_its_name(self):
        """Measured 2026-12-08: the right customer and value, labelled "name · code" (苏州汽车零部件客户04 · KH004, 15600), was scored wrong."""
        import importlib.util
        from pathlib import Path
        spec = importlib.util.spec_from_file_location('score_ask_in_steps', Path(__file__).resolve().parent.parent / 'scripts' / 'score_ask_in_steps.py')
        scorer = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(scorer)
        case = {'expect': 'groups', 'truth': [['苏州汽车零部件客户04', 15600]]}
        said = lambda label, value=15600: {'status': 'answered', 'answer': {'groups': [[label, value]]}}
        self.assertEqual(scorer.judge(case, 200, said('苏州汽车零部件客户04 · KH004')), 'right')
        self.assertEqual(scorer.judge(case, 200, said('苏州汽车零部件客户05 · KH004')), 'wrong')   # the code is dropped, never the name
        self.assertEqual(scorer.judge(case, 200, said('苏州汽车零部件客户04 · KH004', 15601)), 'wrong')
        self.assertEqual(scorer.judge(case, 200, said('KH004 · 苏州汽车零部件客户04')), 'right')
        self.assertEqual(scorer.judge({'expect': 'groups', 'truth': [['A · B', 1]]}, 200, said('A · B', 1)), 'right')   # no part is a code: the label stays whole


class ModelWordsTests(StepsCase):
    def test_a_long_value_and_purpose_only_the_model_wrote_go_out_labelled_as_the_models(self):
        """Check D-1: the purpose line, the query as written and a value the model made up are the model's; they reach the page only where it says so."""
        plan = {'reasoning': '先找这一类产品再数客户',
                'steps': [{'purpose': '找出全部高精度伺服电机驱动器系列的产品', 'query': "SELECT LIST p FROM (p:产品) WHERE p.品类 = '高精度伺服驱动装置系列的产品'"},
                          {'purpose': '数一数买过这些产品的全部客户有多少', 'query': MOTOR_CUSTOMERS}]}
        with self.service(gateway=PlanModel(plan)) as (base, out):
            team = self.planted_team(base)
            status, body = self.ask(team['ann'], '这一类产品有多少客户买过？')
            self.assertEqual((status, body['status'], body['quotes_model']), (200, 'stopped', True), body)
            self.assertEqual(team['ann'].get(f'/api/workspace/ask/{body["id"]}')[0], 200)
