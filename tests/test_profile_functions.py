"""Stage 2.4, functions from the Q&A: a profile grants published functions by name (and, when it says name@N, by version); the in-app Q&A asked through
that profile may call a granted one as a tool. The question writer's first reply names the function, code runs it under the asking person's own access
(row rules, columns kept from them) and shows the table it returns; the writer never sees a row. A function the profile does not grant is refused, and
every call, refused ones too, leaves a line in function_ask_call: who, through which profile, which function and version, what it read, the result's size.

The model is the recorded reply the Q&A tests use (tests.test_ask_in_steps.PlanModel). Functions run in the Python sandbox, which is not installed on every
machine: here the run is the code executed in this process over the same input tables the service reads (read_input, under the caller's access), so the
rows each reader gets are the service's own."""
import json
import sqlite3
from unittest import mock

from ontology_poc_generator import pipeline_python
from tests.test_access import Client
from tests.test_agent_profiles import PROFILE, ProfileCase
from tests.test_ask_in_steps import PlanModel
from tests.test_published_functions import CODE, CODE_V2, FUNCTION, ORDERS

CALL = {'reasoning': '用函数列出每张订单的金额', 'functions': [{'function': 'order_amounts'}], 'steps': []}
KEPT_CODE = "def process(tables):\n    return [{'order_no': r['订单号'], '金额': r.get('金额')} for r in tables['orders']]\n"
KEPT = {**FUNCTION, 'english_name': 'kept_amounts', 'name': 'Kept amounts', 'description': 'Orders with the amount column', 'code': KEPT_CODE,
        'columns': [{'name': 'order_no', 'type': 'text'}, {'name': '金额', 'type': 'text'}]}
OTHER = {**FUNCTION, 'english_name': 'order_numbers', 'name': 'Order numbers', 'description': 'Just the order numbers',
         'code': "def process(tables):\n    return [{'order_no': r['订单号']} for r in tables['orders']]\n", 'columns': [{'name': 'order_no', 'type': 'text'}]}
DESK = {**PROFILE, 'english_name': 'fn_desk', 'name': 'Function desk', 'instructions': 'Use the published functions.',
        'scope': {'types': ['order', 'customer', 'product'], 'relations': [], 'views': [], 'measures': []}, 'skills': ['ask_steps'], 'functions': ['order_amounts']}


def in_process(conn, user, tables, code, columns, limits=None, *, granted=False):
    """pipeline_python.run_table without the sandbox: the same inputs in, the same shape out."""
    scope = {}
    exec(code, scope)   # the invented code of this test file
    names = [c['name'] for c in columns]
    got = scope['process'](tables)
    return {'rows': [{n: r.get(n) for n in names} for r in got],
            'record': {'outcome': 'ok', 'wall_ms': 1, 'fuel_used': 0, 'stderr_tail': '', 'rows_in_by_input': {k: len(v) for k, v in tables.items()}}}


class AskFunctionCase(ProfileCase):
    def setUp(self):
        super().setUp()
        patch = mock.patch.object(pipeline_python, 'run_table', in_process)
        patch.start()
        self.addCleanup(patch.stop)

    def world(self, base):
        team = self.planted_team(base)
        self.assertEqual(team['admin'].post('/api/settings', {'python_steps': True})[0], 200)
        return team

    def publish(self, team, definition):
        status, made = team['ann'].post('/api/workspace/functions', definition)
        self.assertEqual(status, 200, made)
        status, body = team['bob'].post('/api/workspace/functions/confirm', {'id': made['id'], 'version': made['version']})
        self.assertEqual(status, 200, body)

    def lines(self, out, where='1 = 1'):
        with sqlite3.connect(out / 'workspace.sqlite') as conn:
            conn.row_factory = sqlite3.Row
            return [dict(r) for r in conn.execute(f'SELECT * FROM function_ask_call WHERE {where} ORDER BY id')]

    def runs(self, out):
        with sqlite3.connect(out / 'workspace.sqlite') as conn:
            conn.row_factory = sqlite3.Row
            if not conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'function_run'").fetchone():
                return []
            return [dict(r) for r in conn.execute('SELECT * FROM function_run ORDER BY id')]


