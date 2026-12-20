"""Every place that asks a model (the 23 call sites of agent_harness.ask_model), driven through its route or its module's entry with the ledger's off switch set, then
with the month's cap reached: the model is not asked, the answer is a 503 with `code` (model_off, model_cap) or the place's own documented refusal, never a 500 or a
502, never a 200 that saved an error, and nothing the person could see was written. The list of sites below is checked against the source: a new ask_model call with no
driver here fails `Registry`. A fake gateway stands in for the model; no key."""
import ast
import base64
import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

from ontology_poc_generator import actor, lang
from ontology_poc_generator.agent_harness import LoggedGateway
from ontology_poc_generator.model_ledger import Ledger
from ontology_poc_generator.recognition import ModelCompletion
from ontology_poc_generator.workspace_store import open_workspace
from tests.test_model_ledger import SRC

MODES = (('off', 'model_off', {'model_off': '1'}), ('cap', 'model_cap', {'model_cap_tokens': '1'}))   # (name, the code that must come back, the settings)
SETTING_KEYS = ('model_off', 'model_cap_tokens', 'model_share_pct')
DRIVEN: dict[str, str] = {}   # site -> the test that drives it
KEPT_OUT = {'model_call', 'model_sent', 'model_call_answer', 'model_hold', 'setting', 'ask_budget', 'session', 'sqlite_sequence'}   # what a block may write: its own record and the person's hourly count


def site(*keys):
    def mark(fn):
        for key in keys:
            DRIVEN[key] = fn.__qualname__
        return fn
    return mark


def put(path, **settings):
    with closing(sqlite3.connect(path, isolation_level=None)) as conn:
        for key in SETTING_KEYS:
            conn.execute('DELETE FROM setting WHERE key = ?', (key,))
        for key, value in settings.items():
            conn.execute('INSERT INTO setting(key, value) VALUES (?, ?)', (key, value))


