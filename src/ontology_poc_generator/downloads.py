"""Downloads with provenance (V3): an answer's table as CSV or .xlsx, and an object type's rows as .xlsx, each holding only what its reader may read.

  an answer   GET /api/workspace/ask/<id>/download?format=csv|xlsx: a kept answer of the reader's own, reopened as its page reopens it (workspace_questions.reopen),
              its whole table at once: every object of a list or a lookup (worked out again under the reader's row rules and the columns they may see now,
              EVERY_ROW instead of one page), or the groups a grouped answer kept. A count, a refusal, a withheld answer and a list at the end of a plan in steps
              (whose rows are not worked out again) have no table: 409, with the reason.
  a type      GET /api/workspace/types/<id>/download: the type's rows as its objects tab reads them (object_types.type_objects, every page): the confirmed
              derived properties and the properties under their names, the rows the reader's row rule keeps, no column kept from them. No 2,000-row cap.

Both are GETs that write nothing: the server reads each in one transaction it rolls back (read_once), so the file is one snapshot. Every .xlsx carries a
provenance sheet (PROVENANCE_SHEETS) naming what the answer's "Show basis" names: the definitions the rows stand on with their version and who confirmed them
when, the data versions read, the row rule that limited the rows, the agent profile asked through, and the reader (with the token they used, if any), then
how many rows the file holds and which columns hold what a model wrote. A CSV is the table alone.

The workbook is written as the case template's export writes its cells (case_template._put: text always as text, a value beginning with = + - or @ marked
with Excel's text prefix, characters a workbook cannot hold left out; no formula, no defined name: without_names), in write-only mode so a big type streams to the
file. A CSV cell follows the dataset CSV's rule (workspace_datasets._csv_cell: = + - @, a tab or a CR at the start gets a ' in front; a plain number is left
alone). The same snapshot gives the same bytes (workspace_datasets.restamp). A column whose cells a model wrote is named in X-OntoPoc-Model-Written-Columns
and the file name says AI-written (workspace_datasets.drafted_headers, drafted_file_name), column by column, never the whole file: check D-1 reads the
download sheet by sheet, cell by cell (model_text.file_payload).

At most MAX_ROWS rows go into one file: past it the download is refused (413) before a row is written, saying how many rows it would hold and the limit,
in the reader's language. Narrow it with a view or a row rule, or ask a builder for the dataset."""
from __future__ import annotations

import csv
import io
import tempfile

from ontology_poc_generator.accounts import ROLE_LABEL
from ontology_poc_generator.caliber import confirmed_words, self_confirmed
from ontology_poc_generator.case_template import _put, without_names
from ontology_poc_generator.derived_properties import derived_id, time_limit
from ontology_poc_generator.lang import tr
from ontology_poc_generator.object_types import _content, dataset_columns, element_row, enum_id, type_detail, type_id, type_objects
from ontology_poc_generator.row_rules import describe, restriction
from ontology_poc_generator.workspace_datasets import XLSX_TYPE, _csv_cell, _sheet_name, _xlsx_value, drafted_file_name, drafted_headers, restamp, workbook_stamp
from ontology_poc_generator.workspace_questions import EVERY_ROW, _kind_and_name, _kind_word, _state_words, reopen
from ontology_poc_generator.workspace_store import current_dataset

MAX_ROWS = 100_000   # rows one download holds at most: 100,000 rows of 21 columns are a 9.5 MB .xlsx, written as read (about 8 MB more memory, measured 2026-12-08)
FORMATS = ('csv', 'xlsx')
PROVENANCE_SHEETS = ('OntoPoc 出处', 'OntoPoc provenance')   # the provenance sheet's name in Chinese and in English (model_text.file_payload reads both)


class DownloadRefused(ValueError):
    """Why a download is not made: str() in the reader's language, `status` the HTTP status (400, 409, 413)."""

    def __init__(self, message: str, status: int):
        super().__init__(message)
        self.status = status


def read_once(conn, make):
    """make() inside one read transaction that is rolled back: the whole file is one snapshot, and nothing is written."""
    conn.execute('BEGIN')
    try:
        return make()
    finally:
        if conn.in_transaction:   # a read stopped for time has ended it already (derived_properties.time_limit)
            conn.execute('ROLLBACK')


