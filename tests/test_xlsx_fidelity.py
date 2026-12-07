"""Excel fidelity (C7): what a test lab keeps in Excel comes in and goes out as it was written.

Formula cells with and without a cached value, display-name headers (Chinese, full-width punctuation), an xlsx export of a dataset version that reads back as
the same rows (text that starts with "=" stays text), and a new version's row-level diff against the previous one; a failed or refused load leaves the current
version as it was, and a refusal names the sheet, row and column. Every workbook is built here with openpyxl, invented data only.
"""
import base64
import io
import json
import re
import unittest
import zipfile
from unittest import mock
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

from openpyxl import Workbook, load_workbook

from ontology_poc_generator.company_sources import load_table_file
from ontology_poc_generator.lang import speaking
from ontology_poc_generator.object_types import create_type
from ontology_poc_generator.workspace_datasets import dataset_detail, upload
from ontology_poc_generator.workspace_store import current_dataset, dataset_records, open_workspace
from tests.test_ontology_server import OntologyServerTests


def workbook(sheets: dict) -> bytes:
    """{sheet: rows} as an .xlsx. A cell written as ('=', formula) is a formula with no cached value; ('=', formula, value) one whose cached value is value."""
    book = Workbook()
    book.remove(book.active)
    cached = {}
    for at, (title, rows) in enumerate(sheets.items(), start=1):
        sheet = book.create_sheet(title)
        for r, row in enumerate(rows, start=1):
            for c, value in enumerate(row, start=1):
                if isinstance(value, tuple):
                    sheet.cell(r, c).value = '=' + value[1]
                    if len(value) > 2:
                        cached[(at, sheet.cell(r, c).coordinate)] = value[2]
                else:
                    sheet.cell(r, c).value = value
                    if isinstance(value, str) and value.startswith('='):
                        sheet.cell(r, c).data_type = 's'   # text that only looks like a formula
    buffer = io.BytesIO()
    book.save(buffer)
    if not cached:
        return buffer.getvalue()
    out = io.BytesIO()   # what Excel writes after it calculated: the formula and its last value (openpyxl writes no value of its own)
    with zipfile.ZipFile(io.BytesIO(buffer.getvalue())) as source, zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as target:
        for item in source.infolist():
            data = source.read(item)
            found = re.match(r'xl/worksheets/sheet(\d+)\.xml$', item.filename)
            if found:
                text = data.decode()
                for (at, cell), value in cached.items():
                    if at == int(found.group(1)):
                        text = re.sub(rf'(<c r="{cell}"[^>]*>)(<f>[^<]*</f>)<v\s*/>', rf'\g<1>\g<2><v>{value}</v>', text)
                data = text.encode()
            target.writestr(item, data)
    return out.getvalue()


def with_cell(data: bytes, cell: str, xml: str) -> bytes:
    """The workbook with one cell of its first sheet written as the XML given (what Excel writes that openpyxl cannot, such as a cached empty string)."""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as source, zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as target:
        for item in source.infolist():
            body = source.read(item)
            if item.filename == 'xl/worksheets/sheet1.xml':
                body = re.sub(rf'<c r="{cell}"[^>]*?(/>|>.*?</c>)', xml, body.decode(), count=1).encode()
            target.writestr(item, body)
    return out.getvalue()


def part(filename, data, **more):
    return {'filename': filename, 'content_base64': base64.b64encode(data).decode(), **more}


HEADER = ['样品编号', '批次', '测量值', '结论']
ROWS = [['S001', 'B1', '12.5', '合格'], ['S002', 'B1', '13', '合格'], ['S003', 'B2', '9.75', '不合格']]


