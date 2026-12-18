"""Build 1 of the model-call record: every call the product makes to a model leaves one row in the workspace file (who, which place, which columns it sent,
tokens, outcome), and the row never holds a prompt, a reply, a value or the provider's own error text.

The ledger is imported inside the tests (`ml()`), so each test fails by itself while the module is missing. No model and no key: a recording fake stands in for the gateway.
Every test makes its own folder and removes it."""
import ast
import importlib
import json
import os
import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

from ontology_poc_generator import actor, agent_harness, lang
from ontology_poc_generator.agent_harness import AGENTS, LoggedGateway, ask_model
from ontology_poc_generator.recognition import ModelCompletion, RecognitionError
from ontology_poc_generator.workspace_store import open_workspace

SRC = Path(__file__).resolve().parent.parent / 'src' / 'ontology_poc_generator'
PLANT = 'ZQ7-never-store-me-4417'


def ml():
    return importlib.import_module('ontology_poc_generator.model_ledger')


class Fake:
    """A gateway that records what it was sent. `replies`: JSON text, or an exception to raise, in order; the last one repeats."""

    def __init__(self, *replies, usage=None):
        self.replies, self.calls, self.usage = list(replies) or ['{}'], [], usage

    def complete_json(self, *, system_prompt, user_prompt, **limits):
        self.calls.append(user_prompt)
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(reply, Exception):
            raise reply
        return ModelCompletion(provider='fake', model='fake-model', content=reply, usage=self.usage)


PERSON = {'id': 5, 'display_name': 'Ann Person', 'username': 'ann', 'role': 'builder', 'token_id': None}
TOKEN = {'id': 5, 'display_name': 'Ann Person', 'username': 'ann', 'role': 'builder', 'token_id': 9, 'token_label': 'nightly'}
MAKER = {'id': 7, 'display_name': 'Maker Mo', 'username': 'mo', 'role': 'builder', 'token_id': None}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)
        os.chmod(self.folder, 0o700)
        self.path = self.folder / 'workspace.sqlite'
        open_workspace(self.path).close()
        self.addCleanup(actor.set_actor, None)
        self.addCleanup(lang.use, 'zh')
        actor.set_actor(None)

    def gateway(self, *replies, sign_in=True, usage=None, ledger=True, path=None):
        inner = Fake(*replies, usage=usage)
        logged = LoggedGateway(inner, self.folder / 'model_calls.jsonl', ledger=ml().Ledger(path or self.path, sign_in=sign_in) if ledger else None)
        return inner, logged

    def rows(self, sql='SELECT * FROM model_call ORDER BY id'):
        with closing(sqlite3.connect(self.path)) as conn:
            conn.row_factory = sqlite3.Row
            return [dict(r) for r in conn.execute(sql)]

    def dump(self) -> str:
        """Every cell of every ledger table and of the log, as one text."""
        with closing(sqlite3.connect(self.path)) as conn:
            return json.dumps([conn.execute(f'SELECT * FROM {t}').fetchall() for t in ('model_call', 'model_sent', 'model_call_answer', 'model_hold', 'log')], ensure_ascii=False, default=str)

    def sent_sets(self):
        return [json.loads(r['json']) for r in self.rows('SELECT * FROM model_sent ORDER BY id')]


class CallSites(unittest.TestCase):
    EXPECTED = {'ask_steps.py': 3, 'board_chat.py': 1, 'board_drafter.py': 1, 'case_drafter.py': 1, 'code_meanings.py': 1, 'company_documents.py': 1,
                'field_descriptions.py': 1, 'memory_items.py': 1, 'name_variants.py': 1, 'object_type_suggest.py': 1, 'ontology_questions.py': 1, 'org_documents.py': 1,
                'pipeline_assist.py': 4, 'pipeline_llm.py': 1, 'public_ontology.py': 1, 'published_functions.py': 1, 'rule_drafter.py': 1, 'workspace_questions.py': 1}

    @staticmethod
    def calls_of(name):
        found = {}
        for path in sorted(SRC.glob('*.py')):
            for node in ast.walk(ast.parse(path.read_text())):
                if isinstance(node, ast.Call) and ((isinstance(node.func, ast.Name) and node.func.id == name) or (isinstance(node.func, ast.Attribute) and node.func.attr == name)):
                    found.setdefault(path.name, []).append(node)
        return found

    def test_every_ask_model_site_passes_sent(self):
        sites = self.calls_of('ask_model')
        self.assertEqual({k: len(v) for k, v in sites.items()}, self.EXPECTED)   # 23 sites; a new one fails here until it is added with its `sent`
        self.assertEqual(sum(self.EXPECTED.values()), 23)
        missing = [f'{file}:{call.lineno}' for file, calls in sites.items() for call in calls if 'sent' not in {k.arg for k in call.keywords}]
        self.assertEqual(missing, [])

    def test_no_other_complete_json_caller(self):
        callers = {k: len(v) for k, v in self.calls_of('complete_json').items()}
        self.assertEqual(callers, {'agent_harness.py': 2, 'needed_questions.py': 1})   # the door, the logged wrapper that forwards, the run's counting wrapper


class Names(Base):
    def test_a_name_is_stripped_of_format_and_control_characters_and_cut(self):
        clean = ml().clean_name
        self.assertEqual(clean('a\u202eb\u2066c\u200bd\x00e\nf'), 'abcdef')
        self.assertEqual(len(clean('x' * 500)), 120)
        self.assertEqual(clean('列 名'), '列 名')

    def test_format_characters_never_reach_the_stored_names_or_the_label(self):
        inner, logged = self.gateway()
        actor.set_actor({**PERSON, 'display_name': 'A\u202en\u2066n'})
        ask_model(logged, 'condition_parser', 'v', 's', {'task': 'filter', 'columns': [{'name': 'to\u202etal'}, {'name': 'x\u2066y'}]}, sent=ml().NONE)
        row = self.rows()[0]
        self.assertEqual(row['actor_label'], 'Ann')
        stored = json.dumps(self.sent_sets(), ensure_ascii=False)
        self.assertIn('total', stored)
        self.assertIn('xy', stored)
        for bad in ('\u202e', '\u2066', '\\u202e', '\\u2066'):
            self.assertNotIn(bad, stored + json.dumps(row, ensure_ascii=False))