def _bounded(rows: int) -> None:
    if rows > MAX_ROWS:
        raise DownloadRefused(tr(f'这个文件会有 {rows:,} 行，一次下载最多 {MAX_ROWS:,} 行：用视图或行规则缩小范围，或请建设者下载数据集',
                                 f'This file would hold {rows:,} rows; one download holds at most {MAX_ROWS:,}. Narrow it with a view or a row rule, '
                                 f'or ask a builder for the dataset'), 413)


def reader_name(user: dict | None) -> str:
    """Who a file was read by: the person's name and user name (case_template's note says it too)."""
    return tr('本机（没有登录）', 'this machine (no sign-in)') if user is None else f'{user["display_name"]} ({user["username"]})'


def _reader_line(user: dict | None) -> list:
    if user is None:
        return [tr('读者', 'Reader'), reader_name(user), '', '', '', '']
    said = ROLE_LABEL[user['role']].lower() if user['role'] in ROLE_LABEL else user['role']
    if user.get('token_id') is not None:   # an agent holding the person's token: it reads what the person may read, and the file says it was the token
        label = user.get('token_label') or ''
        said += tr(f'，用令牌「{label}」', f', with the token "{label}"')
    return [tr('读者', 'Reader'), reader_name(user), '', '', '', said]


def _head() -> list:
    return [tr('项目', 'Item'), tr('名称', 'Name'), tr('版本', 'Version'), tr('确认人', 'Confirmed by'), tr('确认时间', 'Confirmed at'), tr('说明', 'Detail')]


def _definition_line(d: dict) -> list:
    """One definition as "Show basis" names it: what it is, its name, version, who confirmed it and when."""
    detail = d.get('confirmed_line') or ('' if d.get('state') in (None, 'confirmed') else _state_words(d['state']))
    return [_kind_word(d['kind'], bool(d.get('ai_generated'))), d['name'], d.get('version'), d.get('confirmed_by') or '', d.get('confirmed_at') or '', detail]


def _closing_lines(table: dict) -> list[list]:
    rows = [[tr('行', 'Rows'), table['count'], '', '', '', tr('只有你能读到的行；你看不到的列不在文件里', 'only the rows you may read; a column kept from you is not in the file')]]
    model = [c['name'] for c in table['columns'] if c['model_written']]
    if model:
        rows.append([tr('AI 写的列', 'AI-written columns'), tr('、', ', ').join(model), '', '', '',
                     tr('这些列的格子是模型写的，没有人核对过', 'the cells of these columns are what a model wrote; no one checked them')])
    return rows


def _csv(table: dict) -> bytes:
    """The table as a CSV Excel opens correctly (UTF-8 with a byte-order mark), each cell as the dataset CSV writes it (_csv_cell)."""
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(_csv_cell(c['name']) for c in table['columns'])
    writer.writerows(map(_csv_cell, row) for row in table['rows'])
    return out.getvalue().encode('utf-8-sig')


def _workbook(title: str, table: dict, lines: list[list], stamp):
    """The table on its own sheet (header: the column names; each cell by its column's type, _xlsx_value) and the provenance sheet, written cell by cell
    through case_template._put, as an open temporary file: the rows are written as they are read (write-only, which writes every text inline, with no
    shared-string table to hold), and the saved file is copied once, in pieces, with no defined name (without_names) and the times `stamp`'s (restamp).
    Nothing the size of the file is held in memory."""
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell
    book = Workbook(write_only=True)

    def cells(sheet, values):
        out = []
        for value in values:
            cell = WriteOnlyCell(sheet)
            _put(cell, value)
            out.append(cell)
        return out

    sheet = book.create_sheet(_sheet_name(title))
    sheet.append(cells(sheet, [c['name'] for c in table['columns']]))
    kinds = [c['kind'] for c in table['columns']]
    for row in table['rows']:
        sheet.append(cells(sheet, [_xlsx_value(v, k) for v, k in zip(row, kinds)]))
    said = book.create_sheet(tr(*PROVENANCE_SHEETS))
    for line in [_head(), *lines]:
        said.append(cells(said, line))
    book.properties.created = stamp
    out = tempfile.TemporaryFile()   # the file as it is sent (ontology_server's reply_file reads it in pieces and closes it)
    try:
        with tempfile.TemporaryFile() as made:
            book.save(made)
            restamp(made, out, stamp, {'xl/workbook.xml': without_names})
    except BaseException:
        out.close()
        raise
    return out


