"""Check D-1, model provenance travels with the data: a dataset version, or a column of one, that holds what a model wrote carries a mark its producer set
(the case drafter: the columns it wrote, DRAFTED_MODEL_COLUMNS; an LLM step of a pipeline: column_mark 'ai'), and what is made from it inherits the mark by column: a pipeline's
preview and output, an object type's objects, the explorer's object, a list a query found, the groups of a chart, a board card or an answer, a person's edited
re-upload. Every route and download that serves those cells says so: the column carries model_written in the JSON, groups carry groups_model_written, a
download carries X-OntoPoc-Drafted-By-Model and AI-drafted in its file name, and the page shows a note. A count, a sum or an average code worked out over
the model's values is not the model's words.

The re-upload rule goes by content, not by header: a column of a version a person uploads over a version with model-written columns keeps the mark when at
least half of its filled cells match the prose of one marked column (the same sentence, a D-1 run of one, or a piece of 3 words or 6 CJK characters, all in
D-1's normal form), whatever its name or place, merged or split, with "edited by <person>" beside it. Numbers, ids and short values never carry it by
similarity; a marked column with no prose (steps, expected values) keeps its mark by header or by place. The mark comes
off only by two people, and only from a column whose content is not what a model wrote: the uploader asks (POST /api/workspace/datasets/own), another
builder or an admin confirms (POST /api/workspace/datasets/own/confirm), and both steps check the content again. The log keeps both.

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
from ontology_poc_generator import mcp_server, model_text
from tests.test_case_drafter import R11_NEGATIVE, R11_POSITIVE, START, Case, case, expect
from tests.test_pipeline_llm import PIPELINES, RowModel, TicketWalkTests
from tests.test_rule_items import part
from tests.test_two_person import SigningTestCase

MODEL_COLUMNS = ['purpose', 'requirements', 'steps', 'expected']   # of a drafted case set, the columns the model wrote (the clauses it cited, its steps and expected
# values in the case grammar too); the id and the specification's version are code's
PERSON = 'Checked by hand: the pump may only start from its resting state'   # a sentence a person wrote, sharing no run with the drafted purposes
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

    def test_the_check_reads_through_full_width_letters_case_and_punctuation(self):
        """The detector and the re-upload match normalise the same way (NFKC, casefold, punctuation and space runs out): full-width text and commas
        between the words no longer hide the model's sentence."""
        model_text.note({'answer': SAID})
        wide = ''.join(chr(ord(c) + 0xFEE0) if '!' <= c <= '~' else '\u3000' if c == ' ' else c for c in SAID)
        for text in (wide, SAID.replace(' ', ', '), SAID.upper(), f'Note: {SAID.lower()}!'):
            with self.subTest(text=text), self.assertRaises(model_text.ModelTextLeak):
                model_text.check('http', 'GET /api/x', {'said': text})

    def test_the_objects_route_and_the_explorer_no_longer_let_every_cell_through(self):
        """The objects route passed model text in any cell (rows[i][j] allowed wholesale): a type over drafted cases went out unlabelled and the check
        said nothing. Each cell now needs its column to say model_written."""
        for where in ('GET /api/workspace/types/case/objects', 'POST /api/workspace/explore/table'):
            self.assertFalse(model_text.allowed('http', where, 'rows[0][1]'), where)

    def test_groups_are_read_by_the_check_not_let_through_by_route(self):
        """A chart, a board card, a page's card and an Ask or Query answer let every group key through: grouped by a drafted purpose, the model's sentences went
        out as keys and labels, unlabelled. A group now needs its result to say groups_model_written; one object's row is read by column too."""
        for exit_, where, key in (('http', 'POST /api/workspace/explore/chart', 'groups[0].key'), ('http', 'POST /api/workspace/dashboards/data', 'components[0].groups[0].label'),
                                  ('http', 'GET /api/workspace/pages/3', 'components[0].result.groups[0].key'), ('http', 'POST /api/workspace/ask', 'answer.groups[0][0]'),
                                  ('http', 'POST /api/workspace/query', 'answer.groups[0][0]'), ('record', 'qa_question', 'answer.groups[0][0]'),
                                  ('http', 'GET /api/workspace/ask/threads/2', 'turns[0].answer.groups[0][0]'), ('mcp', 'read_thread', 'turns[0].answer.groups[0][0]')):
            self.assertFalse(model_text.allowed(exit_, where, key), (where, key))
        model_text.note({'answer': SAID})
        model_text.check('http', 'POST /api/x', {'groups': [{'key': SAID, 'label': SAID, 'value': 2}], 'groups_model_written': True})
        model_text.check('http', 'POST /api/x', {'answer': {'groups': [[SAID, 2]], 'groups_model_written': True}})
        model_text.check('http', 'GET /api/x', {'columns': [{'name': 'n'}, {'name': 'say', 'model_written': True}], 'row': ['1', SAID]})
        for wrong in ({'groups': [{'key': SAID, 'value': 2}]}, {'answer': {'groups': [[SAID, 2]]}}, {'answer': {'groups': [['a', SAID]], 'groups_model_written': True}},
                      {'columns': [{'name': 'n', 'model_written': True}, {'name': 'say'}], 'row': ['1', SAID]}):
            with self.subTest(wrong=wrong), self.assertRaises(model_text.ModelTextLeak):
                model_text.check('http', 'POST /api/x', wrong)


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

    def drafted(self, cases=None) -> str:
        self.begin({'R1.1': cases or [R11_POSITIVE, R11_NEGATIVE]})
        return self.draft(['R1.1'])['set']['dataset']

    def get(self, who, path):
        return self.ok(who.get(path))

    def test_a_pipeline_over_drafted_cases_is_labelled_in_its_preview_and_its_output(self):
        name = self.drafted()
        spec = {'steps': [{'id': 'i', 'type': 'input', 'dataset': name}, {'id': 'out', 'type': 'output', 'from': 'i', 'name': 'drafted-copy'}]}
        self.ok(self.ann.post(PIPELINES, {'name': 'copy-drafted', 'spec': spec}))
        shown = self.ok(self.ann.post(f'{PIPELINES}/preview', {'id': 'copy-drafted', 'node': 'out'}))
        columns = MODEL_COLUMNS
        self.assertEqual(marked(shown['columns']), columns)   # the column whose values the model wrote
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
        self.assertEqual(marked(detail['columns']), MODEL_COLUMNS)   # not the id, the version, the clause ids or the steps and values code wrote from checked terms
        key = next(c['name'] for c in detail['columns'] if c['possible_key'])
        self.ok(self.ann.post('/api/workspace/types', {'english_name': 'drafted_case', 'name': 'Drafted case', 'dataset': name, 'key': [key],
                                                       'properties': [{'column': key}, {'column': 'purpose'}]}))
        objects = self.get(self.bob, '/api/workspace/types/drafted_case/objects')
        self.assertEqual(marked(objects['columns']), ['purpose'])   # the key is an id code assigned
        self.assertIn(R11_POSITIVE['purpose'], [r[1] for r in objects['rows']])

    def drafted_type(self, confirm=False) -> tuple[str, str]:
        """An object type over a drafted case set, proposed by ann and confirmed by bob when asked (a query reads confirmed definitions only): (dataset, key)."""
        name = self.drafted()
        detail = self.get(self.bob, f'/api/workspace/datasets/{name}')
        key = next(c['name'] for c in detail['columns'] if c['possible_key'])
        self.ok(self.ann.post('/api/workspace/types', {'english_name': 'drafted_case', 'name': 'Drafted case', 'dataset': name, 'key': [key],
                                                       'properties': [{'column': key}, {'column': 'purpose'}, {'column': 'requirements'}]}))
        if confirm:
            shown = self.get(self.bob, '/api/workspace/types/drafted_case')
            self.ok(self.bob.post('/api/workspace/types/confirm', {'id': 'drafted_case', 'version': shown['version'], 'seen': shown['seen']}))
        return name, key

    def test_one_object_in_the_explorer_marks_the_model_s_columns(self):
        _, key = self.drafted_type()
        shown = self.get(self.bob, '/api/workspace/explore/drafted_case/object/1')
        self.assertEqual(marked(shown['columns']), ['purpose', 'requirements'])
        self.assertIn(shown['row'][[c['column'] for c in shown['columns']].index('purpose')], (R11_POSITIVE['purpose'], R11_NEGATIVE['purpose']))

    def test_a_chart_and_a_board_card_grouped_by_a_drafted_purpose_say_their_groups_are_the_model_s(self):
        self.drafted_type()
        chart = self.ok(self.bob.post('/api/workspace/explore/chart', {'query': {'type': 'drafted_case'}, 'chart': {'kind': 'bar', 'group': 'purpose', 'fn': 'count'}}))
        self.assertIs(chart['groups_model_written'], True)
        self.assertIn(R11_POSITIVE['purpose'], [g['key'] for g in chart['groups']])
        counted = self.ok(self.bob.post('/api/workspace/explore/chart', {'query': {'type': 'drafted_case'}, 'chart': {'kind': 'number', 'fn': 'count'}}))
        self.assertNotIn('groups_model_written', counted)   # a count code made is not the model's words
        spec = {'components': [{'id': 'by', 'title': 'By purpose', 'query': {'type': 'drafted_case'}, 'chart': {'kind': 'bar', 'group': 'purpose', 'fn': 'count'}}]}
        board = self.ok(self.ann.post('/api/workspace/dashboards', {'name': 'Drafted', 'spec': spec}))
        data = self.ok(self.ann.post('/api/workspace/dashboards/data', {'id': board['id'], 'bar': {}}))
        card = next(c for c in data['components'] if c['id'] == 'by')
        self.assertIs(card['result']['groups_model_written'], True)

    def test_a_query_and_the_mcp_tool_mark_a_list_s_columns_and_groups_by_a_drafted_column(self):
        _, key = self.drafted_type(confirm=True)
        listed = self.ok(self.bob.post('/api/workspace/query', {'text': 'SELECT LIST o FROM (o:drafted_case)'}))
        self.assertEqual(marked(listed['answer']['objects']['columns']), ['purpose', 'requirements'])
        grouped = self.ok(self.bob.post('/api/workspace/query', {'text': 'SELECT o.purpose, count(o) FROM (o:drafted_case) GROUP BY o.purpose'}))
        self.assertIs(grouped['answer']['groups_model_written'], True)
        self.assertIn(R11_POSITIVE['purpose'], [g[0] for g in grouped['answer']['groups']])
        counted = self.ok(self.bob.post('/api/workspace/query', {'text': 'SELECT count(o) FROM (o:drafted_case)'}))
        self.assertNotIn('groups_model_written', counted['answer'])
        bob = self.bob

        class Session:   # the MCP tool as an outside agent calls it, through the same route
            def request(self, path, payload=None):
                status, body = bob.post(path, payload)
                if status != 200:
                    raise AssertionError(body)
                return body
        out = mcp_server.ontopoc_query(Session(), {'text': 'SELECT o.purpose, count(o) FROM (o:drafted_case) GROUP BY o.purpose'})
        self.assertIs(out['answer']['groups_model_written'], True)
        out = mcp_server.ontopoc_query(Session(), {'text': 'SELECT LIST o FROM (o:drafted_case)'})
        self.assertEqual(marked(out['answer']['objects']['columns']), ['purpose', 'requirements'])

    def test_a_count_over_drafted_purposes_is_code_s_and_a_max_is_the_model_s(self):
        name = self.drafted()
        spec = {'steps': [{'id': 'i', 'type': 'input', 'dataset': name},
                          {'id': 'g', 'type': 'transform', 'from': 'i', 'operators': [{'op': 'aggregate', 'group_by': ['purpose'], 'aggregations': [
                              {'fn': 'count', 'column': 'purpose', 'as': 'how_many'}, {'fn': 'count_distinct', 'column': 'purpose', 'as': 'kinds'},
                              {'fn': 'max', 'column': 'purpose', 'as': 'last'}]}]},
                          {'id': 'out', 'type': 'output', 'from': 'g', 'name': 'drafted-counts'}]}
        self.ok(self.ann.post(PIPELINES, {'name': 'count-drafted', 'spec': spec}))
        shown = self.ok(self.ann.post(f'{PIPELINES}/preview', {'id': 'count-drafted', 'node': 'out'}))
        self.assertEqual(marked(shown['columns']), ['purpose', 'last'])

    def edited_upload(self, name, change=None) -> list[list[str]]:
        """Download the version as CSV, let `change` edit its rows (default: a person writes one purpose cell anew) and upload it over the name."""
        status, _, body = download(self.ann, self.base, f'/api/workspace/datasets/{name}?format=csv')
        self.assertEqual(status, 200)
        rows = list(csv.reader(io.StringIO(body.decode('utf-8-sig'))))
        if change is None:
            at = rows[0].index('purpose')
            rows[1][at] = PERSON   # one cell written anew by a person
        else:
            rows = change(rows)
        out = io.StringIO()
        csv.writer(out).writerows(rows)
        self.ok(self.ann.post('/api/workspace/datasets/upload', {'files': [part(f'{name}.csv', out.getvalue(), target=name, mode='overwrite')]}))
        return rows

    def test_renamed_moved_and_added_columns_keep_the_mark_by_content(self):
        """Renaming headers dropped the mark (it went by name). Now a column keeps it when at least half its filled cells are a marked column's cells."""
        name = self.drafted()

        def change(rows):
            head = rows[0]
            col = {h: [r[head.index(h)] for r in rows[1:]] for h in head}
            mine = ['Written by me from scratch', 'Also mine, nothing of the model']
            fresh = {'goal': col['purpose'], 'id': col['id'], 'how': [v + ' ' for v in col['steps']], 'expected': [col['expected'][0], 'a check I wrote'], 'note': mine,
                     'requirements_rewritten': ['mine one', 'mine two']}
            return [list(fresh), *[[fresh[h][i] for h in fresh] for i in range(len(rows) - 1)]]
        self.edited_upload(name, change)
        detail = self.get(self.bob, f'/api/workspace/datasets/{name}')
        # goal by its prose; how (the steps renamed and moved) by its unchanged cells; expected by its header; note and the rewrite were never the model's
        self.assertEqual(marked(detail['columns']), ['goal', 'how', 'expected'])
        self.assertEqual(detail['model_edited_by'], ['Ann'])
        self.assertEqual(detail['model_changed'], {'goal': 0, 'how': 0, 'expected': 1})
        conn = sqlite3.connect(self.out / 'workspace.sqlite')
        try:
            line = json.loads(conn.execute("SELECT after_json FROM log WHERE element_id = ? AND change = 'model_text_kept'", (f'dataset:{name}',)).fetchone()[0])
        finally:
            conn.close()
        self.assertEqual(line['came_from'], {'goal': 'purpose', 'how': 'steps'})
        status, headers, _ = download(self.bob, self.base, f'/api/workspace/datasets/{name}?format=csv')
        self.assertEqual(json.loads(unquote(headers['X-OntoPoc-Model-Written-Columns'])), ['goal', 'how', 'expected'])

    def reshaped(self, change, cases=None) -> dict:
        """A drafted set downloaded, reshaped by `change` ({header: [cells]} -> {header: [cells]}) and uploaded over itself: the new version's page."""
        name = self.drafted(cases)

        def apply(rows):
            head = rows[0]
            fresh = change({h: [r[head.index(h)] for r in rows[1:]] for h in head})
            return [list(fresh), *[[fresh[h][i] for h in fresh] for i in range(len(rows) - 1)]]
        self.edited_upload(name, apply)
        detail = self.get(self.bob, f'/api/workspace/datasets/{name}')
        self.assertEqual(detail['version'], 2)
        return detail

    def test_a_few_words_added_to_every_cell_keep_the_mark(self):
        """Every purpose cell with " (ok)" added matched no cell of the marked column whole, so the mark came off with no request, no log and no second person.
        A cell now matches when it shares a run with the column (D-1's own: 6 words or 12 CJK characters) or is a piece of one of its cells, or holds one."""
        detail = self.reshaped(lambda col: {**col, 'purpose': [v + ' (ok)' for v in col['purpose']]})
        self.assertIn('purpose', marked(detail['columns']))
        self.assertEqual(detail['model_changed']['purpose'], 2)
        self.assertNotIn('purpose', detail['model_ownable'])   # every cell differs, but each still holds what the model wrote: not the person's to own

    def test_two_columns_merged_into_one_keep_the_mark(self):
        def merge(col):
            rest = {h: v for h, v in col.items() if h not in ('purpose', 'steps')}
            return {**rest, 'what_and_how': [f'{p} | {s}' for p, s in zip(col['purpose'], col['steps'])]}   # the model's purpose run into code's steps
        self.assertIn('what_and_how', marked(self.reshaped(merge)['columns']))

    def test_both_halves_of_a_split_column_keep_the_mark(self):
        """Three-word halves are shorter than a D-1 run: each half is a piece of a marked cell, which is enough here."""
        def split(col):
            rest = {h: v for h, v in col.items() if h != 'purpose'}
            words = [v.split(' ') for v in col['purpose']]
            return {**rest, 'first_half': [' '.join(w[:3]) for w in words], 'second_half': [' '.join(w[3:]) for w in words]}
        detail = self.reshaped(split)
        self.assertEqual([c for c in marked(detail['columns']) if c.endswith('_half')], ['first_half', 'second_half'])

    def test_a_person_s_numbers_ids_and_short_values_never_carry_the_mark(self):
        """A person's column of 1, 1 matched the drafted version cells whole and was marked for good (nothing in it counted as changed, so it could not be
        owned). Only cells D-1 counts as prose carry the mark by matching; numbers, dates, ids and short values never do."""
        def change(col):
            out = {**col, 'round': ['1' for _ in col['purpose']], 'case': col['id'], 'checked_on': ['2026-12-08' for _ in col['purpose']],
                   'state': ['Priming' for _ in col['purpose']], 'steps_again': col['steps']}
            return {('score' if h == 'requirements' else h): (['1', '2'][:len(v)] if h == 'requirements' else v) for h, v in out.items()}   # a person's numbers where the clauses were
        detail = self.reshaped(change)
        self.assertEqual(marked(detail['columns']), ['purpose', 'steps', 'expected', 'steps_again'])   # a copy of the model's steps is still the model's

    def test_a_drafted_set_marks_its_steps_and_expected_values_in_the_page_and_the_download(self):
        """The model wrote the steps and the expected values too, in the case grammar (and chose values the defaults count shows): they are marked; the id and
        the version code assigned are not."""
        name = self.drafted()
        detail = self.get(self.bob, f'/api/workspace/datasets/{name}')
        self.assertEqual(marked(detail['columns']), MODEL_COLUMNS)
        status, headers, _ = download(self.bob, self.base, f'/api/workspace/datasets/{name}?format=csv')
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(unquote(headers['X-OntoPoc-Model-Written-Columns'])), MODEL_COLUMNS)

    def test_columns_that_are_not_prose_keep_the_mark_by_header_or_by_place(self):
        """Steps and expected values are not prose, so no similarity carries them: a column keeps their mark when its header is theirs (any case), or when it
        stands where they stood and at least half its cells are theirs unchanged."""
        def change(col):
            return {({'steps': 'STEPS', 'expected': 'outcome'}.get(h, h)): v for h, v in col.items()}   # renamed in place
        detail = self.reshaped(change)
        self.assertEqual(marked(detail['columns']), ['purpose', 'requirements', 'STEPS', 'outcome'])
        self.assertEqual({c: n for c, n in detail['model_changed'].items() if c in ('STEPS', 'outcome')}, {'STEPS': 0, 'outcome': 0})

    def test_a_column_that_is_not_prose_keeps_the_mark_renamed_and_moved_with_its_cells_unchanged(self):
        """Renaming the steps and moving them to the end, changing no cell, dropped the mark (neither the header nor the place was theirs). Any column whose
        filled cells are at least half the marked column's cells unchanged keeps it, unless its values repeat so much that equal cells say nothing."""
        detail = self.reshaped(lambda col: {**{h: v for h, v in col.items() if h != 'steps'}, 'procedure': col['steps']})
        self.assertEqual(marked(detail['columns']), ['purpose', 'requirements', 'expected', 'procedure'])
        self.assertEqual(detail['model_changed']['procedure'], 0)

    # four cases: three take the same steps, and every one cites R1.1 alone
    REPEATED = [case(f'Start edge in Standby enters Priming on pump {n}', ['R1.1'], 'state_transition', START, [expect('pump_state', 'Priming', 'clause', ['R1.1'])])
                for n in (1, 2, 3)] + [R11_NEGATIVE]

    def test_repeated_steps_keep_the_mark_renamed_and_moved(self):
        """Three of four steps the same: the column was excluded as repetitive and lost its mark when renamed and moved. Only number cells and one-word cells
        are left out of the exact match now; a column keeps the mark when half of the rest are the marked column's cells."""
        detail = self.reshaped(lambda col: {**{h: v for h, v in col.items() if h != 'steps'}, 'procedure': col['steps']}, self.REPEATED)
        self.assertEqual(len(detail['preview']['rows']), 4)
        self.assertIn('procedure', marked(detail['columns']))

    def test_clause_ids_keep_the_mark_renamed_and_moved(self):
        """Every case cites R1.1 alone: a one-word cell, but a clause number by the workspace's own pattern, so it counts for the exact match."""
        detail = self.reshaped(lambda col: {**{h: v for h, v in col.items() if h != 'requirements'}, 'cites': col['requirements']}, self.REPEATED)
        self.assertIn('cites', marked(detail['columns']))

    def test_a_person_s_own_column_that_matches_model_output_stays_marked_and_cannot_be_owned(self):
        """A person's own column of R1.1 is, cell for cell, what the model wrote, so it is marked and owning it is refused: the content decides, not the column's
        name or history. A known limit: the person edits it, or it stays marked."""
        name = self.drafted(self.REPEATED)
        self.edited_upload(name, lambda rows: [[*rows[0], 'my_refs'], *[[*r, 'R1.1'] for r in rows[1:]]])
        detail = self.get(self.bob, f'/api/workspace/datasets/{name}')
        self.assertIn('my_refs', marked(detail['columns']))
        self.assertNotIn('model_matched', detail)
        self.assertNotIn('my_refs', detail['model_ownable'])
        status, body = self.ann.post('/api/workspace/datasets/own', {'name': name, 'version': 2, 'columns': ['my_refs']})
        self.assertEqual(status, 409, body)
        self.assertIn('my_refs', body['error'])

    def test_the_model_s_own_column_renamed_and_moved_is_still_its_output_and_needs_a_changed_cell_to_own(self):
        """Renaming and moving purpose and steps, no cell changed, tagged them inherited by match: a request and a confirmation took the mark off with no edit.
        Owning goes by content now: a column holding what the model wrote cannot be owned, whatever its name, place or history."""
        name = self.drafted(self.REPEATED)

        def change(rows):
            head = rows[0]
            col = {h: [r[head.index(h)] for r in rows[1:]] for h in head}
            fresh = {**{h: v for h, v in col.items() if h not in ('purpose', 'steps')}, 'goal': col['purpose'], 'procedure': col['steps']}
            return [list(fresh), *[[fresh[h][i] for h in fresh] for i in range(len(rows) - 1)]]
        self.edited_upload(name, change)
        detail = self.get(self.bob, f'/api/workspace/datasets/{name}')
        self.assertTrue({'goal', 'procedure'} <= set(marked(detail['columns'])))
        self.assertEqual([c for c in detail['model_ownable'] if c in ('goal', 'procedure')], [])
        for column in ('goal', 'procedure'):
            self.ok(self.ann.post('/api/workspace/datasets/own', {'name': name, 'version': 2, 'columns': [column]}), 409)
        self.ok(self.bob.post('/api/workspace/datasets/own/confirm', {'name': name, 'version': 2}), 409)   # nothing was asked, so nothing to confirm
        self.assertTrue({'goal', 'procedure'} <= set(marked(self.get(self.bob, f'/api/workspace/datasets/{name}')['columns'])))

    def upload_rows(self, name, change):
        status, _, body = download(self.ann, self.base, f'/api/workspace/datasets/{name}?format=csv')
        self.assertEqual(status, 200)
        rows = list(csv.reader(io.StringIO(body.decode('utf-8-sig'))))
        head = rows[0]
        fresh = change({h: [r[head.index(h)] for r in rows[1:]] for h in head})
        out = io.StringIO()
        csv.writer(out).writerows([list(fresh), *[[fresh[h][i] for h in fresh] for i in range(len(rows) - 1)]])
        self.ok(self.ann.post('/api/workspace/datasets/upload', {'files': [part(f'{name}.csv', out.getvalue(), target=name, mode='overwrite')]}))
        return self.get(self.bob, f'/api/workspace/datasets/{name}')

    def test_a_copy_kept_after_its_original_is_dropped_cannot_be_owned(self):
        """Copy steps to how, then drop steps in the next upload: how was still inherited and could be owned unchanged."""
        name = self.drafted(self.REPEATED)
        self.upload_rows(name, lambda col: {**col, 'how': col['steps']})
        detail = self.upload_rows(name, lambda col: {h: v for h, v in col.items() if h != 'steps'})
        self.assertEqual(detail['version'], 3)
        self.assertIn('how', marked(detail['columns']))
        self.assertNotIn('how', detail['model_ownable'])
        self.ok(self.ann.post('/api/workspace/datasets/own', {'name': name, 'version': 3, 'columns': ['how']}), 409)

    def test_the_model_s_values_moved_under_another_header_cannot_be_owned_there(self):
        """Refill steps with a person's text while the model's steps sit under how: how was inherited and could be owned unchanged. Now steps, a person's text
        under the model's header, may be owned (two people), and how, the model's text, may not."""
        name = self.drafted(self.REPEATED)
        mine = [f'Run the start test on pump {n} by hand and write down what it does' for n in range(1, 5)]
        detail = self.upload_rows(name, lambda col: {**col, 'steps': mine, 'how': col['steps']})
        self.assertTrue({'steps', 'how'} <= set(marked(detail['columns'])))
        self.assertIn('steps', detail['model_ownable'])
        self.assertNotIn('how', detail['model_ownable'])
        self.ok(self.ann.post('/api/workspace/datasets/own', {'name': name, 'version': 2, 'columns': ['how']}), 409)
        self.ok(self.ann.post('/api/workspace/datasets/own', {'name': name, 'version': 2, 'columns': ['steps']}))
        self.ok(self.bob.post('/api/workspace/datasets/own/confirm', {'name': name, 'version': 2}))
        detail = self.get(self.bob, f'/api/workspace/datasets/{name}')
        self.assertNotIn('steps', marked(detail['columns']))
        self.assertIn('how', marked(detail['columns']))

    def test_full_width_letters_and_commas_keep_the_mark(self):
        wide = lambda text: ''.join(chr(ord(c) + 0xFEE0) if '!' <= c <= '~' else '\u3000' if c == ' ' else c for c in text)
        detail = self.reshaped(lambda col: {**col, 'purpose': [wide(v) for v in col['purpose']], 'commas': [v.replace(' ', ', ') for v in col['purpose']]})
        self.assertEqual(marked(detail['columns']), [*MODEL_COLUMNS, 'commas'])

    def log(self, name, change):
        conn = sqlite3.connect(self.out / 'workspace.sqlite')
        try:
            return [(who, json.loads(after)) for who, after in conn.execute('SELECT who, after_json FROM log WHERE element_id = ? AND change = ? ORDER BY rowid', (f'dataset:{name}', change))]
        finally:
            conn.close()

    def test_owning_the_words_takes_the_uploader_s_request_and_another_person_s_confirmation(self):
        name = self.drafted()
        rows = self.edited_upload(name)
        detail = self.get(self.bob, f'/api/workspace/datasets/{name}')
        self.assertEqual((detail['version'], detail['origin']), (2, 'upload'))
        self.assertNotIn('drafted_by_model', detail)   # a person's version, not the drafter's
        self.assertIs(detail['model_written'], True)
        self.assertEqual(marked(detail['columns']), MODEL_COLUMNS)
        self.assertEqual(detail['model_edited_by'], ['Ann'])
        self.assertEqual(detail['model_changed']['purpose'], 1)
        self.assertEqual(detail['model_ownable'], {'purpose': 1})   # half its cells are not what the model wrote
        self.assertIsNone(detail['own_request'])
        status, headers, _ = download(self.bob, self.base, f'/api/workspace/datasets/{name}?format=csv')
        self.assertEqual(status, 200)
        # the request: only the uploader, only the version a person uploaded, only columns whose cells they changed
        self.ok(self.bob.post('/api/workspace/datasets/own', {'name': name, 'version': 2, 'columns': ['purpose']}), 403)
        self.ok(self.vera.post('/api/workspace/datasets/own', {'name': name, 'version': 2, 'columns': ['purpose']}), 403)   # a viewer
        self.ok(self.ann.post('/api/workspace/datasets/own', {'name': name, 'version': 1, 'columns': ['purpose']}), 409)   # the drafter's own version stays the model's
        self.ok(self.ann.post('/api/workspace/datasets/own', {'name': name, 'version': 2, 'columns': ['purpose', 'steps']}), 409)   # steps: still what the model wrote
        self.ok(self.ann.post('/api/workspace/datasets/own/confirm', {'name': name, 'version': 2}), 409)   # nothing asked yet
        asked = self.ok(self.ann.post('/api/workspace/datasets/own', {'name': name, 'version': 2, 'columns': ['purpose']}))
        self.assertEqual((asked['request']['columns'], asked['request']['changed'], asked['request']['who']), (['purpose'], {'purpose': 1}, 'Ann'))
        shown = self.get(self.bob, f'/api/workspace/datasets/{name}')
        self.assertEqual((shown['own_request']['columns'], shown['own_request']['mine']), (['purpose'], False))
        self.assertIn('purpose', marked(shown['columns']))   # still marked while it waits
        # the confirmation: never the person who asked
        self.ok(self.ann.post('/api/workspace/datasets/own/confirm', {'name': name, 'version': 2}), 403)
        done = self.ok(self.bob.post('/api/workspace/datasets/own/confirm', {'name': name, 'version': 2}))
        self.assertEqual((done['columns'], done['requested_by']), (['purpose'], 'Ann'))
        detail = self.get(self.bob, f'/api/workspace/datasets/{name}')
        self.assertEqual(marked(detail['columns']), ['requirements', 'steps', 'expected'])   # the columns nobody changed stay the model's
        self.assertIsNone(detail['own_request'])
        status, headers, _ = download(self.bob, self.base, f'/api/workspace/datasets/{name}?format=csv')
        self.assertNotIn('purpose', json.loads(unquote(headers['X-OntoPoc-Model-Written-Columns'])))
        [(who, line)] = self.log(name, 'model_text_own_requested')
        self.assertEqual((who, line['version'], line['columns'], line['changed']), ('Ann', 2, ['purpose'], {'purpose': 1}))
        [(who, line)] = self.log(name, 'model_text_owned')
        self.assertEqual((who, line['version'], line['columns'], line['requested_by']), ('Bob', 2, ['purpose'], 'Ann'))
        self.ok(self.bob.post('/api/workspace/datasets/own/confirm', {'name': name, 'version': 2}), 409)   # nothing left waiting

    def test_a_case_check_over_an_edited_reupload_still_labels_the_purposes(self):
        name = self.drafted()
        self.edited_upload(name)
        run = self.ok(self.ann.post('/api/workspace/case-check/run', {'document': self.doc['id'], 'cases': name, 'records': 'executed-records'}))['run']
        self.assertIs(run['model_written'], True)
