"""Downloads with provenance (V3): an answer's table as CSV or .xlsx, and a type's rows as .xlsx under the property names, every row the reader may read and
no other. Every .xlsx carries a provenance sheet: the definitions the rows stand on and who confirmed them, the data versions, the row rule that limited them
and the reader, as the answer's "Show basis" names them. Text a spreadsheet would run is written as text; a download past MAX_ROWS is refused with a reason.

The sample is test_which_ones' orders and handling measures, here with 2,500 orders. The model is scripted: it never sees a row."""
import csv
import io
import json
import sqlite3
import unittest
import zipfile
from unittest import mock
from urllib.error import HTTPError
from urllib.parse import unquote
from urllib.request import Request, urlopen

import openpyxl

import tests  # noqa: F401  the package turns check D-1 on (tests/__init__.py)
from ontology_poc_generator import access, downloads, model_text
from tests.test_model_written_travels import DraftedCasesTravelTests
from tests.test_which_ones import ORDER, Sample, Scripted, item

ROWS = 2_500
ORDERS = [{'订单号': f'DD{i:06d}', '客户编号': f'KH00{i % 4 + 1}', '紧急程度': '1' if i % 3 == 0 else '0', '金额': str(20000 + i * 7919 % 60000),
           '承诺日期': f'2026-06-{i % 28 + 1:02d}'} for i in range(1, ROWS + 1)]
NAMES = {'订单号': 'Order number', '客户编号': 'Customer', '紧急程度': 'Urgency', '金额': 'Amount', '承诺日期': 'Promised'}
NAMED = {**ORDER, 'properties': [{**p, 'name': NAMES[p['column']]} for p in ORDER['properties']]}
LIST = item({'start': 'order', 'where': [], 'list': {}})
GROUPED = item({'start': 'order', 'where': [], 'via': [], 'group_by': ['客户编号'], 'share': None, 'measure': None})
XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
VERA_ROWS = [r for r in ORDERS if r['客户编号'] == 'KH001']
RISKY = ['=1+2', '+3+4', '-A1', '@SUM(1)', '-5', '+3']   # the last two are plain numbers: left alone, as the dataset CSV leaves them (an upload trims a
# leading tab or CR, so those two are checked on the writer itself)


def part(name: str, rows: list[dict]) -> dict:
    import base64
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=list(rows[0]), lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
    return {'filename': name, 'content_base64': base64.b64encode(out.getvalue().encode('utf-8')).decode()}


def fetch(client, path, lang='en', token=None):
    """(status, headers, bytes) of a download as the page's link (or an agent with a token) gets it."""
    headers = {'Accept-Language': lang, **({'Authorization': f'Bearer {token}'} if token else {'Cookie': f'{client.cookie_name}={client.cookie}'})}
    try:
        with urlopen(Request(client.base + path, headers=headers), timeout=120) as response:
            return response.status, response.headers, response.read()
    except HTTPError as exc:
        with exc:
            return exc.code, exc.headers, exc.read()


def text(value) -> str:
    return '' if value is None else str(value)


def csv_rows(data: bytes) -> list[list[str]]:
    return list(csv.reader(io.StringIO(data.decode('utf-8-sig'))))


def sheet_rows(book, index: int = 0) -> list[list[str]]:
    return [[text(v) for v in row] for row in book.worksheets[index].iter_rows(values_only=True)]


def provenance(book) -> list[list[str]]:
    assert book.worksheets[-1].title in downloads.PROVENANCE_SHEETS, book.sheetnames
    return sheet_rows(book, -1)


def pages(client, path) -> tuple[list[dict], list[list[str]]]:
    """Every page of a list (an answer reopened, or a type's objects tab) as the page reads it: (columns, rows)."""
    status, first = client.get(path)
    assert status == 200, first
    shown = first['answer']['objects'] if 'answer' in first else first
    rows, last = [[text(v) for v in r] for r in shown['rows']], shown['pages']
    for n in range(2, last + 1):
        status, body = client.get(f'{path}{"&" if "?" in path else "?"}page={n}')
        assert status == 200, body
        rows += [[text(v) for v in r] for r in (body['answer']['objects'] if 'answer' in body else body)['rows']]
    return shown['columns'], rows