class GrantedCallTests(AskFunctionCase):
    def test_the_qa_answers_by_calling_a_granted_function_and_the_call_is_logged(self):
        model = PlanModel(CALL)
        with self.service(gateway=model) as (base, out):
            team = self.world(base)
            self.publish(team, FUNCTION)
            made = self.confirmed(team, **DESK)
            status, body = self.ask_through(team['ann'], made['id'], '每张订单的金额是多少？', writes='steps')
            self.assertEqual((status, body['status']), (200, 'answered'), body)
            objects = body['answer']['objects']
            self.assertEqual([c['column'] for c in objects['columns']], ['order_no', 'customer', 'amount'])
            self.assertEqual(body['answer']['total'], len(ORDERS))
            self.assertEqual(len(objects['rows']), len(ORDERS) if len(ORDERS) <= 100 else 100)
            self.assertEqual(objects['rows'][0][0], ORDERS[0]['订单号'])
            self.assertEqual((body['answer']['function']['id'], body['answer']['function']['version']), ('order_amounts', 1))
            self.assertEqual(len(model.requests), 1)   # one model call: it chose the function, it never saw a row
            self.assertIn('order_amounts', model.prompts[0])
            self.assertNotIn(ORDERS[0]['订单号'], json.dumps(model.requests, ensure_ascii=False))
            (line,) = self.lines(out)
            self.assertEqual((line['who'], line['profile'], line['function'], line['function_version'], line['outcome'], line['code']),
                             ('Ann', 'fn_desk', 'order_amounts', 1, 'ok', None))
            self.assertEqual((line['rows_out'], line['token_id']), (len(ORDERS), None))
            self.assertGreater(line['bytes'], 0)
            self.assertEqual(json.loads(line['inputs_json'])[0]['name'], 'orders')
            (run,) = self.runs(out)
            self.assertEqual((run['kind'], run['profile'], run['viewer'], run['model_calls'], line['run_id']), ('call', 'fn_desk', 'Ann', 0, run['id']))
            self.assertEqual(body['profile']['id'], 'fn_desk')

    def test_a_token_asking_through_the_profile_calls_it_under_its_person_and_the_line_names_the_token(self):
        model = PlanModel(CALL)
        with self.service(gateway=model) as (base, out):
            team = self.world(base)
            self.publish(team, FUNCTION)
            made = self.confirmed(team, **DESK)
            token = self.bearer(team['admin'], self.user_id(team['admin'], 'ann'))
            status, body = self.ask_through(Client(base), made['id'], '每张订单的金额是多少？', writes='steps', **token)
            self.assertEqual((status, body['status']), (200, 'answered'), body)
            (line,) = self.lines(out)
            self.assertEqual((line['who'], line['outcome']), ('Ann', 'ok'))
            self.assertIsNotNone(line['token_id'])

    def test_the_unconfirmed_profile_in_its_test_chat_may_call_what_it_names_for_those_who_may_test_it(self):
        model = PlanModel(CALL)
        with self.service(gateway=model) as (base, out):
            team = self.world(base)
            self.publish(team, FUNCTION)
            made = self.propose(team['ann'], **DESK)
            status, body = self.ask_through(team['ann'], made['id'], '每张订单的金额是多少？', writes='steps', test=True)
            self.assertEqual((status, body['status'], body['profile']['test']), (200, 'answered', True), body)


