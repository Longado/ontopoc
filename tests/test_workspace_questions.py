"""Q&A on the workspace, walked through the real service on the seven planted tables with a model that writes the query it is told to write: it answers only from
confirmed definitions, names the definition when it refuses, never sends a row to the model, and keeps what each answer stood on. Expected numbers come from the
planted records counted here (16 cancelled orders out of 160, 3 orders naming KH099 which the customer table lacks)."""
import json
import sqlite3

from ontology_poc_generator.recognition import ModelCompletion
from tests import test_workspace_store as planted
from tests.test_object_relations import CUSTOMER, RELATION, customers_mended
from tests.test_object_types import COMMIT, LATEST_COMMIT, LATEST_STOCK, MEANINGS, ORDER, STOCK, TABLES, VALID, shifted_orders_csv
from tests.test_two_person import SigningTestCase

ORDERS = planted.planted_bundle()['sources']['订单']['records']
CANCELLED = sum(1 for r in ORDERS if r['状态码'] == '2')
QUESTION = '取消的订单有多少？'
CANCELLED_QUERY = {'start': 'order', 'where': [{'field': '状态码', 'equals': '2'}], 'via': [], 'group_by': None, 'share': None, 'measure': None}
USED = [{'id': '订单.状态码=已取消', 'direction': 'include', 'basis': '取消的订单'}]
ALL_ORDERS = {'start': 'order', 'where': [], 'via': [], 'group_by': None, 'share': None, 'measure': None}


class AskModel:
    """Writes the item it was given for the question it is asked, and keeps every request it received."""

    def __init__(self, item):
        self.item, self.requests = item, []

    def complete_json(self, *, system_prompt, user_prompt, timeout_seconds=None):
        request = json.loads(user_prompt)
        self.requests.append(request)
        return ModelCompletion('test', 'test-model', json.dumps({'questions': [{'question': request['asked'], **self.item}]}, ensure_ascii=False))


def cancelled(query=CANCELLED_QUERY, used=USED):
    return {'reasoning': '订单里状态码为 2 的是已取消', 'query': query, 'definitions_used': used}