class SentIsDerived(Base):
    def ask(self, request, sent=None, agent='condition_parser'):
        inner, logged = self.gateway()
        ask_model(logged, agent, 'v', 's', request, sent=sent if sent is not None else ml().NONE)
        return self.sent_sets()[-1] if self.sent_sets() else None

    def names(self, groups):
        return sorted(n for g in groups for n in g['columns'])

    def test_a_planted_undeclared_column_is_in_the_record_anyway(self):
        actor.set_actor(PERSON)
        sent = ml().Sent.of((3, ['declared']), kinds=('names',))
        groups = self.ask({'task': 'filter', 'columns': [{'name': 'declared'}, {'name': 'planted_undeclared'}]}, sent)
        self.assertEqual(self.names(groups), ['declared', 'planted_undeclared'])
        self.assertIn({'dataset': 3, 'columns': ['declared']}, groups)
        self.assertIn('undeclared', json.loads(self.rows()[0]['kinds_json']))

    def test_a_site_that_declares_nothing_still_has_its_columns_recorded(self):
        actor.set_actor(PERSON)
        self.assertEqual(self.names(self.ask({'task': 'filter', 'columns': [{'name': 'a1'}, {'name': 'b1'}]})), ['a1', 'b1'])

    def test_the_declared_set_is_kept_when_it_is_all_there_is(self):
        actor.set_actor(PERSON)
        groups = self.ask({'task': 'filter', 'columns': [{'name': 'a1'}]}, ml().Sent.of((4, ['a1']), kinds=('names',)))
        self.assertEqual(groups, [{'dataset': 4, 'columns': ['a1']}])
        self.assertNotIn('undeclared', json.loads(self.rows()[0]['kinds_json']))

    def test_the_shapes_the_builders_use_are_walked(self):
        actor.set_actor(PERSON)
        shapes = {
            'table modeller': {'sources': {'orders': {'fields': {'f_one': ['x'], 'f_two': ['y']}, 'facts': {'f_one': {}, 'f_two': {}}}}},
            'row judge': {'task': 't', 'inputs': {'in_one': 'cell value', 'in_two': ''}, 'answer': {'type': 'text'}},
            'catalog': {'asked': 'q', 'ontology': {'object_types': [{'key': 'k', 'attributes': [{'path': 'attr_one'}, {'path': 'attr_two', 'values': ['v']}]}]}},
            'meanings': {'columns': [{'id': 'i', 'table': 't', 'column': 'col_one', 'values': []}]},
            'types': {'types': [{'type': 'k', 'fields': [{'path': 'fld_one'}, {'path': 'fld_two'}]}]},
            'datasets': {'datasets': [{'name': 'd', 'columns': [{'name': 'dc_one'}, {'name': 'dc_two'}]}]},
            'plan': {'selected': [{'id': 'n', 'columns': [{'name': 'pc_one'}]}]},
        }
        want = {'table modeller': ['f_one', 'f_two'], 'row judge': ['in_one', 'in_two'], 'catalog': ['attr_one', 'attr_two'], 'meanings': ['col_one'], 'types': ['fld_one', 'fld_two'],
                'datasets': ['dc_one', 'dc_two'], 'plan': ['pc_one']}
        for label, request in shapes.items():
            with self.subTest(label):
                self.assertEqual(sorted(ml().names_in(request)), want[label])

    def test_values_are_not_names(self):
        self.assertEqual(ml().names_in({'asked': PLANT, 'text': PLANT, 'names': [[PLANT, 3]], 'vocabulary': [{'term': PLANT}], 'earlier': [{'q': PLANT}]}), set())