class RefusedCallTests(AskFunctionCase):
    def test_a_function_the_profile_does_not_grant_is_refused_logged_and_never_run(self):
        model = PlanModel({**CALL, 'functions': [{'function': 'order_numbers'}]}, {**CALL, 'functions': [{'function': 'no_such_function'}]},
                          {**CALL, 'functions': [{'function': 'x; DROP TABLE y -- ' + 'z' * 60}]})
        with self.service(gateway=model) as (base, out):
            team = self.world(base)
            self.publish(team, FUNCTION)
            self.publish(team, OTHER)
            made = self.confirmed(team, **DESK)
            for name in ('order_numbers', 'no_such_function', None):
                body = self.ask_through(team['ann'], made['id'], '列出订单号', writes='steps')[1]
                self.assertEqual((body['status'], body['refusal']['kind']), ('refused', 'function_not_granted'), body)
                self.assertNotIn('answer', body)
            self.assertEqual(self.runs(out), [])   # nothing ran
            lines = self.lines(out)
            self.assertEqual([(l['function'], l['outcome'], l['code']) for l in lines],
                             [('order_numbers', 'refused', 'not_granted'), ('no_such_function', 'refused', 'not_granted'), (None, 'refused', 'not_granted')])
            self.assertTrue(all(l['who'] == 'Ann' and l['profile'] == 'fn_desk' and l['run_id'] is None for l in lines))

    def test_a_profile_with_no_functions_refuses_a_call_the_model_asks_for_and_a_second_call_in_one_answer_is_refused(self):
        model = PlanModel(CALL, {**CALL, 'functions': [{'function': 'order_amounts'}, {'function': 'order_amounts'}]})
        with self.service(gateway=model) as (base, out):
            team = self.world(base)
            self.publish(team, FUNCTION)
            bare = self.confirmed(team, **{**DESK, 'english_name': 'bare_desk', 'functions': []})
            body = self.ask_through(team['ann'], bare['id'], '每张订单的金额是多少？', writes='steps')[1]
            self.assertEqual((body['status'], body['refusal']['kind']), ('refused', 'function_not_granted'), body)
            self.assertNotIn('order_amounts', model.prompts[0])   # not offered
            made = self.confirmed(team, **DESK)
            body = self.ask_through(team['ann'], made['id'], '每张订单的金额是多少？', writes='steps')[1]
            self.assertEqual(body['status'], 'answered', body)
            self.assertEqual([(l['outcome'], l['code']) for l in self.lines(out)], [('refused', 'not_granted'), ('ok', None), ('refused', 'too_many_calls')])

    def test_a_function_unpublished_since_is_refused_naming_nothing_kept(self):
        model = PlanModel(CALL)
        with self.service(gateway=model) as (base, out):
            team = self.world(base)
            self.publish(team, FUNCTION)
            made = self.confirmed(team, **DESK)
            with sqlite3.connect(out / 'workspace.sqlite') as conn:
                conn.execute("DELETE FROM confirmation WHERE element_id = 'function:order_amounts'")
            body = self.ask_through(team['ann'], made['id'], '每张订单的金额是多少？', writes='steps')[1]
            self.assertEqual(body['status'], 'refused', body)
            self.assertEqual(self.runs(out), [])
            self.assertEqual([(l['outcome'], l['code']) for l in self.lines(out)], [('refused', 'not_published')])


