"""Functions, stage 2 (items 2.1 to 2.3): each version's history, the debugger of a test run (its time, each model call with its tokens, the tool calls and a step
trace) and the model block (a step that asks the model for a text per row, kept marked model-written and never read as confirmed).

The model here is a recorded one: it answers each request from a table of invented replies and says its token counts, as a provider does. No real model is asked.
The tests that run code skip where the pinned sandbox runtime is not installed (pipeline_python.availability)."""
import json
import sqlite3
import unittest

from ontology_poc_generator import pipeline_python
from ontology_poc_generator.recognition import ModelCompletion, RecognitionError
from tests.test_published_functions import CODE, CODE_V2, FUNCTION, ORDERS, URL, FunctionCase

SANDBOX = pipeline_python.availability()
NEEDS_SANDBOX = unittest.skipUnless(SANDBOX['available'], f'the Python step sandbox is not installed here: {SANDBOX["reason"]}')

FIRST_THREE = ("def process(tables):\n"
               "    rows = sorted(tables['orders'], key=lambda r: r['订单号'])[:3]\n"
               "    return [{'order_no': r['订单号'], 'customer': r['客户编号'], 'amount': r.get('金额')} for r in rows]\n")
PER_CUSTOMER = ("def process(tables):\n"
                "    seen = sorted({r['客户编号'] for r in tables['orders']})\n"
                "    return [{'order_no': c, 'customer': c, 'amount': None} for c in seen]\n")
MODEL = {'prompt': 'In one short sentence, say what order $order_no of customer $customer is worth ($amount).', 'column': 'note'}
MODEL_CHANGES = {'code': FIRST_THREE, 'model': MODEL}   # what a model function changes in the order_amounts function
FIRST_NUMBERS = [r['订单号'] for r in sorted(ORDERS, key=lambda r: r['订单号'])[:3]]
REPLIES = {n: f'Order {n} is a routine sale that the desk can ship as planned this week.' for n in FIRST_NUMBERS}   # invented, in the recorded model's table
TOKENS = {'prompt_tokens': 120, 'completion_tokens': 18}


class RecordedModel:
    """Answers each row's request from the table of recorded replies, with token counts; remembers every request. `fail`: order numbers whose request fails."""
    model = 'recorded-model'

    def __init__(self, replies=None, fail=()):
        self.requests, self.replies, self.fail = [], replies or REPLIES, set(fail)

    @property
    def calls(self):
        return len(self.requests)

    def complete_json(self, *, system_prompt, user_prompt, timeout_seconds=None, **_):
        request = json.loads(user_prompt)
        self.requests.append(request)
        number = request['inputs'].get('order_no')
        if number in self.fail:
            raise RecognitionError('model request failed: boom')
        return ModelCompletion('test', 'recorded-model', json.dumps({'basis': 'the order line', 'answer': self.replies[number]}), usage=TOKENS)


def walk(value):
    """Every key of every dict inside `value`."""
    if isinstance(value, dict):
        for k, v in value.items():
            yield k
            yield from walk(v)
    elif isinstance(value, list):
        for v in value:
            yield from walk(v)