class Never(Base):
    """A planted value that reaches the model is nowhere in the record."""

    def run_surfaces(self, logged):
        from ontology_poc_generator import code_meanings, company_documents, org_documents, pipeline_assist, pipeline_llm
        pipeline_llm.judge(logged, {'kind': 'text', 'choices': [], 'max_chars': 50}, {'task': 't', 'inputs': {'colA': PLANT}, 'answer': {'type': 'text'}})
        pipeline_assist.parse_condition(logged, 's', [{'name': 'colB', 'type': 'text', 'values_seen': [{'value': PLANT}]}], {}, {}, {})
        pipeline_assist.explain(logged, [{'id': '1', 'op': PLANT}])
        pipeline_assist.parse_expression(logged, f's {PLANT}', [{'name': 'colC', 'type': 'text'}], ['sum'])
        pipeline_assist.ask_plan(logged, f's {PLANT}', {'n1': [{'name': 'colD', 'type': 'text', 'values_seen': [{'value': PLANT}]}]})
        code_meanings.draft_meanings([{'id': 't.c', 'source': 't', 'column': 'colE', 'rows': 3, 'values': [{'value': PLANT, 'facts': {}}]}], logged, 'purpose')
        company_documents.build_document_ontology({'chunks': [f'text {PLANT}'], 'decision': 'd'}, logged)
        org_documents.build_org_ontology({'chunks': [f'text {PLANT}'], 'decision': 'd'}, logged)

    def test_a_planted_value_is_sent_but_never_stored(self):
        actor.set_actor(PERSON)
        inner, logged = self.gateway()
        self.run_surfaces(logged)
        self.assertGreaterEqual(sum(PLANT in c for c in inner.calls), 7)   # the plant did reach the model, on the surfaces that carry text
        self.assertEqual(len(self.rows()), len(inner.calls))   # one row per call
        self.assertNotIn(PLANT, self.dump())
        self.assertNotIn('purpose', self.dump().replace('"surface"', ''))   # no prompt text either

    def test_a_planted_header_is_in_the_sent_set_only(self):
        actor.set_actor(PERSON)
        header = 'hdr_ZQ9_header'
        inner, logged = self.gateway()
        ask_model(logged, 'condition_parser', 'v', 's', {'task': 'filter', 'columns': [{'name': header, 'type': 'text'}]}, sent=ml().NONE)
        self.assertIn(header, json.dumps(self.sent_sets()))
        with closing(sqlite3.connect(self.path)) as conn:
            for table in ('model_call', 'model_call_answer', 'model_hold', 'log'):
                self.assertNotIn(header, json.dumps(conn.execute(f'SELECT * FROM {table}').fetchall(), default=str), table)

    def test_a_type_suggestion_stores_the_header_and_not_the_cells(self):
        from ontology_poc_generator import object_type_suggest
        from ontology_poc_generator.workspace_store import import_records
        header = 'hdr_ZQ8_suggest'
        with closing(open_workspace(self.path)) as conn:
            import_records(conn, 'orders', [{header: PLANT, 'amount': '5'}, {header: 'b', 'amount': '6'}], 'test', 'sha-1')
            inner, logged = self.gateway()
            actor.set_actor(PERSON)
            with self.assertRaises(object_type_suggest.TypeRefused):   # the fake's reply holds no types: refused after the call, which is all this test needs
                object_type_suggest.suggest_types(conn, logged, ['orders'], 'purpose', 'Ann', '2026-01-01T00:00:00Z')
        self.assertEqual(len(inner.calls), 1)
        self.assertIn(header, json.dumps(self.sent_sets()))
        self.assertNotIn(PLANT, self.dump())

    def test_error_text_is_not_stored_only_a_code(self):
        actor.set_actor(PERSON)
        for message, code in ((f'model request failed: HTTP Error 402: Payment Required {PLANT}', 'http_402'), (f'model request failed: timed out {PLANT}', 'timeout'), (f'model request failed: boom {PLANT}', None)):
            inner, logged = self.gateway(RecognitionError(message))
            ask_model(logged, 'row_judge', 'v', 's', {'task': PLANT}, sent=ml().NONE)
            row = self.rows()[-1]
            self.assertEqual(row['outcome'], 'request')
            if code:
                self.assertEqual(row['error_code'], code)
            self.assertRegex(row['error_code'] or '', r'^[a-z0-9_]{1,40}$')
        inner, logged = self.gateway('not json at all ' + PLANT)
        ask_model(logged, 'row_judge', 'v', 's', {}, sent=ml().NONE)
        self.assertEqual((self.rows()[-1]['outcome'], self.rows()[-1]['error_code']), ('not_json', 'not_json'))
        self.assertNotIn(PLANT, self.dump())

    def test_no_prompt_or_reply_column_exists(self):
        with closing(sqlite3.connect(self.path)) as conn:
            columns = {r[1] for t in ('model_call', 'model_sent', 'model_call_answer', 'model_hold') for r in conn.execute(f'PRAGMA table_info({t})')}
        self.assertTrue({'at', 'surface', 'sent_id', 'tokens_in', 'error_code', 'json', 'answer_id'} <= columns)   # the tables are there to be looked at
        for bad in ('prompt', 'system', 'user', 'reply', 'content', 'request', 'error', 'message', 'body', 'text'):
            self.assertNotIn(bad, columns)


class OneRowPerCall(Base):
    def test_every_agent_leaves_exactly_one_row_per_call_ok_failed_or_unreadable(self):
        actor.set_actor(PERSON)
        for agent in AGENTS:
            for reply, outcome in (('{}', 'ok'), (RecognitionError('model request failed: HTTP Error 500: x'), 'request'), ('nope', 'not_json')):
                inner, logged = self.gateway(reply, usage={'prompt_tokens': 11, 'completion_tokens': 5})
                before = len(self.rows())
                ask_model(logged, agent, 'v1', 'system', {'k': 1}, sent=ml().NONE)
                rows = self.rows()
                self.assertEqual(len(rows) - before, 1, (agent, outcome))
                row = rows[-1]
                self.assertEqual((row['surface'], row['outcome'], row['prompt_version'], row['actor_kind'], row['user_id'], row['actor_label']), (agent, outcome, 'v1', 'person', 5, 'Ann Person'))
                self.assertIsInstance(row['ms'], int)
                self.assertEqual(row['month'], row['at'][:7])
        self.assertEqual(len(self.rows()), len(AGENTS) * 3)

    def test_tokens_cost_price_and_model_are_kept_and_an_unpriced_model_has_no_cost(self):
        actor.set_actor(PERSON)
        inner, logged = self.gateway(usage={'prompt_tokens': 1000, 'completion_tokens': 500})
        logged.price_in, logged.price_out = 2.0, 4.0
        ask_model(logged, 'row_judge', 'v', 'system words', {'k': 'v'}, sent=ml().NONE)
        row = self.rows()[0]
        self.assertEqual((row['tokens_in'], row['tokens_out'], row['price_in'], row['price_out'], row['model']), (1000, 500, 2.0, 4.0, 'fake-model'))
        self.assertAlmostEqual(row['cost'], 0.004)
        self.assertGreater(row['tokens_est'], len('system words'))
        inner, logged = self.gateway(usage={'prompt_tokens': 10, 'completion_tokens': 5})
        ask_model(logged, 'row_judge', 'v', 's', {}, sent=ml().NONE)
        self.assertEqual((self.rows()[-1]['cost'], self.rows()[-1]['tokens_in']), (None, 10))

    def test_a_reply_with_no_usage_has_null_tokens(self):
        actor.set_actor(PERSON)
        inner, logged = self.gateway()
        ask_model(logged, 'row_judge', 'v', 's', {}, sent=ml().NONE)
        row = self.rows()[0]
        self.assertEqual((row['tokens_in'], row['tokens_out']), (None, None))
        self.assertIsNotNone(row['tokens_est'])

    def test_the_call_file_line_is_as_it_was_and_holds_nothing_of_the_record(self):
        actor.set_actor(PERSON)
        inner, logged = self.gateway(usage={'prompt_tokens': 3, 'completion_tokens': 2})
        ask_model(logged, 'row_judge', 'v', 's', {'inputs': {'c': PLANT}}, sent=ml().NONE)
        (line,) = [json.loads(x) for x in (self.folder / 'model_calls.jsonl').read_text(encoding='utf-8').splitlines()]
        self.assertEqual(sorted(line), sorted(['at', 'agent', 'label', 'prompt_version', 'model', 'ms', 'outcome', 'error', 'usage', 'tokens_in', 'tokens_out', 'cost']))
        self.assertNotIn(PLANT, json.dumps(line))

    def test_the_model_page_reads_the_table(self):
        actor.set_actor(PERSON)
        inner, logged = self.gateway(RecognitionError('model request failed: HTTP Error 402: x'))
        ask_model(logged, 'row_judge', 'v', 's', {}, sent=ml().NONE)
        records = logged.records()
        self.assertEqual([(r['agent'], r['label'], r['outcome']) for r in records], [('row_judge', AGENTS['row_judge'], 'request')])
        self.assertIn('HTTP Error 402', records[0]['error'])   # the code, in the words the page already reads
        from ontology_poc_generator import model_page
        self.assertEqual(model_page.snapshot(logged)['service']['last_call']['http_status'], 402)

    def test_a_gateway_with_no_ledger_works_as_before(self):
        inner, logged = self.gateway(ledger=False)
        self.assertEqual(ask_model(logged, 'row_judge', 'v', 's', {}, sent=ml().NONE).failure, None)
        self.assertTrue((self.folder / 'model_calls.jsonl').exists())
        self.assertEqual(ask_model(Fake(), 'row_judge', 'v', 's', {}).failure, None)   # a plain fake, and `sent` left out, as every older test calls it