class AccessTests(AskFunctionCase):
    def test_the_function_runs_under_the_askers_row_rules_and_a_hidden_column_is_neither_read_nor_named(self):
        model = PlanModel(CALL, {**CALL, 'functions': [{'function': 'kept_amounts'}]}, {**CALL, 'functions': [{'function': 'kept_amounts'}]})
        with self.service(gateway=model) as (base, out):
            team = self.world(base)
            admin = team['admin']
            self.publish(team, FUNCTION)
            self.publish(team, KEPT)
            ids = {n: self.user_id(admin, n) for n in ('ann', 'bob', 'vera')}
            self.assertEqual(admin.post('/api/workspace/row-rules', {'type': 'order', 'rules': [{'column': '客户编号', 'value': 'KH026', 'user_ids': [ids['vera']]},
                                                                                              {'column': '客户编号', 'value': 'KH022', 'user_ids': [ids['ann'], ids['bob']]}]})[0], 200)
            self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'order', 'column': '金额', 'visible_to': [ids['bob']]})[0], 200)
            made = self.confirmed(team, **{**DESK, 'functions': ['kept_amounts', 'order_amounts']})
            mine = [r for r in ORDERS if r['客户编号'] == 'KH026']
            annes = [r for r in ORDERS if r['客户编号'] == 'KH022']
            body = self.ask_through(team['vera'], made['id'], '每张订单的金额是多少？', writes='steps')[1]
            self.assertEqual(body['status'], 'answered', body)
            self.assertEqual(body['answer']['total'], len(mine))   # only her rows
            self.assertIn('order_amounts', model.prompts[0])
            self.assertNotIn('金额', model.prompts[0])   # a function column named like the column kept from her is not named to the model
            self.assertIn('kept_amounts', model.prompts[0])
            body = self.ask_through(team['ann'], made['id'], '每张订单的金额是多少？', writes='steps')[1]
            self.assertEqual(body['status'], 'answered', body)
            self.assertEqual(body['answer']['total'], len(annes))   # Ann's own rows, not Vera's
            self.assertEqual([c['column'] for c in body['answer']['objects']['columns']], ['order_no'])   # the column kept from Ann is not in her answer at all
            self.assertTrue(all(len(r) == 1 for r in body['answer']['objects']['rows']))
            kept = self.ask_through(team['bob'], made['id'], '每张订单的金额是多少？', writes='steps')[1]
            self.assertIn('金额', model.prompts[2])   # Bob may read it: the column is named to the model for him
            self.assertEqual((kept['status'], kept['answer']['total']), ('answered', len(annes)), kept)
            self.assertNotIn(None, {r[1] for r in kept['answer']['objects']['rows']})   # what Bob may read reaches the code


class PinnedVersionTests(AskFunctionCase):
    def test_a_grant_that_names_a_version_runs_that_version_after_a_newer_one_is_published(self):
        model = PlanModel(CALL, CALL)
        with self.service(gateway=model) as (base, out):
            team = self.world(base)
            self.publish(team, FUNCTION)
            pinned = self.confirmed(team, **{**DESK, 'english_name': 'pinned_desk', 'functions': ['order_amounts@1']})
            latest = self.confirmed(team, **DESK)
            self.assertEqual(team['ann'].get(f'/api/workspace/profiles/{pinned["id"]}')[1]['functions'], ['order_amounts@1'])
            shown = team['ann'].get('/api/workspace/functions/order_amounts')[1]
            self.assertEqual(team['ann'].post('/api/workspace/functions/update', {'id': 'order_amounts', 'version': shown['version'], 'code': CODE_V2})[0], 200)
            self.publish_again(team)
            old = self.ask_through(team['ann'], pinned['id'], '每张订单的金额是多少？', writes='steps')[1]
            new = self.ask_through(team['ann'], latest['id'], '每张订单的金额是多少？', writes='steps')[1]
            self.assertEqual((old['answer']['function']['version'], new['answer']['function']['version']), (1, 2))
            self.assertEqual(old['answer']['objects']['rows'][0][2], ORDERS[0]['金额'])
            self.assertEqual(new['answer']['objects']['rows'][0][2], f"({ORDERS[0]['金额']})")
            self.assertEqual([l['function_version'] for l in self.lines(out)], [1, 2])

    def publish_again(self, team):
        shown = team['bob'].get('/api/workspace/functions/order_amounts')[1]
        status, body = team['bob'].post('/api/workspace/functions/confirm', {'id': 'order_amounts', 'version': shown['version']})
        self.assertEqual(status, 200, body)

    def test_a_grant_of_a_version_that_was_never_published_or_a_function_that_is_not_there_is_refused_when_the_profile_is_written(self):
        with self.service(gateway=PlanModel(CALL)) as (base, out):
            team = self.world(base)
            self.publish(team, FUNCTION)
            for bad in (['order_amounts@2'], ['order_amounts@0'], ['order_amounts@x'], ['nothing@1'], ['order_amounts@1', 'order_amounts@1x'], [7]):
                with self.subTest(grant=bad):
                    status, body = team['ann'].post('/api/workspace/profiles', {**DESK, 'english_name': 'bad_desk', 'functions': bad})
                    self.assertEqual(status, 400, body)