def _file(fmt: str, stem: str, title: str, table: dict, lines: list[list], stamp) -> tuple:
    """(the file: bytes for a CSV, an open temporary file for an .xlsx; content type; file name; headers)."""
    model = [c['name'] for c in table['columns'] if c['model_written']]
    name, headers = drafted_file_name(stem, None, bool(model), fmt), drafted_headers(None, model)   # by column: never the whole file as the model's
    if fmt == 'csv':
        return _csv(table), 'text/csv; charset=utf-8', name, headers
    return _workbook(title, table, [*lines, *_closing_lines(table)], stamp), XLSX_TYPE, name, headers


# --- an answer's table -------------------------------------------------------------------------------------------------------------------------------

def _group_key(key):
    return tr(' / ', ' / ').join(map(str, key)) if isinstance(key, (list, tuple)) else key


def answer_table(record: dict) -> dict | None:
    """{'columns': [{'name', 'kind', 'model_written'}], 'rows', 'count'} of an answer as its page shows it, or None when it has no table: a list or a lookup
    (answer.objects, with its rows), or groups."""
    answer = record.get('answer')
    if not isinstance(answer, dict) or record.get('withheld') or record.get('rows_not_kept'):
        return None
    objects = answer.get('objects')
    if isinstance(objects, dict):
        if not isinstance(objects.get('rows'), list):
            return None
        columns = [{'name': c.get('name') or c['column'], 'kind': c.get('type') or 'text', 'model_written': bool(c.get('model_written'))} for c in objects['columns']]
        return {'columns': columns, 'rows': objects['rows'], 'count': len(objects['rows'])}
    groups = answer.get('groups')
    if not isinstance(groups, list) or not groups:
        return None
    width = len(groups[0])
    group = {'name': tr('分组', 'Group'), 'kind': 'text', 'model_written': bool(answer.get('groups_model_written') or record.get('groups_model_written'))}   # its keys are the model's
    number = lambda name: {'name': name, 'kind': 'decimal', 'model_written': False}   # what code counted, added up or averaged
    measure, share = answer.get('measure'), answer.get('share')
    if isinstance(measure, dict) and width == 3:
        op = tr('合计', 'sum') if measure.get('op') == 'sum' else tr('平均', 'average')
        rest = [number(tr(f'{measure.get("field")} 的{op}', f'{op} of {measure.get("field")}')), number(tr('计入的个数', 'Counted'))]
    elif isinstance(share, dict) and width == 3:
        rest = [number(f'{share.get("field")} = {share.get("equals")}'), number(tr('总数', 'Total'))]
    elif width == 3:
        rest = [number(tr('合计或平均', 'Sum or average')), number(tr('有值的个数', 'With a value'))]
    else:
        rest = [number(tr('个数', 'Count'))]
    rows = [[_group_key(g[0]), *g[1:]] for g in groups]
    return {'columns': [group, *rest][:width], 'rows': rows, 'count': len(rows), 'total_groups': answer.get('total_groups', len(rows))}