class HistoryTests(FunctionCase):
    def test_each_publish_is_a_line_with_who_when_and_what_changed_and_the_log_has_it(self):
        with self.service() as (base, out):
            team = self.world(base, switch=False)
            ann, bob, vera = team['ann'], team['bob'], team['vera']
            made = self.propose(ann)
            self.assertEqual(made['history'], [])   # nothing published yet
            self.publish(bob)
            shown = self.ok(ann.get(f'{URL}/order_amounts'))
            self.ok(ann.post(f'{URL}/update', {'id': 'order_amounts', 'version': shown['version'], 'code': CODE_V2, 'description': 'With brackets'}))
            self.publish(bob)
            history = self.ok(ann.get(f'{URL}/order_amounts'))['history']
            self.assertEqual([h['version'] for h in history], [1, 2])
            first, second = history
            self.assertEqual((first['confirmed_by'], first['proposed_by'], first['first']), ('Bob', 'Ann', True))
            self.assertEqual((second['confirmed_by'], second['proposed_by'], second['first']), ('Bob', 'Ann', False))
            self.assertEqual(second['changed'], ['description', 'code'])   # the fields, in the order a function lists them
            self.assertTrue(first['at'] and second['at'])
            self.assertEqual(self.ok(vera.get(f'{URL}/order_amounts'))['history'], history)   # a viewer reads the same lines: who, when, which fields
            self.assertFalse({'code', 'old', 'new'} & set(walk(history)))   # never the code itself
            conn = sqlite3.connect(out / 'workspace.sqlite')
            lines = conn.execute("SELECT who, change FROM log WHERE element_id = 'function:order_amounts' ORDER BY rowid").fetchall()
            conn.close()
            self.assertEqual([who for who, change in lines if change == 'confirmed'], ['Bob', 'Bob'])   # every publish is logged

    def test_a_viewer_sees_no_draft_line_and_a_model_block_change_is_named(self):
        with self.service() as (base, out):
            team = self.world(base, switch=False)
            ann, bob = team['ann'], team['bob']
            self.propose(ann)
            self.publish(bob)
            shown = self.ok(ann.get(f'{URL}/order_amounts'))
            self.ok(ann.post(f'{URL}/update', {'id': 'order_amounts', 'version': shown['version'], 'model': MODEL}))
            done = self.publish(bob)
            self.assertEqual(done['history'][-1]['changed'], ['model'])
            self.assertEqual(done['published']['model'], MODEL)


class ModelSpecTests(FunctionCase):
    def test_a_model_block_names_only_columns_the_code_writes_and_a_column_of_its_own(self):
        with self.service() as (base, out):
            team = self.world(base, switch=False)
            ann = team['ann']
            for model in ({'prompt': 'Describe $missing', 'column': 'note'}, {'prompt': 'Describe $order_no', 'column': 'order_no'},
                          {'prompt': '', 'column': 'note'}, {'prompt': 'Describe $order_no', 'column': 'no te'}, {'prompt': 'x' * 2001, 'column': 'note'},
                          {'prompt': 'Describe $order_no', 'column': 'note', 'extra': 1}, 'a prompt'):
                self.propose(ann, 400, english_name='noted', model=model)
            made = self.propose(ann, english_name='noted', model={'prompt': 'Describe $order_no', 'column': 'note'})
            self.assertEqual(made['draft']['model'], {'prompt': 'Describe $order_no', 'column': 'note'})
            self.assertEqual(made['draft']['columns'], FUNCTION['columns'])   # the model's column is not one of the code's

    def test_a_column_kept_from_the_model_cannot_feed_a_model_block(self):
        with self.service() as (base, out):
            team = self.world(base, switch=False)
            admin, ann = team['admin'], team['ann']
            self.ok(admin.post('/api/workspace/types/privacy', {'id': 'order', 'column': '金额', 'hide_values': True}))
            refused = self.propose(ann, 409, english_name='noted', model={'prompt': 'Describe $order_no', 'column': 'note'})
            self.assertEqual(refused['code'], 'unsent')
            self.assertIn('orders', refused['error'])
            self.propose(ann, english_name='plain')   # the same inputs with no model block are not held back