NAMED = {**FUNCTION, 'english_name': 'named_amounts', 'name': '金额表', 'description': 'Orders with an amount', 'columns': [{'name': 'order_no', 'type': 'text'}, {'name': '订单金额', 'type': 'text'}],
         'code': "def process(tables):\n    return [{'order_no': r['订单号'], '订单金额': r.get('金额')} for r in tables['orders']]\n"}


class HiddenNamesTests(AskFunctionCase):
    def test_a_column_kept_from_the_reader_is_not_in_the_answer_the_prompt_or_the_function_name_whatever_the_output_column_is_called(self):
        model = PlanModel({**CALL, 'functions': [{'function': 'kept_amounts'}]}, {**CALL, 'functions': [{'function': 'named_amounts'}]}, {**CALL, 'functions': [{'function': 'named_amounts'}]})
        with self.service(gateway=model) as (base, out):
            team = self.world(base)
            admin = team['admin']
            self.publish(team, KEPT)
            self.publish(team, NAMED)
            self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'order', 'column': '金额', 'visible_to': [self.user_id(admin, 'bob')]})[0], 200)
            made = self.confirmed(team, **{**DESK, 'functions': ['kept_amounts', 'named_amounts']})
            body = self.ask_through(team['ann'], made['id'], '订单')[1]
            self.assertEqual(body['status'], 'answered', body)
            self.assertEqual([c['column'] for c in body['answer']['objects']['columns']], ['order_no'])
            self.assertTrue(all(len(r) == 1 for r in body['answer']['objects']['rows']))
            self.assertNotIn('金额', json.dumps(body['answer'], ensure_ascii=False))
            body = self.ask_through(team['ann'], made['id'], '订单')[1]
            self.assertEqual([c['column'] for c in body['answer']['objects']['columns']], ['order_no'])
            self.assertNotIn('金额', model.prompts[1])   # neither the column 订单金额 nor the function's name 金额表 reach the model
            self.assertNotIn('金额', json.dumps({k: body[k] for k in ('path', 'answer')}, ensure_ascii=False).replace('订单', ''))   # what code wrote; the recorded model reply is its own words
            self.assertIn('Function: named_amounts (version 1)\nDescription: Orders with an amount\nOutput columns: order_no\n', model.prompts[1])   # offered by its English name, with the one column she may read
            bob = self.ask_through(team['bob'], made['id'], '订单')[1]
            self.assertIn('订单金额', [c['column'] for c in bob['answer']['objects']['columns']])