class FormulaCellTests(unittest.TestCase):
    def test_a_formula_cell_with_no_cached_value_is_kept_as_its_text_and_reported(self):
        data = workbook({'测量': [HEADER, ['S001', 'B1', ('=', 'B9*2'), '合格'], ['S002', 'B1', '13', '合格']]})
        source = load_table_file('lab.xlsx', data)['sources']['测量']
        self.assertEqual(source['records'][0]['测量值'], '=B9*2')   # not empty: the formula's text, kept as text
        changes = source['read_changes']
        self.assertEqual(changes['formula_text'], [{'sheet': '测量', 'row': 2, 'column': '测量值', 'cell': 'C2', 'formula': '=B9*2'}])
        self.assertEqual(changes['formula_text_count'], 1)
        conn = open_workspace(':memory:')
        self.addCleanup(conn.close)
        [r] = upload(conn, [part('lab.xlsx', data)], '小林')
        self.assertEqual(r['read_changes']['formula_text'][0]['cell'], 'C2')
        self.assertEqual(dataset_records(conn, current_dataset(conn, 'lab'))[0]['测量值'], '=B9*2')   # one sheet: the dataset takes the file's name

    def test_a_formula_cell_with_a_cached_value_keeps_the_value_and_is_counted(self):
        data = workbook({'测量': [HEADER, ['S001', 'B1', ('=', '10+2.5', '12.5'), '合格'], ['S002', 'B1', ('=', '6.5*2', '13'), '合格'], ['S003', 'B2', '9.75', '不合格']]})
        source = load_table_file('lab.xlsx', data)['sources']['测量']
        self.assertEqual([r['测量值'] for r in source['records']], ['12.5', '13', '9.75'])
        self.assertEqual(source['read_changes'], {'formula_values': 2})

    def test_a_formula_whose_saved_result_is_empty_text_stays_empty(self):
        """Excel saved the result: an empty text (t="str", with an empty or no <v>). That is a value, not a missing one: the cell stays empty."""
        for xml in ('<c r="C2" t="str"><f>IF(B2="x","y","")</f><v></v></c>', '<c r="C2" t="str"><f>IF(B2="x","y","")</f></c>'):
            with self.subTest(xml=xml):
                data = with_cell(workbook({'测量': [HEADER, ['S001', 'B1', 'placeholder', '合格'], ['S002', 'B1', '13', '合格']]}), 'C2', xml)
                source = load_table_file('lab.xlsx', data)['sources']['测量']
                self.assertIsNone(source['records'][0]['测量值'])
                self.assertEqual(source['read_changes'], {'formula_values': 1})

    def test_the_version_keeps_its_formula_notes_for_its_page(self):
        conn = open_workspace(':memory:')
        self.addCleanup(conn.close)
        upload(conn, [part('lab.xlsx', workbook({'测量': [HEADER, ['S001', 'B1', ('=', 'B9*2'), '合格'], ['S002', 'B1', ('=', '6.5*2', '13'), '合格']]}))], '小林')
        said = {'formula_text': [{'sheet': '测量', 'row': 2, 'column': '测量值', 'cell': 'C2', 'formula': '=B9*2'}], 'formula_text_count': 1, 'formula_values': 1}
        self.assertEqual(dataset_detail(conn, 'lab')['versions'][0]['formulas'], said)
        viewer = {'id': 9, 'role': 'viewer', 'username': 'v', 'display_name': 'v'}
        with mock.patch('ontology_poc_generator.workspace_datasets.dataset_hidden', return_value=False):
            self.assertEqual(dataset_detail(conn, 'lab', user=viewer)['versions'][0]['formulas'], {'formula_text_count': 1, 'formula_values': 1})   # no cell, no formula text

    def test_the_upload_preview_says_what_reading_the_formulas_did(self):
        import tempfile
        from pathlib import Path
        from ontology_poc_generator.upload_preview import moved_by_upload
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / 'workspace.sqlite'
            open_workspace(db).close()
            data = workbook({'测量': [HEADER, ['S001', 'B1', ('=', 'B9*2'), '合格']]})
            answer = moved_by_upload(db, [part('lab.xlsx', data)], '小林', None)
            self.assertEqual(answer['read_changes']['lab']['formula_text'][0]['cell'], 'C2')
            conn = open_workspace(db)
            self.assertIsNone(current_dataset(conn, 'lab'))   # nothing written
            conn.close()

    def test_a_workbook_without_formulas_says_nothing_about_them(self):
        source = load_table_file('lab.xlsx', workbook({'测量': [HEADER, *ROWS]}))['sources']['测量']
        self.assertNotIn('read_changes', source)


