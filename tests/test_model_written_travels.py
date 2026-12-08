"""Check D-1, model provenance travels with the data: a dataset version, or a column of one, that holds what a model wrote carries a mark its producer set
(the case drafter: the version's origin; an LLM step of a pipeline: column_mark 'ai'), and what is made from it inherits the mark by column: a pipeline's
preview and output, an object type's objects, a person's edited re-upload. Every route and download that serves those cells says so: the column carries
model_written in the JSON, a download carries X-OntoPoc-Drafted-By-Model and AI-drafted in its file name, and the page shows a note.

The re-upload rule: a new version a person uploads over a version with model-written columns keeps the mark on every column it still has, whatever was edited,
with "edited by <person>" beside it: code cannot tell how much of an edited cell is still the model's. The mark comes off only when the person who uploaded the
version says the words are their own (POST /api/workspace/datasets/own), which the log keeps.

The fake models here are invented: they prove the mechanics only."""
import csv
import io
import json
import sqlite3
import unittest
from urllib.error import HTTPError
from urllib.parse import quote, unquote
from urllib.request import Request, urlopen

import tests  # noqa: F401  the package turns the check on (tests/__init__.py)
from ontology_poc_generator import model_text
from tests.test_case_drafter import R11_NEGATIVE, R11_POSITIVE, Case
from tests.test_pipeline_llm import PIPELINES, RowModel, TicketWalkTests
from tests.test_rule_items import part
from tests.test_two_person import SigningTestCase

SAID = 'The customer wants someone to call them back about this ticket before Friday'   # what the fake model writes for every row: prose, in no request


def load_tests(loader, standard, pattern):   # the classes lent below keep their own tests where they are defined
    suite = loader.suiteClass()
    for case in (ObjectsAllowanceTests, LlmTextStepTests, DraftedCasesTravelTests):
        suite.addTests(loader.loadTestsFromTestCase(case))
    return suite


def download(client, base, path):
    """(status, headers, bytes) of a file download, as the page's link gets it."""
    request = Request(base + path, headers={'Cookie': f'{client.cookie_name}={client.cookie}', 'Accept-Language': 'en'})
    try:
        with urlopen(request, timeout=30) as response:
            return response.status, response.headers, response.read()
    except HTTPError as exc:
        return exc.code, exc.headers, exc.read()


def marked(columns) -> list[str]:
    return [c['name'] for c in columns if c.get('model_written') is True]


class ObjectsAllowanceTests(unittest.TestCase):
    def setUp(self):
        self.leaks = len(model_text.LEAKS)
        model_text.reset()

    def tearDown(self):
        del model_text.LEAKS[self.leaks:]   # the leaks made here on purpose are not the suite's
        model_text.reset()

    def test_a_table_is_labelled_by_column_and_a_download_by_the_columns_its_header_names(self):
        model_text.note({'answer': SAID})
        model_text.check('http', 'GET /api/x', {'columns': [{'name': 'n'}, {'name': 'say', 'model_written': True}], 'rows': [['1', SAID]]})
        model_text.check('http', 'GET /api/x', {'preview': {'columns': ['n', 'say'], 'rows': [['1', SAID]], 'model_written': ['say']}})
        for wrong in ({'columns': [{'name': 'n', 'model_written': True}, {'name': 'say'}], 'rows': [['1', SAID]]},   # the mark is on another column
                      {'columns': ['n', 'say'], 'rows': [['1', SAID]], 'model_written': ['n']},
                      {'columns': ['n', 'say'], 'rows': [['1', SAID]], 'model_written': True}):   # a dataset-wide true does not clear a table's cells
            with self.subTest(wrong=wrong), self.assertRaises(model_text.ModelTextLeak):
                model_text.check('http', 'GET /api/x', wrong)
        body = f'n,say\n1,{SAID}\n'.encode('utf-8-sig')
        model_text.check('http', 'GET /api/x', model_text.file_payload('text/csv; charset=utf-8', body, {model_text.MODEL_WRITTEN_HEADER: quote(json.dumps(['say']))}))
        for headers in ({model_text.MODEL_WRITTEN_HEADER: quote(json.dumps(['n']))}, {}):
            with self.subTest(headers=headers), self.assertRaises(model_text.ModelTextLeak):
                model_text.check('http', 'GET /api/x', model_text.file_payload('text/csv; charset=utf-8', body, headers))

    def test_the_objects_route_and_the_explorer_no_longer_let_every_cell_through(self):
        """The objects route passed model text in any cell (rows[i][j] allowed wholesale): a type over drafted cases went out unlabelled and the check
        said nothing. Each cell now needs its column to say model_written."""
        for where in ('GET /api/workspace/types/case/objects', 'POST /api/workspace/explore/table'):
            self.assertFalse(model_text.allowed('http', where, 'rows[0][1]'), where)