class PinnedBoundaryTests(AskFunctionCase):
    V2 = {'code': CODE_V2}

    def two_versions(self, team, inputs_v1, inputs_v2=None):
        self.publish(team, {**FUNCTION, 'inputs': inputs_v1})
        shown = team['ann'].get('/api/workspace/functions/order_amounts')[1]
        status, body = team['ann'].post('/api/workspace/functions/update', {'id': 'order_amounts', 'version': shown['version'], 'inputs': inputs_v2 or [{'name': 'orders', 'type': 'order'}], 'code': CODE_V2})
        self.assertEqual(status, 200, body)
        shown = team['bob'].get('/api/workspace/functions/order_amounts')[1]
        self.assertEqual(team['bob'].post('/api/workspace/functions/confirm', {'id': 'order_amounts', 'version': shown['version']})[0], 200)

    def test_a_pinned_version_whose_content_is_gone_is_refused_not_replaced_by_the_latest(self):
        model = PlanModel(CALL)
        with self.service(gateway=model) as (base, out):
            team = self.world(base)
            self.two_versions(team, [{'name': 'orders', 'type': 'order'}])
            made = self.confirmed(team, **{**DESK, 'functions': ['order_amounts@1']})
            with sqlite3.connect(out / 'workspace.sqlite') as conn:
                conn.execute("DROP TRIGGER IF EXISTS confirmation_no_update")
                first = conn.execute("SELECT id FROM confirmation WHERE element_id = 'function:order_amounts' ORDER BY id LIMIT 1").fetchone()[0]
                conn.execute('UPDATE confirmation SET content_json = NULL WHERE id = ?', (first,))
            status, body = team['ann'].post('/api/workspace/functions/call', {'function': 'order_amounts', 'profile': made['id']})
            self.assertEqual(status, 409, body)
            self.assertEqual(self.runs(out), [])
            body = self.ask_through(team['ann'], made['id'], '订单', writes='steps')[1]
            self.assertEqual(body['status'], 'refused', body)
            self.assertEqual(self.runs(out), [])

    def test_the_inputs_of_the_version_that_runs_are_checked_on_a_call_and_when_a_pin_is_saved(self):
        statuses = {'name': 'statuses', 'meanings': {'type': 'order', 'column': '状态码'}}
        with self.service(gateway=PlanModel(CALL)) as (base, out):
            team = self.world(base)
            admin = team['admin']
            self.two_versions(team, [statuses, {'name': 'orders', 'type': 'order'}])   # version 1 reads a column's meanings, version 2 only the orders
            made = self.confirmed(team, **{**DESK, 'functions': ['order_amounts@1']})
            self.assertEqual(team['ann'].post('/api/workspace/functions/call', {'function': 'order_amounts', 'profile': made['id']})[0], 200)
            self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'order', 'column': '状态码', 'visible_to': [self.user_id(admin, 'bob')]})[0], 200)
            status, body = team['ann'].post('/api/workspace/functions/call', {'function': 'order_amounts', 'profile': made['id']})   # version 2 would pass; version 1 runs
            self.assertEqual(status, 404, body)
            status, body = team['ann'].post('/api/workspace/profiles', {**DESK, 'english_name': 'late_pin', 'functions': ['order_amounts@1']})
            self.assertEqual(status, 400, body)
            self.assertEqual(team['ann'].post('/api/workspace/profiles', {**DESK, 'english_name': 'late_latest', 'functions': ['order_amounts@2']})[0], 200)

    def test_confirming_a_profile_checks_the_pinned_version_for_the_person_who_confirms(self):
        statuses = {'name': 'statuses', 'meanings': {'type': 'order', 'column': '状态码'}}
        with self.service(gateway=PlanModel(CALL)) as (base, out):
            team = self.world(base)
            admin = team['admin']
            self.two_versions(team, [statuses, {'name': 'orders', 'type': 'order'}])
            made = self.propose(team['ann'], **{**DESK, 'functions': ['order_amounts@1']})
            self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'order', 'column': '状态码', 'visible_to': [self.user_id(admin, 'ann')]})[0], 200)   # Bob may not read version 1's input
            status, body = team['bob'].post('/api/workspace/profiles/confirm', {'id': made['id'], 'version': made['version']})
            self.assertEqual(status, 409, body)

    def test_a_later_version_with_an_input_the_caller_may_not_read_does_not_block_the_version_the_profile_pins(self):
        statuses = {'name': 'statuses', 'meanings': {'type': 'order', 'column': '状态码'}}
        with self.service(gateway=PlanModel(CALL)) as (base, out):
            team = self.world(base)
            admin = team['admin']
            self.two_versions(team, [{'name': 'orders', 'type': 'order'}], [statuses, {'name': 'orders', 'type': 'order'}])
            made = self.confirmed(team, **{**DESK, 'functions': ['order_amounts@1']})
            self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'order', 'column': '状态码', 'visible_to': [self.user_id(admin, 'bob')]})[0], 200)
            status, body = team['ann'].post('/api/workspace/functions/call', {'function': 'order_amounts', 'profile': made['id']})
            self.assertEqual(status, 200, body)
            self.assertEqual(body['record']['function_version'], 1)