@NEEDS_SANDBOX
class DebuggerTests(FunctionCase):
    def test_a_test_run_shows_its_time_its_reads_and_a_step_trace_with_inputs_and_outputs(self):
        with self.service() as (base, out):
            team = self.world(base)
            ann = team['ann']
            self.propose(ann, code=FIRST_THREE)
            record = self.ok(ann.post(f'{URL}/debug', {'id': 'order_amounts'}))['record']
            trace = record['trace']
            self.assertIsInstance(record['ms'], int)
            (read,) = trace['tool_calls']
            self.assertEqual((read['input'], read['kind'], read['rows']), ('orders', 'type', len(ORDERS)))
            self.assertIsInstance(read['ms'], int)
            self.assertEqual((trace['model_calls'], trace['tokens']), ([], {'in': 0, 'out': 0}))
            (step,) = trace['steps']
            self.assertEqual((step['id'], step['kind']), ('code', 'code'))
            self.assertEqual([(i['name'], i['rows']) for i in step['inputs']], [('orders', len(ORDERS))])
            self.assertEqual(step['output']['rows'], 3)
            self.assertEqual([c['name'] for c in step['output']['sample']['columns']], ['order_no', 'customer', 'amount'])
            self.assertEqual([r[0] for r in step['output']['sample']['rows']], FIRST_NUMBERS)
            sample = step['inputs'][0]['sample']
            self.assertEqual(len(sample['rows']), 5)   # a few rows of what the code read, not all
            self.assertIn('订单号', [c['name'] for c in sample['columns']])
            kept = self.ok(ann.get(f"{URL}/runs/{record['id']}"))['trace']   # what is kept holds the counts and times, never the rows it sampled
            self.assertNotIn('sample', set(walk(kept)))
            self.assertEqual([(i['name'], i['rows']) for i in kept['steps'][0]['inputs']], [('orders', len(ORDERS))])

    def test_a_failed_run_keeps_the_trace_up_to_the_failure(self):
        with self.service() as (base, out):
            team = self.world(base)
            ann = team['ann']
            self.propose(ann, code="def process(tables):\n    raise ValueError('boom')\n")
            record = self.ok(ann.post(f'{URL}/debug', {'id': 'order_amounts'}))['record']
            self.assertEqual(record['status'], 'failed')
            self.assertEqual(len(record['trace']['tool_calls']), 1)
            self.assertEqual(record['trace']['steps'][0]['output']['rows'], None)

    def test_a_trace_holds_only_what_the_reader_may_read_and_no_hidden_column(self):
        with self.service() as (base, out):
            team = self.world(base)
            admin, ann, bob, vera = team['admin'], team['ann'], team['bob'], team['vera']
            self.propose(ann, code=CODE)
            self.publish(bob)
            self.ok(admin.post('/api/workspace/row-rules', {'type': 'order', 'rules': [{'column': '客户编号', 'value': 'KH026', 'user_ids': [self.user_id(admin, 'vera')]}]}))
            self.ok(admin.post('/api/workspace/column-access', {'type': 'order', 'column': '金额', 'visible_to': [self.user_id(admin, 'bob')]}))
            mine = [r for r in ORDERS if r['客户编号'] == 'KH026']
            seen = self.call(vera)['record']
            trace = seen['trace']
            self.assertEqual(trace['tool_calls'][0]['rows'], len(mine))
            sample = trace['steps'][0]['inputs'][0]['sample']
            self.assertEqual({row[[c['name'] for c in sample['columns']].index('客户编号')] for row in sample['rows']}, {'KH026'})
            self.assertNotIn('金额', json.dumps(trace, ensure_ascii=False))   # a hidden column is not named, in a column list or a cell
            self.assertNotIn('金额', json.dumps(seen, ensure_ascii=False))
            self.assertNotIn('sample', set(walk(self.ok(vera.get(f"{URL}/runs/{seen['id']}"))['trace'])))   # nothing sampled is kept: a rule changed later cannot be outrun by it
            self.assertEqual(self.ok(admin.get(f"{URL}/runs/{seen['id']}"))['trace']['tool_calls'][0]['rows'], len(mine))

    def test_a_kept_record_names_no_column_hidden_after_the_run(self):
        with self.service() as (base, out):
            team = self.world(base)
            admin, ann, bob = team['admin'], team['ann'], team['bob']
            self.propose(ann, code=CODE)
            self.publish(bob)
            ran = self.call(bob)['record']
            self.assertIn('金额', json.dumps(self.call(bob)['record']['trace'], ensure_ascii=False))   # the run's own answer shows what it read
            self.ok(admin.post('/api/workspace/column-access', {'type': 'order', 'column': '金额', 'visible_to': [self.user_id(admin, 'ann')]}))
            kept = self.ok(bob.get(f"{URL}/runs/{ran['id']}"))
            self.assertNotIn('金额', json.dumps(kept, ensure_ascii=False))