class QuestionTests(SigningTestCase):
    def team(self, base):
        team = self.people(base, 'ann', 'bob', 'vera', roles={'vera': 'viewer'})
        self.assertEqual(team['ann'].post('/api/workspace/datasets/upload', {'files': TABLES})[0], 200)
        return team

    def confirm(self, client, name, column=None):
        shown = client.get(f'/api/workspace/types/{name}')[1]
        shown = next(p for p in shown['properties'] if p['column'] == column)['meanings'] if column else shown
        status, body = client.post('/api/workspace/types/confirm', {'id': name, 'version': shown['version'], 'seen': shown['seen'], **({'column': column} if column else {})})
        self.assertEqual(status, 200, body)

    def confirmed_orders(self, team):
        self.assertEqual(team['ann'].post('/api/workspace/types', ORDER)[0], 200)
        self.confirm(team['bob'], 'order', '状态码')
        self.confirm(team['bob'], 'order')

    def ask(self, client, question=QUESTION):
        return client.post('/api/workspace/ask', {'question': question})

    def test_cancelled_orders_are_answered_with_their_definitions_and_versions_and_refused_once_the_codes_shift(self):
        model = AskModel(cancelled())
        with self.service(gateway=model) as (base, out):
            team = self.team(base)
            ann, bob = team['ann'], team['bob']
            self.confirmed_orders(team)
            status, body = self.ask(ann)
            self.assertEqual(status, 200, body)
            self.assertEqual((body['status'], body['answer']['total'], body['reasoning']), ('answered', CANCELLED, '订单里状态码为 2 的是已取消'))
            self.assertEqual(CANCELLED, 16)
            self.assertEqual([(d['kind'], d['name'], d['confirmed_by'], d['state']) for d in body['definitions']],
                            [('type', '订单', 'Bob', 'confirmed'), ('meaning', '订单.状态码', 'Bob', 'confirmed')])
            self.assertEqual(body['datasets'], {'订单': 1})
            self.assertEqual([s['name'] for s in body['steps']], ['理解问题', '找对象类型', '找关系', '改写成查询', '核对定义', '结果'])
            self.assertIn('已取消', body['path'])
            # the model was told the catalog and the meanings, and read no row: no order number, no amount
            sent = json.dumps(model.requests[0], ensure_ascii=False)
            self.assertIn('已取消', sent)
            self.assertNotIn(ORDERS[0]['订单号'], sent)
            state_column = next(a for a in model.requests[0]['ontology']['object_types'][0]['attributes'] if a['path'] == '状态码')
            self.assertEqual((state_column['values'], state_column['type'], state_column['meanings']), (['0', '1', '2'], 'integer', {'0': '已交付', '1': '生产中', '2': '已取消'}))
            order_number = next(a for a in model.requests[0]['ontology']['object_types'][0]['attributes'] if a['path'] == '订单号')
            self.assertNotIn('values', order_number)   # a key identifies objects: its values are not catalog
            # the same question after the codes shift: refused before the model is asked, naming the meaning, the reason and who could confirm it
            saved = body['id']
            self.assertEqual(ann.post('/api/workspace/datasets/upload', {'files': [shifted_orders_csv()]})[0], 200)
            asked_before = len(model.requests)
            status, refused = self.ask(ann)
            self.assertEqual(status, 200, refused)
            self.assertEqual(refused['status'], 'refused')
            self.assertEqual(len(model.requests), asked_before)
            names = [d['name'] for d in refused['refusal']['definitions']]
            self.assertEqual(names, ['订单.状态码', '订单'])
            meaning = refused['refusal']['definitions'][0]
            self.assertEqual((meaning['state'], meaning['who_can_confirm']), ('needs_look', ['Bob', '管理员']))
            self.assertIn('取值变了', meaning['reason'])
            self.assertIn('订单.状态码', refused['reason'])
            self.assertIn(meaning['reason'], refused['reason'])
            # the answer saved before says its data has a newer version and that its definitions are not as they were
            status, reopened = ann.get(f'/api/workspace/ask/{saved}')
            self.assertEqual(status, 200, reopened)
            self.assertEqual(reopened['stale'], [{'dataset': '订单', 'read': 1, 'now': 2}])
            self.assertEqual({(c['name'], c['state']) for c in reopened['changed']}, {('订单', 'needs_look'), ('订单.状态码', 'needs_look')})
            self.assertEqual(reopened['answer']['total'], CANCELLED)   # what it said then, unchanged
            scope = ann.get('/api/workspace/ask')[1]
            self.assertEqual(scope['types'], [])   # nothing in scope: 订单 waits for another look
            self.assertEqual([d['name'] for d in scope['left_out']], ['订单'])
            self.assertEqual([h['question'] for h in scope['history']], [QUESTION, QUESTION])

    def test_a_question_builds_the_graph_of_its_rows_once(self):
        from unittest import mock
        from ontology_poc_generator import ontology_questions, public_ontology, workspace_questions
        built = []
        counted = lambda *a, **k: built.append(1) or public_ontology.build_graph(*a, **k)
        with self.service(gateway=AskModel(cancelled())) as (base, out), mock.patch.object(workspace_questions, 'build_graph', counted), mock.patch.object(ontology_questions, 'build_graph', counted):
            team = self.team(base)
            self.confirmed_orders(team)
            status, body = self.ask(team['ann'])
            self.assertEqual((status, body['status'], body['answer']['total']), (200, 'answered', CANCELLED), body)
            self.assertEqual(len(built), 0)   # worked out in SQLite (query_sql): no graph at all
            from ontology_poc_generator import query_sql
            query_sql.ON = False
            try:
                status, body = self.ask(team['ann'])
            finally:
                query_sql.ON = True
            self.assertEqual((status, body['answer']['total']), (200, CANCELLED), body)
            self.assertEqual(len(built), 1)   # worked out in Python: the answerer's graph is the one ask_questions walks

    def confirm_view(self, client, type_name, name):
        shown = next(v for v in client.get(f'/api/workspace/types/{type_name}/views')[1]['views'] if v['name'] == name)
        status, body = client.post('/api/workspace/types/views/confirm', {'id': name, 'version': shown['version'], 'seen': shown['seen']})
        self.assertEqual(status, 200, body)

    def test_a_confirmed_view_answers_valid_orders_naming_the_view_and_who_confirmed_it_and_the_question_is_refused_once_the_codes_shift(self):
        model = AskModel(cancelled(query=ALL_ORDERS, used=[{'id': '有效订单', 'direction': 'include', 'basis': '有效订单'}]))
        with self.service(gateway=model) as (base, out):
            team = self.team(base)
            ann, bob, vera = team['ann'], team['bob'], team['vera']
            self.confirmed_orders(team)
            self.assertEqual(ann.post('/api/workspace/types/views', VALID)[0], 200)
            # put forward and not yet confirmed: the question that names the view is refused before the model is asked, with its state and who could confirm
            status, refused = self.ask(ann, '有效订单有多少？')
            self.assertEqual((status, refused['status'], len(model.requests)), (200, 'refused', 0))
            self.assertEqual([(d['kind'], d['name'], d['state'], d['who_can_confirm']) for d in refused['refusal']['definitions']], [('view', '有效订单', 'checked', ['Bob', '管理员'])])
            self.assertIn('视图「有效订单」', refused['reason'])
            self.confirm_view(bob, 'order', '有效订单')
            status, body = self.ask(ann, '有效订单有多少？')
            self.assertEqual((status, body['status'], body['answer']['total']), (200, 'answered', 144))
            self.assertEqual((CANCELLED, len(ORDERS)), (16, 160))   # 160 planted orders, 16 cancelled: 144 are left
            self.assertEqual([(d['kind'], d['name'], d['confirmed_by'], d['state']) for d in body['definitions']], [('type', '订单', 'Bob', 'confirmed'), ('view', '有效订单', 'Bob', 'confirmed')])
            self.assertEqual(body['evidence']['views'], [{'name': '有效订单', 'kind': 'filter', 'source': '订单', 'rows': 144, 'from': '订单里只留 状态码 不是「已取消」 的行', 'confirmed_by': 'Bob'}])
            self.assertEqual([u['how'] for u in body['understood']], ['读视图 有效订单'])
            told = model.requests[0]['definitions']
            self.assertIn({'id': '有效订单', 'name': '有效订单', 'kind': 'view', 'means': '订单里只留 状态码 不是「已取消」 的行'}, told)
            self.assertEqual(vera.get('/api/workspace/ask')[1]['views'], [{'id': '有效订单', 'name': '有效订单', 'type': 'order'}])
            # the model may also say the question leaves out the meaning: the view that leaves it out is read, and nothing else
            model.item = cancelled(query=ALL_ORDERS, used=[{'id': '订单.状态码=已取消', 'direction': 'exclude', 'basis': '不算已取消'}])
            status, body = self.ask(ann, '不算已取消的订单有多少？')
            self.assertEqual((body['status'], body['answer']['total'], [u['how'] for u in body['understood']]), ('answered', 144, ['读视图 有效订单']))
            self.assertEqual([d['name'] for d in body['definitions'] if d['kind'] == 'view'], ['有效订单'])
            model.item = cancelled(query=ALL_ORDERS, used=[{'id': '有效订单', 'direction': 'include', 'basis': '有效订单'}])
            saved = self.ask(ann, '有效订单有多少？')[1]['id']
            # the codes shift: the meaning, the type and the view need a look; the question is refused naming all three and nobody is asked
            self.assertEqual(ann.post('/api/workspace/datasets/upload', {'files': [shifted_orders_csv()]})[0], 200)
            asked_before = len(model.requests)
            status, refused = self.ask(ann, '有效订单有多少？')
            self.assertEqual((status, refused['status'], len(model.requests)), (200, 'refused', asked_before))
            self.assertEqual([(d['kind'], d['name'], d['state']) for d in refused['refusal']['definitions']],
                             [('meaning', '订单.状态码', 'needs_look'), ('type', '订单', 'needs_look'), ('view', '有效订单', 'needs_look')])
            self.assertIn('视图「有效订单」', refused['reason'])
            reopened = ann.get(f'/api/workspace/ask/{saved}')[1]
            self.assertEqual({(c['name'], c['state']) for c in reopened['changed']}, {('订单', 'needs_look'), ('有效订单', 'needs_look')})
            self.assertEqual(reopened['answer']['total'], 144)   # what it said then
            self.assertEqual(ann.get('/api/workspace/ask')[1]['views'], [])   # nothing in scope any more

    def test_latest_views_answer_the_latest_snapshot_and_the_latest_commitment_and_the_numbers_are_those_counted_by_hand(self):
        stock_query = {'start': 'stock', 'where': [], 'via': [], 'group_by': None, 'share': None, 'measure': {'field': '库存数量', 'op': 'sum'}}
        commit_query = {'start': 'commit', 'where': [], 'via': [], 'group_by': None, 'share': None, 'measure': {'field': '承诺数量', 'op': 'sum'}}
        model = AskModel(cancelled(query=stock_query, used=[{'id': '最新快照', 'direction': 'include', 'basis': '最新快照'}]))
        with self.service(gateway=model) as (base, out):
            team = self.team(base)
            ann, bob = team['ann'], team['bob']
            for t, view in ((STOCK, LATEST_STOCK), (COMMIT, LATEST_COMMIT)):
                self.assertEqual(ann.post('/api/workspace/types', t)[0], 200)
                self.confirm(bob, t['english_name'])
                self.assertEqual(ann.post('/api/workspace/types/views', view)[0], 200)
                self.confirm_view(bob, t['english_name'], view['name'])
            # by hand from the planted rows: the greatest month of each product, and the greatest version of each order
            snapshots = planted.planted_bundle()['sources']['库存快照']['records']
            newest_month = {}
            for r in snapshots:
                newest_month[r['产品编号']] = max(newest_month.get(r['产品编号'], ''), r['快照月份'])
            stock_now = sum(int(r['库存数量']) for r in snapshots if r['快照月份'] == newest_month[r['产品编号']])
            commitments = planted.planted_bundle()['sources']['订单承诺']['records']
            newest_version = {}
            for r in commitments:
                newest_version[r['订单号']] = max(newest_version.get(r['订单号'], 0), int(r['承诺版本']))
            commit_now = sum(int(r['承诺数量']) for r in commitments if int(r['承诺版本']) == newest_version[r['订单号']])
            self.assertEqual((stock_now, commit_now), (1115, 552))
            status, body = self.ask(ann, '最新快照的库存数量一共多少？')
            self.assertEqual((status, body['status'], body['answer']['measure']['value'], body['answer']['total']), (200, 'answered', 1115, 12), body)   # 1115 over 12 rows
            self.assertEqual([(v['name'], v['rows']) for v in body['evidence']['views']], [('最新快照', 12)])
            model.item = cancelled(query=commit_query, used=[{'id': '最新承诺', 'direction': 'include', 'basis': '最新承诺'}])
            status, body = self.ask(ann, '最新承诺的承诺数量一共多少？')
            self.assertEqual((body['status'], body['answer']['measure']['value'], body['answer']['total']), ('answered', 552, 60))
            self.assertEqual([(v['name'], v['rows'], v['confirmed_by']) for v in body['evidence']['views']], [('最新承诺', 60, 'Bob')])
            # the same measure without the view adds up every snapshot: the view is what makes it "latest"
            model.item = cancelled(query=stock_query, used=[])
            status, body = self.ask(ann, '库存数量一共多少？')
            self.assertEqual((body['answer']['measure']['value'], body['answer']['total']), (sum(int(r['库存数量']) for r in snapshots), 72))
            self.assertNotIn('views', body.get('evidence') or {})

    def test_a_view_on_a_column_marked_not_to_send_values_is_not_offered_to_the_model(self):
        model = AskModel(cancelled(query=ALL_ORDERS, used=[]))
        with self.service(gateway=model) as (base, out):
            team = self.team(base)
            ann, bob = team['ann'], team['bob']
            self.confirmed_orders(team)
            self.assertEqual(ann.post('/api/workspace/types/views', VALID)[0], 200)
            self.confirm_view(bob, 'order', '有效订单')
            self.assertEqual(ann.post('/api/workspace/types/privacy', {'id': 'order', 'column': '状态码', 'hide_values': True})[0], 200)
            self.assertEqual(ann.get('/api/workspace/ask')[1]['views'], [])
            self.ask(ann, '订单有多少？')
            self.assertNotIn('definitions', model.requests[0])   # neither the meaning nor the view that would tell it

    def test_a_viewers_scope_leaves_out_unconfirmed_and_hidden_types_and_questions_are_each_persons_own(self):
        model = AskModel(cancelled())
        with self.service(gateway=model) as (base, out):
            team = self.team(base)
            ann, bob, vera, admin = team['ann'], team['bob'], team['vera'], team['admin']
            self.confirmed_orders(team)
            self.assertEqual(ann.post('/api/workspace/types', CUSTOMER)[0], 200)   # proposed, not confirmed
            self.assertEqual(vera.get('/api/workspace/ask')[1]['types'], [{'id': 'order', 'name': '订单'}])
            self.assertEqual(vera.get('/api/workspace/ask')[1]['left_out'], [])   # a viewer is not told what waits
            self.assertEqual([t['id'] for t in bob.get('/api/workspace/ask')[1]['types']], ['order'])
            self.assertEqual([d['name'] for d in bob.get('/api/workspace/ask')[1]['left_out']], ['客户'])
            status, answered = self.ask(vera)
            self.assertEqual((status, answered['answer']['total']), (200, CANCELLED))
            # a question that names the unconfirmed 客户 is refused, with who could confirm it
            status, refused = self.ask(bob, '客户有多少？')
            self.assertEqual((refused['status'], refused['refusal']['definitions'][0]['name'], refused['refusal']['definitions'][0]['who_can_confirm']), ('refused', '客户', ['Bob', '管理员']))
            self.assertIn('还没有另一位确认', refused['reason'])
            # a viewer's question is saved for that viewer only
            self.assertEqual([h['id'] for h in vera.get('/api/workspace/ask')[1]['history']], [answered['id']])
            self.assertEqual(ann.get(f'/api/workspace/ask/{answered["id"]}')[0], 404)
            self.assertEqual(admin.get(f'/api/workspace/ask/{answered["id"]}')[0], 404)
            self.assertEqual(vera.get(f'/api/workspace/ask/{answered["id"]}')[0], 200)
            # the type is restricted to Bob: Vera's scope is empty and what she asked before is withheld; nothing is said about the type to a question she asks now
            self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'order', 'visible_to': [3]})[0], 200)
            self.assertEqual(vera.get('/api/workspace/ask')[1]['types'], [])
            asked_before = len(model.requests)
            status, nothing = self.ask(vera)
            self.assertEqual((nothing['status'], nothing['refusal']['kind'], nothing['refusal']['left_out']), ('refused', 'not_in_scope', []))
            self.assertEqual(len(model.requests), asked_before)
            self.assertNotIn('订单', json.dumps({k: v for k, v in nothing.items() if k != 'question'}, ensure_ascii=False))
            status, withheld = vera.get(f'/api/workspace/ask/{answered["id"]}')
            self.assertEqual((status, withheld['withheld']), (200, {'types': ['订单']}))
            self.assertNotIn('answer', withheld)

    def test_an_english_question_that_says_customers_is_refused_for_the_unconfirmed_customer_type_before_the_model_is_asked(self):
        model = AskModel(cancelled())
        with self.service(gateway=model) as (base, _):
            team = self.team(base)
            self.confirmed_orders(team)
            self.assertEqual(team['ann'].post('/api/workspace/types', CUSTOMER)[0], 200)   # proposed, not confirmed; its English name is "customer"
            for question in ('How many customer records are there?', 'How many customers are there?', 'How many Customers placed orders?'):
                status, refused = self.ask(team['bob'], question)
                self.assertEqual((status, refused['status'], len(model.requests)), (200, 'refused', 0), question)
                self.assertEqual((refused['refusal']['definitions'][0]['name'], refused['refusal']['definitions'][0]['who_can_confirm']), ('客户', ['Bob', '管理员']), question)

    def test_a_name_is_heard_in_its_english_plural_and_singular_and_not_inside_another_word(self):
        from ontology_poc_generator.workspace_questions import _named
        for question, name in (('how many customers', 'customer'), ('list the Categories', 'category'), ('count boxes', 'box'), ('all sales_orders', 'sales_order'),
                               ('one order only', 'orders'), ('which category', 'categories'), ('the Order.', 'order')):
            self.assertTrue(_named(question, name), (question, name))
        for question, name in (('customerservice calls', 'customer'), ('a new ordering', 'order'), ('reorders', 'order'),
                               ('how many classes', 'clas'), ('客户有多少', 'customer')):
            self.assertFalse(_named(question, name), (question, name))

    def test_a_refusal_saved_before_the_type_was_restricted_shows_no_name_when_reopened(self):
        model = AskModel(cancelled())
        with self.service(gateway=model) as (base, out):
            team = self.team(base)
            ann, bob, admin = team['ann'], team['bob'], team['admin']
            self.assertEqual(ann.post('/api/workspace/types', ORDER)[0], 200)   # proposed, not confirmed
            status, refused = self.ask(bob, '订单有多少？')
            self.assertEqual((refused['status'], refused['refusal']['kind']), ('refused', 'unsettled'))
            self.assertIn('订单', [d['name'] for d in bob.get(f'/api/workspace/ask/{refused["id"]}')[1]['refusal']['definitions']])   # still there while Bob may see it
            self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'order', 'visible_to': [2]})[0], 200)   # Ann only
            status, withheld = bob.get(f'/api/workspace/ask/{refused["id"]}')
            self.assertEqual((status, withheld['withheld']), (200, {'types': []}))
            self.assertNotIn('订单', json.dumps({k: v for k, v in withheld.items() if k != 'question'}, ensure_ascii=False))
            self.assertNotIn('refusal', withheld)

    def test_the_definitions_an_answer_records_are_the_ones_it_was_read_from_even_when_one_is_changed_while_the_model_works(self):
        class Slow(AskModel):
            def complete_json(self, **kw):
                done = super().complete_json(**kw)
                conn = sqlite3.connect(self.out / 'workspace.sqlite')
                conn.execute("UPDATE element_state SET version = version + 1 WHERE element_id IN ('objtype:order', 'enum:order:状态码')")
                conn.commit()
                conn.close()
                return done
        model = Slow(cancelled())
        with self.service(gateway=model) as (base, out):
            model.out = out
            team = self.team(base)
            self.confirmed_orders(team)
            before = {e: v for e, v in sqlite3.connect(out / 'workspace.sqlite').execute("SELECT element_id, version FROM element_state WHERE element_id IN ('objtype:order', 'enum:order:状态码')")}
            status, body = self.ask(team['ann'])
            self.assertEqual((status, body['status']), (200, 'answered'))
            self.assertEqual({d['id']: d['version'] for d in body['definitions']}, before)   # what it stood on, not what is on file after the call
            reopened = team['ann'].get(f'/api/workspace/ask/{body["id"]}')[1]
            self.assertEqual({c['id'] for c in reopened['changed']}, set(before))

    def test_a_person_made_a_viewer_since_asking_reads_the_saved_answer_without_its_rows(self):
        model = AskModel(cancelled())
        with self.service(gateway=model) as (base, out):
            team = self.team(base)
            self.confirmed_orders(team)
            saved = self.ask(team['bob'])[1]
            self.assertIn('examples', json.dumps(saved))   # a builder reads the orders behind the count
            conn = sqlite3.connect(out / 'workspace.sqlite')
            conn.execute("UPDATE user SET role = 'viewer' WHERE username = 'bob'")
            conn.commit()
            conn.close()
            status, reopened = team['bob'].get(f'/api/workspace/ask/{saved["id"]}')
            self.assertEqual(status, 200, reopened)
            self.assertEqual(reopened['answer']['total'], CANCELLED)
            self.assertNotIn('examples', json.dumps(reopened))

    def test_a_filter_the_model_claims_but_the_query_does_not_apply_is_refused(self):
        model = AskModel(cancelled(query={'start': 'order', 'where': [], 'via': [], 'group_by': None, 'share': None, 'measure': None},
                                   used=[{'id': '订单.状态码=已取消', 'direction': 'exclude', 'basis': '不算已取消'}]))
        with self.service(gateway=model) as (base, out):
            team = self.team(base)
            self.confirmed_orders(team)
            status, body = self.ask(team['ann'], '不算已取消的订单有多少？')
            self.assertEqual((status, body['status']), (200, 'definition_unmet'))
            self.assertNotIn('answer', body)
            self.assertEqual(body['refusal']['definitions'][0]['definition'], '已取消')

    def not_cancelled(self, *labels, measure=None, direction='exclude'):
        where = [{'field': '状态码', 'not_equals': labels[0] if len(labels) == 1 else list(labels)}]
        return cancelled(query={**ALL_ORDERS, 'where': where, 'measure': measure},
                         used=[{'id': f'订单.状态码={label}', 'direction': direction, 'basis': f'不算{label}'} for label in labels])

    def test_orders_that_are_not_cancelled_are_answered_by_leaving_the_confirmed_meaning_out_and_the_answer_says_which_codes_count(self):
        amount = self.not_cancelled('已取消', measure={'field': '金额', 'op': 'sum'})
        model = AskModel(amount)
        with self.service(gateway=model) as (base, out):
            team = self.team(base)
            self.confirmed_orders(team)
            status, body = self.ask(team['ann'], '没取消的订单金额一共多少？')
            self.assertEqual((status, body['status']), (200, 'answered'), body)
            self.assertEqual((body['answer']['total'], body['answer']['measure']['value']), (144, 2426560))
            self.assertEqual(sum(int(r['金额']) for r in ORDERS if r['状态码'] != '2'), 2426560)
            self.assertIn('状态码 不是 2（已取消）：算进 0 已交付、1 生产中', body['path'])
            self.assertEqual([(u['definition'], u['direction'], u['how']) for u in body['understood']], [('已取消', 'exclude', '状态码 不是 2（已取消）')])
            self.assertEqual([d['name'] for d in body['definitions']], ['订单', '订单.状态码'])   # the meaning it left a code out by is a definition the answer stands on
            self.assertNotIn('not_in_question', json.dumps(body['evidence']))   # 没取消 is the question saying it, though not in the label's words
            model.item = self.not_cancelled('已取消')
            status, body = self.ask(team['ann'], '没取消的订单有多少？')
            self.assertEqual((body['status'], body['answer']['total']), ('answered', 144))
            # leaving out two meanings at once: only the 96 delivered ones stay
            model.item = self.not_cancelled('已取消', '生产中')
            status, body = self.ask(team['ann'], '不算已取消和生产中的订单有多少？')
            self.assertEqual((body['status'], body['answer']['total']), ('answered', 96), body)
            self.assertIn('状态码 不是 1（生产中）、2（已取消）：算进 0 已交付', body['path'])

    def test_two_meanings_asked_for_together_are_answered_by_leaving_the_other_codes_out(self):
        # 已交付和生产中: the query language has no "is one of", so the model leaves 已取消 out and says it includes the two it keeps (the public demo's
        # "已取消和已退款的订单" was refused this way, the reason naming meanings the question never said)
        both = cancelled(query={**ALL_ORDERS, 'where': [{'field': '状态码', 'not_equals': ['2']}], 'measure': {'field': '金额', 'op': 'sum'}},
                         used=[{'id': f'订单.状态码={label}', 'direction': 'include', 'basis': label} for label in ('已交付', '生产中')])
        with self.service(gateway=AskModel(both)) as (base, out):
            team = self.team(base)
            self.confirmed_orders(team)
            status, body = self.ask(team['vera'], '已交付和生产中的订单一共多少笔，金额多少？')
            self.assertEqual((status, body['status']), (200, 'answered'), body)
            self.assertEqual((body['answer']['measure']['value'], body['answer']['measure']['counted']), (2426560, 144))
            self.assertEqual(sorted((u['definition'], u['direction']) for u in body['understood']), [('已交付', 'include'), ('生产中', 'include')])

    def test_two_meanings_said_to_be_kept_while_another_filter_on_the_column_drops_one_are_refused_not_answered(self):
        # the reviewer's case: not 已取消, and also 状态码 = 1, keeps only 生产中 (48 orders, 759,850) while the model says 已交付 is included too
        narrowed = cancelled(query={**ALL_ORDERS, 'where': [{'field': '状态码', 'not_equals': ['2']}, {'field': '状态码', 'equals': '1'}], 'measure': {'field': '金额', 'op': 'sum'}},
                             used=[{'id': f'订单.状态码={label}', 'direction': 'include', 'basis': label} for label in ('已交付', '生产中')])
        with self.service(gateway=AskModel(narrowed)) as (base, out):
            team = self.team(base)
            self.confirmed_orders(team)
            status, body = self.ask(team['vera'], '已交付和生产中的订单一共多少笔，金额多少？')
            self.assertEqual((status, body['status']), (200, 'definition_unmet'), body)
            self.assertNotIn('answer', body)
            self.assertIn('「已交付」', body['reason'])

    def test_an_order_type_never_answers_with_two_rows_for_one_order(self):
        # The guarantee, not a regression test (it passes with the per-row reading too): "not 2" drops an object that holds a 2 in any of its rows, so
        # leaving the rest out keeps 已交付 and 生产中 only while each order has one row. Here a type is confirmed only on a key that is unique and filled,
        # and data that repeats it sends the type back for a look that cannot be passed: an order with a 已交付 row and a 已取消 row (DD20260001) never
        # reaches a question. The regression test is test_answer_checks' team-shaped one
        from tests.test_answer_checks import orders_with_a_second_row
        both = cancelled(query={**ALL_ORDERS, 'where': [{'field': '状态码', 'not_equals': ['2']}]},
                         used=[{'id': f'订单.状态码={label}', 'direction': 'include', 'basis': label} for label in ('已交付', '生产中')])
        repeated = next(f for f in orders_with_a_second_row() if f['filename'] == '订单.csv')
        with self.service(gateway=AskModel(both)) as (base, out):
            team = self.people(base, 'ann', 'bob', 'vera', roles={'vera': 'viewer'})
            self.assertEqual(team['ann'].post('/api/workspace/datasets/upload', {'files': orders_with_a_second_row()})[0], 200)
            status, body = team['ann'].post('/api/workspace/types', ORDER)
            self.assertEqual(status, 400, body)
            self.assertIn('DD20260001（2 行）', body['error'])
        with self.service(gateway=AskModel(both)) as (base, out):
            team = self.team(base)
            self.confirmed_orders(team)
            self.assertEqual(self.ask(team['vera'], '已交付和生产中的订单一共多少笔？')[1]['answer']['total'], 144)
            self.assertEqual(team['ann'].post('/api/workspace/datasets/upload', {'files': [{**repeated, 'target': '订单', 'mode': 'overwrite'}]})[0], 200)
            shown = team['bob'].get('/api/workspace/types/order')[1]
            self.assertEqual(shown['state'], 'needs_look')
            status, body = team['bob'].post('/api/workspace/types/confirm', {'id': 'order', 'version': shown['version'], 'seen': shown['seen']})
            self.assertEqual(status, 409, body)
            self.assertIn('不唯一', body['error'])
            status, body = self.ask(team['vera'], '已交付和生产中的订单一共多少笔？')
            self.assertEqual(status, 200, body)
            self.assertNotIn('answer', body)

    def test_a_query_that_leaves_a_meaning_out_while_the_model_says_include_or_nothing_is_refused(self):
        for direction, how in (('include', '问题要把它算进来，这条查询却把它排除了'), ('mention', '却按它筛选了行')):
            with self.subTest(direction=direction), self.service(gateway=AskModel(self.not_cancelled('已取消', direction=direction))) as (base, out):
                team = self.team(base)
                self.confirmed_orders(team)
                status, body = self.ask(team['ann'], '没取消的订单有多少？')
                self.assertEqual((status, body['status']), (200, 'definition_unmet'), body)
                self.assertNotIn('answer', body)
                self.assertIn(how, body['reason'])
        with self.service(gateway=AskModel(cancelled(query={**ALL_ORDERS, 'where': [{'field': '状态码', 'not_equals': '已取消'}]}, used=[]))) as (base, out):
            team = self.team(base)
            self.confirmed_orders(team)
            status, body = self.ask(team['ann'], '没取消的订单有多少？')
            self.assertEqual(body['status'], 'definition_unmet', body)
            self.assertIn('没有说明问题是要包含还是排除它', body['reason'])

    def test_a_code_nobody_confirmed_a_meaning_for_stops_an_exclusion_question_before_the_model_is_asked(self):
        model = AskModel(self.not_cancelled('已取消'))
        with self.service(gateway=model) as (base, out):
            team = self.team(base)
            self.confirmed_orders(team)
            self.assertEqual(team['ann'].post('/api/workspace/datasets/upload', {'files': [shifted_orders_csv()]})[0], 200)   # 3 appears, with no meaning
            status, body = self.ask(team['ann'], '没取消的订单金额一共多少？')
            self.assertEqual((status, body['status'], len(model.requests)), (200, 'refused', 0), body)
            self.assertIn('新出现 3（16 行，没有含义）', json.dumps(body['refusal'], ensure_ascii=False))
            self.assertNotIn('answer', body)

    def test_a_column_marked_not_to_send_values_goes_to_the_model_without_its_values_or_meanings(self):
        model = AskModel(cancelled())
        with self.service(gateway=model) as (base, out):
            team = self.team(base)
            self.confirmed_orders(team)
            self.assertEqual(team['vera'].post('/api/workspace/types/privacy', {'id': 'order', 'column': '状态码', 'hide_values': True})[0], 403)
            status, body = team['ann'].post('/api/workspace/types/privacy', {'id': 'order', 'column': '状态码', 'hide_values': True})
            self.assertEqual((status, body), (200, {'hide_values': True}))
            detail = team['bob'].get('/api/workspace/types/order')[1]
            self.assertEqual({p['column']: p['hide_values'] for p in detail['properties']}, {'订单号': False, '金额': False, '状态码': True})
            self.assertEqual(detail['state'], 'confirmed')   # the switch is not part of the definition
            self.assertIn('不再把取值发给模型', team['bob'].get('/api/workspace/types/order/log')[1]['log'][0]['text'])
            self.assertEqual(team['ann'].post('/api/workspace/types/privacy', {'id': 'order', 'column': '没有这一列', 'hide_values': True})[0], 400)
            self.ask(team['ann'])
            request = model.requests[0]
            state_column = next(a for a in request['ontology']['object_types'][0]['attributes'] if a['path'] == '状态码')
            self.assertEqual(state_column, {'path': '状态码', 'type': 'integer'})
            self.assertNotIn('definitions', request)   # the meaning of a column marked this way is not told either

    def test_a_short_master_table_does_not_go_to_the_model_whole_only_the_columns_whose_values_come_back(self):
        model = AskModel(cancelled(query={'start': 'product', 'where': [], 'via': [], 'group_by': None, 'share': None, 'measure': None}, used=[]))
        product = {'english_name': 'product', 'name': '产品', 'dataset': '产品', 'key': ['产品编号'], 'properties': [{'column': '产品名称'}, {'column': '品类'}, {'column': '单价'}]}
        with self.service(gateway=model) as (base, out):
            team = self.team(base)
            self.assertEqual(team['ann'].post('/api/workspace/types', product)[0], 200)
            self.confirm(team['bob'], 'product')
            self.assertEqual(self.ask(team['ann'], '产品有多少？')[0], 200)
            sent = json.dumps(model.requests[0], ensure_ascii=False)
            planted_products = planted.planted_bundle()['sources']['产品']['records']
            for r in planted_products:
                self.assertNotIn(r['产品名称'], sent)   # twelve products, twelve different names and prices: the table minus its key
                self.assertNotIn(r['单价'], sent)
            columns = {a['path']: a for a in model.requests[0]['ontology']['object_types'][0]['attributes']}
            self.assertNotIn('values', columns['产品名称'])
            self.assertEqual(columns['品类']['values'], sorted({r['品类'] for r in planted_products}))   # four categories over twelve rows come back

    def test_orders_whose_customer_is_missing_are_answered_from_the_relation_check_and_the_answer_stands_on_both_types_and_the_relation(self):
        unmatched = {'reasoning': '问的是订单里客户编号在客户表里找不到的', 'query': None, 'missing': 'query_language', 'definitions_used': [],
                     'unmatched_relation': {'relation': 'order_customer', 'direction': 'many_without_one', 'other_conditions': False}}
        model = AskModel(unmatched)
        with self.service(gateway=model) as (base, out):
            team = self.team(base)
            ann, bob = team['ann'], team['bob']
            self.assertEqual(ann.post('/api/workspace/types', {k: v for k, v in ORDER.items() if k != 'enums'} | {'properties': [{'column': '订单号'}, {'column': '金额'}]})[0], 200)
            self.assertEqual(ann.post('/api/workspace/types', CUSTOMER)[0], 200)
            self.assertEqual(ann.post('/api/workspace/relations', RELATION)[0], 200)
            for name in ('order', 'customer'):
                self.confirm(bob, name)
            self.assertEqual(ann.post('/api/workspace/datasets/upload', {'files': [customers_mended()]})[0], 200)
            shown = bob.get('/api/workspace/relations/order_customer')[1]
            self.assertEqual(bob.post('/api/workspace/queue/confirm', {'element': 'relation:order_customer', 'version': shown['version'], 'seen': shown['check']['signature']})[0], 200)
            question = '有多少订单的客户在客户表里找不到？'
            status, body = self.ask(ann, question)
            self.assertEqual(status, 200, body)
            self.assertEqual(body['status'], 'answered', body)
            self.assertEqual(body['answer']['total'], 3)
            self.assertEqual(body['answer']['relation_gap']['keys'], ['KH099'])
            self.assertEqual(sorted(d['name'] for d in body['definitions']), ['客户', '订单', '订单属于客户'])
            self.assertEqual(body['datasets'], {'订单': 1, '客户': 2})
            status, viewer_body = self.ask(team['vera'], question)
            self.assertEqual(viewer_body['answer']['relation_gap'].get('keys'), None)   # a viewer reads the count, not which customers
            self.assertEqual(viewer_body['answer']['total'], 3)

    def test_a_confirmed_relation_a_query_cannot_walk_is_named_with_why_when_a_question_needs_it(self):
        gap = {'reasoning': '要按客户分组，但订单和客户之间没有关系', 'query': None, 'missing': 'ontology', 'definitions_used': []}
        model = AskModel(gap)
        with self.service(gateway=model) as (base, out):
            team = self.team(base)
            ann, bob, vera = team['ann'], team['bob'], team['vera']
            self.assertEqual(ann.post('/api/workspace/types', {k: v for k, v in ORDER.items() if k != 'enums'} | {'properties': [{'column': '订单号'}, {'column': '金额'}]})[0], 200)
            self.assertEqual(ann.post('/api/workspace/types', CUSTOMER)[0], 200)
            self.assertEqual(ann.post('/api/workspace/relations', RELATION)[0], 200)
            for name in ('order', 'customer'):
                self.confirm(bob, name)
            self.assertEqual(ann.post('/api/workspace/datasets/upload', {'files': [customers_mended()]})[0], 200)
            shown = bob.get('/api/workspace/relations/order_customer')[1]
            self.assertEqual(bob.post('/api/workspace/queue/confirm', {'element': 'relation:order_customer', 'version': shown['version'], 'seen': shown['check']['signature']})[0], 200)
            for who in (ann, vera):
                status, body = self.ask(who, '订单金额最高的三个客户是谁？')
                self.assertEqual((status, body['status']), (200, 'ontology_gap'), body)
                named = [d for d in body['refusal']['left_out'] if d['id'] == 'relation:order_customer']
                self.assertEqual(len(named), 1, body['refusal'])
                self.assertEqual((named[0]['kind'], named[0]['name'], named[0]['state']), ('relation', '订单属于客户', 'confirmed'))
                self.assertIn('客户编号 + 城市', named[0]['reason'])   # why a query cannot walk it: the customer is keyed on more than the joined column
                scope = who.get('/api/workspace/ask')[1]
                self.assertIn('relation:order_customer', [d['id'] for d in scope['left_out']])
                self.assertNotIn('order_customer', [r['id'] for r in scope['relations']])

    def test_a_row_rule_limits_what_a_question_counts_and_a_relation_shows_the_answer_says_so_and_a_saved_answer_is_withheld_when_the_rule_changes(self):
        orders = {**ORDER, 'properties': [*ORDER['properties'], {'column': '客户编号'}]}
        kh001 = sum(1 for r in ORDERS if r['客户编号'] == 'KH001')
        model = AskModel(cancelled(query=ALL_ORDERS, used=[]))
        with self.service(gateway=model) as (base, out):
            team = self.team(base)
            ann, bob, vera, admin = team['ann'], team['bob'], team['vera'], team['admin']
            self.assertEqual(ann.post('/api/workspace/types', orders)[0], 200)
            self.assertEqual(ann.post('/api/workspace/types', CUSTOMER)[0], 200)
            self.assertEqual(ann.post('/api/workspace/relations', RELATION)[0], 200)
            self.confirm(bob, 'order', '状态码')
            for name in ('order', 'customer'):
                self.confirm(bob, name)
            self.assertEqual(ann.post('/api/workspace/datasets/upload', {'files': [customers_mended()]})[0], 200)
            shown = bob.get('/api/workspace/relations/order_customer')[1]
            self.assertEqual(bob.post('/api/workspace/queue/confirm', {'element': 'relation:order_customer', 'version': shown['version'], 'seen': shown['check']['signature']})[0], 200)
            self.assertEqual(kh001, 5)
            status, everything = self.ask(vera, '一共有多少订单？')
            self.assertEqual((status, everything['status'], everything['answer']['total'], 'limited_by_rule' in everything), (200, 'answered', 160, False))
            vera_id = next(u['id'] for u in admin.get('/api/users')[1]['users'] if u['username'] == 'vera')
            rule = {'type': 'order', 'rules': [{'column': '客户编号', 'value': 'KH001', 'user_ids': [vera_id]}]}
            self.assertEqual(admin.post('/api/workspace/row-rules', rule)[0], 200)
            # the count is of her rows only, and the answer says rows were limited
            status, limited = self.ask(vera, '一共有多少订单？')
            self.assertEqual((status, limited['status'], limited['answer']['total']), (200, 'answered', kh001))
            self.assertEqual(limited['limited_by_rule'], [{'type': 'order', 'name': '订单', 'rule': '客户编号 = KH001'}])
            # the other people who may read the type: a builder no rule names sees none of its rows, an admin all of them
            self.assertEqual(self.ask(admin, '一共有多少订单？')[1]['answer']['total'], 160)
            status, none = self.ask(ann, '一共有多少订单？')
            self.assertEqual((none['status'], none['limited_by_rule'][0]['rule']), ('no_data', '没有一条规则让你看到行'))
            # the relation: connected rows and unmatched ones are counted over the orders she may read (all five name a customer the table has)
            numbers = vera.get('/api/workspace/relations/order_customer')[1]['check']['numbers']
            self.assertEqual((numbers['rows'], numbers['matched'], numbers['unmatched']), (kh001, kh001, 0))
            self.assertEqual(admin.get('/api/workspace/relations/order_customer')[1]['check']['numbers']['rows'], 160)
            model.item = {'reasoning': '客户在客户表里找不到的订单', 'query': None, 'missing': 'query_language', 'definitions_used': [],
                          'unmatched_relation': {'relation': 'order_customer', 'direction': 'many_without_one', 'other_conditions': False}}
            status, gap = self.ask(vera, '有多少订单的客户在客户表里找不到？')
            self.assertEqual((gap['status'], gap['answer']['total']), ('answered', 0))   # not the 3 KH099 orders: she may not read them
            self.assertEqual(self.ask(admin, '有多少订单的客户在客户表里找不到？')[1]['answer']['total'], 3)
            # what she asked under one rule is not shown under another
            self.assertEqual(vera.get(f'/api/workspace/ask/{limited["id"]}')[1]['answer']['total'], kh001)
            rule['rules'][0]['value'] = 'KH002'
            self.assertEqual(admin.post('/api/workspace/row-rules', rule)[0], 200)
            status, withheld = vera.get(f'/api/workspace/ask/{limited["id"]}')
            self.assertEqual((status, withheld['withheld']), (200, {'types': ['订单']}))
            self.assertIn('行规则后来变了', withheld['reason'])
            self.assertNotIn('answer', withheld)

    def test_a_rule_on_one_type_limits_a_question_through_another_type_on_the_same_dataset_and_the_queue_shows_a_limited_person_counts_only(self):
        orders = {**ORDER, 'properties': [*ORDER['properties'], {'column': '客户编号'}]}
        amount = {'english_name': 'order_amount', 'name': '订单金额', 'dataset': '订单', 'key': ['订单号'], 'properties': [{'column': '订单号'}, {'column': '金额'}]}
        kh001 = sum(1 for r in ORDERS if r['客户编号'] == 'KH001')
        model = AskModel(cancelled(query={**ALL_ORDERS, 'start': 'order_amount'}, used=[]))
        with self.service(gateway=model) as (base, out):
            team = self.team(base)
            ann, bob, vera, admin = team['ann'], team['bob'], team['vera'], team['admin']
            for payload in (orders, CUSTOMER, amount):
                self.assertEqual(ann.post('/api/workspace/types', payload)[0], 200)
            self.assertEqual(ann.post('/api/workspace/relations', RELATION)[0], 200)   # proposed, not confirmed: it waits in the queue
            self.confirm(bob, 'order', '状态码')
            for name in ('order', 'customer', 'order_amount'):
                self.confirm(bob, name)
            vera_id = next(u['id'] for u in admin.get('/api/users')[1]['users'] if u['username'] == 'vera')
            self.assertEqual(self.ask(vera, '一共有多少订单金额？')[1]['answer']['total'], 160)
            self.assertEqual(admin.post('/api/workspace/row-rules', {'type': 'order', 'rules': [{'column': '客户编号', 'value': 'KH001', 'user_ids': [vera_id]}]})[0], 200)   # on `order`, not on the type asked about
            status, body = self.ask(vera, '一共有多少订单金额？')
            self.assertEqual((status, body['answer']['total']), (200, kh001))
            self.assertEqual([l['type'] for l in body['limited_by_rule']], ['order_amount'])
            # the queue: a person a rule limits (Bob is named by none) reads the counts of the rows he may read, no key and no sample; an admin reads the whole check
            text = lambda client: ' '.join(l['text'] for i in client.get('/api/workspace/queue')[1]['items'] if i['element'] == 'relation:order_customer' for l in i['lines'])
            self.assertIn('KH099', text(admin))
            self.assertNotIn('KH', text(bob))
            self.assertNotIn('160', text(bob))
            item = next(i for i in bob.get('/api/workspace/queue')[1]['items'] if i['element'] == 'relation:order_customer')
            self.assertFalse(item['can_confirm'])
            status, body = bob.post('/api/workspace/queue/confirm', {'element': 'relation:order_customer', 'version': item['version'], 'seen': item['seen']})
            self.assertEqual(status, 403)
            self.assertIn('行规则', body['error'])

    # --- the tally: how many questions were answered and how many were held back, counted by the service ---------------------------------------------

    def held_back(self, team):
        """One answered question, then the codes shift and two people are refused: the numbers the tally is checked against."""
        self.confirmed_orders(team)
        self.assertEqual(self.ask(team['ann'])[1]['status'], 'answered')
        self.assertEqual(team['ann'].post('/api/workspace/datasets/upload', {'files': [shifted_orders_csv()]})[0], 200)
        self.assertEqual(self.ask(team['ann'])[1]['status'], 'refused')
        self.assertEqual(self.ask(team['bob'])[1]['status'], 'refused')

    def test_the_tally_counts_everyones_questions_by_outcome_and_names_the_definitions_that_held_them_back(self):
        with self.service(gateway=AskModel(cancelled())) as (base, out):
            team = self.team(base)
            self.held_back(team)
            status, body = team['bob'].get('/api/workspace/ask/tally')
            self.assertEqual(status, 200, body)
            self.assertEqual(body['last_7_days'], {'asked': 3, 'answered': 1, 'refused': 2, 'unanswered': 0})
            self.assertEqual(body['previous_7_days'], {'asked': 0, 'answered': 0, 'refused': 0, 'unanswered': 0})
            self.assertEqual([(d['kind'], d['name'], d['questions']) for d in body['held_back']], [('meaning', '订单.状态码', 2), ('type', '订单', 2)])
            self.assertNotIn(QUESTION, json.dumps(body, ensure_ascii=False))   # counts and definition names: nobody's question, nobody's name
            self.assertNotIn('Ann', json.dumps(body, ensure_ascii=False))
            # a question from nine days ago belongs to the week before
            conn = sqlite3.connect(out / 'workspace.sqlite')
            with conn:
                first = conn.execute('SELECT MIN(id) FROM qa_question').fetchone()[0]
                conn.execute("UPDATE qa_question SET asked_at = strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now', '-9 days') WHERE id = ?", (first,))
            conn.close()
            body = team['admin'].get('/api/workspace/ask/tally')[1]
            self.assertEqual(body['last_7_days'], {'asked': 2, 'answered': 0, 'refused': 2, 'unanswered': 0})
            self.assertEqual(body['previous_7_days'], {'asked': 1, 'answered': 1, 'refused': 0, 'unanswered': 0})

    def test_the_tally_is_for_builders_and_admins_and_a_question_that_could_not_be_worked_out_is_counted_apart(self):
        gap = {'reasoning': '没有这样的数据', 'status': 'ontology_gap', 'query': None, 'definitions_used': []}
        with self.service(gateway=AskModel(gap)) as (base, out):
            team = self.team(base)
            self.confirmed_orders(team)
            status, body = self.ask(team['vera'], '订单的利润率是多少？')
            self.assertEqual(status, 200, body)
            self.assertNotIn(body['status'], ('answered', 'no_data', 'refused'))
            self.assertEqual(team['vera'].get('/api/workspace/ask/tally')[0], 403)   # a viewer sees their own history, not the team's counts
            self.assertEqual(team['ann'].get('/api/workspace/ask/tally')[1]['last_7_days'], {'asked': 1, 'answered': 0, 'refused': 0, 'unanswered': 1})

    def test_a_reply_that_holds_no_question_is_kept_with_a_plain_reason_and_counted_as_unanswered(self):
        class Unshaped(AskModel):
            """Replies without the question it was asked: an object of some other shape (seen from a real model on 销售额是多少？), or text that is not JSON."""
            def complete_json(self, *, system_prompt, user_prompt, timeout_seconds=None):
                self.requests.append(json.loads(user_prompt))
                return ModelCompletion('test', 'test-model', self.item)
        model = Unshaped(json.dumps({'clarify': ['全部订单', '有效订单']}, ensure_ascii=False))
        with self.service(gateway=model) as (base, out):
            team = self.team(base)
            self.confirmed_orders(team)
            vera = team['vera']
            for reply in (model.item, '销售额要按哪个口径？'):
                model.item = reply
                status, body = self.ask(vera, '销售额是多少？')
                self.assertEqual((status, body['status']), (200, 'no_query'), body)
                self.assertNotIn('answer', body)
                for internal in ('问题列表', 'JSON', 'query', 'null'):   # what the reader is told is not the service's own words about the reply
                    self.assertNotIn(internal, body['reason'])
                self.assertIn('没有给出数字', body['reason'])
                self.assertIn('订单', body['reason'])   # what may be asked about, so the question can be put more plainly
                self.assertEqual(body['steps'][-1]['failed'], True)
            self.assertEqual([(h['question'], h['status']) for h in vera.get('/api/workspace/ask')[1]['history']], [('销售额是多少？', 'no_query')] * 2)
            self.assertEqual(team['ann'].get('/api/workspace/ask/tally')[1]['last_7_days'], {'asked': 2, 'answered': 0, 'refused': 0, 'unanswered': 2})

    def test_the_tally_names_no_definition_its_reader_may_not_see(self):
        with self.service(gateway=AskModel(cancelled())) as (base, out):
            team = self.team(base)
            self.held_back(team)
            admin = team['admin']
            people = {p['name']: p['id'] for p in admin.get('/api/workspace/permissions')[1]['people']}
            self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'order', 'visible_to': [people['Bob']]})[0], 200)
            body = team['ann'].get('/api/workspace/ask/tally')[1]   # 订单 is Bob's now: Ann reads the counts and no name
            self.assertEqual(body['last_7_days']['refused'], 2)
            self.assertEqual(body['held_back'], [])
            self.assertEqual([d['name'] for d in team['bob'].get('/api/workspace/ask/tally')[1]['held_back']], ['订单.状态码', '订单'])

    def kept(self, out, status, answer='{}', days_ago=0):
        """A question written straight into the file, as an older version or another code path may have left it."""
        conn = sqlite3.connect(out / 'workspace.sqlite')
        with conn:
            conn.execute("INSERT INTO qa_question(user_id, asked_by, question, asked_at, status, answer_json, definitions_json, dataset_versions_json, types_json) "
                         "VALUES (NULL, NULL, 'q', strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now', ?), ?, ?, '[]', '{}', '[]')", (f'-{days_ago} days', status, answer))
        conn.close()

    def test_the_tally_counts_a_check_that_stopped_an_answer_as_held_back_and_reads_past_a_row_it_cannot_parse(self):
        with self.service(gateway=AskModel(cancelled())) as (base, out):
            team = self.team(base)
            for status in ('definition_unmet', 'needs_derived'):   # the definition check stopped it, or a measure waits for confirming: held back, not a failure
                self.kept(out, status)
            for status in ('ontology_gap', 'query_limit', 'a_status_from_later'):   # nothing confirmed answers it, or the query could not be run
                self.kept(out, status)
            for answer in ('not json', '[]', 'null', '{"refusal": "x"}', '{"refusal": {"definitions": "x"}}', '{"refusal": {"kind": "unsettled", "definitions": [3, {"id": 7}]}}'):
                self.kept(out, 'refused', answer)
            status, body = team['ann'].get('/api/workspace/ask/tally')
            self.assertEqual(status, 200, body)
            self.assertEqual(body['last_7_days'], {'asked': 11, 'answered': 0, 'refused': 8, 'unanswered': 3})
            self.assertEqual(body['held_back'], [])
            for path in ('/api/workspace/ask/tally/', '/api/workspace/ask//tally'):   # the same counts by another spelling are no more a viewer's
                self.assertEqual(team['vera'].get(path)[0], 403, path)

    def test_the_tally_names_what_still_waits_for_confirming_and_only_what_a_confirmation_would_free(self):
        with self.service(gateway=AskModel(cancelled(query=ALL_ORDERS, used=[{'id': '有效订单', 'direction': 'include', 'basis': '有效订单'}]))) as (base, out):
            team = self.team(base)
            ann, bob = team['ann'], team['bob']
            self.confirmed_orders(team)
            self.assertEqual(ann.post('/api/workspace/types/views', VALID)[0], 200)
            self.assertEqual(self.ask(ann, '有效订单有多少？')[1]['status'], 'refused')
            held = bob.get('/api/workspace/ask/tally')[1]['held_back']
            self.assertEqual([(d['kind'], d['name'], d['questions']) for d in held], [('view', '有效订单', 1)])
            # a refusal over a relation that cannot be walked names a confirmed definition: nothing in the review queue would free it, so it is counted and not listed
            self.kept(out, 'refused', json.dumps({'refusal': {'kind': 'unwalkable', 'definitions': [{'id': held[0]['id'], 'kind': 'view', 'name': '有效订单'}]}}, ensure_ascii=False))
            self.assertEqual([d['questions'] for d in bob.get('/api/workspace/ask/tally')[1]['held_back']], [1])
            self.confirm_view(bob, 'order', '有效订单')   # confirmed since: the questions it held back stay counted, and it no longer waits for anyone
            body = bob.get('/api/workspace/ask/tally')[1]
            self.assertEqual((body['last_7_days']['refused'], body['held_back']), (2, []))