class LlmTextStepTests(SigningTestCase):
    """Hole 1: an LLM step that writes text. Its trial, the preview, a run, the dataset it writes and that dataset's downloads all hold the model's words."""
    team, make, go = TicketWalkTests.team, TicketWalkTests.make, TicketWalkTests.go

    SPEC = {'steps': [{'id': 't', 'type': 'input', 'dataset': '售后工单'},
                      {'id': 'c', 'type': 'llm', 'from': 't', 'model': 'test-model', 'name': '跟进', 'template': 'empty', 'prompt': '这张工单要怎么跟进：$问题描述', 'output': 'text'},
                      {'id': 'out', 'type': 'output', 'from': 'c', 'name': '工单跟进', 'key': {'columns': ['工单号']}}]}

    def test_an_llm_text_step_is_labelled_in_its_trial_preview_output_and_downloads(self):
        model = RowModel(answer=lambda text: SAID)
        with self.service(gateway=model) as (base, out):
            ann = self.team(base)['ann']
            self.make(ann, self.SPEC, '跟进')
            status, trial = ann.post(f'{PIPELINES}/llm/trial', {'id': '跟进', 'step': 'c', 'mode': 'sample', 'n': 3, 'seed': 7})
            self.assertEqual(status, 200, trial)
            self.assertTrue(all(t['model_written'] is True for t in trial['trials']), trial['trials'][0])
            for node in ('c', 'out'):
                status, shown = ann.post(f'{PIPELINES}/preview', {'id': '跟进', 'node': node})
                self.assertEqual(status, 200, (node, shown))
                self.assertEqual(marked(shown['columns']), ['跟进', '跟进_错误'], node)
            self.assertEqual(self.go(ann, '跟进')['status'], 'success')
            status, review = ann.post(f'{PIPELINES}/review', {'id': '跟进'})
            self.assertEqual(status, 200, review)
            status, detail = ann.get('/api/workspace/datasets/' + quote('工单跟进'))
            self.assertEqual(status, 200, detail)
            self.assertEqual(marked(detail['columns']), ['跟进', '跟进_错误'])
            self.assertIs(detail['model_written'], True)
            self.assertNotIn('drafted_by_model', detail)   # a pipeline wrote it, not the case drafter
            for kind in ('csv', 'xlsx'):
                status, headers, body = download(ann, base, '/api/workspace/datasets/' + quote('工单跟进') + f'?format={kind}')
                self.assertEqual(status, 200, body[:300])
                self.assertEqual(json.loads(unquote(headers['X-OntoPoc-Model-Written-Columns'])), ['跟进', '跟进_错误'])
                self.assertIn('AI', unquote(headers['Content-Disposition']))


