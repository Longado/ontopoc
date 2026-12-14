"""Stage 2.3 meets 2.4: a function with a model block (or one that reads model-written input) called from the in-app Q&A. The Q&A's own gateway reaches the
block, the person's hour is charged once (the question's own ask), the answer and the saved answer carry the model-written mark on those columns and are
not shown as confirmed, and a token asking through the Q&A never makes the model work. The model is recorded: one plan reply, then a reply per row."""
import json
import sqlite3

from ontology_poc_generator.recognition import ModelCompletion
from tests.test_function_steps import FIRST_NUMBERS, MODEL_CHANGES, REPLIES, TOKENS
from tests.test_profile_functions import CALL, DESK, FUNCTION, AskFunctionCase, Client


class QaAndRowModel:
    """The plan for a question (the Q&A's own request has `asked`) and a recorded text per row (the model block's request has `task`)."""
    model = 'recorded-model'

    def __init__(self):
        self.plans, self.rows, self.prompts, self.plan = 0, 0, [], CALL   # the prompts of the Q&A's own requests; the plan it answers with

    def complete_json(self, *, system_prompt, user_prompt, timeout_seconds=None, **_):
        request = json.loads(user_prompt)
        if 'asked' in request:
            self.plans += 1
            self.prompts.append(system_prompt)
            return ModelCompletion('test', 'recorded-model', json.dumps(self.plan, ensure_ascii=False))
        self.rows += 1
        return ModelCompletion('test', 'recorded-model', json.dumps({'basis': 'the row', 'answer': REPLIES[request['inputs']['order_no']]}), usage=TOKENS)


class ModelFunctionInTheQaTests(AskFunctionCase):
    def published(self, base, **changes):
        team = self.world(base)
        self.publish(team, {**FUNCTION, **MODEL_CHANGES, **changes})
        return team, self.confirmed(team, **DESK)

    def asks(self, out):
        with sqlite3.connect(out / 'workspace.sqlite') as conn:
            return conn.execute("SELECT COUNT(*) FROM ask_budget WHERE who LIKE 'user:%'").fetchone()[0]

    def test_the_qa_reaches_the_model_block_with_its_own_gateway_and_charges_one_ask(self):
        model = QaAndRowModel()
        with self.service(gateway=model) as (base, out):
            team, made = self.published(base)
            status, body = self.ask_through(team['ann'], made['id'], 'Notes on the first orders?', writes='steps')
            self.assertEqual((status, body['status']), (200, 'answered'), body)
            self.assertEqual((model.plans, model.rows), (1, 3))
            self.assertEqual(self.asks(out), 1)   # the question's ask; the block's calls are not asked for again
            (run,) = self.runs(out)
            self.assertEqual(run['model_calls'], 3)

    def test_the_answer_and_the_saved_answer_mark_the_model_columns_and_are_not_confirmed(self):
        model = QaAndRowModel()
        with self.service(gateway=model) as (base, out):
            team, made = self.published(base)
            status, body = ask = self.ask_through(team['ann'], made['id'], 'Notes on the first orders?', writes='steps')
            self.assertEqual(status, 200, body)
            kept = team['ann'].get(f'/api/workspace/ask/{body["id"]}')
            self.assertEqual(kept[0], 200, kept[1])
            for answer in (body['answer'], kept[1]['answer']):
                columns = answer['objects']['columns']
                self.assertEqual([c['column'] for c in columns], ['order_no', 'customer', 'amount', 'note'])
                self.assertEqual([c.get('model_written') for c in columns], [None, None, None, True])
                if answer is body['answer']:   # a saved answer keeps its columns and marks, not its rows
                    self.assertEqual([r[3] for r in answer['objects']['rows']], [REPLIES[n] for n in FIRST_NUMBERS])
                self.assertIs(answer['function']['model_written'], True)
                self.assertIs(answer['function']['confirmed'], False)

    def test_a_function_that_reads_a_model_written_input_is_marked_in_the_answer_too(self):
        model = QaAndRowModel()
        with self.service(gateway=model) as (base, out):
            team = self.world(base)
            self.publish(team, FUNCTION)
            made = self.confirmed(team, **DESK)
            with sqlite3.connect(out / 'workspace.sqlite') as conn:
                (dataset_id,) = conn.execute("SELECT id FROM dataset WHERE name = '订单' ORDER BY version DESC LIMIT 1").fetchone()
                conn.execute("INSERT INTO column_mark (dataset_id, column_name, mark) VALUES (?, '客户编号', 'ai')", (dataset_id,))
            status, body = self.ask_through(team['ann'], made['id'], 'Amounts?', writes='steps')
            self.assertEqual(status, 200, body)
            self.assertTrue(all(c.get('model_written') for c in body['answer']['objects']['columns']))
            self.assertIs(body['answer']['function']['confirmed'], False)
            self.assertEqual(model.rows, 0)

    def test_a_token_asking_through_the_qa_never_makes_the_model_block_work(self):
        model = QaAndRowModel()
        with self.service(gateway=model) as (base, out):
            team, made = self.published(base)
            token = self.bearer(team['admin'], self.user_id(team['admin'], 'ann'))
            status, body = self.ask_through(Client(base), made['id'], 'Notes on the first orders?', writes='steps', **token)
            self.assertEqual((status, body['status']), (200, 'refused'), body)
            self.assertEqual(model.rows, 0)
            self.assertEqual(self.lines(out)[0]['code'], 'model_token')
