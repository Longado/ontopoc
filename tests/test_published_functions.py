"""Published functions (wave 4, V1): a builder's Python table function over confirmed types, views, rule items and code meanings, tried in the python-table
sandbox, published when another person confirms it, and called by a person, an agent profile's token or MCP. Every run keeps a record: the code's hash, each
input's version, row count and rows hash, whose view it read through, the time and model calls 0; a re-run of a record gives identical bytes.

Walked through the real service on the planted orders (an invented workspace) and on the dosing fixture's rule items. The tests that run code skip where the
pinned sandbox runtime is not installed (pipeline_python.availability)."""
import hashlib
import json
import sqlite3
import unittest
from pathlib import Path

from ontology_poc_generator import mcp_server, pipeline_python, rule_items, rule_levels
from ontology_poc_generator.object_types import _content, element_row
from tests.test_derived_properties import ORDER, DerivedTestCase
from tests.test_rule_items import ITEMS, NoModel, DosingCase
from tests.test_workspace_store import planted_bundle

SANDBOX = pipeline_python.availability()
NEEDS_SANDBOX = unittest.skipUnless(SANDBOX['available'], f'the Python step sandbox is not installed here: {SANDBOX["reason"]}')
URL = '/api/workspace/functions'
ORDERS = planted_bundle()['sources']['订单']['records']
CODE = ("def process(tables):\n"
        "    out = []\n"
        "    for r in tables['orders']:\n"
        "        out.append({'order_no': r['订单号'], 'customer': r['客户编号'], 'amount': r.get('金额')})\n"
        "    return out\n")
CODE_V2 = CODE.replace("r.get('金额')", "'(' + str(r.get('金额')) + ')'")
FUNCTION = {'english_name': 'order_amounts', 'name': 'Order amounts', 'description': 'Each order with its customer and amount',
            'inputs': [{'name': 'orders', 'type': 'order'}], 'code': CODE,
            'columns': [{'name': 'order_no', 'type': 'text'}, {'name': 'customer', 'type': 'text'}, {'name': 'amount', 'type': 'text'}]}
PROFILE = {'english_name': 'fn_desk', 'name': 'Function desk', 'instructions': 'Use the published functions.',
           'scope': {'types': ['order'], 'relations': [], 'views': [], 'measures': []}, 'style': {'language': 'en', 'brevity': 'short', 'units': ''},
           'skills': ['ask_steps']}
GRID_CODE = (Path(__file__).resolve().parent / 'fixtures' / 'functions' / 'candidate_grid.py').read_text(encoding='utf-8')


def output_sha256(table: dict) -> str:
    """The SHA-256 a record keeps: the column names and rows, compact JSON, UTF-8."""
    return hashlib.sha256(json.dumps({'columns': [c['name'] for c in table['columns']], 'rows': table['rows']}, ensure_ascii=False,
                                     separators=(',', ':')).encode('utf-8')).hexdigest()


class FunctionCase(DerivedTestCase):
    """The planted order type confirmed (Ann put it forward, Bob confirmed it), the Python switch on, Ann's function over it."""

    def world(self, base, switch=True):
        team = self.team(base)
        self.foundation(team, types=(ORDER,), relations=())
        if switch:
            self.ok(team['admin'].post('/api/settings', {'python_steps': True}))
        return team

    def ok(self, response, status=200):
        self.assertEqual(response[0], status, response[1])
        return response[1]

    def propose(self, client, status=200, **changes):
        return self.ok(client.post(URL, {**FUNCTION, **changes}), status)

    def publish(self, client, name='order_amounts', status=200):
        shown = self.ok(client.get(f'{URL}/{name}'))
        return self.ok(client.post(f'{URL}/confirm', {'id': name, 'version': shown['version']}), status)

    def call(self, client, status=200, **body):
        return self.ok(client.post(f'{URL}/call', {'function': 'order_amounts', **body}), status)

    def user_id(self, admin, name):
        return next(u['id'] for u in admin.get('/api/users')[1]['users'] if u['username'] == name)

    def bearer(self, admin, name):
        made = self.ok(admin.post('/api/users/tokens', {'user_id': self.user_id(admin, name), 'label': 'agent', 'scope': 'all'}))
        return made['token'], {'headers': {'Authorization': f'Bearer {made["token"]}', 'Accept-Language': 'en'}, 'origin': None}

    def granting(self, team, functions=('order_amounts',)):
        made = self.ok(team['ann'].post('/api/workspace/profiles', {**PROFILE, 'functions': list(functions)}))
        return self.ok(team['bob'].post('/api/workspace/profiles/confirm', {'id': made['id'], 'version': made['version']}))