def answer_file(conn, user: dict | None, question_id: int, fmt) -> tuple:
    """(file, content type, file name, headers: _file) of a kept answer's table, the reader's own answer reopened now (workspace_questions.reopen: 404 for an answer
    that is not theirs). Called inside read_once."""
    if fmt not in FORMATS:
        raise DownloadRefused(tr('format 写 csv 或 xlsx', 'format is csv or xlsx'), 400)
    record = reopen(conn, user, question_id, EVERY_ROW)
    table = answer_table(record)
    if table is None:
        said = record.get('reason') if record.get('withheld') or record.get('status') not in ('answered', 'no_data') else None
        raise DownloadRefused(said or tr('这条回答没有表格可以下载：只有列出对象或分组的回答有表格',
                                         'This answer has no table to download: only an answer that lists objects or groups them has one'), 409)
    _bounded(table['count'])
    lines = [_reader_line(user), [tr('问题', 'Question'), record.get('question') or '', '', '', record.get('asked_at') or '', '']]
    profile = record.get('profile')
    if isinstance(profile, dict) and profile.get('id'):   # asked through an agent profile: its scope cut what the answer could read
        lines.append([tr('智能体配置', 'Agent profile'), profile.get('name') or profile['id'], profile.get('version'), '', '', tr('测试', 'test') if profile.get('test') else ''])
    lines += [_definition_line(d) for d in record.get('definitions') or []]
    read = record.get('data_as_of') or [{'dataset': n, 'version': v, 'imported_at': None} for n, v in sorted((record.get('datasets') or {}).items())]
    lines += [[tr('数据', 'Data'), d['dataset'], d['version'], '', '', tr(f'{d["imported_at"]} 导入', f'imported {d["imported_at"]}') if d.get('imported_at') else ''] for d in read]
    lines += [[tr('行规则', 'Row rule'), l['name'], '', '', '', l['rule']] for l in record.get('limited_by_rule') or []]
    if table.get('total_groups', 0) > table['count']:
        lines.append([tr('分组', 'Groups'), f'{table["count"]} / {table["total_groups"]}', '', '', '', tr('回答只保留了排在前面的组', 'the answer keeps the first groups only')])
    stamp = workbook_stamp(max([d['imported_at'] for d in read if d.get('imported_at')] or [record.get('asked_at') or '']))
    return _file(fmt, tr(f'回答-{question_id}', f'answer-{question_id}'), tr('回答', 'Answer'), table, lines, stamp)


# --- a type's rows -----------------------------------------------------------------------------------------------------------------------------------

def _element_line(conn, element_id: str) -> list | None:
    """A definition of the type (the type, a meaning, a derived property) as an answer's basis names it, read from its row now."""
    row = element_row(conn, element_id)
    if row is None or row['content_json'] is None:
        return None
    kind, name = _kind_and_name(conn, row)
    own = row['state'] == 'confirmed' and row['confirmed_by'] and self_confirmed(conn, element_id)
    return _definition_line({'kind': kind, 'name': name, 'state': row['state'], 'version': row['version'], 'confirmed_by': row['confirmed_by'] if row['state'] == 'confirmed' else None,
                             'confirmed_at': row['confirmed_at'] if row['state'] == 'confirmed' else None, 'ai_generated': kind == 'derived' and _content(row).get('kind') == 'ai',
                             **({'confirmed_line': confirmed_words(row['confirmed_by'], None, True)} if own else {})})


def type_file(conn, english_name, user: dict | None) -> tuple:
    """(file, content type, file name, headers: _file) of a type's rows as its objects tab reads them for this person, every page (object_types.type_objects),
    refused past MAX_ROWS before a row is read. Called inside read_once."""
    english_name = str(english_name)
    with time_limit(conn):
        detail = type_detail(conn, english_name, user)
        found = type_objects(conn, english_name, None, user, bound=_bounded, detail=detail)
    dataset = current_dataset(conn, detail['dataset'])
    kinds = {n: c['type'] for n, c in dataset_columns(conn, dataset['id']).items()}
    columns = [{'name': c['name'], 'kind': c.get('type') if c.get('derived') else kinds.get(c['column'], 'text'), 'model_written': bool(c.get('model_written'))} for c in found['columns']]
    table = {'columns': columns, 'rows': found['rows'], 'count': found['total']}
    ids = [type_id(english_name), *(enum_id(english_name, p['column']) for p in detail['properties'] if p['meanings']),
           *(derived_id(english_name, c['column'][len('derived:'):]) for c in found['columns'] if c.get('derived'))]
    lines = [_reader_line(user), *filter(None, (_element_line(conn, i) for i in ids)),
             [tr('数据', 'Data'), dataset['name'], dataset['version'], '', '', tr(f'{dataset["imported_at"]} 导入', f'imported {dataset["imported_at"]}')]]
    limit = restriction(conn, type_id(english_name), user)
    if limit is not None:
        lines.append([tr('行规则', 'Row rule'), detail['name'], '', '', '', describe(limit)])
    if detail.get('columns_kept'):
        lines.append([tr('不给你看的列', 'Columns kept from you'), detail['columns_kept'], '', '', '', tr('不在文件里', 'not in this file')])
    stem = tr(f'{detail["name"]}-第{dataset["version"]}版', f'{detail["name"]}-v{dataset["version"]}')
    return _file('xlsx', stem, detail['name'], table, lines, workbook_stamp(dataset['imported_at']))