class ValuesAreNotNames(Base):
    """A column may be called path, column, field or name; what is in its cells is a value and never a name."""
    SECRETS = [f'SECRET-{w}-{n}' for w, n in (('ZEBRA', 77), ('QUOKKA', 88), ('OTTER', 99), ('HERON', 11), ('LYNX', 22))]

    def stored(self):
        return self.dump()

    def test_names_in_reads_the_keys_of_inputs_and_never_their_values(self):
        z, q, o, h, _ = self.SECRETS
        found = ml().names_in({'task': 't', 'inputs': {'path': z, 'column': q, 'field': h, 'name': o, 'Amount': 'x'}})
        self.assertEqual(found, {'path', 'column', 'field', 'name', 'Amount'})

    def test_a_pipeline_row_with_columns_called_path_column_field_and_name_stores_no_cell(self):
        from ontology_poc_generator import pipeline_llm
        actor.set_actor(PERSON)
        z, q, o, h, l = self.SECRETS
        inner, logged = self.gateway()
        pipeline_llm.judge(logged, {'kind': 'text', 'choices': [], 'max_chars': 50},
                           {'task': 't', 'inputs': {'path': z, 'column': q, 'field': h, 'name': l, 'Amount': o}, 'answer': {'type': 'text'}})
        self.assertTrue(all(x in inner.calls[0] for x in (z, q, o, h, l)))   # the cells did reach the model
        for secret in self.SECRETS:
            self.assertNotIn(secret, self.stored())
        self.assertEqual(sorted(g for s in self.sent_sets() for grp in s for g in grp['columns']), ['Amount', 'column', 'field', 'name', 'path'])

    def test_values_under_path_column_and_field_keys_of_every_other_row_carrying_request_are_not_stored(self):
        from ontology_poc_generator import pipeline_assist
        actor.set_actor(PERSON)
        z, q, o, h, l = self.SECRETS
        inner, logged = self.gateway()
        fact = {'name': 'colB', 'type': 'text', 'values_seen': [{'value': z, 'path': q, 'column': o, 'field': h}], 'meanings': {'path': l}}
        pipeline_assist.parse_condition(logged, 's', [fact], {}, {}, {})
        pipeline_assist.explain(logged, [{'id': '1', 'op': 'filter', 'column': 'colX', 'where': {'column': 'colX', 'value': z, 'values': [q], 'path': o, 'field': h}}])
        ask_model(logged, 'table_modeller', 'v', 's', {'sources': {'t': {'fields': {'path': [z], 'column': [q]}, 'facts': {'field': {'values': [o]}}, 'rows': [{'path': h}]}}}, sent=ml().NONE)
        ask_model(logged, 'question_writer', 'v', 's', {'asked': l, 'ontology': {'object_types': [{'key': 'k', 'attributes': [{'path': 'p_one', 'values': [z], 'meanings': {'column': q}}]}]}}, sent=ml().NONE)
        self.assertEqual(len(inner.calls), 4)
        for secret in self.SECRETS:
            self.assertNotIn(secret, self.stored())
        names = {n for s in self.sent_sets() for grp in s for n in grp['columns']}
        self.assertTrue({'colB', 'colX', 'path', 'column', 'field', 'p_one'} <= names)