class Downloads(Sample):
    def ready(self, base, orders=ORDERS):
        """The sample with 2,500 orders under property names; Vera (a viewer) reads only customer KH001's orders and not the amount."""
        team = self.setup(base, view=False, orders=orders, order_type=NAMED)
        admin = team['admin']
        ids = {name: self.user_id(admin, name) for name in ('ann', 'bob', 'vera')}
        rules = [{'column': '客户编号', 'value': 'KH001', 'user_ids': [ids['vera']]}, {'column': '', 'value': '', 'user_ids': [ids['ann'], ids['bob']]}]
        self.assertEqual(admin.post('/api/workspace/row-rules', {'type': 'order', 'rules': rules})[0], 200)
        status, body = admin.post('/api/workspace/column-access', {'type': 'order', 'column': '金额', 'visible_to': [ids['ann'], ids['bob']]})
        self.assertEqual(status, 200, body)
        return team

    def asked(self, client, model, reply, question='列出全部订单') -> dict:
        body = self.ask(client, model, question, reply)
        self.assertEqual(body['status'], 'answered', body)
        return body


class AnswerDownloadTests(Downloads):
    def test_a_list_answer_downloads_whole_as_csv_and_xlsx_and_its_rows_are_the_readers(self):
        model = Scripted(LIST)
        with self.service(gateway=model) as (base, out):
            team = self.ready(base)
            for who, expected in (('ann', ORDERS), ('vera', VERA_ROWS)):
                client = team[who]
                with self.subTest(who=who):
                    asked = self.asked(client, model, LIST)
                    columns, shown = pages(client, f'/api/workspace/ask/{asked["id"]}')
                    self.assertEqual(len(shown), len(expected))
                    head = [c['name'] for c in columns]
                    status, headers, data = fetch(client, f'/api/workspace/ask/{asked["id"]}/download?format=csv')
                    self.assertEqual(status, 200, data)
                    self.assertTrue(headers['Content-Type'].startswith('text/csv'))
                    self.assertIn('.csv', unquote(headers['Content-Disposition']))
                    table = csv_rows(data)
                    self.assertEqual(table[0], head)
                    self.assertEqual(table[1:], shown)   # every page, in the answer's order: 2,500 rows for Ann, whole
                    status, headers, data = fetch(client, f'/api/workspace/ask/{asked["id"]}/download?format=xlsx')
                    self.assertEqual((status, headers['Content-Type']), (200, XLSX), data)
                    book = openpyxl.load_workbook(io.BytesIO(data))
                    self.assertEqual(len(book.worksheets), 2)
                    rows = sheet_rows(book)
                    self.assertEqual(rows[0], head)
                    self.assertEqual(rows[1:], shown)
                    self.assertEqual(sorted(r[0] for r in rows[1:]), sorted(r['订单号'] for r in expected))
                    if who == 'vera':   # a column kept from her is not in the file at all
                        self.assertNotIn('Amount', head)
                        amounts = {r['金额'] for r in ORDERS} - {r['订单号'] for r in ORDERS}
                        self.assertFalse(amounts & {v for row in rows for v in row})
                    else:
                        self.assertEqual(len(rows) - 1, ROWS)

    def test_a_grouped_answer_downloads_its_groups(self):
        model = Scripted(GROUPED)
        with self.service(gateway=model) as (base, out):
            team = self.ready(base)
            asked = self.asked(team['ann'], model, GROUPED, '每个客户有多少订单？')
            status, _, data = fetch(team['ann'], f'/api/workspace/ask/{asked["id"]}/download?format=csv')
            self.assertEqual(status, 200, data)
            table = csv_rows(data)
            self.assertEqual(len(table[0]), 2)
            self.assertEqual(table[1:], [[text(v) for v in g] for g in asked['answer']['groups']])
            vera = self.asked(team['vera'], model, GROUPED, '每个客户有多少订单？')
            status, _, data = fetch(team['vera'], f'/api/workspace/ask/{vera["id"]}/download?format=xlsx')
            self.assertEqual(status, 200, data)
            self.assertEqual(sheet_rows(openpyxl.load_workbook(io.BytesIO(data)))[1:], [['KH001', str(len(VERA_ROWS))]])   # her own count

    def test_an_answer_without_a_table_and_someone_elses_answer_are_refused(self):
        count = item({'start': 'order', 'where': [], 'via': [], 'group_by': None, 'share': None, 'measure': None})
        model = Scripted(count)
        with self.service(gateway=model) as (base, out):
            team = self.ready(base)
            asked = self.asked(team['ann'], model, count, '有多少订单？')
            status, _, data = fetch(team['ann'], f'/api/workspace/ask/{asked["id"]}/download?format=csv')
            self.assertEqual(status, 409, data)
            self.assertIn('table', json.loads(data)['error'])
            status, _, data = fetch(team['ann'], f'/api/workspace/ask/{asked["id"]}/download?format=csv', lang='zh')
            self.assertIn('表', json.loads(data)['error'])
            listed = self.asked(team['ann'], model, LIST)
            self.assertEqual(fetch(team['vera'], f'/api/workspace/ask/{listed["id"]}/download?format=csv')[0], 404)   # not hers: as an id nobody has
            self.assertEqual(fetch(team['ann'], '/api/workspace/ask/987654/download?format=csv')[0], 404)
            self.assertEqual(fetch(team['ann'], f'/api/workspace/ask/{listed["id"]}/download?format=pdf')[0], 400)
            self.assertEqual(fetch(team['ann'], f'/api/workspace/ask/{listed["id"]}/download')[0], 400)