def tables(path) -> dict:
    """Everything of the workspace the person could see: every table but the record of model calls, the settings and the hourly count."""
    with closing(sqlite3.connect(path)) as conn:
        names = [n for (n,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'") if n not in KEPT_OUT]
        return {n: conn.execute(f'SELECT * FROM "{n}"').fetchall() for n in sorted(names)}


def files(folder: Path) -> dict:
    return {p.name: p.read_bytes() for p in sorted(folder.iterdir()) if p.is_file() and not p.name.startswith(('workspace.sqlite', 'model_calls'))}


class Counting:
    """A fake model that says how often it was asked."""

    def __init__(self, reply='{}'):
        self.reply, self.calls = reply, 0

    def complete_json(self, *, system_prompt, user_prompt, **limits):
        self.calls += 1
        return ModelCompletion('fake', 'fake-model', self.reply)


class Refusals(unittest.TestCase):
    def refused(self, status, body, code, note=''):
        self.assertEqual(status, 503, (note, body))
        self.assertEqual(body.get('code'), code, (note, body))
        self.assertTrue(body.get('error'), note)


# --- the sites a module's own function answers ---------------------------------------------------------------------------------------------------------------

class Modules(Refusals):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        os.chmod(self.tmp.name, 0o700)
        self.path = Path(self.tmp.name) / 'workspace.sqlite'
        open_workspace(self.path).close()
        self.addCleanup(actor.set_actor, None)
        self.addCleanup(lang.use, 'zh')
        actor.set_actor(None)
        lang.use('en')
        self.inner = Counting()
        self.gateway = LoggedGateway(self.inner, Path(self.tmp.name) / 'model_calls.jsonl', ledger=Ledger(self.path, sign_in=False))

    def each(self, fn):
        for name, code, settings in MODES:
            put(self.path, **settings)
            with self.subTest(mode=name):
                fn(code)
                self.assertEqual(self.inner.calls, 0, 'the model was asked')

    @site('pipeline_llm.py:judge')
    def test_a_pipeline_row(self):
        from ontology_poc_generator import pipeline_llm

        def check(code):
            got = pipeline_llm.judge(self.gateway, {'kind': 'text'}, {'inputs': {'c': 'v'}})
            self.assertTrue(got['request_failed'])   # the rows after it are not tried
            self.assertEqual(got['status'], 'failed')
            self.assertNotIn('not the agreed', got['message'])
            self.assertTrue(got['message'])
        self.each(check)

    @site('pipeline_assist.py:parse_condition', 'pipeline_assist.py:parse_expression', 'pipeline_assist.py:ask_plan', 'pipeline_assist.py:explain')
    def test_the_four_assists_say_503(self):
        from ontology_poc_generator import pipeline_assist as pa
        facts = [{'name': 'a', 'type': 'text'}]

        def check(code):
            for got in (pa.parse_condition(self.gateway, 's', facts, {}, {}, {}), pa.parse_expression(self.gateway, 's', facts, []),
                        pa.ask_plan(self.gateway, 's', {'n1': facts}), pa.explain(self.gateway, [{'type': 'filter'}])):
                self.assertEqual(got.get('status'), 503, got)
                self.assertTrue(got['error'])
        self.each(check)

    @site('field_descriptions.py:draft_descriptions')
    def test_field_descriptions(self):
        from ontology_poc_generator.field_descriptions import draft_descriptions
        from tests.test_field_descriptions import BUNDLE, HANDOVER, ONTOLOGY

        def check(code):
            out = draft_descriptions(ONTOLOGY, BUNDLE, HANDOVER, self.gateway, '')
            self.assertEqual((out['types'], bool(out['error']), out.get('blocked')), ({}, True, code))
        self.each(check)

    @site('code_meanings.py:draft_meanings')
    def test_code_meanings(self):
        from ontology_poc_generator.code_meanings import draft_meanings
        profiles = [{'id': 'x.c', 'source': 'x', 'column': 'c', 'rows': 3, 'values': [{'value': '1', 'facts': {}}]}]

        def check(code):
            out = draft_meanings(profiles, self.gateway, '')
            self.assertEqual((out['columns'], bool(out['error']), out.get('blocked')), ({}, True, code))
        self.each(check)

    @site('company_documents.py:build_document_ontology', 'org_documents.py:build_org_ontology')
    def test_the_two_document_builds(self):
        from ontology_poc_generator.company_documents import build_document_ontology
        from ontology_poc_generator.org_documents import build_org_ontology
        bundle = {'decision': 'd', 'chunks': ['some text'], 'paragraphs': ['some text'], 'file': {'name': 'a.txt', 'kind': 'document', 'sha256': 'x'}}

        def check(code):
            for build in (build_document_ontology, build_org_ontology):
                out = build(bundle, self.gateway)
                found = [e for a in out['attempts'] for e in a['errors'] if e['code'] == 'model_blocked']
                self.assertTrue(found, (build.__name__, out))
                self.assertEqual(found[0].get('blocked'), code)
        self.each(check)

    @site('published_functions.py:_ask_rows')
    def test_a_published_functions_model_block(self):
        from ontology_poc_generator import published_functions as pf

        def check(code):
            answers, calls, why = pf._ask_rows(None, None, self.gateway, {'prompt': 'say $a'}, ['a'], [['v']], budget=False)
            self.assertEqual(answers, [None])
            self.assertTrue(why)   # the run fails with the block's own sentence
        self.each(check)


# --- the sites a route of the older screen answers -----------------------------------------------------------------------------------------------------------

class OlderScreen(Refusals):
    def run_server(self, model, **built):
        from tests.test_ontology_server import OntologyServerTests
        ctx = OntologyServerTests().server(gateway=model)
        self.base, self.out = ctx.__enter__()
        self.addCleanup(ctx.__exit__, None, None, None)
        self.addCleanup(actor.set_actor, None)

    def blocked(self, route, payload, run_name, before=None):
        from tests.test_ontology_ask_server import call
        asked = self.model.calls if hasattr(self.model, 'calls') else len(self.model.requests)
        for name, code, settings in MODES:
            put(self.out / 'workspace.sqlite', **settings)
            seen = files(self.out), tables(self.out / 'workspace.sqlite')
            with self.subTest(mode=name, route=route):
                status, body = call(self.base, route, payload)
                self.refused(status, body, code, route)
                self.assertEqual((files(self.out), tables(self.out / 'workspace.sqlite')), seen, 'something was written')
                self.assertEqual(self.model.calls if hasattr(self.model, 'calls') else len(self.model.requests), asked, 'the model was asked')

    @site('ontology_questions.py:ask_questions')
    def test_the_older_screens_ask_keeps_what_it_had(self):
        from tests.test_ontology_ask_server import QuestionModel, call
        from tests.test_ontology_server import CSV

        class Model(QuestionModel):
            requests = []

            def complete_json(self, **kw):
                self.requests.append(kw)
                return super().complete_json(**kw)
        self.model = Model()
        self.model.requests = []
        self.run_server(self.model)
        status, run = call(self.base, '/api/ontology/build', {'filename': 'orders.csv', 'content_base64': base64.b64encode(CSV).decode()})
        self.assertEqual(status, 200)
        self.assertEqual(call(self.base, '/api/ontology/ask', {'saved_as': run['saved_as']})[0], 200)   # earlier good answers, now in the saved run
        kept = json.loads((self.out / run['saved_as']).read_text(encoding='utf-8'))['evaluation']['questions']
        self.assertTrue(kept['items'] and not kept['error'])
        self.blocked('/api/ontology/ask', {'saved_as': run['saved_as']}, run['saved_as'])
        self.blocked('/api/ontology/ask', {'saved_as': run['saved_as'], 'question': '哪个客户订单最多？'}, run['saved_as'])
        self.assertEqual(json.loads((self.out / run['saved_as']).read_text(encoding='utf-8'))['evaluation']['questions'], kept)

    @site('name_variants.py:propose_name_variants')
    def test_the_variants_route(self):
        from tests.test_name_variants_server import Model, ROWS
        from tests.test_ontology_ask_server import call
        self.model = Model()
        self.model.requests = []
        original = self.model.complete_json

        def counted(**kw):
            self.model.requests.append(kw)
            return original(**kw)
        self.model.complete_json = counted
        self.run_server(self.model)
        _, run = call(self.base, '/api/ontology/build', {'filename': '客户.csv', 'content_base64': base64.b64encode(ROWS).decode()})
        self.blocked('/api/ontology/variants', {'saved_as': run['saved_as']}, run['saved_as'])
        self.assertNotIn('variants', json.loads((self.out / run['saved_as']).read_text(encoding='utf-8'))['evaluation'])

    @site('public_ontology.py:auto_build_ontology')
    def test_a_build_is_refused_and_saves_no_run(self):
        from tests.test_ontology_ask_server import QuestionModel, call
        from tests.test_ontology_server import CSV
        self.model = QuestionModel()
        self.model.calls = 0
        self.run_server(self.model)
        original = self.model.complete_json

        def counted(**kw):
            self.model.calls += 1
            return original(**kw)
        self.model.complete_json = counted
        with closing(open_workspace(self.out / 'workspace.sqlite')):
            pass
        for name, code, settings in MODES:
            put(self.out / 'workspace.sqlite', **settings)
            seen = files(self.out)
            status, body = call(self.base, '/api/ontology/build', {'filename': 'orders.csv', 'content_base64': base64.b64encode(CSV).decode()})
            self.refused(status, body, code, name)
            self.assertEqual((files(self.out), self.model.calls), (seen, 0))

    def test_a_build_job_keeps_the_code_of_its_refusal(self):   # the same site as the build above, started as a job (polled)
        from tests.test_ontology_ask_server import QuestionModel, call
        from tests.test_ontology_jobs import wait
        from tests.test_ontology_server import CSV
        self.model = QuestionModel()
        self.model.calls = 0
        self.run_server(self.model)
        original = self.model.complete_json

        def counted(**kw):
            self.model.calls += 1
            return original(**kw)
        self.model.complete_json = counted
        with closing(open_workspace(self.out / 'workspace.sqlite')):
            pass
        for name, code, settings in MODES:
            put(self.out / 'workspace.sqlite', **settings)
            status, started = call(self.base, '/api/ontology/jobs', {'filename': 'orders.csv', 'content_base64': base64.b64encode(CSV).decode()})
            self.assertEqual(status, 202, name)
            job = wait(self.base, started['job_id'])
            self.assertEqual((job['state'], job.get('code')), ('failed', code), (name, job))
            self.assertTrue(job.get('error'), name)
            self.assertEqual(self.model.calls, 0)

    def test_a_build_job_keeps_its_code_on_disk_so_a_restart_still_says_which_block(self):
        from tests.test_ontology_ask_server import QuestionModel, call
        from tests.test_ontology_jobs import wait
        from tests.test_ontology_server import CSV
        self.model = QuestionModel()
        self.run_server(self.model)
        with closing(open_workspace(self.out / 'workspace.sqlite')):
            pass
        name, code, settings = MODES[0]
        put(self.out / 'workspace.sqlite', **settings)
        status, started = call(self.base, '/api/ontology/jobs', {'filename': 'orders.csv', 'content_base64': base64.b64encode(CSV).decode()})
        self.assertEqual(status, 202, name)
        job = wait(self.base, started['job_id'])
        self.assertEqual((job['state'], job.get('code')), ('failed', code), job)
        kept = json.loads((self.out / 'jobs' / f'{started["job_id"]}.json').read_text(encoding='utf-8'))
        self.assertEqual(kept.get('code'), code)   # the file a restarted service reads the job from
        from ontology_poc_generator import ontology_server
        import threading
        again = ontology_server.make_server(port=0, gateway=self.model, output_dir=self.out, no_auth=True)   # a service started afresh over the same folder
        thread = threading.Thread(target=lambda: again.serve_forever(poll_interval=0.01), daemon=True)
        thread.start()
        try:
            from urllib.request import urlopen
            with urlopen(f'http://127.0.0.1:{again.server_port}/api/ontology/jobs/{started["job_id"]}', timeout=30) as response:
                reread = json.load(response)
        finally:
            again.shutdown()
            again.server_close()
            thread.join()
        self.assertEqual((reread['state'], reread.get('code')), ('failed', code))

    @site('field_descriptions.py:draft_descriptions_route')
    def test_the_field_form_route(self):
        from tests.test_field_descriptions import DescribeModel
        from tests.test_ontology_ask_server import call
        from tests.test_ontology_server import CSV
        self.model = DescribeModel()
        self.model.requests = []
        original = self.model.complete_json

        def counted(**kw):
            self.model.requests.append(kw)
            return original(**kw)
        self.model.complete_json = counted
        self.run_server(self.model)
        _, run = call(self.base, '/api/ontology/build', {'filename': 'orders.csv', 'content_base64': base64.b64encode(CSV).decode()})
        self.blocked('/api/ontology/form/draft', {'saved_as': run['saved_as']}, run['saved_as'])

    @site('code_meanings.py:draft_meanings_route')
    def test_the_code_meanings_route(self):
        from tests.test_code_meanings import ServerCodeMeaningsTests
        helper = ServerCodeMeaningsTests()
        helper.setUp()
        self.addCleanup(helper.doCleanups)
        self.base, self.out, self.model = helper.base, helper.out, helper.model
        self.model.requests = getattr(self.model, 'requests', [])
        self.blocked('/api/ontology/code-meanings/draft', {'saved_as': helper.run['saved_as']}, helper.run['saved_as'])


# --- the sites a route of the team's workspace answers -------------------------------------------------------------------------------------------------------

from tests.test_ask_in_steps import CHAIN, MOTOR_CUSTOMERS, PlanModel, StepsCase   # noqa: E402
from tests.test_memory_items import DESK, MemoryCase, MemoryModel   # noqa: E402
from tests.test_replan_each import REVIEWED   # noqa: E402


class Asks(Refusals, StepsCase):
    def ask(self, client, **more):
        return client.post('/api/workspace/ask', {'question': '电机类产品的客户的订单的售后工单有多少？', 'writes': 'steps', **more})

    @site('ask_steps.py:_answer')
    def test_the_question_writer(self):
        model = PlanModel(CHAIN)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            for name, code, settings in MODES:
                put(out / 'workspace.sqlite', **settings)
                seen = tables(out / 'workspace.sqlite')
                status, body = self.ask(team['ann'])
                self.refused(status, body, code, name)
                self.assertEqual((model.requests, tables(out / 'workspace.sqlite')), ([], seen))

    @site('workspace_questions.py:_answered_in_text')
    def test_the_question_written_as_query_text(self):
        model = PlanModel(CHAIN)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            for name, code, settings in MODES:
                put(out / 'workspace.sqlite', **settings)
                seen = tables(out / 'workspace.sqlite')
                status, body = team['ann'].post('/api/workspace/ask', {'question': '订单有多少？', 'writes': 'query'})
                self.refused(status, body, code, name)
                self.assertEqual((model.requests, tables(out / 'workspace.sqlite')), ([], seen))

    @site('ask_steps.py:look')
    def test_the_look_at_a_plan_after_a_step(self):
        for name, code, settings in MODES:
            reviewed = PlanModel(REVIEWED)
            with self.subTest(mode=name), self.service(gateway=reviewed) as (base, out):
                team = self.planted_team(base)
                original = reviewed.complete_json

                def once(**kw):
                    done = original(**kw)
                    put(out / 'workspace.sqlite', **settings)   # the switch is turned while the first call is answered
                    return done
                reviewed.complete_json = once
                status, body = team['ann'].post('/api/workspace/ask', {'question': '电机类产品的客户的订单的售后工单有多少？', 'writes': 'steps', 'review': 'steps'})
                self.assertEqual((status, len(reviewed.requests), body['status']), (200, 1, 'answered'), body)   # the plan stands as it was; the look was blocked, not a 500
                self.assertIn('blocked', {r[0] for r in sqlite3.connect(out / 'workspace.sqlite').execute("SELECT substr(outcome, 1, 7) FROM model_call")})

    @site('ask_steps.py:replan')
    def test_the_replan_after_an_empty_step(self):
        empty = {'reasoning': 'r', 'steps': [{'purpose': '电机', 'query': "SELECT LIST p FROM (p:产品) WHERE p.品类 = '电机' AND p.单价 > 99999999"}, {'purpose': '客户', 'query': MOTOR_CUSTOMERS}]}
        for name, code, settings in MODES:
            model = PlanModel(empty)
            with self.subTest(mode=name), self.service(gateway=model) as (base, out):
                team = self.planted_team(base)
                original = model.complete_json

                def once(**kw):
                    done = original(**kw)
                    put(out / 'workspace.sqlite', **settings)
                    return done
                model.complete_json = once
                status, body = self.ask(team['ann'])
                self.assertEqual((status, len(model.requests), body['status']), (200, 1, 'stopped'), body)


class Memory(Refusals, MemoryCase):
    @site('memory_items.py:propose')
    def test_a_memory_proposal(self):
        model = MemoryModel(CHAIN, {'items': [DESK]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            thread, answer = self.asked(team['ann'])
            asked = len(model.requests)
            for name, code, settings in MODES:
                put(out / 'workspace.sqlite', **settings)
                seen = tables(out / 'workspace.sqlite')
                status, body = team['ann'].post('/api/workspace/memory/propose', {'thread': thread})
                self.refused(status, body, code, name)
                self.assertEqual((len(model.requests), tables(out / 'workspace.sqlite')), (asked, seen))


from tests.test_board_chat import ANSWER, ChatModel, QUESTION as BOARD_QUESTION, PROPOSE   # noqa: E402
from tests.test_board_drafter import DRAFT, SENTENCE   # noqa: E402
from tests.test_explorer import UseLayerCase   # noqa: E402


class Boards(Refusals, UseLayerCase):
    @site('board_drafter.py:draft', 'board_chat.py:propose', 'object_type_suggest.py:suggest_types')
    def test_the_board_drafter_the_board_chat_and_the_type_suggestion(self):
        model = ChatModel(ANSWER)
        with self.service(gateway=model) as (base, out):
            team = self.team(base)
            self.world(team)
            ann = team['ann']
            status, answer = ann.post('/api/workspace/ask', {'question': BOARD_QUESTION, 'writes': 'query'})
            self.assertEqual(status, 200, answer)
            state = ann.post('/api/workspace/dashboards/chat/start', {'question_id': answer['id']})[1]
            asked = len(model.requests)
            routes = ((DRAFT, {'sentence': SENTENCE}), (PROPOSE, {'spec': state['spec'], 'title': state['title'], 'marked': state['marked'], 'message': '加一块'}),
                      ('/api/workspace/types/suggest', {'datasets': ['订单'], 'purpose': '订单的金额'}))
            for name, code, settings in MODES:
                put(out / 'workspace.sqlite', **settings)
                seen = tables(out / 'workspace.sqlite')
                for path, body in routes:
                    status, got = ann.post(path, body)
                    self.refused(status, got, code, f'{name} {path}')
                self.assertEqual((len(model.requests), tables(out / 'workspace.sqlite')), (asked, seen))


from tests.test_case_drafter import Case as CaseWorld   # noqa: E402
from tests.test_rule_items import STATES   # noqa: E402


class Drafters(Refusals, CaseWorld):
    @site('rule_drafter.py:draft', 'case_drafter.py:draft')
    def test_the_rule_drafter_and_the_case_drafter(self):
        model = self.begin()
        for name, code, settings in MODES:
            put(self.out / 'workspace.sqlite', **settings)
            seen = tables(self.out / 'workspace.sqlite')
            asked = len(model.requests) if hasattr(model, 'requests') else 0
            for path, body in (('/api/workspace/rule-items/draft', {'document': self.doc['id'], 'clauses': ['R1.1'], 'vocabulary': 'term', 'states': STATES}),
                               ('/api/workspace/case-sets/draft', {'document': self.doc['id'], 'records': 'executed-records', 'clauses': ['R1.1']})):
                status, got = self.ann.post(path, body)
                self.refused(status, got, code, f'{name} {path}')
            self.assertEqual((len(model.requests) if hasattr(model, 'requests') else 0, tables(self.out / 'workspace.sqlite')), (asked, seen))


# --- the list of sites ----------------------------------------------------------------------------------------------------------------------------------------

def sites_in_source() -> set[str]:
    found = set()
    for path in sorted(SRC.glob('*.py')):
        tree = ast.parse(path.read_text())
        parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and ((isinstance(node.func, ast.Name) and node.func.id == 'ask_model') or (isinstance(node.func, ast.Attribute) and node.func.attr == 'ask_model')):
                outer = node
                while outer in parents and not isinstance(outer, ast.FunctionDef):
                    outer = parents[outer]
                found.add(f'{path.name}:{outer.name}')
    return found


class Registry(unittest.TestCase):
    EXTRA = {'field_descriptions.py:draft_descriptions_route', 'code_meanings.py:draft_meanings_route'}   # the older screen's routes that reach two of the sites, driven as well

    def test_every_ask_model_site_has_a_driver_and_every_driver_a_site(self):
        in_source = sites_in_source()
        self.assertEqual(len(in_source), 23, sorted(in_source))
        self.assertEqual(sorted(in_source - set(DRIVEN)), [], 'a site with no driver in this file')
        self.assertEqual(sorted(set(DRIVEN) - in_source - self.EXTRA), [], 'a driver for a site that is gone')


if __name__ == '__main__':
    unittest.main()