class KindsSayWhenValuesLeave(Base):
    """The row says what kind of content the request carried, from the request itself and whatever the site declared; never the values."""
    V = ['SECRET-FOX-31', 'SECRET-ELK-32', 'SECRET-IBIS-33']

    def kinds_of(self, request, sent=None):
        actor.set_actor(PERSON)
        inner, logged = self.gateway()
        ask_model(logged, 'question_writer', 'v', 's', request, sent=sent or ml().NONE)
        self.assertTrue(any(v in inner.calls[0] for v in self.V))   # the value did go to the model
        self.assertFalse(any(v in self.dump() for v in self.V))   # and is nowhere in the record
        return json.loads(self.rows()[-1]['kinds_json'])

    def test_a_replan_that_tells_the_closest_stored_values(self):
        request = {'asked': 'q', 'replan': {'steps_left': 2, 'results': [{'step': 1, 'query': 'SELECT count(o) FROM (o:t)', 'result': 'not_in_data',
                                                                         'absent': [{'field': 'o.c', 'value': self.V[0], 'closest': [self.V[1]]}]}]}}
        self.assertIn('stored_values', self.kinds_of(request))

    def test_category_values_in_a_catalog_or_in_facts(self):
        self.assertIn('categories', self.kinds_of({'ontology': {'object_types': [{'key': 'k', 'attributes': [{'path': 'p', 'values': [self.V[0]]}]}]}}))
        self.assertIn('categories', self.kinds_of({'task': 'filter', 'columns': [{'name': 'c', 'values_seen': [{'value': self.V[1]}]}]}))

    def test_a_literal_inside_a_query_string(self):
        self.assertIn('literals', self.kinds_of({'asked': 'q', 'board': {'tiles': [{'id': 1, 'query': f"SELECT count(o) FROM (o:t) WHERE o.c = '{self.V[2]}'"}]}}))
        self.assertIn('literals', self.kinds_of({'replan': {'remaining': [{'step': 2, 'query': f"SELECT count(o) FROM (o:t) WHERE o.c = '{self.V[0]}'"}]}}))
        self.assertNotIn('literals', self.kinds_of({'asked': 'q', 'replan': {'remaining': [{'step': 2, 'query': 'SELECT count(o) FROM (o:t)'}]}, 'x': self.V[0]}))

    def test_rows(self):
        self.assertIn('rows', self.kinds_of({'asked': 'q', 'rows': [{'a': self.V[0]}]}))
        self.assertIn('rows', self.kinds_of({'task': 't', 'inputs': {'c': self.V[1]}}))
        self.assertNotIn('rows', self.kinds_of({'asked': self.V[0], 'ontology': {'object_types': []}}))

    def test_a_request_with_none_of_these_says_only_what_the_site_declared(self):
        self.assertEqual(self.kinds_of({'asked': self.V[0]}, ml().Sent(kinds=('turns',))), ['turns'])


class Images(Base):
    def test_figures_sent_as_images_are_a_kind_of_what_went_out(self):
        actor.set_actor(PERSON)
        inner, logged = self.gateway()
        inner.reads_images = True
        ask_model(logged, 'rule_drafter', 'v', 's', {'clauses': [{'id': 'a', 'text': 't'}]}, images=[{'id': 'f1', 'mime': 'image/png', 'data': 'AAAA'}], sent=ml().PASSAGES)
        self.assertEqual(json.loads(self.rows()[0]['kinds_json']), ['images', 'passages'])
        self.assertNotIn('AAAA', self.dump())


class Who(Base):
    def one(self, **kw):
        inner, logged = self.gateway(**kw)
        judgement = ask_model(logged, 'row_judge', 'v', 's', {}, sent=ml().NONE)
        return inner, judgement, self.rows()

    def test_a_person(self):
        actor.set_actor(PERSON)
        _, _, rows = self.one()
        self.assertEqual((rows[0]['actor_kind'], rows[0]['user_id'], rows[0]['token_id']), ('person', 5, None))

    def test_a_token_and_the_person_behind_it(self):
        actor.set_actor(TOKEN)
        _, _, rows = self.one()
        self.assertEqual((rows[0]['actor_kind'], rows[0]['user_id'], rows[0]['token_id'], rows[0]['actor_label']), ('token', 5, 9, 'Ann Person'))

    def test_a_schedule_thread_is_its_makers_and_says_it_was_not_live(self):
        inner, logged = self.gateway()

        def tick():
            with ml().acting('schedule', 'schedule', '12', user=MAKER):
                ask_model(logged, 'row_judge', 'v', 's', {}, sent=ml().NONE)
        thread = threading.Thread(target=tick)
        thread.start()
        thread.join()
        row = self.rows()[0]
        self.assertEqual((row['actor_kind'], row['user_id'], row['token_id'], row['job_kind'], row['job_id'], row['actor_label']), ('schedule', 7, None, 'schedule', '12', 'Maker Mo'))

    def test_the_schedule_runner_sets_the_makers_context(self):
        from ontology_poc_generator import workspace_schedules
        inner, logged = self.gateway()
        seen = []

        def pipeline(conn, s, reason, lock, engine, llm, user):
            ask_model(logged, 'row_judge', 'v', 's', {}, sent=ml().NONE)
            seen.append(user['id'])
            return []
        with closing(open_workspace(self.path)) as conn, mock.patch.object(workspace_schedules, 'maker_of', return_value=(MAKER, None)), mock.patch.object(workspace_schedules, '_run_pipeline', pipeline):
            workspace_schedules.run_schedule(conn, {'id': 31, 'kind': 'pipeline', 'target': 'p', 'name': 'n', 'created_by': 'Maker Mo'}, 'schedule', None)
        row = self.rows()[0]
        self.assertEqual((seen, row['actor_kind'], row['user_id'], row['job_id']), ([7], 'schedule', 7, '31'))

    def test_a_carried_worker_thread_keeps_the_person(self):
        actor.set_actor(PERSON)
        inner, logged = self.gateway()
        done = []
        thread = threading.Thread(target=lang.carry(lambda: done.append(ask_model(logged, 'row_judge', 'v', 's', {}, sent=ml().NONE))))
        thread.start()
        thread.join()
        self.assertEqual((self.rows()[0]['actor_kind'], self.rows()[0]['user_id']), ('person', 5))

    def test_a_question_suite_run_is_the_run_of_the_person_who_started_it(self):
        inner, logged = self.gateway()
        with ml().acting('run', 'run', '4', user=PERSON):
            ask_model(logged, 'question_writer', 'v', 's', {}, sent=ml().NONE)
        row = self.rows()[0]
        self.assertEqual((row['actor_kind'], row['user_id'], row['job_kind'], row['job_id']), ('run', 5, 'run', '4'))

    def test_no_sign_in_records_the_local_admin(self):
        _, _, rows = self.one(sign_in=False)
        self.assertEqual((rows[0]['actor_kind'], rows[0]['user_id']), ('local', None))

    def test_sign_in_on_and_nobody_known_refuses_the_call_and_says_so(self):
        inner, judgement, rows = self.one()
        self.assertEqual(inner.calls, [])   # the model was not asked
        self.assertEqual((judgement.failure, judgement.status), ('request', 503))
        self.assertTrue(judgement.message)
        self.assertEqual([(r['outcome'], r['actor_kind']) for r in rows], [('blocked_actor', 'unknown')])
        lang.use('en')
        _, again, _ = self.one()
        self.assertNotEqual(again.message, judgement.message)

    def test_a_refused_call_does_not_count_as_a_model_call_of_the_thread(self):
        before = agent_harness.calls_here()
        self.one()
        self.assertEqual(agent_harness.calls_here(), before)

    def test_a_ledger_that_cannot_be_written_refuses_the_call(self):
        actor.set_actor(PERSON)
        inner, logged = self.gateway(path=self.folder / 'no-such-folder' / 'workspace.sqlite')
        judgement = ask_model(logged, 'row_judge', 'v', 's', {}, sent=ml().NONE)
        self.assertEqual(inner.calls, [])
        self.assertEqual((judgement.failure, judgement.status), ('request', 503))

    def test_a_ledger_missing_its_tables_refuses_the_call(self):
        actor.set_actor(PERSON)
        with closing(sqlite3.connect(self.path, isolation_level=None)) as conn:
            conn.execute('DROP TABLE model_call')
        inner, logged = self.gateway()
        judgement = ask_model(logged, 'row_judge', 'v', 's', {}, sent=ml().NONE)
        self.assertEqual((inner.calls, judgement.failure), ([], 'request'))

    def test_a_write_that_fails_after_the_call_is_counted_and_the_answer_stands(self):
        actor.set_actor(PERSON)
        inner, logged = self.gateway('{"a": 1}')
        with mock.patch.object(logged.ledger, 'settle', side_effect=sqlite3.OperationalError('disk full')):
            judgement = ask_model(logged, 'row_judge', 'v', 's', {}, sent=ml().NONE)
        self.assertEqual(judgement.reply, {'a': 1})
        self.assertEqual(logged.ledger.failures, 1)