class TypeDownloadTests(Downloads):
    def test_a_type_downloads_every_row_under_property_names_and_a_viewer_only_hers(self):
        with self.service(gateway=None) as (base, out):
            team = self.ready(base)
            for who, expected in (('ann', ORDERS), ('vera', VERA_ROWS)):
                client = team[who]
                with self.subTest(who=who):
                    columns, shown = pages(client, '/api/workspace/types/order/objects')
                    status, headers, data = fetch(client, '/api/workspace/types/order/download')
                    self.assertEqual((status, headers['Content-Type']), (200, XLSX), data)
                    self.assertIn('.xlsx', unquote(headers['Content-Disposition']))
                    book = openpyxl.load_workbook(io.BytesIO(data))
                    self.assertEqual(len(book.worksheets), 2)
                    rows = sheet_rows(book)
                    self.assertEqual(rows[0], [c['name'] for c in columns])   # display names, not column names
                    self.assertEqual(rows[1:], shown)   # the objects tab's rows, every page
                    self.assertEqual(len(rows) - 1, len(expected))   # 2,500 for Ann: no cap below the limit
                    at = rows[0].index('Order number')
                    self.assertEqual([r[at] for r in rows[1:]], [r['订单号'] for r in expected])
                    if who == 'ann':
                        self.assertIn('Amount', rows[0])
                        self.assertEqual([r[rows[0].index('Amount')] for r in rows[1:]], [r['金额'] for r in ORDERS])
                    else:
                        self.assertNotIn('Amount', rows[0])   # the column kept from her is absent, and so is the formula that reads it
                        self.assertNotIn('高风险', rows[0])
            self.assertEqual(fetch(team['ann'], '/api/workspace/types/nothing/download')[0], 404)

    def test_a_token_downloads_what_its_person_may_read_and_the_routes_write_nothing(self):
        model = Scripted(LIST)
        with self.service(gateway=model) as (base, out):
            team = self.ready(base)
            vera = team['vera']
            asked = self.asked(vera, model, LIST)
            status, made = vera.post('/api/auth/tokens', {'label': 'sheet agent', 'scope': 'read'})
            self.assertEqual(status, 200, made)
            conn = sqlite3.connect(out / 'workspace.sqlite')
            tables = [t for (t,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
            counts = lambda: {t: conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0] for t in tables}
            before = counts()
            for path in ('/api/workspace/types/order/download', f'/api/workspace/ask/{asked["id"]}/download?format=xlsx', f'/api/workspace/ask/{asked["id"]}/download?format=csv'):
                with self.subTest(path=path):
                    status, _, by_token = fetch(vera, path, token=made['token'])
                    self.assertEqual(status, 200, by_token)
                    status, _, by_page = fetch(vera, path)
                    if path.endswith('csv'):
                        self.assertEqual(by_token, by_page)
                    else:   # the same rows; the provenance sheet names the token it was read with
                        token_book, page_book = (openpyxl.load_workbook(io.BytesIO(d)) for d in (by_token, by_page))
                        self.assertEqual(sheet_rows(token_book), sheet_rows(page_book))
                        self.assertIn('sheet agent', json.dumps(provenance(token_book), ensure_ascii=False))
            self.assertEqual(counts(), before)
            conn.close()
            for method, path in (('GET', '/api/workspace/types/order/download'), ('GET', '/api/workspace/ask/3/download')):
                self.assertEqual(access.route_role(method, path), 'viewer')
                self.assertTrue(access.read_token_allows(method, path))


class ProvenanceTests(Downloads):
    def test_the_provenance_sheet_matches_show_basis(self):
        model = Scripted(LIST)
        with self.service(gateway=model) as (base, out):
            team = self.ready(base)
            vera = team['vera']
            asked = self.asked(vera, model, LIST)
            status, basis = vera.get(f'/api/workspace/ask/{asked["id"]}', headers={'Accept-Language': 'en'})
            self.assertEqual(status, 200, basis)
            status, _, data = fetch(vera, f'/api/workspace/ask/{asked["id"]}/download?format=xlsx')
            sheet = provenance(openpyxl.load_workbook(io.BytesIO(data)))
            self.assertEqual(sheet[0], ['Item', 'Name', 'Version', 'Confirmed by', 'Confirmed at', 'Detail'])
            lines = {(r[0], r[1]): r for r in sheet[1:]}
            self.assertTrue(basis['definitions'])
            for d in basis['definitions']:
                line = next(r for r in sheet[1:] if r[1] == d['name'] and r[2] == str(d['version']))
                self.assertEqual((line[3], line[4]), (d['confirmed_by'], d['confirmed_at']))
            for name, version in basis['datasets'].items():
                self.assertEqual(lines[('Data', name)][2], str(version))
            self.assertEqual(lines[('Reader', 'Vera (vera)')][5], 'viewer')
            self.assertEqual(lines[('Row rule', basis['limited_by_rule'][0]['name'])][5], basis['limited_by_rule'][0]['rule'])
            self.assertEqual(lines[('Rows', str(len(VERA_ROWS)))][0], 'Rows')
            self.assertEqual(lines[('Question', '列出全部订单')][0], 'Question')
            status, _, data = fetch(vera, f'/api/workspace/ask/{asked["id"]}/download?format=xlsx', lang='zh')
            book = openpyxl.load_workbook(io.BytesIO(data))
            self.assertEqual(book.worksheets[-1].title, 'OntoPoc 出处')
            self.assertEqual(provenance(book)[0], ['项目', '名称', '版本', '确认人', '确认时间', '说明'])
            self.assertIn(['读者', 'Vera (vera)', '', '', '', '查看者'], provenance(book))

    def test_a_types_provenance_names_the_type_its_meanings_its_formula_and_its_data(self):
        with self.service(gateway=None) as (base, out):
            team = self.ready(base)
            ann = team['ann']
            page = ann.get('/api/workspace/types/order')[1]
            status, _, data = fetch(ann, '/api/workspace/types/order/download')
            sheet = provenance(openpyxl.load_workbook(io.BytesIO(data)))
            lines = {(r[0], r[1]): r for r in sheet[1:]}
            self.assertEqual(lines[('Object type', page['name'])][2:5], [str(page['version']), 'Bob', page['confirmed_at']])
            self.assertEqual(lines[('Meaning', f'{page["name"]}.紧急程度')][3], 'Bob')
            self.assertEqual(lines[('Derived property', f'{page["name"]}.高风险')][3], 'Bob')
            self.assertEqual(lines[('Data', 'orders')][2], str(page['dataset_version']))
            self.assertEqual(lines[('Reader', 'Ann (ann)')][5], 'builder')
            self.assertEqual(lines[('Rows', str(ROWS))][0], 'Rows')
            vera = provenance(openpyxl.load_workbook(io.BytesIO(fetch(team['vera'], '/api/workspace/types/order/download')[2])))
            said = {(r[0], r[1]): r for r in vera[1:]}
            self.assertEqual(said[('Row rule', page['name'])][5], '客户编号 = KH001')
            self.assertEqual(said[('Columns kept from you', '1')][0], 'Columns kept from you')
            self.assertNotIn(('Derived property', f'{page["name"]}.高风险'), said)


class SafetyTests(Downloads):
    def test_text_a_spreadsheet_would_run_is_written_as_text(self):
        orders = [{**r, '客户编号': RISKY[i % len(RISKY)]} for i, r in enumerate(ORDERS[:40])]
        model = Scripted(LIST)
        with self.service(gateway=model) as (base, out), mock.patch('tests.test_which_ones.csv_part', part):   # quoted, so a tab or a CR stays in its cell
            team = self.setup(base, view=False, orders=orders, order_type=NAMED)
            ann = team['ann']
            asked = self.asked(ann, model, LIST)
            status, _, data = fetch(ann, f'/api/workspace/ask/{asked["id"]}/download?format=csv')
            self.assertEqual(status, 200, data)
            cells = {row[1] for row in csv_rows(data)[1:]}
            self.assertEqual(cells, {"'=1+2", "'+3+4", "'-A1", "'@SUM(1)", '-5', '+3'})
            table = {'columns': [{'name': '=head', 'kind': 'text', 'model_written': False}], 'rows': [['\t=1'], ['\r=2']]}
            self.assertEqual(csv_rows(downloads._csv(table)), [["'=head"], ["'\t=1"], ["'\r=2"]])
            for path in (f'/api/workspace/ask/{asked["id"]}/download?format=xlsx', '/api/workspace/types/order/download'):
                with self.subTest(path=path):
                    status, _, data = fetch(ann, path)
                    self.assertEqual(status, 200, data)
                    book = openpyxl.load_workbook(io.BytesIO(data))
                    at = sheet_rows(book)[0].index('Customer')
                    written = [row[at] for row in book.worksheets[0].iter_rows(min_row=2)]
                    self.assertTrue(all(c.data_type == 's' for c in written))   # never a formula
                    self.assertTrue(all(c.quotePrefix for c in written if c.value[:1] in '=+-@'))
                    with zipfile.ZipFile(io.BytesIO(data)) as z:
                        self.assertFalse(any('<f>' in z.read(n).decode() or '<f ' in z.read(n).decode() for n in z.namelist() if n.startswith('xl/worksheets/')))
                        self.assertNotIn('definedName', z.read('xl/workbook.xml').decode())

    def test_a_download_past_the_limit_is_refused_with_a_reason_in_the_readers_language(self):
        model = Scripted(LIST)
        with self.service(gateway=model) as (base, out):
            team = self.ready(base)
            asked = self.asked(team['ann'], model, LIST)
            with mock.patch.object(downloads, 'MAX_ROWS', 1000):
                for path in ('/api/workspace/types/order/download', f'/api/workspace/ask/{asked["id"]}/download?format=csv'):
                    with self.subTest(path=path):
                        status, _, data = fetch(team['ann'], path)
                        self.assertEqual(status, 413, data)
                        self.assertIn('1,000', json.loads(data)['error'])
                        self.assertIn('2,500', json.loads(data)['error'])
                        status, _, data = fetch(team['ann'], path, lang='zh')
                        self.assertIn('1,000', json.loads(data)['error'])
                        self.assertIn('行', json.loads(data)['error'])
                self.assertEqual(fetch(team['vera'], '/api/workspace/types/order/download')[0], 200)   # her 625 rows are under it

    def test_the_same_snapshot_gives_the_same_bytes(self):
        with self.service(gateway=None) as (base, out):
            team = self.ready(base, orders=ORDERS[:60])
            first, again = (fetch(team['ann'], '/api/workspace/types/order/download')[2] for _ in range(2))
            self.assertEqual(first, again)


class NameSafetyTests(Downloads):
    """A name reaches a file name and a sheet title: a control character there breaks the workbook, and a bidi control (U+202E) makes the file name read
    backwards. A new name with a control character (a tab is let through) is refused with a reason; a name already in the store is read with those
    characters and every other Unicode format character (Cf) left out of the file name and the sheet title."""
    BAD = '订\u0001单'

    def test_a_name_with_a_control_character_is_refused_in_the_readers_language(self):
        with self.service(gateway=None) as (base, out):
            ann = self.setup(base, view=False)['ann']
            payloads = {'type': {**NAMED, 'english_name': 'order2', 'name': self.BAD},
                        'property': {**NAMED, 'english_name': 'order3', 'name': 'Orders 3', 'properties': [{**NAMED['properties'][0], 'name': 'Order\x7fnumber'}, *NAMED['properties'][1:]]}}
            for what, payload in payloads.items():
                with self.subTest(what=what):
                    status, body = ann.post('/api/workspace/types', payload, headers={'Accept-Language': 'en'})
                    self.assertEqual(status, 400, body)
                    self.assertIn('control character', body['error'])
            upload = {'files': [{**part('more.csv', ORDERS[:3]), 'name': self.BAD}]}
            status, body = ann.post('/api/workspace/datasets/upload', upload, headers={'Accept-Language': 'en'})
            self.assertEqual(status, 400, body)
            self.assertIn('control character', body['error'])
            for path, payload in (('/api/workspace/types', payloads['type']), ('/api/workspace/datasets/upload', upload)):
                status, body = ann.post(path, payload, headers={'Accept-Language': 'zh'})
                self.assertEqual(status, 400, body)
                self.assertIn('控制字符', body['error'])
            self.assertEqual(ann.post('/api/workspace/types', {**NAMED, 'english_name': 'order4', 'name': 'Orders\t4'})[0], 200)   # a tab is let through

    def test_a_name_with_a_format_character_is_refused_but_an_emoji_joiner_is_not(self):
        """Security review finding 3: U+202E and the other characters that spoof a name in the page and the logs (bidi overrides and isolates, invisible spacers) are refused as a control character is; a joiner that scripts and emoji need is not (test_name_characters)."""
        with self.service(gateway=None) as (base, out):
            ann = self.setup(base, view=False)['ann']
            for bad in ('evil\u202egpj', 'a\u200bb', 'a\u2066b', 'a\ufeffb'):
                with self.subTest(name=bad.encode('unicode_escape')):
                    status, body = ann.post('/api/workspace/types', {**NAMED, 'english_name': 'order2', 'name': bad}, headers={'Accept-Language': 'en'})
                    self.assertEqual((status, 'control character' in body.get('error', '')), (400, True), body)
                    upload = {'files': [{**part('more.csv', ORDERS[:3]), 'name': bad}]}
                    status, body = ann.post('/api/workspace/datasets/upload', upload, headers={'Accept-Language': 'en'})
                    self.assertEqual((status, 'control character' in body.get('error', '')), (400, True), body)
            status, body = ann.post('/api/workspace/types', {**NAMED, 'english_name': 'order5', 'name': 'Family \U0001f468\u200d\U0001f469'})
            self.assertEqual(status, 200, body)

    def test_a_stored_name_with_control_or_bidi_characters_downloads_with_them_left_out(self):
        with self.service(gateway=None) as (base, out):
            team = self.ready(base, orders=ORDERS[:30])
            conn = sqlite3.connect(out / 'workspace.sqlite')   # what an older version let in
            with conn:
                conn.execute("UPDATE element_state SET content_json = json_set(content_json, '$.name', ?) WHERE element_id = 'objtype:order'", ('订\u0001单\u202egpj.exe',))
            conn.close()
            for who in ('ann', 'vera'):
                with self.subTest(who=who):
                    status, headers, data = fetch(team[who], '/api/workspace/types/order/download')
                    self.assertEqual(status, 200, data)
                    name = unquote(headers['Content-Disposition'].split("filename*=UTF-8''", 1)[1])
                    self.assertEqual(name, '订单gpj.exe-v1.xlsx')
                    self.assertEqual(openpyxl.load_workbook(io.BytesIO(data)).sheetnames[0], '订单gpj.exe')

    def test_every_download_names_its_file_and_sheet_through_one_helper(self):
        from ontology_poc_generator import workspace_datasets
        self.assertEqual(workspace_datasets.drafted_file_name('a\u202eb\x01c\u200bd\x7f', None, False, 'xlsx'), 'abcd.xlsx')
        self.assertEqual(workspace_datasets.drafted_file_name('订\u202e单', None, True, 'csv'), workspace_datasets.drafted_file_name('订单', None, True, 'csv'))
        self.assertEqual(workspace_datasets._sheet_name('订\x01单\u202e/x'), '订单_x')
        self.assertEqual(workspace_datasets._sheet_name('\x01\u202e'), 'Sheet1')


class ModelWrittenDownloadTests(DraftedCasesTravelTests):
    """Check D-1 reads these downloads cell by cell: a column of what the model wrote is named in X-OntoPoc-Model-Written-Columns and the file name, and no
    route lets a whole file through."""

    def test_a_types_download_marks_the_models_columns_and_nothing_wholesale(self):
        self.drafted_type(confirm=True)
        status, headers, data = fetch(self.bob, '/api/workspace/types/drafted_case/download')
        self.assertEqual(status, 200, data)   # check D-1 ran at the exit and found every model sentence in a marked column
        self.assertEqual(json.loads(unquote(headers['X-OntoPoc-Model-Written-Columns'])), ['purpose', 'requirements'])
        self.assertIsNone(headers.get(model_text.DRAFTED_HEADER))   # not the whole file
        self.assertIn('-AI-written.xlsx', unquote(headers['Content-Disposition']))
        sheet = provenance(openpyxl.load_workbook(io.BytesIO(data)))
        self.assertIn(['AI-written columns', 'purpose, requirements'], [r[:2] for r in sheet])
        for key in ('xl/sharedStrings.xml', 'columns', 'rows[0][1]', 'sheets.OntoPoc provenance[1][1]'):
            for where in ('GET /api/workspace/types/drafted_case/download', 'GET /api/workspace/ask/1/download'):
                self.assertFalse(model_text.allowed('http', where, key), (where, key))

    def test_the_check_reads_every_sheet_of_a_download_cell_by_cell(self):
        self.drafted_type(confirm=True)
        _, headers, data = fetch(self.bob, '/api/workspace/types/drafted_case/download')
        named = {model_text.MODEL_WRITTEN_HEADER: headers[model_text.MODEL_WRITTEN_HEADER]}
        said = openpyxl.load_workbook(io.BytesIO(data)).worksheets[0]['B2'].value
        model_text.check('http', 'GET /api/workspace/types/drafted_case/download', model_text.file_payload(XLSX, data, named))
        for sheet, cell in ((0, 'A2'), (-1, 'B3')):   # the model's words in the key column, or in the provenance sheet
            with self.subTest(sheet=sheet, cell=cell):
                book = openpyxl.load_workbook(io.BytesIO(data))
                book.worksheets[sheet][cell] = said
                out = io.BytesIO()
                book.save(out)
                before = len(model_text.LEAKS)
                try:
                    with self.assertRaises(model_text.ModelTextLeak):
                        model_text.check('http', 'GET /api/workspace/types/drafted_case/download', model_text.file_payload(XLSX, out.getvalue(), named))
                finally:
                    del model_text.LEAKS[before:]


def load_tests(loader, standard, pattern):   # the classes borrowed from other modules keep their own tests where they are defined
    suite = loader.suiteClass()
    for case in (AnswerDownloadTests, TypeDownloadTests, ProvenanceTests, SafetyTests, NameSafetyTests, ModelWrittenDownloadTests):
        suite.addTests(loader.loadTestsFromNames([f'{__name__}.{case.__name__}.{n}' for n in vars(case) if n.startswith('test_')]))
    return suite


if __name__ == '__main__':
    unittest.main()
