"""What a function may say to the Q&A's model and in its answer: the names of what is hidden from the reader or outside the profile (the set the follow-up
suggestions are checked against, ask_steps._unsayable), the model block's column among the output columns, the refusals a model block can meet, and the
grants that cannot be used when the pinned version is no longer published."""
import sqlite3

from ontology_poc_generator import function_asks
from ontology_poc_generator.workspace_store import open_workspace
from tests.test_function_asks_model import MODEL_CHANGES, QaAndRowModel
from tests.test_function_steps import PER_CUSTOMER
from tests.test_profile_functions import CALL, DESK, FUNCTION, AskFunctionCase

def block(prompt):
    """What the builders wrote of the functions, between the marker lines."""
    return prompt[prompt.index(function_asks.BLOCK_START):prompt.index(function_asks.BLOCK_END)]


TICKET_WORDS = {**FUNCTION, 'english_name': 'order_tickets', 'name': 'Orders and tickets', 'description': '售后工单 raised for each order',
                'code': "def process(tables):\n    return [{'order_no': r['订单号'], '问题类型': ''} for r in tables['orders']]\n",
                'columns': [{'name': 'order_no', 'type': 'text'}, {'name': '问题类型', 'type': 'text'}]}


class UnsayableNamesTests(AskFunctionCase):
    def test_the_name_of_a_type_outside_the_profile_is_in_neither_the_prompt_nor_the_answer(self):
        model = QaAndRowModel()
        plan = {**CALL, 'functions': [{'function': 'order_tickets'}]}
        model.plan = plan
        with self.service(gateway=model) as (base, out):
            team = self.world(base)
            self.publish(team, TICKET_WORDS)
            made = self.confirmed(team, **{**DESK, 'functions': ['order_tickets']})   # the profile's scope holds order, customer and product: not the ticket type
            status, body = self.ask_through(team['ann'], made['id'], 'Orders?', writes='steps')
            self.assertEqual(status, 200, body)
            self.assertIn('Function: order_tickets', block(model.prompts[0]))
            self.assertNotIn('售后工单', block(model.prompts[0]))
            self.assertNotIn('问题类型', block(model.prompts[0]))
            self.assertEqual([c['column'] for c in body['answer']['objects']['columns']], ['order_no'])
            self.assertNotIn('问题类型', str({k: body[k] for k in ('path', 'answer')}))


class OfferedColumnsTests(AskFunctionCase):
    def test_the_model_block_column_is_listed_as_model_written(self):
        model = QaAndRowModel()
        with self.service(gateway=model) as (base, out):
            team = self.world(base)
            self.publish(team, {**FUNCTION, **MODEL_CHANGES})
            made = self.confirmed(team, **DESK)
            self.ask_through(team['ann'], made['id'], 'Notes?', writes='steps')
            self.assertIn('Output columns: order_no, customer, amount, note (model-written)\n', block(model.prompts[0]))


class RefusalTextTests(AskFunctionCase):
    def test_a_model_block_that_cannot_run_says_why_in_the_refusal(self):
        model = QaAndRowModel()
        with self.service(gateway=model) as (base, out):
            team = self.world(base)
            self.publish(team, {**FUNCTION, **MODEL_CHANGES, 'code': PER_CUSTOMER})
            made = self.confirmed(team, **DESK)
            body = self.ask_through(team['ann'], made['id'], 'Notes?', writes='steps')[1]
            self.assertEqual((body['status'], body['refusal']['code']), ('refused', 'model_rows'))
            self.assertNotIn(function_asks.reason('nothing_like_it'), body['reason'])   # not the generic words
            for code in ('model_rows', 'unsent'):
                self.assertNotEqual(function_asks.reason(code), function_asks.reason('nothing_like_it'))
            self.assertEqual(model.rows, 0)


class GrantsTests(AskFunctionCase):
    def test_a_pinned_grant_of_a_function_no_longer_published_is_not_usable(self):
        with self.service(gateway=QaAndRowModel()) as (base, out):
            team = self.world(base)
            self.publish(team, FUNCTION)
            with sqlite3.connect(out / 'workspace.sqlite') as conn:   # the last confirmation holds no definition: nothing is published now, version 1 is still on record
                conn.execute("INSERT INTO confirmation(element_id, confirmed_by, confirmed_at, content_json) VALUES ('function:order_amounts', 'Bob', '2026-12-15T00:00:00+00:00', NULL)")
            conn = open_workspace(out / 'workspace.sqlite')
            try:
                self.assertEqual(function_asks.not_usable(conn, None, ['order_amounts@1']), ['order_amounts@1'])
            finally:
                conn.close()