class AppendOnly(Base):
    def insert(self, at, surface='row_judge'):
        """A row as an old build or a restore could have left it: the guard against a back-dated insert is out of the way for this one statement, then put back."""
        with closing(sqlite3.connect(self.path, isolation_level=None)) as conn:
            conn.execute('DROP TRIGGER IF EXISTS model_call_at_near_now')
            row = conn.execute("INSERT INTO model_call(at, month, actor_kind, surface, outcome) VALUES (?, ?, 'person', ?, 'ok')", (at, at[:7], surface)).lastrowid
            ml().step_two(conn)
            return row

    def sql(self, statement, *args):
        with closing(sqlite3.connect(self.path, isolation_level=None)) as conn:
            return conn.execute(statement, args).rowcount

    @staticmethod
    def ago(days):
        from datetime import datetime, timedelta, timezone
        return (datetime.now(timezone.utc) - timedelta(days=days)).strftime('%Y-%m-%dT%H:%M:%SZ')

    def test_insert_or_replace_over_a_recent_row_is_refused_and_the_row_is_as_it_was(self):
        row = self.ago(0)
        first = self.insert(row)
        before = self.rows()
        with self.assertRaises(sqlite3.IntegrityError):
            self.sql(f"INSERT OR REPLACE INTO model_call(id, at, month, actor_kind, surface, outcome) VALUES ({first}, '2020-01-01T00:00:00Z', '2020-01', 'person', 'forged', 'ok')")
        with self.assertRaises(sqlite3.IntegrityError):
            self.sql(f"REPLACE INTO model_call(id, at, month, actor_kind, surface, outcome) VALUES ({first}, ?, ?, 'person', 'forged', 'ok')", row, row[:7])
        self.assertEqual(self.rows(), before)

    def test_a_plain_insert_with_an_old_or_future_or_unreadable_time_is_refused(self):
        for at in (self.ago(40), self.ago(2), '2020-01-01T00:00:00Z', 'yesterday', '', self.ago(-3)):
            with self.assertRaises(sqlite3.IntegrityError, msg=at):
                self.sql("INSERT INTO model_call(at, month, actor_kind, surface, outcome) VALUES (?, '2026-12', 'person', 'row_judge', 'ok')", at)
        self.assertEqual(self.rows(), [])
        with self.assertRaises(sqlite3.IntegrityError):
            self.sql("INSERT INTO model_call_answer(job_id, answer_id, at) VALUES ('j', 1, ?)", self.ago(40))

    def test_a_sent_set_or_an_answer_link_cannot_be_replaced_by_id_hash_or_job(self):
        with closing(sqlite3.connect(self.path, isolation_level=None)) as conn:
            conn.execute("INSERT INTO model_sent(id, hash, json) VALUES (1, 'h1', '[]')")
            conn.execute("INSERT INTO model_call_answer(job_id, answer_id, at) VALUES ('j', 1, ?)", (self.ago(0),))
        for statement in ("INSERT OR REPLACE INTO model_sent(id, hash, json) VALUES (1, 'h2', '[1]')", "INSERT OR REPLACE INTO model_sent(hash, json) VALUES ('h1', '[1]')",
                          "REPLACE INTO model_call_answer(job_id, answer_id, at) VALUES ('j', 2, ?)"):
            with self.assertRaises(sqlite3.IntegrityError, msg=statement):
                self.sql(statement, *([self.ago(0)] if '?' in statement else []))
        self.assertEqual([(r['hash'], r['json']) for r in self.rows('SELECT * FROM model_sent')], [('h1', '[]')])
        self.assertEqual([r['answer_id'] for r in self.rows('SELECT * FROM model_call_answer')], [1])

    def test_the_door_still_writes_the_same_set_twice_and_an_answer_once(self):
        actor.set_actor(PERSON)
        inner, logged = self.gateway()
        for _ in range(2):
            ask_model(logged, 'condition_parser', 'v', 's', {'columns': [{'name': 'a1'}]}, sent=ml().NONE)
        self.assertEqual((len(self.rows()), len(self.sent_sets())), (2, 1))
        with closing(open_workspace(self.path)) as conn:
            ml().link_answer(conn, 'j', 4)
            ml().link_answer(conn, 'j', 4)
        self.assertEqual(len(self.rows('SELECT * FROM model_call_answer')), 1)

    def test_update_is_refused_on_every_ledger_table(self):
        row = self.insert(self.ago(0))
        with closing(sqlite3.connect(self.path, isolation_level=None)) as conn:
            conn.execute("INSERT INTO model_sent(hash, json) VALUES ('h', '[]')")
            conn.execute("INSERT INTO model_call_answer(job_id, answer_id, at) VALUES ('j', 1, ?)", (self.ago(0),))
        for statement in (f"UPDATE model_call SET surface = 'x' WHERE id = {row}", "UPDATE model_sent SET json = '[1]'", "UPDATE model_call_answer SET answer_id = 2"):
            with self.assertRaises(sqlite3.IntegrityError, msg=statement):
                self.sql(statement)

    def test_a_recent_row_cannot_be_deleted(self):
        for days in (0, 1, 34):
            row = self.insert(self.ago(days))
            with self.assertRaises(sqlite3.IntegrityError, msg=days):
                self.sql(f'DELETE FROM model_call WHERE id = {row}')
        with self.assertRaises(sqlite3.IntegrityError):
            self.sql('DELETE FROM model_call')

    def test_a_row_past_the_floor_can_be_deleted_with_no_setting_flag(self):
        old = self.insert(self.ago(36))
        young = self.insert(self.ago(2))
        self.assertEqual(self.sql(f'DELETE FROM model_call WHERE id = {old}'), 1)
        self.assertEqual([r['id'] for r in self.rows()], [young])

    def test_a_setting_cannot_switch_append_only_off(self):
        schema = '\n'.join(ml().SCHEMA_STATEMENTS)
        self.assertNotIn('model_pruning', schema)
        self.assertNotIn('setting', schema)
        with closing(sqlite3.connect(self.path, isolation_level=None)) as conn:
            conn.execute("INSERT OR REPLACE INTO setting(key, value) VALUES ('model_pruning', '1')")
        row = self.insert(self.ago(1))
        with self.assertRaises(sqlite3.IntegrityError):
            self.sql(f'DELETE FROM model_call WHERE id = {row}')

    def test_a_sent_set_that_a_call_uses_stays_and_one_nobody_uses_may_go(self):
        with closing(sqlite3.connect(self.path, isolation_level=None)) as conn:
            conn.execute("INSERT INTO model_sent(id, hash, json) VALUES (1, 'a', '[]'), (2, 'b', '[]')")
            conn.execute("INSERT INTO model_call(at, month, actor_kind, surface, outcome, sent_id) VALUES (?, ?, 'person', 'row_judge', 'ok', 1)", (self.ago(0), self.ago(0)[:7]))
        with self.assertRaises(sqlite3.IntegrityError):
            self.sql('DELETE FROM model_sent WHERE id = 1')
        self.assertEqual(self.sql('DELETE FROM model_sent WHERE id = 2'), 1)

    def test_an_answer_link_follows_the_same_floor(self):
        with closing(sqlite3.connect(self.path, isolation_level=None)) as conn:
            conn.execute('DROP TRIGGER IF EXISTS model_call_answer_new_row')   # as a restored file could hold an old link: the guard against a back-dated insert is out of the way for this one statement
            conn.execute("INSERT INTO model_call_answer(job_id, answer_id, at) VALUES ('new', 1, ?), ('old', 2, ?)", (self.ago(1), self.ago(40)))
            ml().step_two(conn)
        with self.assertRaises(sqlite3.IntegrityError):
            self.sql("DELETE FROM model_call_answer WHERE job_id = 'new'")
        self.assertEqual(self.sql("DELETE FROM model_call_answer WHERE job_id = 'old'"), 1)

    def test_pruning_deletes_only_past_the_keep_days_and_writes_an_audit_line(self):
        self.insert(self.ago(400))
        self.insert(self.ago(380))
        keep = self.insert(self.ago(100))
        with closing(open_workspace(self.path)) as conn:
            result = ml().prune(conn, 365)
            self.assertEqual(result['rows'], 2)
            lines = conn.execute("SELECT who, change, after_json FROM log WHERE change = 'model_calls_pruned'").fetchall()
            from ontology_poc_generator import audit_log
            self.assertEqual(audit_log.verify(conn)['breaks'], 0)
        self.assertEqual([r['id'] for r in self.rows()], [keep])
        self.assertEqual(len(lines), 1)
        after = json.loads(lines[0][2])
        self.assertEqual((after['rows'], after['first_id'], after['last_id']), (2, 1, 2))

    def test_pruning_never_goes_under_the_floor(self):
        row = self.insert(self.ago(36))
        recent = self.insert(self.ago(20))
        with closing(open_workspace(self.path)) as conn:
            ml().prune(conn, 1)   # asked for one day: the floor of 35 holds
        self.assertEqual([r['id'] for r in self.rows()], [recent])
        self.assertNotIn(row, [r['id'] for r in self.rows()])

    def test_pruning_with_nothing_to_remove_writes_no_line(self):
        self.insert(self.ago(3))
        with closing(open_workspace(self.path)) as conn:
            self.assertEqual(ml().prune(conn, 365)['rows'], 0)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM log WHERE change = 'model_calls_pruned'").fetchone()[0], 0)