class DisplayNameTests(AskFunctionCase):
    def test_the_display_name_and_other_names_of_a_hidden_property_are_not_in_the_prompt_or_the_answer(self):
        model = PlanModel({**CALL, 'functions': [{'function': 'total_named'}]})
        total = {**NAMED, 'english_name': 'total_named', 'name': 'Total named', 'columns': [{'name': 'order_no', 'type': 'text'}, {'name': 'Amount', 'type': 'text'}, {'name': '订单总额', 'type': 'text'}],
                 'code': "def process(tables):\n    return [{'order_no': r['订单号'], 'Amount': r.get('金额'), '订单总额': r.get('金额')} for r in tables['orders']]\n"}
        with self.service(gateway=model) as (base, out):
            team = self.world(base)
            admin = team['admin']
            self.publish(team, total)
            with sqlite3.connect(out / 'workspace.sqlite') as conn:
                text = conn.execute("SELECT content_json FROM element_state WHERE element_id = 'objtype:order'").fetchone()[0]
                content = json.loads(text)
                for p in content['properties']:
                    if p['column'] == '金额':
                        p['name'], p['other_names'] = '订单总额', ['Amount']
                conn.execute("UPDATE element_state SET content_json = ? WHERE element_id = 'objtype:order'", (json.dumps(content, ensure_ascii=False),))
            self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'order', 'column': '金额', 'visible_to': [self.user_id(admin, 'bob')]})[0], 200)
            made = self.confirmed(team, **{**DESK, 'functions': ['total_named']})
            body = self.ask_through(team['ann'], made['id'], '订单', writes='steps')[1]
            self.assertEqual(body['status'], 'answered', body)
            self.assertEqual([c['column'] for c in body['answer']['objects']['columns']], ['order_no'])
            self.assertNotIn('Amount', model.prompts[0].split('PUBLISHED FUNCTIONS')[1])
            self.assertNotIn('订单总额', model.prompts[0].split('PUBLISHED FUNCTIONS')[1])


class ProbeTests(AskFunctionCase):
    def test_a_call_through_an_unconfirmed_or_hidden_profile_is_answered_as_one_that_is_not_there(self):
        from ontology_poc_generator import function_asks
        with self.service(gateway=PlanModel(CALL)) as (base, out):
            team = self.world(base)
            admin = team['admin']
            self.publish(team, FUNCTION)
            waiting = self.propose(team['ann'], **{**DESK, 'english_name': 'waiting_pin', 'functions': ['order_amounts@1']})
            listed = self.confirmed(team, **{**DESK, 'english_name': 'listed_pin', 'functions': ['order_amounts@1'], 'access': {'people': [self.user_id(admin, 'bob')], 'roles': []}})
            asked = lambda who, name: team[who].post('/api/workspace/functions/call', {'function': 'order_amounts', 'profile': name})
            nothing = asked('vera', 'nothing_here')
            same = lambda got, name: (got[0], json.dumps(got[1], ensure_ascii=False).replace(name, 'X'))
            self.assertEqual(same(asked('vera', waiting['id']), waiting['id']), same(nothing, 'nothing_here'))
            self.assertEqual(same(asked('vera', listed['id']), listed['id']), same(nothing, 'nothing_here'))

    def test_a_one_character_hidden_alias_does_not_drop_unrelated_names(self):
        from ontology_poc_generator import function_asks
        self.assertFalse(function_asks._hit('Amount', {'a', 'A'}))
        self.assertTrue(function_asks._hit('订单金额', {'金额'}))