class DraftedCasesTravelTests(Case):
    """Holes 2 to 4: a drafted case set read by a pipeline and by an object type, and re-uploaded by a person after an edit."""

    def drafted(self) -> str:
        self.begin({'R1.1': [R11_POSITIVE, R11_NEGATIVE]})
        return self.draft(['R1.1'])['set']['dataset']

    def get(self, who, path):
        return self.ok(who.get(path))

    def test_a_pipeline_over_drafted_cases_is_labelled_in_its_preview_and_its_output(self):
        name = self.drafted()
        spec = {'steps': [{'id': 'i', 'type': 'input', 'dataset': name}, {'id': 'out', 'type': 'output', 'from': 'i', 'name': 'drafted-copy'}]}
        self.ok(self.ann.post(PIPELINES, {'name': 'copy-drafted', 'spec': spec}))
        shown = self.ok(self.ann.post(f'{PIPELINES}/preview', {'id': 'copy-drafted', 'node': 'out'}))
        columns = [c['name'] for c in shown['columns']]
        self.assertEqual(marked(shown['columns']), columns)   # every column the drafter wrote
        self.assertEqual(self.ok(self.ann.post(f'{PIPELINES}/run', {'id': 'copy-drafted'}))['status'], 'success')
        detail = self.get(self.ann, '/api/workspace/datasets/drafted-copy')
        self.assertEqual(marked(detail['columns']), columns)
        self.assertIs(detail['model_written'], True)
        status, headers, _ = download(self.ann, self.base, '/api/workspace/datasets/drafted-copy?format=csv')
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(unquote(headers['X-OntoPoc-Model-Written-Columns'])), columns)

    def test_an_object_type_over_drafted_cases_marks_each_column_the_model_wrote(self):
        name = self.drafted()
        detail = self.get(self.bob, f'/api/workspace/datasets/{name}')
        self.assertEqual(marked(detail['columns']), [c['name'] for c in detail['columns']])
        key = next(c['name'] for c in detail['columns'] if c['possible_key'])
        self.ok(self.ann.post('/api/workspace/types', {'english_name': 'drafted_case', 'name': 'Drafted case', 'dataset': name, 'key': [key],
                                                       'properties': [{'column': key}, {'column': 'purpose'}]}))
        objects = self.get(self.bob, '/api/workspace/types/drafted_case/objects')
        self.assertEqual(marked(objects['columns']), [key, 'purpose'])
        self.assertIn(R11_POSITIVE['purpose'], [r[1] for r in objects['rows']])

    def edited_upload(self, name) -> list[list[str]]:
        status, _, body = download(self.ann, self.base, f'/api/workspace/datasets/{name}?format=csv')
        self.assertEqual(status, 200)
        rows = list(csv.reader(io.StringIO(body.decode('utf-8-sig'))))
        at = rows[0].index('purpose')
        rows[1][at] = rows[1][at] + ' (checked)'   # one cell edited by a person
        out = io.StringIO()
        csv.writer(out).writerows(rows)
        self.ok(self.ann.post('/api/workspace/datasets/upload', {'files': [part(f'{name}.csv', out.getvalue(), target=name, mode='overwrite')]}))
        return rows

    def test_an_edited_reupload_keeps_the_mark_with_who_edited_it_until_its_uploader_owns_the_words(self):
        name = self.drafted()
        rows = self.edited_upload(name)
        detail = self.get(self.bob, f'/api/workspace/datasets/{name}')
        self.assertEqual((detail['version'], detail['origin']), (2, 'upload'))
        self.assertNotIn('drafted_by_model', detail)   # a person's version, not the drafter's
        self.assertIs(detail['model_written'], True)
        self.assertEqual(marked(detail['columns']), rows[0])
        self.assertEqual(detail['model_edited_by'], ['Ann'])
        status, headers, _ = download(self.bob, self.base, f'/api/workspace/datasets/{name}?format=csv')
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(unquote(headers['X-OntoPoc-Model-Written-Columns'])), rows[0])
        # only the person who uploaded the version may say the words are theirs; the log keeps it
        self.ok(self.bob.post('/api/workspace/datasets/own', {'name': name, 'version': 2}), 403)
        self.ok(self.ann.post('/api/workspace/datasets/own', {'name': name, 'version': 1}), 409)   # the drafter's own version stays the model's
        owned = self.ok(self.ann.post('/api/workspace/datasets/own', {'name': name, 'version': 2}))
        self.assertEqual(owned['columns'], rows[0])
        detail = self.get(self.bob, f'/api/workspace/datasets/{name}')
        self.assertNotIn('model_written', detail)
        self.assertEqual(marked(detail['columns']), [])
        status, headers, _ = download(self.bob, self.base, f'/api/workspace/datasets/{name}?format=csv')
        self.assertIsNone(headers['X-OntoPoc-Model-Written-Columns'])
        conn = sqlite3.connect(self.out / 'workspace.sqlite')
        try:
            line = conn.execute("SELECT who, after_json FROM log WHERE element_id = ? AND change = 'model_text_owned'", (f'dataset:{name}',)).fetchone()
        finally:
            conn.close()
        self.assertEqual((line[0], json.loads(line[1])['version'], json.loads(line[1])['columns']), ('Ann', 2, rows[0]))
        self.ok(self.ann.post('/api/workspace/datasets/own', {'name': name, 'version': 2}), 409)   # nothing left to own

    def test_a_case_check_over_an_edited_reupload_still_labels_the_purposes(self):
        name = self.drafted()
        self.edited_upload(name)
        run = self.ok(self.ann.post('/api/workspace/case-check/run', {'document': self.doc['id'], 'cases': name, 'records': 'executed-records'}))['run']
        self.assertIs(run['model_written'], True)