class AnswerLink(Base):
    def test_an_ask_ties_its_calls_to_the_answer_it_served(self):
        from ontology_poc_generator import workspace_questions
        actor.set_actor(PERSON)
        inner, logged = self.gateway()

        def inner_ask(conn, gateway, user, question, *a, **kw):   # stands for the body of an ask: two model calls inside, then an answer saved as id 41
            ask_model(gateway, 'question_writer', 'v', 's', {}, sent=ml().NONE)
            ask_model(gateway, 'question_writer', 'v', 's', {}, sent=ml().NONE)
            return {'id': 41, 'status': 'answered'}
        with closing(open_workspace(self.path)) as conn, mock.patch.object(workspace_questions, '_ask', inner_ask):
            answer = workspace_questions.ask(conn, logged, PERSON, 'how many')
        self.assertEqual(answer['id'], 41)
        rows = self.rows()
        self.assertEqual({(r['job_kind'], r['job_id']) for r in rows}.__len__(), 1)
        self.assertEqual(rows[0]['job_kind'], 'answer')
        links = self.rows('SELECT * FROM model_call_answer')
        self.assertEqual([(l['job_id'], l['answer_id']) for l in links], [(rows[0]['job_id'], 41)])
        self.assertEqual(self.rows('SELECT COUNT(*) AS n FROM model_call c JOIN model_call_answer a ON a.job_id = c.job_id WHERE a.answer_id = 41')[0]['n'], 2)

    def test_a_refused_or_unkept_ask_has_calls_and_no_link(self):
        from ontology_poc_generator import workspace_questions
        actor.set_actor(PERSON)
        inner, logged = self.gateway()

        def inner_ask(conn, gateway, user, question, *a, **kw):
            ask_model(gateway, 'question_writer', 'v', 's', {}, sent=ml().NONE)
            return {'id': None, 'status': 'refused'}
        with closing(open_workspace(self.path)) as conn, mock.patch.object(workspace_questions, '_ask', inner_ask):
            workspace_questions.ask(conn, logged, PERSON, 'q', keep=False)
        self.assertEqual((len(self.rows()), self.rows('SELECT COUNT(*) AS n FROM model_call_answer')[0]['n']), (1, 0))

    def test_an_ask_inside_a_run_keeps_the_runs_job(self):
        from ontology_poc_generator import workspace_questions
        inner, logged = self.gateway()

        def inner_ask(conn, gateway, user, question, *a, **kw):
            ask_model(gateway, 'question_writer', 'v', 's', {}, sent=ml().NONE)
            return {'id': None}
        with closing(open_workspace(self.path)) as conn, mock.patch.object(workspace_questions, '_ask', inner_ask), ml().acting('run', 'run', '8', user=PERSON):
            workspace_questions.ask(conn, logged, PERSON, 'q', keep=False)
        self.assertEqual((self.rows()[0]['job_kind'], self.rows()[0]['job_id']), ('run', '8'))