@NEEDS_SANDBOX
class ModelBlockTests(FunctionCase):
    def test_a_test_run_asks_the_model_per_row_and_shows_each_call_with_its_tokens(self):
        model = RecordedModel()
        with self.service(gateway=model) as (base, out):
            team = self.world(base)
            ann = team['ann']
            self.propose(ann, **MODEL_CHANGES)
            got = self.ok(ann.post(f'{URL}/debug', {'id': 'order_amounts'}))
            record, table = got['record'], got['table']
            self.assertEqual(model.calls, 3)
            self.assertEqual((record['status'], record['model_calls'], record['model_written']), ('ok', 3, True))
            self.assertEqual([c['name'] for c in table['columns']], ['order_no', 'customer', 'amount', 'note'])
            self.assertEqual([c.get('model_written') for c in table['columns']], [None, None, None, True])   # only the model's column carries the mark
            self.assertEqual([r[3] for r in table['rows']], [REPLIES[n] for n in FIRST_NUMBERS])
            trace = record['trace']
            self.assertEqual(trace['tokens'], {'in': 360, 'out': 54})
            self.assertEqual([(c['step'], c['model'], c['outcome'], c['tokens_in'], c['tokens_out']) for c in trace['model_calls']], [('model', 'recorded-model', 'ok', 120, 18)] * 3)
            self.assertEqual([s['id'] for s in trace['steps']], ['code', 'model'])
            step = trace['steps'][1]
            self.assertEqual((step['calls'], step['prompt'], step['column']), (3, MODEL['prompt'], 'note'))
            self.assertEqual([c.get('model_written') for c in step['output']['sample']['columns']], [None, None, None, True])
            self.assertEqual(model.requests[0]['inputs'], {'order_no': FIRST_NUMBERS[0], 'customer': model.requests[0]['inputs']['customer'], 'amount': model.requests[0]['inputs']['amount']})
            self.assertNotIn('$', model.requests[0]['task'])   # the instruction holds no row: the values go in the request's inputs

    def test_published_output_is_marked_model_written_in_every_answer_that_carries_it_and_is_not_confirmed(self):
        model = RecordedModel()
        with self.service(gateway=model) as (base, out):
            team = self.world(base)
            ann, bob = team['ann'], team['bob']
            self.propose(ann, **MODEL_CHANGES)
            self.publish(bob)
            called = self.call(bob)   # the exit check of every test run fails a reply that carries the model's sentence beside no mark
            self.assertEqual([c.get('model_written') for c in called['table']['columns']], [None, None, None, True])
            self.assertTrue(called['record']['model_written'])
            via = self.ok(bob.post('/api/v1/functions/call', {'function': 'order_amounts'}))
            self.assertEqual([c.get('model_written') for c in via['data']['table']['columns']], [None, None, None, True])
            self.assertFalse(via['standing']['confirmed'])   # never read as a confirmed answer
            self.assertIn('note', via['standing']['why'])
            kept = self.ok(bob.get(f"{URL}/runs/{called['record']['id']}"))
            self.assertTrue(kept['model_written'])
            again = self.ok(bob.post(f'{URL}/rerun', {'record': called['record']['id']}))   # a re-run asks again and keeps the mark
            self.assertEqual([c.get('model_written') for c in again['table']['columns']], [None, None, None, True])
            self.assertEqual(model.calls, 9)

    def test_a_token_never_makes_the_model_work_and_a_service_with_no_model_says_so(self):
        model = RecordedModel()
        with self.service(gateway=model) as (base, out):
            team = self.world(base)
            admin, ann, bob = team['admin'], team['ann'], team['bob']
            self.propose(ann, **MODEL_CHANGES)
            self.publish(bob)
            self.granting(team)
            _, token = self.bearer(admin, 'bob')
            refused = self.ok(bob.post(f'{URL}/call', {'function': 'order_amounts', 'profile': 'fn_desk'}, **token), 403)
            self.assertEqual(refused['code'], 'model_token')
            self.assertEqual(model.calls, 0)
        with self.service(gateway=None) as (base, out):
            team = self.world(base)
            ann, bob = team['ann'], team['bob']
            self.propose(ann, **MODEL_CHANGES)
            self.assertEqual(self.ok(ann.post(f'{URL}/debug', {'id': 'order_amounts'}), 503)['code'], 'no_model')

    def test_too_many_rows_for_the_model_are_refused_before_the_first_call(self):
        model = RecordedModel()
        with self.service(gateway=model) as (base, out):
            team = self.world(base)
            ann = team['ann']
            self.propose(ann, **{**MODEL_CHANGES, 'code': PER_CUSTOMER})
            refused = self.ok(ann.post(f'{URL}/debug', {'id': 'order_amounts'}), 409)
            self.assertEqual(refused['code'], 'model_rows')
            self.assertEqual(model.calls, 0)

    def test_a_failed_model_call_fails_the_run_and_a_column_kept_from_the_model_stops_a_published_one(self):
        model = RecordedModel(fail=FIRST_NUMBERS[1:2])
        with self.service(gateway=model) as (base, out):
            team = self.world(base)
            admin, ann, bob = team['admin'], team['ann'], team['bob']
            self.propose(ann, **MODEL_CHANGES)
            got = self.ok(ann.post(f'{URL}/debug', {'id': 'order_amounts'}))
            self.assertEqual((got['record']['status'], got['record']['model_calls']), ('failed', 3))
            self.assertNotIn('table', got)
            self.assertEqual([c['outcome'] for c in got['record']['trace']['model_calls']], ['ok', 'request', 'ok'])
            self.publish(bob)
            self.ok(admin.post('/api/workspace/types/privacy', {'id': 'order', 'column': '金额', 'hide_values': True}))
            calls = model.calls
            self.assertEqual(self.ok(bob.post(f'{URL}/call', {'function': 'order_amounts'}), 409)['code'], 'unsent')
            self.assertEqual(model.calls, calls)

    def test_a_model_run_counts_as_one_ask_of_the_persons_hour(self):
        model = RecordedModel()
        with self.service(gateway=model) as (base, out):
            team = self.world(base)
            ann = team['ann']
            self.propose(ann, **MODEL_CHANGES)
            self.ok(ann.post(f'{URL}/debug', {'id': 'order_amounts'}))
            conn = sqlite3.connect(out / 'workspace.sqlite')
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM ask_budget WHERE who LIKE 'user:%'").fetchone()[0], 1)
            conn.close()