class DisplayHeaderTests(unittest.TestCase):
    def setUp(self):
        self.conn = open_workspace(':memory:')
        self.addCleanup(self.conn.close)

    def test_a_chinese_header_survives_as_the_display_name(self):
        upload(self.conn, [part('样品.xlsx', workbook({'Sheet1': [HEADER, *ROWS]}))], '小林')
        page = dataset_detail(self.conn, '样品')
        self.assertEqual([c['name'] for c in page['columns']], HEADER)   # as written: no pinyin, no transliteration
        self.assertEqual(page['preview']['rows'][0], ROWS[0])

    def test_a_header_with_a_full_width_colon_loads(self):
        header = ['样品编号', '测量值：毫米', '备注（可空）']
        results = upload(self.conn, [part('尺寸.xlsx', workbook({'Sheet1': [header, ['S001', '1.25', None], ['S002', '1.5', '复测']]}))], '小林')
        self.assertEqual([(r['name'], r['rows']) for r in results], [('尺寸', 2)])
        self.assertEqual([c['name'] for c in dataset_detail(self.conn, '尺寸')['columns']], header)
        [r] = upload(self.conn, [part('尺寸2.xlsx', workbook({'Sheet1': [header, ['S001', '1.3', None]]}), target='尺寸', mode='update_by_key', key_columns=['样品编号'])], '小林')
        self.assertEqual(r['changes']['changed'], 1)


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.conn = open_workspace(':memory:')
        self.addCleanup(self.conn.close)

    def test_an_export_round_trips(self):
        from ontology_poc_generator.workspace_datasets import dataset_xlsx
        rows = [*ROWS, ['007', 'B3', '-5', '=1+1'], ['S005', None, '1.50', '+86 10 1234'], ['S006', 'B3', '123456789012345678', '@备注']]
        upload(self.conn, [part('样品.xlsx', workbook({'Sheet1': [HEADER, *rows]}))], '小林')
        stored = dataset_records(self.conn, current_dataset(self.conn, '样品'))
        name, data = dataset_xlsx(self.conn, '样品')
        self.assertEqual(name, '样品-第1版.xlsx')
        again = load_table_file(name, data)['sources']
        self.assertEqual(list(again), ['样品'])
        self.assertEqual(again['样品']['records'], stored)
        self.assertNotIn('read_changes', again['样品'])
        self.assertEqual(dataset_xlsx(self.conn, '样品')[1], data)   # the same version gives the same bytes

    def test_a_decimal_is_a_number_only_when_it_reads_back_as_the_same_text(self):
        from ontology_poc_generator.workspace_datasets import dataset_xlsx, xlsx_changes
        text = 'id,v\n1,1.0\n2,2.5\n3,-0.0\n4,1.10\n5,0.30000000000000004\n6,-0\n7,12\n'
        upload(self.conn, [part('数.csv', text.encode())], '小林')
        stored = dataset_records(self.conn, current_dataset(self.conn, '数'))
        _, data = dataset_xlsx(self.conn, '数')
        self.assertEqual(load_table_file('x.xlsx', data)['sources']['数']['records'], stored)
        sheet = load_workbook(io.BytesIO(data)).active
        self.assertEqual([sheet[f'B{r}'].data_type for r in range(2, 9)], ['s', 'n', 's', 's', 's', 's', 'n'])   # 2.5 and 12 stay numbers Excel can add up
        self.assertEqual(xlsx_changes(self.conn, '数'), {'cells': 0, 'first': []})

    def test_an_exported_formula_like_text_reads_back_as_text(self):
        from ontology_poc_generator.workspace_datasets import dataset_xlsx
        upload(self.conn, [part('样品.xlsx', workbook({'Sheet1': [HEADER, ['S001', 'B1', '12.5', '=1+1']]}))], '小林')
        _, data = dataset_xlsx(self.conn, '样品')
        cell = load_workbook(io.BytesIO(data)).active['D2']
        self.assertEqual((cell.value, cell.data_type), ('=1+1', 's'))   # a text cell: Excel shows it, it does not run it
        self.assertTrue(cell.quotePrefix)
        self.assertEqual(load_table_file('x.xlsx', data)['sources']['样品']['records'][0]['结论'], '=1+1')

    def test_the_xlsx_route_is_served_like_the_csv_one(self):
        def call(base, path, payload=None):
            request = Request(base + path, data=None if payload is None else json.dumps(payload).encode(), headers={'Content-Type': 'application/json'})
            try:
                with urlopen(request, timeout=30) as response:
                    return response.status, response.headers.get('Content-Type'), response.headers.get('Content-Disposition'), response.read()
            except HTTPError as exc:
                with exc:
                    return exc.code, exc.headers.get('Content-Type'), None, exc.read()

        with OntologyServerTests().server(gateway=None) as (base, _):
            call(base, '/api/workspace/datasets/upload', {'files': [part('样品.xlsx', workbook({'Sheet1': [HEADER, *ROWS]}))]})
            status, kind, disposition, data = call(base, f'/api/workspace/datasets/{quote("样品")}?format=xlsx&version=1')
            self.assertEqual((status, kind), (200, 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'))
            self.assertIn('xlsx', disposition)
            self.assertEqual([list(r.values()) for r in load_table_file('a.xlsx', data)['sources']['样品']['records']], ROWS)
            self.assertEqual(call(base, f'/api/workspace/datasets/{quote("没有")}?format=xlsx')[0], 404)
            self.assertEqual(call(base, f'/api/workspace/datasets/{quote("样品")}?format=xlsx&version=9')[0], 404)
        from ontology_poc_generator.access import route_role
        self.assertEqual(route_role('GET', '/api/workspace/datasets/样品'), 'viewer')   # and the viewer is refused the rows in the handler, as for the CSV


class ExportChangeTests(unittest.TestCase):
    """Characters an .xlsx cannot hold (control characters other than tab and line breaks) are left out of the export: never silently. The count of cells
    changed and the first of them (sheet, row, column) are on the download's headers and on the dataset page."""
    TEXT = '样品编号,批次,结论\nS001,B1,合格\nS002,B\x0b2,不\x01合格\nS003,B3,合格\n'

    def setUp(self):
        self.conn = open_workspace(':memory:')
        self.addCleanup(self.conn.close)
        upload(self.conn, [part('样品.csv', self.TEXT.encode())], '小林')

    def test_the_cells_the_export_changes_are_counted_and_named(self):
        from ontology_poc_generator.workspace_datasets import dataset_xlsx, xlsx_changes
        said = {'cells': 2, 'first': [{'sheet': '样品', 'row': 3, 'column': '批次'}, {'sheet': '样品', 'row': 3, 'column': '结论'}]}
        self.assertEqual(xlsx_changes(self.conn, '样品'), said)
        self.assertEqual(dataset_detail(self.conn, '样品')['xlsx_changes'], said)
        records = load_table_file('x.xlsx', dataset_xlsx(self.conn, '样品')[1])['sources']['样品']['records']
        self.assertEqual((records[1]['批次'], records[1]['结论']), ('B2', '不合格'))   # what the count says was changed
        upload(self.conn, [part('干净.csv', '编号\nA\n'.encode())], '小林')
        self.assertEqual(xlsx_changes(self.conn, '干净'), {'cells': 0, 'first': []})
        self.assertNotIn('xlsx_changes', dataset_detail(self.conn, '干净'))

    def test_counting_the_changed_cells_of_fifty_thousand_rows_takes_under_a_second(self):
        import time
        from ontology_poc_generator.workspace_datasets import xlsx_changes
        from ontology_poc_generator.workspace_store import import_records
        rows = [{'编号': f'K{i}', '值': f'a\x0bb{i}', '备注': 'x'} for i in range(50_000)]
        import_records(self.conn, '大表', rows, 'upload', 'sha-big', '小林', mode='new')
        started = time.perf_counter()
        found = xlsx_changes(self.conn, '大表')
        self.assertLess(time.perf_counter() - started, 1.0)
        self.assertEqual(found['cells'], 50_000)
        self.assertEqual(found['first'][:2], [{'sheet': '大表', 'row': 2, 'column': '值'}, {'sheet': '大表', 'row': 3, 'column': '值'}])

    def test_the_download_says_so_in_its_headers(self):
        from urllib.parse import unquote
        with OntologyServerTests().server(gateway=None) as (base, _):
            body = json.dumps({'files': [part('样品.csv', self.TEXT.encode())]}).encode()
            with urlopen(Request(base + '/api/workspace/datasets/upload', data=body, headers={'Content-Type': 'application/json'}), timeout=30):
                pass
            with urlopen(base + f'/api/workspace/datasets/{quote("样品")}?format=xlsx', timeout=30) as response:
                self.assertEqual(response.headers['X-OntoPoc-Changed-Cells'], '2')
                first = json.loads(unquote(response.headers['X-OntoPoc-Changed-Cells-First']))
                self.assertEqual(first, [{'sheet': '样品', 'row': 3, 'column': '批次'}, {'sheet': '样品', 'row': 3, 'column': '结论'}])


class ReuploadDiffTests(unittest.TestCase):
    def setUp(self):
        self.conn = open_workspace(':memory:')
        self.addCleanup(self.conn.close)
        upload(self.conn, [part('样品.xlsx', workbook({'Sheet1': [HEADER, *ROWS]}))], '小林')

    def again(self, rows, **more):
        [r] = upload(self.conn, [part('样品-新.xlsx', workbook({'Sheet1': [HEADER, *rows]}), target='样品', **more)], '小王')
        return r

    def test_a_reupload_by_key_reports_added_changed_and_removed(self):
        r = self.again([ROWS[0], ['S002', 'B1', '13.5', '合格'], ['S004', 'B3', '8', '合格']], mode='overwrite', key_columns=['样品编号'])
        diff = r['diff']
        self.assertEqual((diff['by'], diff['key_columns']), ('key', ['样品编号']))
        self.assertEqual({k: diff[k] for k in ('added', 'changed', 'removed', 'unchanged')}, {'added': 1, 'changed': 1, 'removed': 1, 'unchanged': 1})
        self.assertEqual((diff['added_keys'], diff['removed_keys']), (['S004'], ['S003']))
        self.assertEqual(diff['changed_rows'], [{'key': 'S002', 'columns': ['测量值']}])
        version = next(v for v in dataset_detail(self.conn, '样品')['versions'] if v['version'] == 2)
        self.assertEqual(version['diff'], diff)   # the version keeps it for its page

    def test_the_key_of_a_type_on_the_dataset_is_the_declared_key(self):
        create_type(self.conn, {'english_name': 'sample', 'name': '样品', 'dataset': '样品', 'key': ['样品编号'],
                                'properties': [{'column': c} for c in HEADER]}, '小林')
        diff = self.again([ROWS[0], ['S002', 'B1', '13.5', '合格'], ['S004', 'B3', '8', '合格']], mode='overwrite')['diff']
        self.assertEqual((diff['by'], diff['added'], diff['changed'], diff['removed']), ('key', 1, 1, 1))

    def test_without_a_key_rows_are_compared_by_content(self):
        diff = self.again([ROWS[0], ['S002', 'B1', '13.5', '合格'], ['S004', 'B3', '8', '合格']], mode='overwrite')['diff']
        self.assertEqual((diff['by'], diff['added'], diff['changed'], diff['removed'], diff['unchanged']), ('content', 2, 0, 2, 1))

    def test_a_blank_key_is_said_to_be_blank_not_repeated(self):
        from ontology_poc_generator.workspace_store import version_diff
        diff = version_diff([{'id': 'a', 'v': '1'}, {'id': None, 'v': '2'}], [{'id': 'a', 'v': '1'}], ['id'])
        self.assertEqual((diff['by'], diff['why']), ('content', 'key_empty'))
        diff = version_diff([{'id': 'a', 'v': '1'}, {'id': 'a', 'v': '2'}], [{'id': 'a', 'v': '1'}], ['id'])
        self.assertEqual(diff['why'], 'key_not_unique')

    def test_an_update_by_key_removes_nothing(self):
        diff = self.again([['S002', 'B1', '13.5', '合格'], ['S004', 'B3', '8', '合格']], mode='update_by_key', key_columns=['样品编号'])['diff']
        self.assertEqual({k: diff[k] for k in ('by', 'added', 'changed', 'removed', 'unchanged')}, {'by': 'key', 'added': 1, 'changed': 1, 'removed': 0, 'unchanged': 2})

    def test_a_new_dataset_has_no_diff(self):
        [r] = upload(self.conn, [part('别的.xlsx', workbook({'Sheet1': [HEADER, *ROWS]}))], '小林')
        self.assertNotIn('diff', r)
        self.assertNotIn('diff', dataset_detail(self.conn, '别的')['versions'][0])


class FailedLoadTests(unittest.TestCase):
    def setUp(self):
        self.conn = open_workspace(':memory:')
        self.addCleanup(self.conn.close)
        upload(self.conn, [part('样品.xlsx', workbook({'Sheet1': [HEADER, *ROWS]}))], '小林')
        self.before = (current_dataset(self.conn, '样品'), dataset_records(self.conn, current_dataset(self.conn, '样品')))

    def assertUnchanged(self):
        now = current_dataset(self.conn, '样品')
        self.assertEqual((now, dataset_records(self.conn, now)), self.before)
        self.assertEqual(len(dataset_detail(self.conn, '样品')['versions']), 1)

    def test_a_refused_load_names_the_sheet_row_and_column_and_leaves_the_version(self):
        data = workbook({'六月': [HEADER, ['S001', 'B1', '1', '合格'], ['S002', 'B1', '2', '合格'], [None, 'B2', '3', '合格']]})
        with self.assertRaises(ValueError) as caught:
            upload(self.conn, [part('六月.xlsx', data, target='样品', mode='update_by_key', key_columns=['样品编号'])], '小王')
        self.assertIn('工作表“六月”第 4 行“样品编号”列', str(caught.exception))
        with speaking("en"), self.assertRaises(ValueError) as caught:
            upload(self.conn, [part('六月.xlsx', data, target='样品', mode='update_by_key', key_columns=['样品编号'])], '小王')
        self.assertIn('sheet "六月", row 4, column "样品编号"', str(caught.exception))
        self.assertUnchanged()

    def test_a_load_that_fails_while_writing_leaves_the_previous_version_intact(self):
        data = workbook({'Sheet1': [HEADER, ['S009', 'B9', '1', '合格']]})
        with mock.patch('ontology_poc_generator.workspace_store._describe', side_effect=RuntimeError('disk full')), self.assertRaises(RuntimeError):
            upload(self.conn, [part('样品.xlsx', data, target='样品', mode='overwrite')], '小王')
        self.assertUnchanged()
        self.assertEqual([n for (n,) in self.conn.execute("SELECT name FROM sqlite_master WHERE name LIKE 'ds_%'")], [f'ds_{self.before[0]["id"]}'])   # no half-written table


if __name__ == '__main__':
    unittest.main()