class Schema(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)
        os.chmod(self.folder, 0o700)

    def objects(self, path):
        with closing(sqlite3.connect(path)) as conn:
            return conn.execute("SELECT type, name FROM sqlite_master WHERE (name LIKE 'model_%') ORDER BY type, name").fetchall()

    def test_step_two_exists_and_a_new_file_has_its_tables_and_triggers(self):
        from ontology_poc_generator import schema_version as sv
        self.assertEqual([n for n, _, _ in sv.STEPS], [1, 2])
        self.assertEqual(sv.STEPS[1][1], 'model_ledger')
        path = self.folder / 'new.sqlite'
        open_workspace(path).close()
        names = {n for _, n in self.objects(path)}
        self.assertTrue({'model_call', 'model_sent', 'model_call_answer', 'model_hold'} <= names)
        self.assertTrue(any(n.startswith('model_call_no_') for n in names))
        with closing(sqlite3.connect(path)) as conn:
            self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0], 2)

    def test_a_v1_file_is_upgraded_to_the_same_shape_with_one_audit_line(self):
        from ontology_poc_generator import schema_version as sv
        fresh, old = self.folder / 'fresh.sqlite', self.folder / 'old.sqlite'
        open_workspace(fresh).close()
        with mock.patch.object(sv, 'STEPS', sv.STEPS[:1]):
            open_workspace(old).close()   # a file as the build before this one made it
        with closing(sqlite3.connect(old, isolation_level=None)) as conn:
            for kind, name in self.objects(old):   # that build had none of these
                conn.execute(f'DROP {kind.upper()} IF EXISTS {name}')
            conn.execute('PRAGMA user_version = 1')
        self.assertEqual(self.objects(old), [])
        open_workspace(old).close()
        self.assertEqual(self.objects(old), self.objects(fresh))
        with closing(sqlite3.connect(old)) as conn:
            self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0], 2)
            lines = conn.execute("SELECT before_json, after_json FROM log WHERE change = 'schema_upgrade'").fetchall()
        self.assertEqual([(json.loads(a), json.loads(b)) for a, b in lines], [({'version': 1}, {'version': 2, 'step': 'model_ledger'})])
        self.assertTrue(any(p.name.startswith('old.sqlite.before-v1') for p in self.folder.iterdir()))

    def test_a_v2_file_is_refused_by_code_that_knows_only_step_one(self):
        from ontology_poc_generator import schema_version as sv
        from ontology_poc_generator.schema_version import SchemaTooNew
        path = self.folder / 'two.sqlite'
        open_workspace(path).close()
        with mock.patch.object(sv, 'STEPS', sv.STEPS[:1]):
            with self.assertRaises(SchemaTooNew):
                open_workspace(path)

    def test_the_triggers_are_in_the_file_so_an_old_process_cannot_write_past_them(self):
        path = self.folder / 'file.sqlite'
        open_workspace(path).close()
        with closing(sqlite3.connect(path)) as conn:
            sql = ' '.join(r[0] for r in conn.execute("SELECT sql FROM sqlite_master WHERE type = 'trigger' AND name LIKE 'model_%'"))
        self.assertIn('BEFORE UPDATE', sql)
        self.assertIn('BEFORE DELETE', sql)
        self.assertIn('-35 days', sql)


class Concurrency(Base):
    def test_eight_threads_write_one_row_each_call_without_losing_any(self):
        inner, logged = self.gateway()
        errors = []

        def work():
            try:
                actor.set_actor(PERSON)
                for _ in range(10):
                    ask_model(logged, 'row_judge', 'v', 's', {'inputs': {'c': 'v'}}, sent=ml().NONE)
            except BaseException as exc:
                errors.append(exc)
        threads = [threading.Thread(target=work) for _ in range(8)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(errors, [])
        self.assertEqual(len(self.rows()), 80)
        self.assertEqual(len(self.sent_sets()), 1)   # one set, stored once


if __name__ == '__main__':
    unittest.main()