@NEEDS_SANDBOX
class StandingTests(FunctionCase):
    def standing(self, client, body=None, record=None):
        if record is None:
            return self.ok(client.post('/api/v1/functions/call', body))
        return self.ok(client.get(f'/api/v1/functions/runs/{record}'))

    def test_a_run_that_fails_part_way_after_the_model_wrote_is_not_confirmed_in_v1_call_or_run(self):
        model = RecordedModel(fail=FIRST_NUMBERS[1:2])
        with self.service(gateway=model) as (base, out):
            team = self.world(base)
            ann, bob = team['ann'], team['bob']
            self.propose(ann, **MODEL_CHANGES)
            self.publish(bob)
            via = self.standing(bob, {'function': 'order_amounts'})
            self.assertEqual(via['data']['record']['status'], 'failed')
            self.assertFalse(via['standing']['confirmed'])
            self.assertFalse(self.standing(bob, record=via['data']['record']['id'])['standing']['confirmed'])

    def test_output_marked_model_written_by_an_input_is_not_confirmed_in_v1_call_or_run(self):
        with self.service() as (base, out):
            team = self.world(base)
            ann, bob = team['ann'], team['bob']
            self.propose(ann)
            self.publish(bob)
            plain = self.standing(bob, {'function': 'order_amounts'})
            self.assertTrue(plain['standing']['confirmed'])
            conn = sqlite3.connect(out / 'workspace.sqlite')
            with conn:
                (dataset_id,) = conn.execute("SELECT id FROM dataset WHERE name = '订单' ORDER BY version DESC LIMIT 1").fetchone()
                conn.execute("INSERT INTO column_mark (dataset_id, column_name, mark) VALUES (?, '客户编号', 'ai')", (dataset_id,))
            conn.close()
            marked = self.standing(bob, {'function': 'order_amounts'})
            self.assertFalse(marked['standing']['confirmed'])
            self.assertFalse(self.standing(bob, record=marked['data']['record']['id'])['standing']['confirmed'])