class PublishingTests(FunctionCase):
    def test_publishing_is_a_change_another_person_confirms_and_a_token_never_writes_tries_or_publishes(self):
        with self.service() as (base, out):
            team = self.world(base, switch=False)
            admin, ann, bob, vera = team['admin'], team['ann'], team['bob'], team['vera']
            self.propose(vera, 403)   # a viewer writes no code
            made = self.propose(ann)
            self.assertEqual((made['state'], made['published'], made['draft']['code']), ('checked', None, CODE))
            self.assertEqual(self.ok(ann.post(f'{URL}/confirm', {'id': 'order_amounts', 'version': made['version']}), 403)['code'], 'self')
            self.ok(vera.get(f'{URL}/order_amounts'), 404)   # not published: not there for a viewer
            self.assertEqual(self.ok(vera.get(URL))['functions'], [])
            _, token = self.bearer(admin, 'bob')
            for path, body in ((URL, {**FUNCTION, 'english_name': 'other'}), (f'{URL}/update', {'id': 'order_amounts', 'version': made['version'], 'code': CODE_V2}),
                               (f'{URL}/debug', {'id': 'order_amounts'}), (f'{URL}/confirm', {'id': 'order_amounts', 'version': made['version']})):
                self.assertEqual(bob.post(path, body, **token)[0], 403, path)
            done = self.publish(bob)
            self.assertEqual((done['state'], done['published']['version'], done['published']['confirmed_by']), ('confirmed', 1, 'Bob'))
            shown = self.ok(vera.get(f'{URL}/order_amounts'))
            self.assertNotIn('code', shown['published'])   # a viewer reads what it does, not its code
            self.assertEqual(shown['published']['code_sha256'], pipeline_python.code_sha256({'code': CODE}))

    def test_an_unconfirmed_input_is_refused_by_name_when_it_is_tried_published_or_called(self):
        with self.service() as (base, out):
            team = self.world(base, switch=False)
            ann, bob = team['ann'], team['bob']
            self.ok(ann.post('/api/workspace/types', {'english_name': 'ticket', 'name': '售后工单', 'dataset': '售后工单', 'key': ['工单号'],
                                                      'properties': [{'column': '订单号'}, {'column': '问题类型'}]}))
            made = self.propose(ann, english_name='with_tickets', inputs=[{'name': 'orders', 'type': 'order'}, {'name': 'open_tickets', 'type': 'ticket'}])
            self.assertEqual(made['problems'], [made['problems'][0]])
            self.assertIn('open_tickets', made['problems'][0])
            self.assertFalse(made['may_publish'])
            tried = self.ok(ann.post(f'{URL}/debug', {'id': 'with_tickets'}, headers={'Accept-Language': 'en'}), 409)
            self.assertEqual(tried['code'], 'unconfirmed')
            self.assertIn('open_tickets', tried['error'])
            self.assertIn('售后工单', tried['error'])
            refused = self.ok(bob.post(f'{URL}/confirm', {'id': 'with_tickets', 'version': made['version']}), 409)
            self.assertIn('open_tickets', refused['error'])
            self.ok(ann.post(URL, {**FUNCTION, 'english_name': 'ghost', 'inputs': [{'name': 'x', 'type': 'no_such_type'}]}), 404)
            self.ok(bob.post(f'{URL}/call', {'function': 'with_tickets'}), 409)   # never published: nothing to call


