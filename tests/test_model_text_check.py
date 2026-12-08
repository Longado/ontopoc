"""Check D-1 fires: a sentence the model wrote, marked at the door (agent_harness.ask_model), fails an exit that has not
said it may show model text; an allowed key, a dict labelled as the model's, and words the model was sent pass."""
import json
import tempfile
import threading
import unittest
import unittest.mock
from http.client import HTTPException
from pathlib import Path
from urllib.request import Request, urlopen

import tests  # noqa: F401  the package turns the check on (tests/__init__.py), also when this file runs alone
from ontology_poc_generator import mcp_server, model_text, ontology_server
from ontology_poc_generator.agent_harness import ask_model
from ontology_poc_generator.recognition import ModelCompletion

SAID = '这句话是模型自己写的，没有经过任何代码核对'
GIVEN = '这是一句发给模型的原话，它只是照着抄回来'


class Gateway:
    def __init__(self, reply=None):
        self.reply = reply or {'reasoning': SAID, 'echo': GIVEN}

    def complete_json(self, *, system_prompt, user_prompt, timeout_seconds=None):
        return ModelCompletion(provider='fake', model='fake', content=json.dumps(self.reply, ensure_ascii=False))


@unittest.skipUnless(model_text._MODE == '1', 'the check raises only under tests (ONTOPOC_MODEL_TEXT_CHECK=1)')
class ModelTextCheckTests(unittest.TestCase):
    def setUp(self):
        self.leaks = len(model_text.LEAKS)
        ask_model(Gateway(), 'question_writer', 'v0', 'system', {'asked': GIVEN})

    def tearDown(self):
        del model_text.LEAKS[self.leaks:]   # the leaks made here on purpose are not the suite's
        model_text.reset()

    def test_a_fake_route_that_echoes_model_text_fails_over_http(self):
        with tempfile.TemporaryDirectory() as out:
            server = ontology_server.make_server(port=0, gateway=None, output_dir=Path(out), no_auth=True)
            base_handler = server.RequestHandlerClass

            class Echo(base_handler):
                def do_GET(self):
                    if self.path == '/api/fake/echo':
                        self.reply(200, {'answer': f'答案是：{SAID}'})
                        return
                    super().do_GET()

            server.RequestHandlerClass = Echo
            server.handle_error = lambda *_: None   # the raise is the point: no traceback on the console
            threading.Thread(target=lambda: server.serve_forever(poll_interval=0.01), daemon=True).start()
            try:
                with self.assertRaises((HTTPException, OSError)):   # the reply never goes out
                    urlopen(Request(f'http://127.0.0.1:{server.server_port}/api/fake/echo'), timeout=10).read()
            finally:
                server.shutdown()
                server.server_close()
        self.assertTrue(any('GET /api/fake/echo key answer' in leak for leak in model_text.LEAKS[self.leaks:]), model_text.LEAKS[self.leaks:])

    def test_a_zip_download_is_checked_member_by_member(self):
        with tempfile.TemporaryDirectory() as out:
            server = ontology_server.make_server(port=0, gateway=None, output_dir=Path(out), no_auth=True)

            class Zipped(server.RequestHandlerClass):
                def do_GET(self):
                    if self.path == '/api/fake/zip':
                        self.reply_files({'brief.md': f'# 需求\n\n{SAID}\n'}, {}, 'run.json', 'brief')
                        return
                    super().do_GET()

            server.RequestHandlerClass = Zipped
            server.handle_error = lambda *_: None
            threading.Thread(target=lambda: server.serve_forever(poll_interval=0.01), daemon=True).start()
            try:
                with self.assertRaises((HTTPException, OSError)):
                    urlopen(Request(f'http://127.0.0.1:{server.server_port}/api/fake/zip'), timeout=10).read()
            finally:
                server.shutdown()
                server.server_close()
        self.assertTrue(any('GET /api/fake/zip key brief.md' in leak for leak in model_text.LEAKS[self.leaks:]), model_text.LEAKS[self.leaks:])

    def test_a_csv_or_excel_download_is_read_cell_by_cell_and_only_a_drafted_header_labels_it(self):
        """A cell is a cell: in a CSV the words run into the comma before them, in an .xlsx into the tag (the first-hour walk's leak went out as a CSV)."""
        said = 'Start edge in Standby enters Priming'   # 6 words: one run, found only when the cell is read on its own
        ask_model(Gateway(reply={'reasoning': said}), 'question_writer', 'v0', 'system', {'asked': 'cases'})
        csv_body = f'id,purpose\nC1,{said}\n'.encode('utf-8-sig')
        from openpyxl import Workbook
        import io
        book = Workbook()
        book.active.append(['id', 'purpose'])
        book.active.append(['C1', said])
        packed = io.BytesIO()
        book.save(packed)
        for kind, body in (('text/csv; charset=utf-8', csv_body), ('application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', packed.getvalue())):
            with self.subTest(kind=kind):
                with self.assertRaises(model_text.ModelTextLeak):
                    model_text.check('http', 'GET /api/workspace/datasets/cases', model_text.file_payload(kind, body))
                model_text.check('http', 'GET /api/workspace/datasets/cases', model_text.file_payload(kind, body, {model_text.DRAFTED_HEADER: 'case_drafter:v1:m'}))

    def test_an_export_into_a_lab_template_is_cleared_only_in_the_cells_its_provenance_sheet_says_the_drafter_wrote(self):
        """Review of W3: the template export (case_template) holds the lab's own cells beside the model's. With the drafted header, only the cells its
        provenance sheet labels as the drafter's, and OntoPoc's note and provenance sheets, are cleared; a template cell, a header and a cell code wrote are
        checked. No route allows the export's sheets as a whole."""
        said = 'Start edge in Standby enters Priming'
        ask_model(Gateway(reply={'reasoning': said}), 'question_writer', 'v0', 'system', {'asked': 'cases'})
        from openpyxl import Workbook
        import io
        where, kind = 'GET /api/workspace/case-sets/export', 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        drafted = {model_text.DRAFTED_HEADER: 'case_drafter:v2:m', model_text.MODEL_WRITTEN_HEADER: '%5B%22Title%22%5D'}   # #196: the columns named, URL-quoted JSON

        def body(at):
            book = Workbook()
            cases = book.active
            cases.title = 'Test cases'
            cases.append(['Case ID', 'Title'])
            cases.append(['AI-001', 'x'])
            book.create_sheet('OntoPoc note').append(['Drafted', 'x'])
            provenance = book.create_sheet('OntoPoc provenance')
            provenance.append(['Sheet', 'Cell', 'Case', 'Column', 'Provenance', 'Detail'])
            provenance.append(['Test cases', 'A2', 'AI-001', 'Case ID', 'code', ''])
            provenance.append(['Test cases', 'B2', 'AI-001', 'Title', 'drafted', ''])
            book[at[0]][at[1]] = said
            packed = io.BytesIO()
            book.save(packed)
            return packed.getvalue()

        for key in ('xl/sharedStrings.xml', 'xl/worksheets/sheet1.xml'):
            self.assertFalse(model_text.allowed('http', where, key), key)
        for at in (('Test cases', 'B2'), ('OntoPoc note', 'B1'), ('OntoPoc provenance', 'F3')):
            model_text.check('http', where, model_text.file_payload(kind, body(at), drafted))
        for at in (('Test cases', 'A1'), ('Test cases', 'A2'), ('Test cases', 'C5')):
            with self.subTest(at=at), self.assertRaises(model_text.ModelTextLeak):
                model_text.check('http', where, model_text.file_payload(kind, body(at), drafted))
        with self.assertRaises(model_text.ModelTextLeak):
            model_text.check('http', where, model_text.file_payload(kind, body(('Test cases', 'B2'))))   # no header: nothing is cleared
        with self.assertRaises(model_text.ModelTextLeak):   # a drafter cell in a column X-OntoPoc-Model-Written-Columns does not name is checked too
            model_text.check('http', where, model_text.file_payload(kind, body(('Test cases', 'B2')), {model_text.DRAFTED_HEADER: 'case_drafter:v2:m'}))

    def test_a_turns_outcome_written_later_is_checked(self):
        from ontology_poc_generator import assistant_history, workspace_store
        with tempfile.TemporaryDirectory() as out:
            conn = workspace_store.open_workspace(Path(out) / 'workspace.sqlite')
            try:
                turn = assistant_history.record(conn, None, 'pipeline', '起草一条管道', [], {'kind': 'pipeline'})
                with self.assertRaises(model_text.ModelTextLeak):
                    assistant_history.mark(conn, None, turn['id'], {'state': 'saved', 'name': SAID})
            finally:
                conn.close()

    def test_an_mcp_tool_that_echoes_model_text_fails(self):
        tool = {'name': 'fake_echo', 'description': '', 'inputSchema': {'type': 'object', 'properties': {}, 'required': []}, 'annotations': {},
                'fn': lambda s, a: {'text': SAID}}
        with unittest.mock.patch.object(mcp_server, 'TOOLS', [tool]):
            with self.assertRaises(model_text.ModelTextLeak):
                mcp_server.handle({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': 'fake_echo', 'arguments': {}}}, None)

    def test_an_allowed_key_a_labelled_dict_and_words_the_model_was_sent_pass(self):
        model_text.check('http', 'POST /api/workspace/ask', {'reasoning': SAID})
        model_text.check('http', 'POST /api/fake/echo', {'reason': SAID, 'reason_from_model': True})
        model_text.check('http', 'POST /api/fake/echo', {'answer': GIVEN})
        with self.assertRaises(model_text.ModelTextLeak):
            model_text.check('http', 'POST /api/workspace/ask', {'reason': SAID})   # the route is allowed some keys, not this one
        with self.assertRaises(model_text.ModelTextLeak):
            model_text.check('record', 'notice', {'text': SAID})

    def test_a_sentence_cut_rejoined_or_partly_copied_is_still_caught(self):
        long = '订单表里没有按周分组需要的字段，所以这个问题现在回答不了。另外金额要按含税算。'
        ask_model(Gateway(reply={'reasoning': long}), 'question_writer', 'v0', 'system', {'asked': '每周的订单'})
        for shown in ('订单表里没有按周分组需要的字段，所以这个问题', long[:15], '原因：' + long.replace('。', ' ')[:30], '订单表里没有按周分组需要的字段 ， 所以'):
            with self.subTest(shown=shown), self.assertRaises(model_text.ModelTextLeak):
                model_text.check('record', 'notice', {'text': shown})
        model_text.check('record', 'notice', {'text': '订单表里没有'})   # shorter than a run: not the model's sentence

    def test_forwarding_to_the_next_model_call_keeps_the_mark_and_only_a_person_typing_takes_it_off(self):
        ask_model(Gateway(), 'question_writer', 'v1', 'system', {'ontology': {'relations': [{'meaning': SAID}]}})   # the product sends it on
        with self.assertRaises(model_text.ModelTextLeak):
            model_text.check('record', 'notice', {'text': SAID})
        model_text.typed({'question': f'为什么{SAID}？', 'spec': {'note': GIVEN}})
        model_text.check('record', 'notice', {'text': SAID})   # a person typed it: theirs too

    def test_a_label_clears_only_the_keys_it_names(self):
        model_text.check('http', 'POST /api/fake/echo', {'reason': SAID, 'reason_from_model': True, 'steps': [{'text': SAID}]})
        model_text.check('http', 'POST /api/fake/echo', {'said': SAID, 'quotes_model': True})
        model_text.check('http', 'POST /api/fake/echo', {'ask': SAID, 'facts': [SAID], 'from_model': True})
        for payload in ({'reason': 'x', 'reason_from_model': True, 'answer': {'text': SAID}},
                        {'reason_from_model': True, 'refusal': {'said': SAID}},
                        {'quotes_model': True, 'draft': {'note': SAID}},
                        {'from_model': True, 'target': {'ask': SAID}}):
            with self.subTest(payload=payload), self.assertRaises(model_text.ModelTextLeak):
                model_text.check('http', 'POST /api/fake/echo', payload)

    def test_unspaced_chinese_joined_by_a_full_stop_is_prose_not_a_dotted_name(self):
        said = '按周分组不支持.请改为按月分组后再问一次'
        ask_model(Gateway(reply={'reasoning': said}), 'question_writer', 'v0', 'system', {'asked': '每周的订单'})
        for shown in (said, '原因：' + said):
            with self.subTest(shown=shown), self.assertRaises(model_text.ModelTextLeak):
                model_text.check('record', 'notice', {'text': shown})
        self.assertFalse(model_text._prose('order.status=cancelled'))   # a dotted name without CJK is still a name

    def test_only_a_top_level_free_text_field_of_a_request_takes_the_mark_off(self):
        for payload in ({'spec': {'text': SAID}}, {'card': {'steps': [{'message': SAID}]}}, {'items': [{'asked': SAID}]}, {'question': [SAID]}):
            model_text.typed(payload)   # nested, or not a string: forwarded data, not words a person typed
            with self.subTest(payload=payload), self.assertRaises(model_text.ModelTextLeak):
                model_text.check('record', 'notice', {'text': SAID})
        model_text.typed({'text': f'我想问：{SAID}'})
        model_text.check('record', 'notice', {'text': SAID})   # typed at the top of the request: theirs

    def test_the_mcp_run_readers_show_the_draft_ontology_as_the_http_run_routes_do(self):
        types = [{'key': k, 'label': label, 'rationale': SAID, 'populated_from': [{'source': 'orders', 'identity': {'id': col}}], 'attributes': []}
                 for k, label, col in (('order', '订单', '订单号'), ('customer', '客户', '客户编号'))]
        run = {'saved_as': 'r.json', 'ontology': {'object_types': types, 'relations': [{'key': 'oc', 'from': 'order', 'to': 'customer', 'label': '属于', 'meaning': SAID, 'source': 'orders'}]},
               'evaluation': {}}

        class Service:
            def run(self, saved_as):
                return run
        model_text.check('http', 'GET /api/ontology/runs/r.json', {'ontology': run['ontology']})   # the HTTP run route shows them as the model's draft
        for tool, key in (('list_objects', 'objects[0].definition'), ('list_relations', 'relations[0].meaning')):
            with self.subTest(tool=tool):
                reply = mcp_server.handle({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': tool, 'arguments': {'saved_as': 'r.json'}}}, Service())
                self.assertFalse(reply['result']['isError'], reply)
                self.assertIn(('mcp', tool, key), model_text.SEEN_ALLOWED)

    def test_every_allowance_says_why(self):
        for exit, where, key, reason in model_text.ALLOWED:
            self.assertIn(exit, ('http', 'mcp', 'record'))
            self.assertTrue(reason.strip(), (exit, where, key))


if __name__ == '__main__':
    unittest.main()