@NEEDS_SANDBOX
class PromptAndViewTests(FunctionCase):
    def test_the_prompt_is_a_builders_to_read_in_a_trace_as_it_is_in_the_definition(self):
        model = RecordedModel()
        with self.service(gateway=model) as (base, out):
            team = self.world(base)
            ann, bob, vera = team['ann'], team['bob'], team['vera']
            self.propose(ann, **MODEL_CHANGES)
            self.publish(bob)
            seen = self.call(vera)
            self.assertNotIn('prompt', set(walk(seen['record']['trace'])))
            self.assertNotIn('prompt', set(walk(self.ok(vera.get(f"{URL}/runs/{seen['record']['id']}"))['trace'])))
            self.assertIn('prompt', set(walk(self.call(bob)['record']['trace'])))

    def test_a_view_edited_after_it_was_confirmed_reaches_no_model_until_it_is_confirmed_again(self):
        model = RecordedModel()
        with self.service(gateway=model) as (base, out):
            team = self.world(base)
            admin, ann, bob = team['admin'], team['ann'], team['bob']
            view = {'name': 'Open orders', 'type': 'order', 'filters': [{'column': '状态码', 'op': 'is_not', 'label': '已交付'}]}
            self.ok(ann.post('/api/workspace/types/views', view))
            shown = next(v for v in self.ok(bob.get('/api/workspace/types/order/views'))['views'] if v['name'] == 'Open orders')
            self.ok(bob.post('/api/workspace/types/views/confirm', {'id': 'Open orders', 'version': shown['version'], 'seen': shown['seen']}))
            self.propose(ann, **{**MODEL_CHANGES, 'inputs': [{'name': 'orders', 'view': 'Open orders'}]})
            self.publish(bob)
            self.ok(admin.post('/api/workspace/types/privacy', {'id': 'order', 'column': '金额', 'hide_values': True}))
            edited = self.ok(ann.post('/api/workspace/types/views/update', {'id': 'Open orders', 'version': shown['version'] + 1, 'name': 'Open orders', 'type': 'order',
                                                                              'filters': [{'column': '状态码', 'op': 'is_not', 'label': '已取消'}]}))
            refused = self.ok(bob.post(f'{URL}/call', {'function': 'order_amounts'}), 409)
            self.assertIn(refused['code'], ('unconfirmed', 'unsent'))
            self.assertEqual(model.calls, 0)


class MeaningsInputTests(FunctionCase):
    def test_the_meanings_of_a_column_kept_from_the_model_cannot_feed_a_model_block_but_another_columns_may(self):
        with self.service() as (base, out):
            team = self.world(base, switch=False)
            admin, ann = team['admin'], team['ann']
            codes = {'name': 'codes', 'meanings': {'type': 'order', 'column': '状态码'}}
            model = {'prompt': 'Describe $order_no', 'column': 'note'}
            self.ok(admin.post('/api/workspace/types/privacy', {'id': 'order', 'column': '金额', 'hide_values': True}))
            self.propose(ann, english_name='other_column', inputs=[codes], model=model)   # the amount is kept from the model, the status codes are not
            self.ok(admin.post('/api/workspace/types/privacy', {'id': 'order', 'column': '状态码', 'hide_values': True}))
            refused = self.propose(ann, 409, english_name='kept_column', inputs=[codes], model=model)
            self.assertEqual(refused['code'], 'unsent')
            self.assertIn('codes', refused['error'])


if __name__ == '__main__':
    unittest.main()