@NEEDS_SANDBOX
class RunTests(FunctionCase):
    def test_the_same_versions_twice_give_identical_bytes_and_the_record_says_what_it_read(self):
        with self.service() as (base, out):
            team = self.world(base)
            ann, bob = team['ann'], team['bob']
            self.propose(ann)
            self.publish(bob)
            first, second = self.call(bob), self.call(bob)
            self.assertEqual(first['table'], second['table'])
            self.assertEqual(len(first['table']['rows']), len(ORDERS))
            record = first['record']
            self.assertEqual(record['output_sha256'], output_sha256(first['table']))   # the bytes the hash is of
            self.assertEqual(record['output_sha256'], second['record']['output_sha256'])
            self.assertNotEqual(record['id'], second['record']['id'])
            self.assertEqual((record['kind'], record['function_version'], record['status'], record['model_calls']), ('call', 1, 'ok', 0))
            self.assertEqual(record['code_sha256'], pipeline_python.code_sha256({'code': CODE}))
            (read,) = record['inputs']
            self.assertEqual((read['name'], read['kind'], read['element'], read['rows'], read['dataset']), ('orders', 'type', 'objtype:order', len(ORDERS), '订单'))
            self.assertIsInstance(read['version'], int)
            self.assertIsInstance(read['dataset_version'], int)
            self.assertEqual(read['rows_sha256'], second['record']['inputs'][0]['rows_sha256'])
            self.assertEqual(record['viewer']['name'], 'Bob')
            self.assertIsInstance(record['ms'], int)
            again = self.ok(bob.post(f'{URL}/rerun', {'record': record['id']}))
            self.assertEqual((again['record']['identical'], again['record']['rerun_of'], again['record']['output_sha256']), (True, record['id'], record['output_sha256']))
            self.assertEqual(again['table'], first['table'])
            self.assertEqual(self.ok(bob.get(f'{URL}/runs/{record["id"]}'))['output_sha256'], record['output_sha256'])
            self.ok(ann.get(f'{URL}/runs/{record["id"]}'), 404)   # another person's record
            self.ok(ann.post(f'{URL}/rerun', {'record': record['id']}), 404)

    def test_a_debug_run_and_a_call_record_no_model_call(self):
        model = NoModel()
        with self.service(gateway=model) as (base, out):
            team = self.world(base)
            ann, bob = team['ann'], team['bob']
            self.propose(ann)
            tried = self.ok(ann.post(f'{URL}/debug', {'id': 'order_amounts'}))
            self.assertEqual((tried['record']['kind'], tried['record']['function_version'], tried['record']['model_calls']), ('debug', None, 0))
            self.assertEqual(tried['record']['inputs'][0]['rows'], len(ORDERS))
            self.publish(bob)
            called = self.call(bob)
            self.assertEqual(called['record']['model_calls'], 0)
            conn = sqlite3.connect(out / 'workspace.sqlite')
            self.assertEqual(conn.execute('SELECT kind, model_calls FROM function_run ORDER BY id').fetchall(), [('debug', 0), ('call', 0)])
            conn.close()
            self.assertEqual(model.calls, 0)

    def test_an_unpublished_edit_leaves_the_output_unchanged_until_it_is_published_again(self):
        with self.service() as (base, out):
            team = self.world(base)
            ann, bob = team['ann'], team['bob']
            self.propose(ann)
            self.publish(bob)
            before = self.call(bob)
            shown = self.ok(ann.get(f'{URL}/order_amounts'))
            edited = self.ok(ann.post(f'{URL}/update', {'id': 'order_amounts', 'version': shown['version'], 'code': CODE_V2}))
            self.assertEqual((edited['state'], edited['unpublished_change'], edited['published']['version']), ('checked', True, 1))
            still = self.call(bob)
            self.assertEqual((still['record']['output_sha256'], still['record']['function_version']), (before['record']['output_sha256'], 1))
            self.assertEqual(still['table'], before['table'])
            tried = self.ok(ann.post(f'{URL}/debug', {'id': 'order_amounts'}))   # the draft, tried: the new code
            self.assertNotEqual(tried['record']['output_sha256'], before['record']['output_sha256'])
            self.publish(bob)
            after = self.call(bob)
            self.assertEqual(after['record']['function_version'], 2)
            self.assertNotEqual(after['record']['output_sha256'], before['record']['output_sha256'])
            self.assertTrue(after['table']['rows'][0][2].startswith('('))
            again = self.ok(bob.post(f'{URL}/rerun', {'record': before['record']['id']}))   # an old record re-runs its own code
            self.assertEqual((again['record']['identical'], again['record']['function_version']), (True, 1))

    def test_a_token_calls_only_through_a_profile_that_grants_it_and_mcp_returns_the_record_id(self):
        with self.service() as (base, out):
            team = self.world(base)
            admin, ann, bob = team['admin'], team['ann'], team['bob']
            self.propose(ann)
            self.publish(bob)
            raw, token = self.bearer(admin, 'bob')
            self.assertEqual(self.ok(bob.post(f'{URL}/call', {'function': 'order_amounts'}, **token), 403)['code'], 'no_grant')
            plain = self.ok(ann.post('/api/workspace/profiles', {**PROFILE, 'english_name': 'plain'}))
            self.ok(bob.post('/api/workspace/profiles/confirm', {'id': plain['id'], 'version': plain['version']}))
            self.assertEqual(self.ok(bob.post(f'{URL}/call', {'function': 'order_amounts', 'profile': 'plain'}, **token), 403)['code'], 'no_grant')
            self.granting(team)
            called = self.ok(bob.post(f'{URL}/call', {'function': 'order_amounts', 'profile': 'fn_desk'}, **token))
            self.assertEqual((called['record']['token'], called['record']['profile'], called['record']['viewer']['name']), (True, 'fn_desk', 'Bob'))
            service = mcp_server.LocalService(base, token=raw)
            listed = mcp_server.handle({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': 'list_functions', 'arguments': {}}}, service)
            self.assertEqual([f['id'] for f in listed['result']['structuredContent']['functions']], ['order_amounts'])
            reply = mcp_server.handle({'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call',
                                       'params': {'name': 'call_function', 'arguments': {'function': 'order_amounts', 'profile': 'fn_desk'}}}, service)
            got = reply['result']['structuredContent']
            self.assertFalse(reply['result']['isError'])
            self.assertIsInstance(got['record']['id'], int)
            self.assertEqual(self.ok(bob.get(f'{URL}/runs/{got["record"]["id"]}'))['id'], got['record']['id'])
            refused = mcp_server.handle({'jsonrpc': '2.0', 'id': 3, 'method': 'tools/call',
                                         'params': {'name': 'call_function', 'arguments': {'function': 'order_amounts'}}}, service)
            self.assertEqual((refused['result']['structuredContent']['status'], refused['result']['structuredContent']['code']), ('refused', 'no_grant'))

    def test_a_token_never_reruns_code_nobody_published(self):
        """The review's chain: Ann edits a published function, tries the draft (D), re-runs D as herself (R, a rerun carrying the draft code). Her token,
        through a profile that grants the function, may re-run neither: a record is a trial by its code, not by its kind."""
        with self.service() as (base, out):
            team = self.world(base)
            admin, ann, bob = team['admin'], team['ann'], team['bob']
            self.propose(ann)
            self.publish(bob)
            self.granting(team)
            published = self.call(ann)
            shown = self.ok(ann.get(f'{URL}/order_amounts'))
            self.ok(ann.post(f'{URL}/update', {'id': 'order_amounts', 'version': shown['version'], 'code': CODE_V2}))
            trial = self.ok(ann.post(f'{URL}/debug', {'id': 'order_amounts'}))['record']
            again = self.ok(ann.post(f'{URL}/rerun', {'record': trial['id']}))['record']   # a person re-runs her own trial
            self.assertEqual((again['kind'], again['function_version'], again['code_sha256']), ('rerun', None, trial['code_sha256']))
            _, token = self.bearer(admin, 'ann')
            for record in (trial, again):
                refused = self.ok(ann.post(f'{URL}/rerun', {'record': record['id'], 'profile': 'fn_desk'}, **token), 403)
                self.assertEqual(refused['code'], 'token', record['kind'])
            self.assertEqual(self.ok(ann.post(f'{URL}/call', {'function': 'order_amounts', 'profile': 'fn_desk'}, **token))['record']['output_sha256'],
                             published['record']['output_sha256'])   # the token still gets the published version
            conn = sqlite3.connect(out / 'workspace.sqlite')
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM function_run WHERE token_id IS NOT NULL AND code_sha256 = ?", (trial['code_sha256'],)).fetchone()[0], 0)
            conn.close()

    def test_a_token_reruns_only_records_of_the_current_published_version_and_a_person_any_of_their_own(self):
        with self.service() as (base, out):
            team = self.world(base)
            admin, ann, bob = team['admin'], team['ann'], team['bob']
            self.propose(ann)
            self.publish(bob)
            self.granting(team)
            _, token = self.bearer(admin, 'bob')
            old = self.ok(bob.post(f'{URL}/call', {'function': 'order_amounts', 'profile': 'fn_desk'}, **token))['record']
            self.assertTrue(self.ok(bob.post(f'{URL}/rerun', {'record': old['id'], 'profile': 'fn_desk'}, **token))['record']['identical'])   # current: allowed
            shown = self.ok(ann.get(f'{URL}/order_amounts'))
            self.ok(ann.post(f'{URL}/update', {'id': 'order_amounts', 'version': shown['version'], 'code': CODE_V2}))
            self.publish(bob)
            refused = self.ok(bob.post(f'{URL}/rerun', {'record': old['id'], 'profile': 'fn_desk'}, **token), 409)
            self.assertEqual(refused['code'], 'superseded')
            audit = self.ok(bob.post(f'{URL}/rerun', {'record': old['id']}))['record']   # a person re-runs their own old record, as an audit
            self.assertEqual((audit['identical'], audit['function_version']), (True, 1))
            fresh = self.ok(bob.post(f'{URL}/call', {'function': 'order_amounts', 'profile': 'fn_desk'}, **token))['record']
            self.assertEqual(fresh['function_version'], 2)
            self.assertTrue(self.ok(bob.post(f'{URL}/rerun', {'record': fresh['id'], 'profile': 'fn_desk'}, **token))['record']['identical'])

    def test_a_call_reads_only_what_the_caller_may_read_and_says_whose_view_it_used(self):
        with self.service() as (base, out):
            team = self.world(base)
            admin, ann, bob, vera = team['admin'], team['ann'], team['bob'], team['vera']
            self.propose(ann)
            self.publish(bob)
            self.ok(admin.post('/api/workspace/row-rules', {'type': 'order', 'rules': [{'column': '客户编号', 'value': 'KH026', 'user_ids': [self.user_id(admin, 'vera')]}]}))
            self.ok(admin.post('/api/workspace/column-access', {'type': 'order', 'column': '金额', 'visible_to': [self.user_id(admin, 'bob')]}))
            mine = [r for r in ORDERS if r['客户编号'] == 'KH026']
            seen = self.call(vera)
            self.assertEqual(len(seen['table']['rows']), len(mine))
            self.assertEqual({r[1] for r in seen['table']['rows']}, {'KH026'})
            self.assertEqual({r[2] for r in seen['table']['rows']}, {None})   # the hidden column never reached the code
            self.assertEqual((seen['record']['viewer']['name'], seen['record']['inputs'][0]['rows']), ('Vera', len(mine)))
            whole = self.call(admin)   # a row rule names who sees which rows: Bob is not named, the admin sees them all
            self.assertEqual(len(whole['table']['rows']), len(ORDERS))
            self.assertEqual(self.call(bob)['table']['rows'], [])
            self.assertNotEqual(whole['record']['inputs'][0]['rows_sha256'], seen['record']['inputs'][0]['rows_sha256'])

    def test_v1_function_result_and_saved_run_keep_the_callers_row_limit(self):
        with self.service() as (base, out):
            team = self.world(base)
            admin, ann, bob, vera = (team[k] for k in ('admin', 'ann', 'bob', 'vera'))
            self.propose(ann, inputs=[{'name': 'statuses', 'meanings': {'type': 'order', 'column': '状态码'}}, {'name': 'orders', 'type': 'order'}])
            self.publish(bob)
            self.ok(admin.post('/api/workspace/row-rules', {'type': 'order', 'rules': [
                {'column': '客户编号', 'value': 'KH026', 'user_ids': [self.user_id(admin, 'vera')]}]}))
            for caller, limited in ((admin, False), (vera, True), (bob, True)):
                answer = self.ok(caller.post('/api/v1/functions/call', {'function': 'order_amounts'}))
                self.assertEqual(answer['rows_limited'], limited)
                record = answer['data']['record']
                self.assertIs(record['inputs'][1]['rows_limited'], limited)
                path = f"/api/v1/functions/runs/{record['id']}"
                self.assertIs(self.ok(admin.get(path))['rows_limited'], limited)
            # Older records cannot establish whether a row-bearing input was unrestricted at call time.
            with sqlite3.connect(out / 'workspace.sqlite') as conn:
                inputs = [{k: v for k, v in i.items() if k != 'rows_limited'} for i in record['inputs']]
                conn.execute('UPDATE function_run SET inputs_json = ? WHERE id = ?', (json.dumps(inputs), record['id']))
            self.assertIs(self.ok(admin.get(path))['rows_limited'], True)

    def test_a_model_written_input_column_marks_every_output_column(self):
        with self.service() as (base, out):
            team = self.world(base)
            ann, bob = team['ann'], team['bob']
            self.propose(ann)
            self.publish(bob)
            self.assertFalse(any(c.get('model_written') for c in self.call(bob)['table']['columns']))
            conn = sqlite3.connect(out / 'workspace.sqlite')
            with conn:
                (dataset_id,) = conn.execute("SELECT id FROM dataset WHERE name = '订单' ORDER BY version DESC LIMIT 1").fetchone()
                conn.execute("INSERT INTO column_mark (dataset_id, column_name, mark) VALUES (?, '客户编号', 'ai')", (dataset_id,))
            conn.close()
            marked = self.call(bob)
            self.assertEqual([c.get('model_written') for c in marked['table']['columns']], [True, True, True])
            self.assertTrue(marked['record']['model_written'])
            self.assertEqual(marked['record']['inputs'][0]['model_written'], ['客户编号'])


@NEEDS_SANDBOX
class MeasureTests(DosingCase):
    def test_the_use_check_candidate_grid_is_reproduced_cell_for_cell_as_a_published_function(self):
        """The deterministic generator in the repo the measure reproduces: the values the use check of rule items tries for each variable
        (rule_levels._Model.candidates), over the dosing fixture's confirmed rule items, vocabulary and state map."""
        self.start()
        self.ok(self.admin.post('/api/settings', {'python_steps': True}))
        for e in ITEMS:
            self.propose(e['clause'])
            if not e.get('expect_question'):
                self.confirm(e['clause'])
        made = self.ok(self.ann.post(URL, {'english_name': 'candidate_grid', 'name': 'Use-check candidate grid', 'code': GRID_CODE,
                                           'inputs': [{'name': 'items', 'rule_items': self.doc['id']}, {'name': 'vocab', 'type': 'term'},
                                                      {'name': 'states', 'meanings': {'type': 'pump_state_map', 'column': 'pump_state'}}],
                                           'columns': [{'name': 'item', 'type': 'text'}, {'name': 'variable', 'type': 'text'},
                                                       {'name': 'position', 'type': 'integer'}, {'name': 'value', 'type': 'text'}]}))
        self.ok(self.bob.post(f'{URL}/confirm', {'id': 'candidate_grid', 'version': made['version']}))
        called = self.ok(self.bob.post(f'{URL}/call', {'function': 'candidate_grid'}))
        conn = sqlite3.connect(self.out / 'workspace.sqlite')
        rows = [element_row(conn, e) for (e,) in conn.execute("SELECT element_id FROM element_state WHERE element_id LIKE 'reqrule:%'")]
        expected = []
        for row in sorted((r for r in rows if r['state'] == 'confirmed'), key=rule_items._order):
            content = _content(row)
            vocabulary, states, _ = rule_items._basis(conn, content, {})
            grid = rule_levels._Model(content, vocabulary, states, rule_levels._referred(conn, content)).candidates
            expected += [[row['element_id'], var, i, json.dumps(v)] for var, values in grid.items() for i, v in enumerate(values)]
        conn.close()
        self.assertEqual(called['table']['rows'], expected)
        self.assertLessEqual({r[0] for r in expected}, {row['element_id'] for row in rows if row['state'] == 'confirmed'})
        self.assertGreater(len(expected), 100)
        self.assertEqual(self.model.calls, 0)
        again = self.ok(self.bob.post(f'{URL}/rerun', {'record': called['record']['id']}))
        self.assertTrue(again['record']['identical'])


if __name__ == '__main__':
    unittest.main()
